# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "websockets>=14.0",
#     "pillow>=10.0",
# ]
# ///
"""Stream a looping animation (built-in 8-bit SpongeBob walking or any --gif) to the ESP32."""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
import signal
from pathlib import Path

import websockets
from PIL import Image, ImageSequence
from websockets.asyncio.server import ServerConnection

from frames import (
    BLACK_PALETTE,
    apply_pixel_mask,
    darkest_palette_index,
    decode_hello,
    encode_frame,
    encode_palette,
    load_disabled_pixels,
    render_rgb,
    write_png,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("hypestar_anim")

# Custom 16-color Bikini Bottom / SpongeBob palette.
SPONGEBOB_PALETTE: tuple[tuple[int, int, int], ...] = (
    (0x08, 0x18, 0x38),  # 0: Deep ocean dark
    (0x1E, 0x8C, 0xD8),  # 1: Ocean blue sky
    (0x66, 0xCC, 0xFF),  # 2: Light cyan / bubbles
    (0xE8, 0xD2, 0x8A),  # 3: Sand light
    (0xC4, 0xA4, 0x58),  # 4: Sand dark / pebbles
    (0xFF, 0xE6, 0x1A),  # 5: SpongeBob yellow
    (0xC8, 0xA8, 0x00),  # 6: Sponge holes / shade
    (0xFF, 0xFF, 0xFF),  # 7: White (eyes, shirt, teeth, socks)
    (0x18, 0x68, 0xCC),  # 8: Iris blue / sock blue
    (0xE8, 0x20, 0x20),  # 9: Red tie / mouth / sock red
    (0x8B, 0x4E, 0x1E),  # 10: Brown square pants
    (0x55, 0x2D, 0x0E),  # 11: Dark brown shade
    (0x00, 0x00, 0x00),  # 12: Black (outlines, shoes, pupils, belt)
    (0xFF, 0x7A, 0xA8),  # 13: Pink (tongue, flower)
    (0x3E, 0xB8, 0x52),  # 14: Seaweed green
    (0xB8, 0x66, 0xFF),  # 15: Purple flower
)


def _set_px(buf: list[int], w: int, h: int, x: int, y: int, c: int) -> None:
    if 0 <= x < w and 0 <= y < h:
        buf[y * w + x] = c


def _fill_rect(buf: list[int], w: int, h: int, x0: int, y0: int, rw: int, rh: int, c: int) -> None:
    for y in range(y0, y0 + rh):
        if 0 <= y < h:
            row = y * w
            for x in range(x0, x0 + rw):
                if 0 <= x < w:
                    buf[row + x] = c


def _draw_line(buf: list[int], w: int, h: int, x0: int, y0: int, x1: int, y1: int, c: int, thick: int = 1) -> None:
    steps = max(abs(x1 - x0), abs(y1 - y0), 1)
    for i in range(steps + 1):
        x = round(x0 + (x1 - x0) * i / steps)
        y = round(y0 + (y1 - y0) * i / steps)
        for dy in range(thick):
            for dx in range(thick):
                _set_px(buf, w, h, x + dx, y + dy, c)


def _draw_flower(buf: list[int], w: int, h: int, cx: int, cy: int, petal_c: int, center_c: int) -> None:
    # Classic Bikini Bottom sky flower
    for dx, dy in ((-3, 0), (3, 0), (0, -3), (0, 3), (-2, -2), (2, -2), (-2, 2), (2, 2)):
        _fill_rect(buf, w, h, cx + dx - 1, cy + dy - 1, 2, 2, petal_c)
    _fill_rect(buf, w, h, cx - 1, cy - 1, 3, 3, center_c)


def render_spongebob_frame(width: int, height: int, tick: int) -> list[int]:
    """Render one frame of SpongeBob happily walking across Bikini Bottom."""
    buf = [1] * (width * height)  # Ocean blue sky

    ground_y = int(height * 0.78)  # ~75 on 64x96

    # Drifting Bikini Bottom sky flowers (top panel)
    f1_x = (width - ((tick * 1) % (width + 20))) + 6
    f2_x = (width - ((tick * 1 + 40) % (width + 20))) + 6
    _draw_flower(buf, width, height, f1_x, 11, 13, 5)
    _draw_flower(buf, width, height, f2_x, 22, 15, 2)

    # Rising bubbles
    for idx, (bx_base, speed, phase) in enumerate(((10, 2, 0), (54, 1, 17), (46, 2, 33))):
        by = (ground_y - 4) - ((tick * speed + phase) % (ground_y - 6))
        bx = bx_base + int(round(math.sin((tick + phase) * 0.4) * 2))
        _fill_rect(buf, width, height, bx, by, 3, 3, 2)
        _set_px(buf, width, height, bx + 1, by + 1, 7)

    # Scrolling sandy floor
    _fill_rect(buf, width, height, 0, ground_y, width, height - ground_y, 3)
    _fill_rect(buf, width, height, 0, ground_y, width, 2, 4)

    # Scrolling sand pebbles (gives strong sense of walking forward to the right)
    scroll = (tick * 3) % width
    for px_base, py_off, pw in ((4, 5, 4), (20, 10, 5), (38, 6, 3), (52, 13, 4), (12, 16, 3), (44, 17, 5)):
        px = (px_base - scroll) % width
        _fill_rect(buf, width, height, px, ground_y + py_off, pw, 2, 4)

    # Swaying background seaweed on left/right edges
    sway = int(round(math.sin(tick * 0.5) * 1.5))
    for base_x in ((5 - scroll // 2) % width, (56 - scroll // 2) % width):
        for seg in range(10):
            sx = base_x + (sway if seg > 4 else 0)
            _fill_rect(buf, width, height, sx, ground_y - 2 - seg * 2, 2, 2, 14)

    # Walking cycle kinematics (8-step smooth stride)
    phase = (tick % 8) * (2.0 * math.pi / 8.0)
    bob = -int(round(abs(math.sin(phase)) * 3))  # Happy bounce on each step
    stride = int(round(math.sin(phase) * 7))     # Leg swing
    arm_swing = -int(round(math.sin(phase) * 6)) # Opposite arm swing

    cx = width // 2
    body_w = 26
    body_h = 26
    pants_h = 9
    shirt_h = 4
    body_x = cx - body_w // 2
    body_y = ground_y - 16 - pants_h - shirt_h - body_h + bob

    # --- Back arm (left side, behind body) ---
    l_shoulder_x = body_x
    l_shoulder_y = body_y + 18
    l_hand_x = l_shoulder_x - 6 - arm_swing // 2
    l_hand_y = l_shoulder_y + 8 + abs(arm_swing) // 3
    _fill_rect(buf, width, height, l_shoulder_x - 3, l_shoulder_y - 2, 4, 4, 7)  # White sleeve
    _draw_line(buf, width, height, l_shoulder_x - 2, l_shoulder_y + 1, l_hand_x, l_hand_y, 5, thick=2)
    _fill_rect(buf, width, height, l_hand_x - 1, l_hand_y - 1, 4, 4, 5)  # Hand

    # --- Legs & Shoes (crossing into bottom panel!) ---
    hip_y = body_y + body_h + shirt_h + pants_h
    foot_y = ground_y + 3

    for side, leg_dx in ((-5, stride), (5, -stride)):
        hip_x = cx + side
        ankle_x = cx + side + leg_dx
        lift = max(0, int(round(math.cos(phase + (0 if side < 0 else math.pi)) * 3)))
        ankle_y = foot_y - 4 - lift

        # Brown pants leg cuff
        _fill_rect(buf, width, height, hip_x - 2, hip_y, 5, 3, 10)
        # Yellow upper leg
        mid_x = (hip_x + ankle_x) // 2
        mid_y = (hip_y + 2 + ankle_y) // 2
        _draw_line(buf, width, height, hip_x, hip_y + 2, mid_x, mid_y, 5, thick=2)
        # White sock with blue + red stripes
        _draw_line(buf, width, height, mid_x, mid_y, ankle_x, ankle_y, 7, thick=2)
        _fill_rect(buf, width, height, mid_x, mid_y + 1, 2, 1, 8)
        _fill_rect(buf, width, height, (mid_x + ankle_x) // 2, (mid_y + ankle_y) // 2, 2, 1, 9)
        # Big shiny black shoe (pointing right!)
        _fill_rect(buf, width, height, ankle_x - 2, ankle_y, 9, 5, 12)
        _fill_rect(buf, width, height, ankle_x + 3, ankle_y - 1, 4, 2, 12)
        _set_px(buf, width, height, ankle_x + 4, ankle_y + 1, 7)  # Shoe shine

    # --- SpongeBob's Yellow Square Body ---
    # Black outline
    _fill_rect(buf, width, height, body_x - 1, body_y - 1, body_w + 2, body_h + shirt_h + pants_h + 2, 12)
    # Yellow sponge interior
    _fill_rect(buf, width, height, body_x, body_y, body_w, body_h, 5)
    # Subtle wavy sponge bumps along top & sides
    for bump in range(0, body_w, 4):
        _set_px(buf, width, height, body_x + bump + 1, body_y - 1, 5)
        _set_px(buf, width, height, body_x + bump + 1, body_y - 2, 12)
    # Darker yellow sponge holes
    for hx, hy, hs in ((2, 2, 3), (21, 3, 3), (3, 19, 3), (21, 18, 2), (18, 22, 2)):
        _fill_rect(buf, width, height, body_x + hx, body_y + hy, hs, hs, 6)

    # --- Face (looking happily slightly right!) ---
    eye_y = body_y + 6
    for ex in (body_x + 7, body_x + 15):
        # Eyelashes (3 per eye)
        for lx in (ex, ex + 2, ex + 4):
            _set_px(buf, width, height, lx, eye_y - 2, 12)
            _set_px(buf, width, height, lx, eye_y - 1, 12)
        # White sclera
        _fill_rect(buf, width, height, ex - 1, eye_y, 7, 7, 12)
        _fill_rect(buf, width, height, ex, eye_y + 1, 5, 5, 7)
        # Blue iris + black pupil shifted slightly right
        _fill_rect(buf, width, height, ex + 2, eye_y + 2, 3, 3, 8)
        _fill_rect(buf, width, height, ex + 3, eye_y + 3, 2, 2, 12)

    # Rosy cheeks
    _fill_rect(buf, width, height, body_x + 4, eye_y + 7, 3, 2, 13)
    _fill_rect(buf, width, height, body_x + 20, eye_y + 7, 3, 2, 13)

    # Big nose pointing right
    _fill_rect(buf, width, height, body_x + 13, eye_y + 6, 4, 2, 5)
    _fill_rect(buf, width, height, body_x + 13, eye_y + 8, 4, 1, 6)

    # Big goofy smile + two buck teeth + pink tongue
    mouth_y = body_y + 16
    _fill_rect(buf, width, height, body_x + 6, mouth_y, 15, 1, 12)
    _fill_rect(buf, width, height, body_x + 8, mouth_y + 1, 11, 4, 9)  # Red mouth
    _fill_rect(buf, width, height, body_x + 10, mouth_y + 1, 3, 3, 7)  # Left buck tooth
    _fill_rect(buf, width, height, body_x + 14, mouth_y + 1, 3, 3, 7)  # Right buck tooth
    _fill_rect(buf, width, height, body_x + 11, mouth_y + 4, 5, 1, 13) # Pink tongue

    # --- White Shirt + Red Tie ---
    shirt_y = body_y + body_h
    _fill_rect(buf, width, height, body_x, shirt_y, body_w, shirt_h, 7)
    # Shirt collar notches
    _set_px(buf, width, height, cx - 3, shirt_y + 1, 12)
    _set_px(buf, width, height, cx + 3, shirt_y + 1, 12)

    # --- Brown Square Pants + Belt ---
    pants_y = shirt_y + shirt_h
    _fill_rect(buf, width, height, body_x, pants_y, body_w, pants_h, 10)
    _fill_rect(buf, width, height, body_x, pants_y + pants_h - 2, body_w, 2, 11)
    # Black dashed belt
    for bx in range(body_x + 1, body_x + body_w - 2, 5):
        _fill_rect(buf, width, height, bx, pants_y + 2, 3, 2, 12)

    # Red tie hanging over shirt and pants
    _fill_rect(buf, width, height, cx - 1, shirt_y, 3, 3, 9)
    _fill_rect(buf, width, height, cx - 2, pants_y, 5, 4, 9)
    _fill_rect(buf, width, height, cx - 1, pants_y + 4, 3, 2, 9)

    # --- Front arm (right side, swinging happily) ---
    r_shoulder_x = body_x + body_w
    r_shoulder_y = body_y + 18
    r_hand_x = r_shoulder_x + 5 + arm_swing // 2
    r_hand_y = r_shoulder_y + 7 - arm_swing // 3
    _fill_rect(buf, width, height, r_shoulder_x - 1, r_shoulder_y - 2, 4, 4, 7)  # White sleeve
    _draw_line(buf, width, height, r_shoulder_x + 1, r_shoulder_y + 1, r_hand_x, r_hand_y, 5, thick=2)
    _fill_rect(buf, width, height, r_hand_x - 1, r_hand_y - 1, 4, 4, 5)  # Hand

    return buf


def load_gif_frames(gif_path: Path, width: int, height: int) -> tuple[list[tuple[int, int, int]], list[list[int]], float]:
    """Load an animated GIF, fit/pad to width x height, and quantize to a shared 16-color palette."""
    with Image.open(gif_path) as im:
        raw_frames: list[Image.Image] = []
        durations_ms: list[int] = []
        for frame in ImageSequence.Iterator(im):
            durations_ms.append(frame.info.get("duration", 100) or 100)
            rgba = frame.convert("RGBA")
            canvas = Image.new("RGB", (width, height), (0, 0, 0))
            rgba.thumbnail((width, height), Image.Resampling.NEAREST)
            off_x = (width - rgba.width) // 2
            off_y = (height - rgba.height) // 2
            canvas.paste(rgba, (off_x, off_y), rgba)
            raw_frames.append(canvas)

    # Build a shared 16-color palette from a horizontal strip of sampled frames
    sample_step = max(1, len(raw_frames) // 16)
    samples = raw_frames[::sample_step]
    strip = Image.new("RGB", (width * len(samples), height))
    for i, f in enumerate(samples):
        strip.paste(f, (i * width, 0))
    pal_img = strip.quantize(colors=16, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)

    raw_pal = pal_img.getpalette() or []
    palette: list[tuple[int, int, int]] = []
    for i in range(16):
        base = i * 3
        if base + 2 < len(raw_pal):
            palette.append((raw_pal[base], raw_pal[base + 1], raw_pal[base + 2]))
        else:
            palette.append((0, 0, 0))

    indexed_frames = [
        list(f.quantize(palette=pal_img, dither=Image.Dither.NONE).getdata())
        for f in raw_frames
    ]
    avg_ms = sum(durations_ms) / max(1, len(durations_ms))
    fps = max(1.0, min(20.0, 1000.0 / avg_ms))
    return palette, indexed_frames, fps


async def send_blank_frame(ws: ServerConnection, width: int, height: int, frame_num: int) -> None:
    """Send an all-black palette + zeroed frame to blank the LED panels cleanly."""
    try:
        await ws.send(encode_palette(BLACK_PALETTE))
        await ws.send(encode_frame(frame_num, width, height, [0] * (width * height)))
        await asyncio.sleep(0.15)
        log.info("Sent blank black frame (#%d) to turn off panels.", frame_num)
    except Exception as exc:
        log.debug("Skipped blank frame on closed socket: %s", exc)


async def stream_to_client(
    ws: ServerConnection,
    gif_path: Path | None,
    fps_override: float | None,
    duration: float | None,
    blank_once: bool,
    stop_event: asyncio.Event,
) -> None:
    peer = ws.remote_address
    log.info("ESP32 connected from %s", peer)
    width = height = 0
    frame_num = 0
    try:
        hello_raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
        if not isinstance(hello_raw, (bytes, bytearray)):
            raise ValueError("Expected binary 0x03 hello message")
        width, height = decode_hello(hello_raw)
        log.info("ESP32 reported display dimensions: %dx%d", width, height)

        if blank_once:
            await send_blank_frame(ws, width, height, 0)
            stop_event.set()
            return

        if gif_path is not None:
            palette, frames, gif_fps = load_gif_frames(gif_path, width, height)
            fps = fps_override or gif_fps
            log.info("Loaded GIF %s: %d frames @ %.1f FPS", gif_path, len(frames), fps)
        else:
            palette = list(SPONGEBOB_PALETTE)
            frames = [render_spongebob_frame(width, height, t) for t in range(64)]
            fps = fps_override or 10.0
            log.info("Generated SpongeBob walking animation (%dx%d, %d frames @ %.1f FPS)", width, height, len(frames), fps)

        # Apply disabled_pixels.json mask so broken LEDs stay off on both host/emulator and board
        disabled = load_disabled_pixels(width=width, height=height)
        if disabled:
            off_idx = darkest_palette_index(palette)
            frames = [apply_pixel_mask(f, width, height, disabled, off_index=off_idx) for f in frames]
            log.info("Applied pixel shut-off mask: %d disabled pixel(s)", len(disabled))

        # Save a preview PNG of frame 0 for quick host inspection
        preview_path = Path("build/preview/animation_frame0.png")
        write_png(preview_path, width * 6, height * 6, render_rgb(width, height, frames[0], palette, scale=6))

        await ws.send(encode_palette(palette))
        log.info("Sent 16-color palette (49 bytes)")

        period = 1.0 / fps
        start = asyncio.get_running_loop().time()
        while not stop_event.is_set():
            t_frame = asyncio.get_running_loop().time()
            if duration is not None and (t_frame - start) >= duration:
                log.info("Reached requested duration (%.1fs); stopping stream.", duration)
                stop_event.set()
                break
            pixels = frames[frame_num % len(frames)]
            await ws.send(encode_frame(frame_num, width, height, pixels))
            frame_num += 1
            if frame_num % int(max(1, round(fps * 2))) == 0:
                log.info("Streamed %d frames (%.1f FPS target)", frame_num, fps)
            elapsed = asyncio.get_running_loop().time() - t_frame
            wait_s = max(0.0, period - elapsed)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=wait_s)
            except asyncio.TimeoutError:
                pass

        if width > 0 and height > 0:
            await send_blank_frame(ws, width, height, frame_num)
    except websockets.ConnectionClosed as exc:
        log.info("ESP32 disconnected (code=%s)", exc.code)


async def run_server(
    host: str,
    port: int,
    gif_path: Path | None,
    fps: float | None,
    duration: float | None,
    blank_once: bool,
) -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    active_tasks: set[asyncio.Task[None]] = set()

    async def handler(ws: ServerConnection) -> None:
        task = asyncio.current_task()
        if task is not None:
            active_tasks.add(task)
        try:
            await stream_to_client(ws, gif_path, fps, duration, blank_once, stop_event)
        finally:
            if task is not None:
                active_tasks.discard(task)

    async with websockets.serve(handler, host, port):
        log.info("Animation WebSocket server listening on ws://%s:%d", host, port)
        await stop_event.wait()
        if active_tasks:
            await asyncio.gather(*active_tasks, return_exceptions=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Stream SpongeBob walking (or any GIF) to the ESP32 HUB75 display.")
    parser.add_argument("--host", default="0.0.0.0", help="Bind IPv4 address (default: 0.0.0.0).")
    parser.add_argument("--port", type=int, default=8766, help="WebSocket port (default: 8766).")
    parser.add_argument("--gif", type=Path, default=None, help="Optional path to an animated .gif file.")
    parser.add_argument("--fps", type=float, default=None, help="Override playback FPS (default: 10 for SpongeBob).")
    parser.add_argument("--duration", type=float, default=None, help="Optional stop time in seconds.")
    parser.add_argument(
        "--blank-once",
        action="store_true",
        help="Wait for the ESP32 to connect, send one all-black frame to turn off the LEDs, and exit.",
    )
    args = parser.parse_args()
    asyncio.run(run_server(args.host, args.port, args.gif, args.fps, args.duration, args.blank_once))


if __name__ == "__main__":
    main()
