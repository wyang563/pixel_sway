"""Unit tests for the Hypestar wire format, 3-panel layout mapping, and preview helpers."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from frames import (
    C64_PALETTE,
    FRAME_MSG_TYPE,
    HELLO_MSG_BYTES,
    HELLO_MSG_TYPE,
    PALETTE_MSG_BYTES,
    PALETTE_MSG_TYPE,
    VerticalChainLayout,
    apply_pixel_mask,
    darkest_palette_index,
    decode_frame,
    decode_hello,
    decode_palette,
    encode_frame,
    encode_hello,
    encode_palette,
    load_disabled_pixels,
    make_test_picture,
    pack_indices,
    render_rgb,
    unpack_indices,
    write_png,
)


class TestPaletteWireFormat(unittest.TestCase):
    def test_palette_round_trip_and_length(self) -> None:
        encoded = encode_palette(C64_PALETTE)
        self.assertEqual(len(encoded), 49)
        self.assertEqual(len(encoded), PALETTE_MSG_BYTES)
        self.assertEqual(encoded[0], PALETTE_MSG_TYPE)
        self.assertEqual(decode_palette(encoded), list(C64_PALETTE))

    def test_palette_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            encode_palette(C64_PALETTE[:15])
        with self.assertRaises(ValueError):
            encode_palette([(256, 0, 0), *C64_PALETTE[1:]])
        with self.assertRaises(ValueError):
            decode_palette(b"\x01" + b"\x00" * 47)
        with self.assertRaises(ValueError):
            decode_palette(b"\x02" + b"\x00" * 48)

    def test_hello_round_trip_and_validation(self) -> None:
        msg = encode_hello(64, 96)
        self.assertEqual(len(msg), HELLO_MSG_BYTES)
        self.assertEqual(msg, bytes([HELLO_MSG_TYPE, 0x00, 0x40, 0x00, 0x60]))
        self.assertEqual(decode_hello(msg), (64, 96))
        with self.assertRaises(ValueError):
            decode_hello(b"\x03\x00\x40\x00")
        with self.assertRaises(ValueError):
            decode_hello(b"\x01\x00\x40\x00\x60")


class TestFrameWireFormat(unittest.TestCase):
    def test_pair_8_and_10_packs_to_0x8a(self) -> None:
        packed = pack_indices([8, 10])
        self.assertEqual(packed, b"\x8A")
        self.assertEqual(unpack_indices(packed, 2), [8, 10])

    def test_64x64_test_picture_message_size_and_round_trip(self) -> None:
        pixels = make_test_picture(64, 64)
        self.assertEqual(len(pixels), 4096)

        self.assertEqual(pixels[0], 1)
        bottom_row = pixels[63 * 64 : 64 * 64]
        self.assertEqual(bottom_row, [1 if x % 2 == 0 else 0 for x in range(64)])

        msg = encode_frame(42, 64, 64, pixels)
        self.assertEqual(len(msg), 2053)
        self.assertEqual(msg[0], FRAME_MSG_TYPE)
        self.assertEqual(struct.unpack_from(">I", msg, 1)[0], 42)

        frame_number, decoded = decode_frame(msg, 64, 64)
        self.assertEqual(frame_number, 42)
        self.assertEqual(decoded, pixels)

    def test_64x96_three_panel_message_size_and_round_trip(self) -> None:
        pixels = make_test_picture(64, 96)
        self.assertEqual(len(pixels), 6144)

        msg = encode_frame(1, 64, 96, pixels)
        self.assertEqual(len(msg), 5 + 3072)  # 3,077 bytes
        frame_number, decoded = decode_frame(msg, 64, 96)
        self.assertEqual(frame_number, 1)
        self.assertEqual(decoded, pixels)

    def test_pair_spanning_row_boundary_without_padding(self) -> None:
        # 3x2 image has 6 pixels -> 3 bytes, with pixel (2, 0) and pixel (0, 1) sharing byte 1.
        pixels = [1, 2, 8, 10, 14, 15]
        msg = encode_frame(7, 3, 2, pixels)
        self.assertEqual(len(msg), 5 + 3)
        self.assertEqual(msg[5:], bytes([0x12, 0x8A, 0xEF]))

        frame_number, decoded = decode_frame(msg, 3, 2)
        self.assertEqual(frame_number, 7)
        self.assertEqual(decoded, pixels)

    def test_odd_final_pixel_padding_and_ignore_low_nibble(self) -> None:
        # 3x3 image has 9 pixels -> 5 bytes; final byte has pixel 8 in high nibble, 0 in low nibble.
        pixels = [0, 1, 2, 3, 4, 5, 6, 7, 13]
        msg = encode_frame(0x01020304, 3, 3, pixels)
        self.assertEqual(len(msg), 5 + 5)
        self.assertEqual(msg[1:5], b"\x01\x02\x03\x04")
        self.assertEqual(msg[-1], 0xD0)

        frame_number, decoded = decode_frame(msg, 3, 3)
        self.assertEqual(frame_number, 0x01020304)
        self.assertEqual(decoded, pixels)

        # Receiver must ignore non-zero garbage in the unused low nibble of the last byte.
        corrupted_padding = bytearray(msg)
        corrupted_padding[-1] = 0xDF
        frame_number_2, decoded_2 = decode_frame(corrupted_padding, 3, 3)
        self.assertEqual(frame_number_2, 0x01020304)
        self.assertEqual(decoded_2, pixels)

    def test_frame_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            encode_frame(0, 2, 2, [0, 1, 2])
        with self.assertRaises(ValueError):
            encode_frame(0, 2, 2, [0, 1, 2, 16])
        with self.assertRaises(ValueError):
            decode_frame(b"\x01\x00\x00\x00\x00\x00\x00", 2, 2)
        with self.assertRaises(ValueError):
            decode_frame(b"\x02\x00\x00\x00\x00\x00", 2, 2)


class TestVerticalChainLayout(unittest.TestCase):
    def test_three_panel_serpentine_mapping(self) -> None:
        # Board 1 (top, y=0..31): upside down, DMA slot 2 (x=128..191)
        # Board 2 (mid, y=32..63): right side up, DMA slot 1 (x=64..127)
        # Board 3 (bot, y=64..95): upside down, DMA slot 0 (x=0..63)
        layout = VerticalChainLayout()
        self.assertEqual((layout.logical_width, layout.logical_height), (64, 96))
        self.assertEqual((layout.dma_width, layout.dma_height), (192, 32))

        # Board 1 corners (upside down)
        self.assertEqual(layout.logical_to_dma(0, 0), (191, 31))
        self.assertEqual(layout.logical_to_dma(63, 31), (128, 0))

        # Board 2 corners (right side up)
        self.assertEqual(layout.logical_to_dma(0, 32), (64, 0))
        self.assertEqual(layout.logical_to_dma(63, 63), (127, 31))

        # Board 3 corners (upside down)
        self.assertEqual(layout.logical_to_dma(0, 64), (63, 31))
        self.assertEqual(layout.logical_to_dma(63, 95), (0, 0))

    def test_layout_is_bijection_across_all_pixels(self) -> None:
        for panel_count in (1, 2, 3):
            layout = VerticalChainLayout(board_upside_down=(True, False, True)[:panel_count])
            seen = {
                layout.logical_to_dma(x, y)
                for y in range(layout.logical_height)
                for x in range(layout.logical_width)
            }
            self.assertEqual(len(seen), layout.logical_width * layout.logical_height)


class TestPixelMask(unittest.TestCase):
    def test_repo_disabled_pixels_config(self) -> None:
        disabled = load_disabled_pixels(width=64, height=96)
        # Board 2 rightmost column (x=63), 17th row from top (local y=16 -> logical y=48)
        self.assertIn((63, 48), disabled)
        pixels = [5] * (64 * 96)
        masked = apply_pixel_mask(pixels, 64, 96, disabled, off_index=0)
        self.assertEqual(masked[48 * 64 + 63], 0)
        self.assertEqual(masked[48 * 64 + 62], 5)
        self.assertEqual(darkest_palette_index(C64_PALETTE), 0)


class TestPreviewPng(unittest.TestCase):
    def test_nearest_neighbor_png_output(self) -> None:
        pixels = make_test_picture(64, 96)
        rgb = render_rgb(64, 96, pixels, C64_PALETTE, scale=8)
        self.assertEqual(len(rgb), 512 * 768 * 3)

        with tempfile.TemporaryDirectory() as tmp:
            png_path = Path(tmp) / "preview.png"
            write_png(png_path, 512, 768, rgb)
            data = png_path.read_bytes()
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            width, height = struct.unpack_from(">II", data, 16)
            self.assertEqual((width, height), (512, 768))


if __name__ == "__main__":
    unittest.main()
