"""Wire format encoder/decoder, palettes, 3-panel layout mapping, and test picture."""

from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

PALETTE_MSG_TYPE = 0x01
FRAME_MSG_TYPE = 0x02
HELLO_MSG_TYPE = 0x03
PALETTE_SIZE = 16
PALETTE_MSG_BYTES = 1 + PALETTE_SIZE * 3  # 49 bytes
FRAME_HEADER_BYTES = 5  # 1 type byte + 4-byte big-endian frame number
HELLO_MSG_BYTES = 5  # 1 type byte + uint16be width + uint16be height

# Default physical panel configuration:
# 3x Waveshare 64x32 HUB75 panels stacked vertically (1x3 = 64x96):
#   Board 1 (top, connected to ESP32): upside down (180 deg)
#   Board 2 (middle):                  right side up (0 deg)
#   Board 3 (bottom, end of chain):    upside down (180 deg)
DEFAULT_PANEL_WIDTH = 64
DEFAULT_PANEL_HEIGHT = 32
DEFAULT_BOARD_UPSIDE_DOWN: tuple[bool, ...] = (True, False, True)

BLACK_PALETTE: tuple[tuple[int, int, int], ...] = ((0, 0, 0),) * PALETTE_SIZE

# Commodore 64 Colodore 16-color palette (RGB triplets in index order 0..15).
C64_PALETTE: tuple[tuple[int, int, int], ...] = (
    (0x00, 0x00, 0x00),  # 0: Black
    (0xFF, 0xFF, 0xFF),  # 1: White
    (0x81, 0x33, 0x38),  # 2: Red
    (0x75, 0xCE, 0xC8),  # 3: Cyan
    (0x8E, 0x3C, 0x97),  # 4: Purple
    (0x56, 0xAC, 0x4D),  # 5: Green
    (0x2E, 0x2C, 0x9B),  # 6: Blue
    (0xED, 0xF1, 0x71),  # 7: Yellow
    (0x8E, 0x50, 0x29),  # 8: Orange
    (0x55, 0x38, 0x00),  # 9: Brown
    (0xC4, 0x6C, 0x71),  # 10: Light Red
    (0x4A, 0x4A, 0x4A),  # 11: Dark Grey
    (0x7B, 0x7B, 0x7B),  # 12: Medium Grey
    (0xA9, 0xFF, 0x9F),  # 13: Light Green
    (0x70, 0x6D, 0xEB),  # 14: Light Blue
    (0xB2, 0xB2, 0xB2),  # 15: Light Grey
)


@dataclass(frozen=True)
class VerticalChainLayout:
    """Maps logical (x, y) coordinates onto a 1xN vertical chain of HUB75 panels.

    Board 0 (Board 1 physically) is at the top and connected directly to the ESP32.
    Because HUB75 shifts data sequentially through the daisy chain, the panel farthest
    from the ESP32 occupies DMA chain slot 0 (x in 0..panel_width-1), while Board 1
    (nearest the ESP32) occupies the highest DMA chain slot.
    """

    panel_width: int = DEFAULT_PANEL_WIDTH
    panel_height: int = DEFAULT_PANEL_HEIGHT
    board_upside_down: tuple[bool, ...] = DEFAULT_BOARD_UPSIDE_DOWN

    def __post_init__(self) -> None:
        if self.panel_width <= 0 or self.panel_height <= 0:
            raise ValueError(
                f"Panel dimensions must be positive, got {self.panel_width}x{self.panel_height}"
            )
        if not self.board_upside_down:
            raise ValueError("board_upside_down must contain at least one panel")

    @property
    def panel_count(self) -> int:
        return len(self.board_upside_down)

    @property
    def logical_width(self) -> int:
        return self.panel_width

    @property
    def logical_height(self) -> int:
        return self.panel_height * self.panel_count

    @property
    def dma_width(self) -> int:
        return self.panel_width * self.panel_count

    @property
    def dma_height(self) -> int:
        return self.panel_height

    def logical_to_dma(self, x: int, y: int) -> tuple[int, int]:
        """Translate logical (x, y) to raw HUB75 DMA strip coordinates (dma_x, dma_y)."""
        if not (0 <= x < self.logical_width and 0 <= y < self.logical_height):
            raise ValueError(
                f"Logical coordinate ({x}, {y}) out of bounds for "
                f"{self.logical_width}x{self.logical_height}"
            )
        board_idx = y // self.panel_height
        local_x = x
        local_y = y % self.panel_height
        if self.board_upside_down[board_idx]:
            local_x = (self.panel_width - 1) - local_x
            local_y = (self.panel_height - 1) - local_y
        dma_slot = (self.panel_count - 1) - board_idx
        return dma_slot * self.panel_width + local_x, local_y


DEFAULT_DISABLED_PIXELS_PATH = Path(__file__).with_name("disabled_pixels.json")


def load_disabled_pixels(
    path: str | Path = DEFAULT_DISABLED_PIXELS_PATH,
    width: int = DEFAULT_PANEL_WIDTH,
    height: int = DEFAULT_PANEL_HEIGHT * len(DEFAULT_BOARD_UPSIDE_DOWN),
    panel_height: int = DEFAULT_PANEL_HEIGHT,
) -> set[tuple[int, int]]:
    """Load disabled logical (x, y) coordinates from disabled_pixels.json."""
    cfg_path = Path(path)
    if not cfg_path.exists():
        return set()
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    disabled: set[tuple[int, int]] = set()
    for entry in data.get("disabled_pixels", []):
        if "x" not in entry or "y" not in entry:
            continue
        x = int(entry["x"])
        y = int(entry["y"])
        if "board" in entry and entry["board"] is not None:
            board = int(entry["board"])
            if board < 1 or not (0 <= y < panel_height):
                continue
            y = (board - 1) * panel_height + y
        if 0 <= x < width and 0 <= y < height:
            disabled.add((x, y))
    return disabled


def darkest_palette_index(palette: Sequence[tuple[int, int, int]]) -> int:
    """Return the index of pure black (0, 0, 0), or the darkest entry in palette."""
    return min(range(len(palette)), key=lambda i: sum(c * c for c in palette[i]))


def apply_pixel_mask(
    pixels: Sequence[int],
    width: int,
    height: int,
    disabled_pixels: Iterable[tuple[int, int]],
    off_index: int = 0,
) -> list[int]:
    """Return a copy of pixels with all disabled (x, y) coordinates forced to off_index."""
    out = list(pixels)
    for x, y in disabled_pixels:
        if 0 <= x < width and 0 <= y < height:
            out[y * width + x] = off_index
    return out


def frame_payload_bytes(width: int, height: int) -> int:
    """Return the packed pixel byte count for a width x height display."""
    if width <= 0 or height <= 0:
        raise ValueError(f"Display dimensions must be positive, got {width}x{height}")
    return (width * height + 1) // 2


def encode_hello(width: int, height: int) -> bytes:
    """Encode a 5-byte display hello message (type 0x03 + uint16be width + uint16be height)."""
    if not (1 <= width <= 0xFFFF and 1 <= height <= 0xFFFF):
        raise ValueError(f"Display dimensions out of uint16 range: {width}x{height}")
    return struct.pack(">BHH", HELLO_MSG_TYPE, width, height)


def decode_hello(data: bytes | bytearray | memoryview) -> tuple[int, int]:
    """Decode a 5-byte display hello message into (width, height)."""
    if len(data) != HELLO_MSG_BYTES:
        raise ValueError(f"Hello message must be {HELLO_MSG_BYTES} bytes, got {len(data)}")
    msg_type, width, height = struct.unpack_from(">BHH", data, 0)
    if msg_type != HELLO_MSG_TYPE:
        raise ValueError(f"Expected hello message type 0x{HELLO_MSG_TYPE:02X}, got 0x{msg_type:02X}")
    if width == 0 or height == 0:
        raise ValueError(f"Hello dimensions must be positive, got {width}x{height}")
    return width, height


def encode_palette(palette: Sequence[tuple[int, int, int]]) -> bytes:
    """Encode 16 RGB triplets into a 49-byte palette message (type 0x01)."""
    if len(palette) != PALETTE_SIZE:
        raise ValueError(f"Palette must have {PALETTE_SIZE} colors, got {len(palette)}")

    out = bytearray(PALETTE_MSG_BYTES)
    out[0] = PALETTE_MSG_TYPE
    offset = 1
    for idx, color in enumerate(palette):
        if len(color) != 3:
            raise ValueError(f"Palette entry {idx} must be an RGB triplet, got {color!r}")
        r, g, b = color
        if not (0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255):
            raise ValueError(f"Palette entry {idx} out of 0..255 range: {color!r}")
        out[offset] = r
        out[offset + 1] = g
        out[offset + 2] = b
        offset += 3
    return bytes(out)


def decode_palette(data: bytes | bytearray | memoryview) -> list[tuple[int, int, int]]:
    """Decode a 49-byte palette message (type 0x01) into 16 RGB triplets."""
    if len(data) != PALETTE_MSG_BYTES:
        raise ValueError(f"Palette message must be {PALETTE_MSG_BYTES} bytes, got {len(data)}")
    if data[0] != PALETTE_MSG_TYPE:
        raise ValueError(f"Expected palette message type 0x{PALETTE_MSG_TYPE:02X}, got 0x{data[0]:02X}")

    return [
        (data[1 + i * 3], data[2 + i * 3], data[3 + i * 3])
        for i in range(PALETTE_SIZE)
    ]


def pack_indices(indices: Sequence[int]) -> bytes:
    """Pack 4-bit color indices two per byte (first pixel in high nibble, second in low nibble)."""
    count = len(indices)
    out = bytearray((count + 1) // 2)
    for i in range(0, count, 2):
        hi = indices[i]
        if not 0 <= hi <= 15:
            raise ValueError(f"Pixel index {i} out of 0..15 range: {hi}")
        if i + 1 < count:
            lo = indices[i + 1]
            if not 0 <= lo <= 15:
                raise ValueError(f"Pixel index {i + 1} out of 0..15 range: {lo}")
        else:
            lo = 0
        out[i // 2] = (hi << 4) | lo
    return bytes(out)


def unpack_indices(data: bytes | bytearray | memoryview, pixel_count: int) -> list[int]:
    """Unpack 4-bit color indices from packed bytes, ignoring trailing padding nibble if odd."""
    if pixel_count < 0:
        raise ValueError(f"pixel_count must be non-negative, got {pixel_count}")
    expected_bytes = (pixel_count + 1) // 2
    if len(data) != expected_bytes:
        raise ValueError(f"Expected {expected_bytes} packed bytes for {pixel_count} pixels, got {len(data)}")

    out: list[int] = []
    for byte in data:
        out.append((byte >> 4) & 0x0F)
        if len(out) < pixel_count:
            out.append(byte & 0x0F)
    return out


def encode_frame(
    frame_number: int,
    width: int,
    height: int,
    pixels: Sequence[int],
) -> bytes:
    """Encode a full frame message (type 0x02 + uint32be frame_number + packed 4-bit pixels)."""
    if not 0 <= frame_number <= 0xFFFFFFFF:
        raise ValueError(f"frame_number out of uint32 range: {frame_number}")
    expected_pixels = width * height
    if width <= 0 or height <= 0:
        raise ValueError(f"Display dimensions must be positive, got {width}x{height}")
    if len(pixels) != expected_pixels:
        raise ValueError(f"Expected {expected_pixels} pixels for {width}x{height}, got {len(pixels)}")

    header = struct.pack(">BI", FRAME_MSG_TYPE, frame_number)
    return header + pack_indices(pixels)


def decode_frame(
    data: bytes | bytearray | memoryview,
    width: int,
    height: int,
) -> tuple[int, list[int]]:
    """Decode a full frame message into (frame_number, pixel_indices)."""
    expected_payload = frame_payload_bytes(width, height)
    expected_len = FRAME_HEADER_BYTES + expected_payload
    if len(data) != expected_len:
        raise ValueError(
            f"Frame message for {width}x{height} must be {expected_len} bytes, got {len(data)}"
        )
    msg_type, frame_number = struct.unpack_from(">BI", data, 0)
    if msg_type != FRAME_MSG_TYPE:
        raise ValueError(f"Expected frame message type 0x{FRAME_MSG_TYPE:02X}, got 0x{msg_type:02X}")

    pixels = unpack_indices(memoryview(data)[FRAME_HEADER_BYTES:], width * height)
    return frame_number, pixels


def make_test_picture(width: int = 64, height: int = 96) -> list[int]:
    """Generate the canonical test picture:
    - 4x4 grid of all 16 palette colors (catches swapped color channels)
    - White mark in the top-left corner (catches rotation)
    - Alternating pixels along the bottom edge (catches reversed nibble packing)
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"Display dimensions must be positive, got {width}x{height}")

    pixels = [0] * (width * height)
    for y in range(height):
        cell_row = (y * 4) // height
        row_offset = y * width
        for x in range(width):
            cell_col = (x * 4) // width
            pixels[row_offset + x] = cell_row * 4 + cell_col

    # White (index 1) mark in the top-left corner.
    mark_w = max(1, min(4, width // 8 or 1))
    mark_h = max(1, min(4, height // 8 or 1))
    for y in range(mark_h):
        for x in range(mark_w):
            pixels[y * width + x] = 1

    # Alternating white (1) / black (0) pixels along the bottom edge.
    bottom_offset = (height - 1) * width
    for x in range(width):
        pixels[bottom_offset + x] = 1 if (x % 2 == 0) else 0

    return pixels


def render_rgb(
    width: int,
    height: int,
    pixels: Sequence[int],
    palette: Sequence[tuple[int, int, int]],
    scale: int = 1,
) -> bytes:
    """Expand indexed pixels to nearest-neighbor scaled RGB24 bytes."""
    if scale <= 0:
        raise ValueError(f"scale must be positive, got {scale}")
    if len(pixels) != width * height:
        raise ValueError(f"Expected {width * height} pixels, got {len(pixels)}")

    out_row_bytes = width * scale * 3
    out = bytearray(height * scale * out_row_bytes)
    for y in range(height):
        row = bytearray(out_row_bytes)
        src_row = y * width
        dst = 0
        for x in range(width):
            r, g, b = palette[pixels[src_row + x]]
            for _ in range(scale):
                row[dst] = r
                row[dst + 1] = g
                row[dst + 2] = b
                dst += 3
        for sy in range(scale):
            start = (y * scale + sy) * out_row_bytes
            out[start : start + out_row_bytes] = row
    return bytes(out)


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def write_png(path: str | Path, width: int, height: int, rgb_bytes: bytes) -> None:
    """Write an uncompressed-filter RGB24 PNG file using only the Python standard library."""
    expected = width * height * 3
    if len(rgb_bytes) != expected:
        raise ValueError(f"Expected {expected} RGB bytes for {width}x{height}, got {len(rgb_bytes)}")

    stride = width * 3
    raw = bytearray((stride + 1) * height)
    for y in range(height):
        dst = y * (stride + 1)
        raw[dst] = 0  # Filter type 0 (None)
        src = y * stride
        raw[dst + 1 : dst + 1 + stride] = rgb_bytes[src : src + stride]

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"".join(
        (
            b"\x89PNG\r\n\x1a\n",
            _png_chunk(b"IHDR", ihdr),
            _png_chunk(b"IDAT", zlib.compress(bytes(raw), level=6)),
            _png_chunk(b"IEND", b""),
        )
    )
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(png)
