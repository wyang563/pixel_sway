#pragma once

#include <array>
#include <cstdint>

namespace hypestar {

struct DmaCoord {
    int16_t x;
    int16_t y;
};

// Maps logical (x, y) coordinates on a 1xN vertical stack of HUB75 panels
// onto raw HUB75 DMA strip coordinates (dma_x in [0, panel_w * count), dma_y in [0, panel_h)).
//
// Physical stack:
//   board_idx 0 (Board 1, top, connected directly to ESP32): upside down (180 deg)
//   board_idx 1 (Board 2, middle):                           right side up (0 deg)
//   board_idx 2 (Board 3, bottom, end of HUB75 chain):       upside down (180 deg)
//
// Because HUB75 shifts pixel data sequentially through the daisy chain, the panel
// farthest from the ESP32 occupies DMA chain slot 0, and Board 1 (nearest the ESP32)
// occupies the highest DMA chain slot (panel_count - 1).
struct VerticalChainLayout {
    int16_t panel_width;
    int16_t panel_height;
    int16_t panel_count;
    std::array<bool, 3> board_upside_down;

    constexpr int16_t logical_width() const { return panel_width; }
    constexpr int16_t logical_height() const { return static_cast<int16_t>(panel_height * panel_count); }
    constexpr int16_t dma_width() const { return static_cast<int16_t>(panel_width * panel_count); }
    constexpr int16_t dma_height() const { return panel_height; }

    constexpr DmaCoord logical_to_dma(int16_t x, int16_t y) const {
        const int16_t board_idx = static_cast<int16_t>(y / panel_height);
        int16_t local_x = x;
        int16_t local_y = static_cast<int16_t>(y % panel_height);
        if (board_upside_down[static_cast<size_t>(board_idx)]) {
            local_x = static_cast<int16_t>((panel_width - 1) - local_x);
            local_y = static_cast<int16_t>((panel_height - 1) - local_y);
        }
        const int16_t dma_slot = static_cast<int16_t>((panel_count - 1) - board_idx);
        return DmaCoord{
            static_cast<int16_t>(dma_slot * panel_width + local_x),
            local_y,
        };
    }
};

}  // namespace hypestar
