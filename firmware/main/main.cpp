#include <cstdint>
#include <vector>

#include "ESP32-HUB75-MatrixPanel-I2S-DMA.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#include "fast_display.hpp"
#include "panel_layout.hpp"
#include "pixel_mask.hpp"
#include "tcp_probe.hpp"
#include "wifi_station.hpp"
#include "wire_format.hpp"
#include "ws_receiver.hpp"

extern "C" {
extern const char disabled_pixels_json_start[] asm("_binary_disabled_pixels_json_start");
}

namespace {

constexpr const char* kTag = "hypestar";
hypestar::PixelMask g_pixel_mask;

constexpr hypestar::VerticalChainLayout kLayout = {
    .panel_width = CONFIG_HYPESTAR_PANEL_WIDTH,
    .panel_height = CONFIG_HYPESTAR_PANEL_HEIGHT,
    .panel_count = CONFIG_HYPESTAR_PANEL_CHAIN,
    .board_upside_down = {
#ifdef CONFIG_HYPESTAR_BOARD1_UPSIDE_DOWN
        true,
#else
        false,
#endif
#ifdef CONFIG_HYPESTAR_BOARD2_UPSIDE_DOWN
        true,
#else
        false,
#endif
#ifdef CONFIG_HYPESTAR_BOARD3_UPSIDE_DOWN
        true,
#else
        false,
#endif
    },
};

hypestar::FastHub75Display* init_hub75_display() {
    ESP_LOGI(
        kTag,
        "Panel config: %d chained panels (%dx%d each) -> logical %dx%d, DMA strip %dx%d",
        kLayout.panel_count,
        kLayout.panel_width,
        kLayout.panel_height,
        kLayout.logical_width(),
        kLayout.logical_height(),
        kLayout.dma_width(),
        kLayout.dma_height()
    );
    for (int i = 0; i < kLayout.panel_count; ++i) {
        ESP_LOGI(
            kTag,
            "  Board %d (logical y=%d..%d, DMA slot %d): %s",
            i + 1,
            i * kLayout.panel_height,
            (i + 1) * kLayout.panel_height - 1,
            (kLayout.panel_count - 1) - i,
            kLayout.board_upside_down[static_cast<size_t>(i)] ? "upside down (180 deg)" : "right side up (0 deg)"
        );
    }

    HUB75_I2S_CFG::i2s_pins pins = {
        CONFIG_HYPESTAR_PIN_R1,
        CONFIG_HYPESTAR_PIN_G1,
        CONFIG_HYPESTAR_PIN_B1,
        CONFIG_HYPESTAR_PIN_R2,
        CONFIG_HYPESTAR_PIN_G2,
        CONFIG_HYPESTAR_PIN_B2,
        CONFIG_HYPESTAR_PIN_A,
        CONFIG_HYPESTAR_PIN_B,
        CONFIG_HYPESTAR_PIN_C,
        CONFIG_HYPESTAR_PIN_D,
        CONFIG_HYPESTAR_PIN_E,
        CONFIG_HYPESTAR_PIN_LAT,
        CONFIG_HYPESTAR_PIN_OE,
        CONFIG_HYPESTAR_PIN_CLK,
    };

    HUB75_I2S_CFG mxconfig(kLayout.panel_width, kLayout.panel_height, kLayout.panel_count, pins);
    mxconfig.double_buff = true;
    mxconfig.clkphase = false;
    mxconfig.i2sspeed = HUB75_I2S_CFG::HZ_15M;  // 16 MHz shift clock (safe for 3-panel chain)
    mxconfig.latch_blanking = 4;
    mxconfig.min_refresh_rate = 180;
    mxconfig.setPixelColorDepthBits(6);         // 6-bit/channel (262k RGB) frees 24 KB SRAM & hits ~285 Hz

    auto* display = new hypestar::FastHub75Display(mxconfig);
    if (!display->begin()) {
        ESP_LOGE(kTag, "MatrixPanel_I2S_DMA::begin() failed — check RAM/pin config");
        delete display;
        return nullptr;
    }
    display->setBrightness8(CONFIG_HYPESTAR_BRIGHTNESS);
    display->init_frame_cache(kLayout);
    display->blank_both_buffers();
    g_pixel_mask.init(kLayout, disabled_pixels_json_start);
    ESP_LOGI(
        kTag,
        "HUB75 ready: %d Hz refresh, %u-bit depth, lsbMsbTransitionBit=%d, free internal heap=%u bytes",
        display->calculated_refresh_rate,
        static_cast<unsigned>(mxconfig.getPixelColorDepthBits()),
        display->get_lsbMsbTransitionBit(),
        static_cast<unsigned>(heap_caps_get_free_size(MALLOC_CAP_INTERNAL))
    );
    return display;
}

void draw_packed_frame(
    MatrixPanel_I2S_DMA& display,
    const hypestar::VerticalChainLayout& layout,
    const hypestar::Palette& palette,
    const uint8_t* frame_msg,
    size_t frame_msg_len,
    bool mirror_x
) {
    uint32_t frame_number = 0;
    if (!hypestar::decode_frame_header(
            frame_msg, frame_msg_len, layout.logical_width(), layout.logical_height(), frame_number)) {
        ESP_LOGE(kTag, "Invalid frame message (len=%u)", static_cast<unsigned>(frame_msg_len));
        return;
    }

    const uint8_t* payload = frame_msg + hypestar::kFrameHeaderBytes;
    const int16_t width = layout.logical_width();
    const int16_t height = layout.logical_height();

    for (int16_t y = 0; y < height; ++y) {
        for (int16_t x = 0; x < width; ++x) {
            const hypestar::DmaCoord dma = layout.logical_to_dma(x, y);
            if (g_pixel_mask.is_disabled(x, y)) {
                display.drawPixelRGB888(dma.x, dma.y, 0, 0, 0);
                continue;
            }
            const int16_t src_x = mirror_x ? static_cast<int16_t>((width - 1) - x) : x;
            const size_t idx = static_cast<size_t>(y) * static_cast<size_t>(width) +
                               static_cast<size_t>(src_x);
            const uint8_t color_idx = hypestar::packed_pixel_at(payload, idx);
            const hypestar::Rgb& c = palette[color_idx];
            display.drawPixelRGB888(dma.x, dma.y, c.r, c.g, c.b);
        }
    }
}

void draw_seam_marker(
    MatrixPanel_I2S_DMA& display,
    const hypestar::VerticalChainLayout& layout,
    int16_t marker_y
) {
    const int16_t center_x = static_cast<int16_t>(layout.logical_width() / 2);
    for (int16_t dx = -2; dx <= 1; ++dx) {
        const hypestar::DmaCoord dma = layout.logical_to_dma(static_cast<int16_t>(center_x + dx), marker_y);
        display.drawPixelRGB888(dma.x, dma.y, 0xFF, 0xFF, 0xFF);
    }
}

[[maybe_unused]] void run_step2_panel_test() {
    ESP_LOGI(kTag, "Hypestar Step 2 bring-up starting");
    auto* display = init_hub75_display();
    if (!display) {
        return;
    }

    hypestar::Palette palette{};
    if (!hypestar::decode_palette(hypestar::kC64PaletteMsg.data(), hypestar::kC64PaletteMsg.size(), palette)) {
        ESP_LOGE(kTag, "Failed to decode built-in C64 palette fixture");
        return;
    }

    const auto test_pixels = hypestar::make_test_picture(kLayout.logical_width(), kLayout.logical_height());
    const auto frame_msg = hypestar::encode_frame(
        0, kLayout.logical_width(), kLayout.logical_height(), test_pixels
    );

    uint32_t cycle = 0;
    constexpr struct {
        const char* name;
        uint8_t r;
        uint8_t g;
        uint8_t b;
    } kColorChecks[] = {
        {"SOLID RED", 0xFF, 0x00, 0x00},
        {"SOLID GREEN", 0x00, 0xFF, 0x00},
        {"SOLID BLUE", 0x00, 0x00, 0xFF},
        {"SOLID WHITE", 0xFF, 0xFF, 0xFF},
    };

    while (true) {
        // Full-screen RGB + White pixel check across all 3 boards
        for (const auto& check : kColorChecks) {
            display->fillScreenRGB888(check.r, check.g, check.b);
            for (int16_t y = 0; y < kLayout.logical_height(); ++y) {
                for (int16_t x = 0; x < kLayout.logical_width(); ++x) {
                    if (g_pixel_mask.is_disabled(x, y)) {
                        const hypestar::DmaCoord dma = kLayout.logical_to_dma(x, y);
                        display->drawPixelRGB888(dma.x, dma.y, 0, 0, 0);
                    }
                }
            }
            display->flipDMABuffer();
            ESP_LOGI(kTag, "Cycle %u: %s (all %dx%d pixels)",
                     static_cast<unsigned>(cycle), check.name,
                     kLayout.logical_width(), kLayout.logical_height());
            vTaskDelay(pdMS_TO_TICKS(1500));
        }

        draw_packed_frame(*display, kLayout, palette, frame_msg.data(), frame_msg.size(), false);
        display->flipDMABuffer();
        ESP_LOGI(kTag, "Cycle %u: normal test picture presented", static_cast<unsigned>(cycle));
        vTaskDelay(pdMS_TO_TICKS(2500));

        draw_packed_frame(*display, kLayout, palette, frame_msg.data(), frame_msg.size(), true);
        display->flipDMABuffer();
        ESP_LOGI(kTag, "Cycle %u: mirrored test picture presented", static_cast<unsigned>(cycle));
        vTaskDelay(pdMS_TO_TICKS(2500));

        ESP_LOGI(kTag, "Cycle %u: seam sweep y=0..%d", static_cast<unsigned>(cycle), kLayout.logical_height() - 1);
        for (int16_t y = 0; y < kLayout.logical_height(); ++y) {
            draw_packed_frame(*display, kLayout, palette, frame_msg.data(), frame_msg.size(), false);
            draw_seam_marker(*display, kLayout, y);
            display->flipDMABuffer();
            vTaskDelay(pdMS_TO_TICKS(35));
        }

        ++cycle;
    }
}

[[maybe_unused]] void run_step3_tcp_test() {
    ESP_LOGI(kTag, "Hypestar Step 3 Wi-Fi + TCP probe starting");
    if (hypestar::wifi_connect_blocking(CONFIG_HYPESTAR_WIFI_SSID, CONFIG_HYPESTAR_WIFI_PASSWORD) != ESP_OK) {
        ESP_LOGE(kTag, "Wi-Fi setup aborted — configure SSID/password via `idf.py menuconfig`.");
        return;
    }
    hypestar::run_tcp_probe(CONFIG_HYPESTAR_SERVER_HOST, CONFIG_HYPESTAR_SERVER_PORT);
}

[[maybe_unused]] void run_step4_websocket_display() {
    ESP_LOGI(kTag, "Hypestar Step 4 outbound WebSocket display starting");
    auto* display = init_hub75_display();
    if (!display) {
        return;
    }
    if (hypestar::wifi_connect_blocking(CONFIG_HYPESTAR_WIFI_SSID, CONFIG_HYPESTAR_WIFI_PASSWORD) != ESP_OK) {
        ESP_LOGE(kTag, "Wi-Fi setup aborted — configure SSID/password via `idf.py menuconfig`.");
        return;
    }
    hypestar::start_ws_receiver(
        display,
        kLayout,
        CONFIG_HYPESTAR_WS_URI,
        CONFIG_HYPESTAR_DISCONNECT_BLANK_SEC,
        &g_pixel_mask,
        CONFIG_HYPESTAR_WS_AUTH_TOKEN,
        CONFIG_HYPESTAR_WS_PING_INTERVAL_SEC,
        CONFIG_HYPESTAR_DOORBELL_URL,
        CONFIG_HYPESTAR_DOORBELL_POLL_SEC
    );
}

}  // namespace

extern "C" void app_main(void) {
#if defined(CONFIG_HYPESTAR_MODE_STEP4_WEBSOCKET)
    run_step4_websocket_display();
#elif defined(CONFIG_HYPESTAR_MODE_STEP3_TCP_TEST)
    run_step3_tcp_test();
#else
    run_step2_panel_test();
#endif
}
