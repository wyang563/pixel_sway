"""Step 1/2 preview: generate, encode, decode, verify, and render the panel test picture."""

from __future__ import annotations

import argparse
from pathlib import Path

from frames import (
    C64_PALETTE,
    DEFAULT_PANEL_HEIGHT,
    DEFAULT_PANEL_WIDTH,
    PALETTE_MSG_BYTES,
    decode_frame,
    decode_palette,
    encode_frame,
    encode_palette,
    frame_payload_bytes,
    make_test_picture,
    render_rgb,
    write_png,
)

PREVIEW_SCALE = 8
OUT_DIR = Path("build/preview")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate and verify the HUB75 test picture preview.")
    parser.add_argument(
        "--panels",
        type=int,
        default=3,
        choices=(1, 2, 3),
        help="Number of stacked 64x32 panels (1=64x32, 2=64x64, 3=64x96; default: 3).",
    )
    parser.add_argument("--scale", type=int, default=PREVIEW_SCALE, help="Nearest-neighbor preview scale.")
    args = parser.parse_args()

    width = DEFAULT_PANEL_WIDTH
    height = DEFAULT_PANEL_HEIGHT * args.panels

    source_palette = list(C64_PALETTE)
    source_pixels = make_test_picture(width, height)
    frame_number = 0

    palette_bytes = encode_palette(source_palette)
    frame_bytes = encode_frame(frame_number, width, height, source_pixels)

    expected_frame_bytes = 5 + frame_payload_bytes(width, height)
    assert len(palette_bytes) == PALETTE_MSG_BYTES == 49, f"Unexpected palette length: {len(palette_bytes)}"
    assert len(frame_bytes) == expected_frame_bytes, f"Unexpected frame length: {len(frame_bytes)}"

    decoded_palette = decode_palette(palette_bytes)
    decoded_frame_number, decoded_pixels = decode_frame(frame_bytes, width, height)

    assert decoded_palette == source_palette, "Decoded palette does not match source palette"
    assert decoded_frame_number == frame_number, "Decoded frame number does not match source"
    assert len(decoded_pixels) == width * height
    for i, (src, dst) in enumerate(zip(source_pixels, decoded_pixels)):
        if src != dst:
            raise AssertionError(f"Pixel mismatch at index {i}: source={src}, decoded={dst}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    palette_path = OUT_DIR / "palette.bin"
    frame_path = OUT_DIR / "frame.bin"
    preview_path = OUT_DIR / "preview.png"

    palette_path.write_bytes(palette_bytes)
    frame_path.write_bytes(frame_bytes)

    rgb = render_rgb(width, height, decoded_pixels, decoded_palette, scale=args.scale)
    write_png(preview_path, width * args.scale, height * args.scale, rgb)

    print(
        f"Verified {len(decoded_pixels)} pixels ({width}x{height}, {args.panels} panel(s)) "
        f"and {len(decoded_palette)} palette colors.\n"
        f"  {palette_path} ({len(palette_bytes)} bytes)\n"
        f"  {frame_path} ({len(frame_bytes)} bytes)\n"
        f"  {preview_path} ({width * args.scale}x{height * args.scale}, {args.scale}x nearest-neighbor)"
    )


if __name__ == "__main__":
    main()
