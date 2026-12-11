#pragma once

#include <cstdint>
#include <vector>

#include "cJSON.h"
#include "esp_log.h"

#include "panel_layout.hpp"

namespace hypestar {

// Fast O(1) lookup mask of disabled logical pixels, parsed at boot from the embedded
// disabled_pixels.json config file so broken LEDs are always forced to RGB (0, 0, 0).
class PixelMask {
  public:
    void init(const VerticalChainLayout& layout, const char* json_text) {
        constexpr const char* kTag = "hypestar_mask";
        width_ = layout.logical_width();
        height_ = layout.logical_height();
        disabled_.assign(static_cast<size_t>(width_) * static_cast<size_t>(height_), 0);
        row_has_disabled_.assign(static_cast<size_t>(height_), 0);
        count_ = 0;

        if (!json_text) {
            return;
        }
        cJSON* root = cJSON_Parse(json_text);
        if (!root) {
            ESP_LOGW(kTag, "Failed to parse disabled_pixels.json; no pixels disabled");
            return;
        }

        cJSON* list = cJSON_GetObjectItemCaseSensitive(root, "disabled_pixels");
        if (cJSON_IsArray(list)) {
            cJSON* entry = nullptr;
            cJSON_ArrayForEach(entry, list) {
                cJSON* x_item = cJSON_GetObjectItemCaseSensitive(entry, "x");
                cJSON* y_item = cJSON_GetObjectItemCaseSensitive(entry, "y");
                cJSON* board_item = cJSON_GetObjectItemCaseSensitive(entry, "board");
                if (!cJSON_IsNumber(x_item) || !cJSON_IsNumber(y_item)) {
                    continue;
                }
                const int x = x_item->valueint;
                int y = y_item->valueint;
                if (cJSON_IsNumber(board_item)) {
                    const int board = board_item->valueint;
                    if (board < 1 || board > layout.panel_count) {
                        ESP_LOGW(kTag, "Ignoring disabled pixel on out-of-range board %d", board);
                        continue;
                    }
                    if (y < 0 || y >= layout.panel_height) {
                        ESP_LOGW(kTag, "Ignoring disabled pixel with local y=%d on board %d", y, board);
                        continue;
                    }
                    y = (board - 1) * layout.panel_height + y;
                }
                if (x >= 0 && x < width_ && y >= 0 && y < height_) {
                    const size_t idx = static_cast<size_t>(y) * static_cast<size_t>(width_) +
                                       static_cast<size_t>(x);
                    if (!disabled_[idx]) {
                        disabled_[idx] = 1;
                        row_has_disabled_[static_cast<size_t>(y)] = 1;
                        ++count_;
                        ESP_LOGI(kTag, "Disabled pixel at logical (%d, %d)", x, y);
                    }
                } else {
                    ESP_LOGW(kTag, "Ignoring out-of-bounds disabled pixel (%d, %d)", x, y);
                }
            }
        }
        cJSON_Delete(root);
        ESP_LOGI(kTag, "Loaded %u disabled pixel(s) from disabled_pixels.json", static_cast<unsigned>(count_));
    }

    inline bool is_disabled(int16_t x, int16_t y) const {
        if (count_ == 0 || x < 0 || y < 0 || x >= width_ || y >= height_) {
            return false;
        }
        return disabled_[static_cast<size_t>(y) * static_cast<size_t>(width_) + static_cast<size_t>(x)] != 0;
    }

    inline bool row_has_disabled(int16_t y) const {
        if (count_ == 0 || y < 0 || y >= height_) {
            return false;
        }
        return row_has_disabled_[static_cast<size_t>(y)] != 0;
    }

    size_t count() const { return count_; }

  private:
    int16_t width_ = 0;
    int16_t height_ = 0;
    std::vector<uint8_t> disabled_;
    std::vector<uint8_t> row_has_disabled_;
    size_t count_ = 0;
};

}  // namespace hypestar
