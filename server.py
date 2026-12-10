# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "websockets>=14.0",
# ]
# ///
"""Step 4 Ubuntu WebSocket server: sends 0x01 palettes and 0x02 frames to the ESP32."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal

import websockets
from websockets.asyncio.server import ServerConnection

from frames import (
    BLACK_PALETTE,
    C64_PALETTE,
    apply_pixel_mask,
    darkest_palette_index,
    decode_hello,
    encode_frame,
    encode_palette,
    load_disabled_pixels,
    make_test_picture,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("hypestar_server")


def swapped_palette(idx_a: int = 2, idx_b: int = 3) -> list[tuple[int, int, int]]:
    """Return a copy of C64_PALETTE with two entries swapped (default: Red <-> Cyan)."""
    pal = list(C64_PALETTE)
    pal[idx_a], pal[idx_b] = pal[idx_b], pal[idx_a]
    return pal


class Step4SessionState:
    def __init__(self, swap_delay: float, test_interrupt: bool, stop_event: asyncio.Event) -> None:
        self.swap_delay = swap_delay
        self.test_interrupt = test_interrupt
        self.stop_event = stop_event
        self.connection_count = 0
        self.frame_number = 0
        self.palette = list(C64_PALETTE)
        self.palette_swapped = False
        self.interrupted_once = False

    async def handle_client(self, ws: ServerConnection) -> None:
        self.connection_count += 1
        conn_id = self.connection_count
        peer = ws.remote_address
        log.info("[conn %d] ESP32 connected from %s", conn_id, peer)
        width = height = 0

        try:
            hello_raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
            if not isinstance(hello_raw, (bytes, bytearray)):
                raise ValueError(f"Expected binary hello message, got {type(hello_raw).__name__}")
            width, height = decode_hello(hello_raw)
            log.info("[conn %d] ESP32 reported display dimensions: %dx%d", conn_id, width, height)

            pixels = make_test_picture(width, height)
            disabled = load_disabled_pixels(width=width, height=height)
            if disabled:
                pixels = apply_pixel_mask(
                    pixels, width, height, disabled, off_index=darkest_palette_index(self.palette)
                )

            # Always send current palette followed by current full frame on every connection.
            await self._send_palette_and_frame(ws, width, height, pixels, conn_id)

            # On first connection, demonstrate palette swap (same pixel indices, 2 colors swap).
            if not self.palette_swapped:
                try:
                    await asyncio.wait_for(self.stop_event.wait(), timeout=self.swap_delay)
                except asyncio.TimeoutError:
                    pass
                if not self.stop_event.is_set():
                    log.info(
                        "[conn %d] Swapping palette entries #2 (Red) <-> #3 (Cyan) and resending same pixel indices",
                        conn_id,
                    )
                    self.palette = swapped_palette(2, 3)
                    self.palette_swapped = True
                    await self._send_palette_and_frame(ws, width, height, pixels, conn_id)

            # Optional Step 4 mid-frame disconnect test: send a truncated 0x02 frame and drop the socket.
            if self.test_interrupt and not self.interrupted_once and not self.stop_event.is_set():
                try:
                    await asyncio.wait_for(self.stop_event.wait(), timeout=self.swap_delay)
                except asyncio.TimeoutError:
                    pass
                if not self.stop_event.is_set():
                    self.interrupted_once = True
                    full_msg = encode_frame(self.frame_number, width, height, pixels)
                    truncated = full_msg[: len(full_msg) // 2]
                    log.info(
                        "[conn %d] Sending truncated frame (%d/%d bytes) then closing socket to test reconnect recovery",
                        conn_id,
                        len(truncated),
                        len(full_msg),
                    )
                    await ws.send(truncated)
                    await ws.close(code=1011, reason="simulated mid-frame disconnect")
                    return

            # Hold connection open until stop_event is signaled or client disconnects.
            await self.stop_event.wait()
            if width > 0 and height > 0:
                await ws.send(encode_palette(BLACK_PALETTE))
                await ws.send(encode_frame(self.frame_number, width, height, [0] * (width * height)))
                self.frame_number += 1
                await asyncio.sleep(0.15)
                log.info("[conn %d] Sent blank black frame on clean shutdown", conn_id)
        except websockets.ConnectionClosed as exc:
            log.info("[conn %d] ESP32 disconnected (code=%s)", conn_id, exc.code)
        except Exception as exc:
            log.error("[conn %d] Session error: %s", conn_id, exc)

    async def _send_palette_and_frame(
        self,
        ws: ServerConnection,
        width: int,
        height: int,
        pixels: list[int],
        conn_id: int,
    ) -> None:
        pal_msg = encode_palette(self.palette)
        frame_msg = encode_frame(self.frame_number, width, height, pixels)
        await ws.send(pal_msg)
        await ws.send(frame_msg)
        log.info(
            "[conn %d] Sent palette (%d bytes) + frame #%d (%d bytes)",
            conn_id,
            len(pal_msg),
            self.frame_number,
            len(frame_msg),
        )
        self.frame_number += 1


async def run_server(host: str, port: int, swap_delay: float, test_interrupt: bool) -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    state = Step4SessionState(swap_delay=swap_delay, test_interrupt=test_interrupt, stop_event=stop_event)
    active_tasks: set[asyncio.Task[None]] = set()

    async def handler(ws: ServerConnection) -> None:
        task = asyncio.current_task()
        if task is not None:
            active_tasks.add(task)
        try:
            await state.handle_client(ws)
        finally:
            if task is not None:
                active_tasks.discard(task)

    async with websockets.serve(handler, host, port):
        log.info("Hypestar WebSocket server listening on ws://%s:%d", host, port)
        await stop_event.wait()
        if active_tasks:
            await asyncio.gather(*active_tasks, return_exceptions=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Hypestar Step 4 WebSocket display server.")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0).")
    parser.add_argument("--port", type=int, default=8766, help="WebSocket port (default: 8766).")
    parser.add_argument(
        "--swap-delay",
        type=float,
        default=3.0,
        help="Seconds before swapping palette entries #2 <-> #3 (default: 3.0).",
    )
    parser.add_argument(
        "--test-interrupt",
        action="store_true",
        help="Send a truncated frame and close the connection once to verify reconnect recovery.",
    )
    args = parser.parse_args()
    try:
        asyncio.run(run_server(args.host, args.port, args.swap_delay, args.test_interrupt))
    except KeyboardInterrupt:
        log.info("Server stopped.")


if __name__ == "__main__":
    main()
