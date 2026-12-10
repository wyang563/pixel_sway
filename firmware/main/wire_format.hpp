#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace hypestar {

constexpr uint8_t kPaletteMsgType = 0x01;
constexpr uint8_t kFrameMsgType = 0x02;
constexpr uint8_t kHelloMsgType = 0x03;
constexpr size_t kPaletteSize = 16;
constexpr size_t kPaletteMsgBytes = 1 + kPaletteSize * 3;  // 49 bytes
constexpr size_t kFrameHeaderBytes = 5;                    // 1 type byte + uint32be frame_number
constexpr size_t kHelloMsgBytes = 5;                       // 1 type byte + uint16be width + uint16be height

inline std::array<uint8_t, kHelloMsgBytes> encode_hello(uint16_t width, uint16_t height) {
    return {
        kHelloMsgType,
        static_cast<uint8_t>((width >> 8) & 0xFF),
        static_cast<uint8_t>(width & 0xFF),
        static_cast<uint8_t>((height >> 8) & 0xFF),
        static_cast<uint8_t>(height & 0xFF),
    };
}

struct Rgb {
    uint8_t r;
    uint8_t g;
    uint8_t b;
};

using Palette = std::array<Rgb, kPaletteSize>;

// Built-in 49-byte wire message for the Commodore 64 Colodore 16-color palette
// (matches build/preview/palette.bin from Step 1 byte-for-byte).
constexpr std::array<uint8_t, kPaletteMsgBytes> kC64PaletteMsg = {
    kPaletteMsgType,
    0x00, 0x00, 0x00,  // 0: Black
    0xFF, 0xFF, 0xFF,  // 1: White
    0x81, 0x33, 0x38,  // 2: Red
    0x75, 0xCE, 0xC8,  // 3: Cyan
    0x8E, 0x3C, 0x97,  // 4: Purple
    0x56, 0xAC, 0x4D,  // 5: Green
    0x2E, 0x2C, 0x9B,  // 6: Blue
    0xED, 0xF1, 0x71,  // 7: Yellow
    0x8E, 0x50, 0x29,  // 8: Orange
    0x55, 0x38, 0x00,  // 9: Brown
    0xC4, 0x6C, 0x71,  // 10: Light Red
    0x4A, 0x4A, 0x4A,  // 11: Dark Grey
    0x7B, 0x7B, 0x7B,  // 12: Medium Grey
    0xA9, 0xFF, 0x9F,  // 13: Light Green
    0x70, 0x6D, 0xEB,  // 14: Light Blue
    0xB2, 0xB2, 0xB2,  // 15: Light Grey
};

constexpr size_t frame_payload_bytes(size_t width, size_t height) {
    return (width * height + 1) / 2;
}

inline bool decode_palette(const uint8_t* data, size_t len, Palette& out) {
    if (len != kPaletteMsgBytes || data[0] != kPaletteMsgType) {
        return false;
    }
    for (size_t i = 0; i < kPaletteSize; ++i) {
        out[i] = Rgb{data[1 + i * 3], data[2 + i * 3], data[3 + i * 3]};
    }
    return true;
}

inline std::vector<uint8_t> encode_frame(
    uint32_t frame_number,
    size_t width,
    size_t height,
    const std::vector<uint8_t>& pixels
) {
    const size_t pixel_count = width * height;
    const size_t payload_len = frame_payload_bytes(width, height);
    std::vector<uint8_t> out(kFrameHeaderBytes + payload_len, 0);

    out[0] = kFrameMsgType;
    out[1] = static_cast<uint8_t>((frame_number >> 24) & 0xFF);
    out[2] = static_cast<uint8_t>((frame_number >> 16) & 0xFF);
    out[3] = static_cast<uint8_t>((frame_number >> 8) & 0xFF);
    out[4] = static_cast<uint8_t>(frame_number & 0xFF);

    for (size_t i = 0; i < pixel_count; i += 2) {
        const uint8_t hi = static_cast<uint8_t>(pixels[i] & 0x0F);
        const uint8_t lo = (i + 1 < pixel_count) ? static_cast<uint8_t>(pixels[i + 1] & 0x0F) : 0;
        out[kFrameHeaderBytes + i / 2] = static_cast<uint8_t>((hi << 4) | lo);
    }
    return out;
}

inline bool decode_frame_header(
    const uint8_t* data,
    size_t len,
    size_t width,
    size_t height,
    uint32_t& out_frame_number
) {
    const size_t expected_len = kFrameHeaderBytes + frame_payload_bytes(width, height);
    if (len != expected_len || data[0] != kFrameMsgType) {
        return false;
    }
    out_frame_number = (static_cast<uint32_t>(data[1]) << 24) |
                       (static_cast<uint32_t>(data[2]) << 16) |
                       (static_cast<uint32_t>(data[3]) << 8) |
                       static_cast<uint32_t>(data[4]);
    return true;
}

inline uint8_t packed_pixel_at(const uint8_t* payload, size_t pixel_index) {
    const uint8_t byte = payload[pixel_index / 2];
    return (pixel_index % 2 == 0) ? static_cast<uint8_t>((byte >> 4) & 0x0F)
                                  : static_cast<uint8_t>(byte & 0x0F);
}

// Generates the canonical test picture matching frames.py make_test_picture():
// - 4x4 grid of all 16 palette colors
// - White (index 1) mark in the top-left corner
// - Alternating white (1) / black (0) pixels along the bottom edge
inline std::vector<uint8_t> make_test_picture(size_t width, size_t height) {
    std::vector<uint8_t> pixels(width * height, 0);
    for (size_t y = 0; y < height; ++y) {
        const size_t cell_row = (y * 4) / height;
        for (size_t x = 0; x < width; ++x) {
            const size_t cell_col = (x * 4) / width;
            pixels[y * width + x] = static_cast<uint8_t>(cell_row * 4 + cell_col);
        }
    }

    const size_t mark_w = (width / 8 > 0) ? ((width / 8 < 4) ? width / 8 : 4) : 1;
    const size_t mark_h = (height / 8 > 0) ? ((height / 8 < 4) ? height / 8 : 4) : 1;
    for (size_t y = 0; y < mark_h; ++y) {
        for (size_t x = 0; x < mark_w; ++x) {
            pixels[y * width + x] = 1;
        }
    }

    const size_t bottom_offset = (height - 1) * width;
    for (size_t x = 0; x < width; ++x) {
        pixels[bottom_offset + x] = (x % 2 == 0) ? 1 : 0;
    }
    return pixels;
}

}  // namespace hypestar
