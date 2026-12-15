#pragma once

#include <array>
#include <cstdint>
#include <cstring>
#include <vector>

#include "ESP32-HUB75-MatrixPanel-I2S-DMA.h"
#include "esp_timer.h"

#include "panel_layout.hpp"
#include "pixel_mask.hpp"
#include "wire_format.hpp"

namespace hypestar {

struct PresentTimings {
    int64_t draw_us = 0;
    int64_t flip_us = 0;
    uint32_t pixels_updated = 0;
    bool skipped = false;
};

// High-FPS HUB75 wrapper using MatrixPanel_I2S_DMA's protected hlineDMA() and
// updateMatrixDMABuffer() directly:
//  - Eliminates per-pixel division/modulo coordinate mapping (unrolled per panel row).
//  - Coalesces contiguous same-color horizontal runs into single hlineDMA() calls.
//  - Tracks each double-buffer slot's previous contents so unchanged pixels are skipped.
class FastHub75Display : public MatrixPanel_I2S_DMA {
public:
    explicit FastHub75Display(const HUB75_I2S_CFG& cfg) : MatrixPanel_I2S_DMA(cfg) {}

    void init_frame_cache(const VerticalChainLayout& layout) {
        const size_t total_px =
            static_cast<size_t>(layout.logical_width()) * static_cast<size_t>(layout.logical_height());
        const size_t packed_bytes = frame_payload_bytes(layout.logical_width(), layout.logical_height());
        slot_indices_[0].assign(total_px, 0xFF);
        slot_indices_[1].assign(total_px, 0xFF);
        front_packed_.assign(packed_bytes, 0);
        slot_valid_[0] = false;
        slot_valid_[1] = false;
        front_valid_ = false;
        back_slot_ = 0;
    }

    void invalidate_cache() {
        slot_valid_[0] = false;
        slot_valid_[1] = false;
        front_valid_ = false;
    }

    // Clears both front and back DMA buffers and resets the diff cache.
    void blank_both_buffers() {
        clearScreen();
        flipDMABuffer();
        back_slot_ ^= 1;
        clearScreen();
        invalidate_cache();
    }

    // Unpacks a 4-bit indexed frame directly into the current DMA back buffer and flips.
    PresentTimings present_packed_frame(
        const VerticalChainLayout& layout,
        const Palette& palette,
        const uint8_t* payload,
        const PixelMask* pixel_mask
    ) {
        PresentTimings timings{};
        const int64_t t_draw_start = esp_timer_get_time();

        const int16_t panel_w = layout.panel_width;
        const int16_t panel_h = layout.panel_height;
        const int16_t panel_count = layout.panel_count;
        const size_t payload_bytes = frame_payload_bytes(layout.logical_width(), layout.logical_height());

        // Front-buffer equality short-circuit: if the incoming frame is byte-for-byte identical
        // to what is already displayed on the visible front buffer, skip both drawing and the
        // blocking ~3.5-7 ms flipDMABuffer() wait.
        if (front_valid_ && front_packed_.size() == payload_bytes &&
            palettes_equal(front_palette_, palette) &&
            std::memcmp(payload, front_packed_.data(), payload_bytes) == 0) {
            timings.skipped = true;
            timings.draw_us = esp_timer_get_time() - t_draw_start;
            return timings;
        }

        // 17th entry (index 16) is the masked-off black sentinel.
        std::array<Rgb, 17> colors{};
        for (size_t i = 0; i < palette.size(); ++i) {
            colors[i] = palette[i];
        }
        colors[16] = Rgb{0, 0, 0};

        const uint8_t slot = back_slot_;
        const bool can_diff =
            slot_valid_[slot] &&
            slot_indices_[slot].size() ==
                static_cast<size_t>(panel_w) * static_cast<size_t>(panel_h * panel_count) &&
            palettes_equal(slot_palette_[slot], palette);
        uint8_t* cache_base = slot_indices_[slot].data();

        // Stack row buffer in ascending DMA-x order (panel_w is 64 on standard panels, max 128).
        uint8_t row_dma_idx[128];

        for (int16_t board = 0; board < panel_count; ++board) {
            const bool flipped = layout.board_upside_down[static_cast<size_t>(board)];
            const int16_t dma_slot = static_cast<int16_t>((panel_count - 1) - board);
            const int16_t dma_x_base = static_cast<int16_t>(dma_slot * panel_w);
            const int16_t logical_y_base = static_cast<int16_t>(board * panel_h);

            for (int16_t local_y = 0; local_y < panel_h; ++local_y) {
                const int16_t logical_y = static_cast<int16_t>(logical_y_base + local_y);
                const int16_t dma_y = flipped ? static_cast<int16_t>((panel_h - 1) - local_y) : local_y;
                const size_t logical_row_off =
                    static_cast<size_t>(logical_y) * static_cast<size_t>(panel_w);
                const uint8_t* packed_row = payload + (logical_row_off >> 1);

                // Unpack 4-bit nibbles (2 pixels per byte) directly into ascending DMA-x order.
                const int16_t pairs = static_cast<int16_t>(panel_w >> 1);
                if (!flipped) {
                    for (int16_t p = 0; p < pairs; ++p) {
                        const uint8_t byte = packed_row[p];
                        const int16_t lx = static_cast<int16_t>(p << 1);
                        row_dma_idx[lx] = static_cast<uint8_t>((byte >> 4) & 0x0F);
                        row_dma_idx[lx + 1] = static_cast<uint8_t>(byte & 0x0F);
                    }
                } else {
                    for (int16_t p = 0; p < pairs; ++p) {
                        const uint8_t byte = packed_row[p];
                        const int16_t lx = static_cast<int16_t>(p << 1);
                        row_dma_idx[(panel_w - 1) - lx] = static_cast<uint8_t>((byte >> 4) & 0x0F);
                        row_dma_idx[(panel_w - 2) - lx] = static_cast<uint8_t>(byte & 0x0F);
                    }
                }

                // Apply disabled-pixel mask (only touches rows that actually have a masked pixel).
                if (pixel_mask && pixel_mask->row_has_disabled(logical_y)) {
                    for (int16_t lx = 0; lx < panel_w; ++lx) {
                        if (pixel_mask->is_disabled(lx, logical_y)) {
                            const int16_t dx = flipped ? static_cast<int16_t>((panel_w - 1) - lx) : lx;
                            row_dma_idx[dx] = 16;
                        }
                    }
                }

                uint8_t* cache_row = cache_base + logical_row_off;
                int16_t dx = 0;
                while (dx < panel_w) {
                    if (can_diff && row_dma_idx[dx] == cache_row[dx]) {
                        ++dx;
                        continue;
                    }
                    const uint8_t cidx = row_dma_idx[dx];
                    const int16_t run_start = dx;
                    ++dx;
                    while (dx < panel_w && row_dma_idx[dx] == cidx &&
                           (!can_diff || row_dma_idx[dx] != cache_row[dx])) {
                        ++dx;
                    }
                    const int16_t run_len = static_cast<int16_t>(dx - run_start);
                    const Rgb& c = colors[cidx];
                    if (run_len == 1) {
                        updateMatrixDMABuffer(
                            static_cast<uint16_t>(dma_x_base + run_start),
                            static_cast<uint16_t>(dma_y),
                            c.r,
                            c.g,
                            c.b
                        );
                    } else {
                        hlineDMA(
                            static_cast<int16_t>(dma_x_base + run_start),
                            dma_y,
                            run_len,
                            c.r,
                            c.g,
                            c.b
                        );
                    }
                    timings.pixels_updated += static_cast<uint32_t>(run_len);
                }

                std::memcpy(cache_row, row_dma_idx, static_cast<size_t>(panel_w));
            }
        }

        slot_palette_[slot] = palette;
        slot_valid_[slot] = true;

        const int64_t t_flip_start = esp_timer_get_time();
        flipDMABuffer();
        back_slot_ ^= 1;
        const int64_t t_end = esp_timer_get_time();

        if (front_packed_.size() == payload_bytes) {
            std::memcpy(front_packed_.data(), payload, payload_bytes);
            front_palette_ = palette;
            front_valid_ = true;
        }

        timings.draw_us = t_flip_start - t_draw_start;
        timings.flip_us = t_end - t_flip_start;
        return timings;
    }

private:
    static bool palettes_equal(const Palette& a, const Palette& b) {
        return std::memcmp(a.data(), b.data(), sizeof(Palette)) == 0;
    }

    std::array<std::vector<uint8_t>, 2> slot_indices_{};
    std::array<Palette, 2> slot_palette_{};
    std::array<bool, 2> slot_valid_{false, false};
    std::vector<uint8_t> front_packed_{};
    Palette front_palette_{};
    bool front_valid_ = false;
    uint8_t back_slot_ = 0;
};

}  // namespace hypestar
