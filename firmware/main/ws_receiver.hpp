#pragma once

#include <cstdint>
#include <cstring>
#include <string>
#include <string_view>
#include <vector>

#include "ESP32-HUB75-MatrixPanel-I2S-DMA.h"
#include "esp_crt_bundle.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_websocket_client.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

#include "doorbell.hpp"
#include "panel_layout.hpp"
#include "pixel_mask.hpp"
#include "wire_format.hpp"

namespace hypestar {

struct PendingFrame {
    bool ready = false;
    uint32_t frame_number = 0;
    Palette palette{};
    std::vector<uint8_t> payload;
};

struct WsReceiverContext {
    MatrixPanel_I2S_DMA* display = nullptr;
    VerticalChainLayout layout{};
    const PixelMask* pixel_mask = nullptr;
    esp_websocket_client_handle_t client = nullptr;
    TaskHandle_t display_task = nullptr;
    SemaphoreHandle_t frame_mutex = nullptr;

    // Preallocated assembly buffer for incoming binary WebSocket messages.
    size_t expected_frame_msg_len = 0;
    std::vector<uint8_t> rx_buf;
    size_t rx_expected_len = 0;
    size_t rx_received = 0;
    bool rx_overflow = false;

    // Active palette installed by the latest complete 0x01 message.
    bool has_palette = false;
    Palette active_palette{};

    // Single-slot latest-frame handoff to the display task (newer frames supersede undrawn ones).
    PendingFrame pending{};
    uint32_t frames_presented = 0;

    // Auto-blank safety net when disconnected for longer than disconnect_blank_sec.
    int disconnect_blank_sec = 10;
    bool is_connected = false;
    bool blanked_while_disconnected = false;
    int64_t disconnected_since_us = 0;

    // Backing storage for optional Authorization header (must outlive esp_websocket_client).
    std::string auth_header;

    // Optional Cloudflare Worker doorbell mode: only open Fly.io WebSocket while doorbell is active.
    std::string ws_uri;
    std::string auth_token;
    std::string doorbell_url;
    int ping_interval_sec = 20;
    int doorbell_poll_sec = 5;
    EventGroupHandle_t session_events = nullptr;
};

namespace detail {

constexpr const char* kWsTag = "hypestar_ws";
constexpr EventBits_t kWsSessionEndedBit = BIT0;

inline void reset_partial_rx(WsReceiverContext& ctx) {
    ctx.rx_expected_len = 0;
    ctx.rx_received = 0;
    ctx.rx_overflow = false;
}

inline void handle_complete_message(WsReceiverContext& ctx, const uint8_t* buf, size_t len) {
    if (len == 0) {
        return;
    }

    const uint8_t msg_type = buf[0];
    if (msg_type == kPaletteMsgType) {
        Palette parsed{};
        if (!decode_palette(buf, len, parsed)) {
            ESP_LOGW(kWsTag, "Dropped invalid palette message (len=%u)", static_cast<unsigned>(len));
            return;
        }
        ctx.active_palette = parsed;
        ctx.has_palette = true;
        ESP_LOGI(kWsTag, "Installed 16-color palette (%u bytes)", static_cast<unsigned>(len));
        return;
    }

    if (msg_type == kFrameMsgType) {
        if (!ctx.has_palette) {
            ESP_LOGW(kWsTag, "Ignoring frame before palette is installed");
            return;
        }
        uint32_t frame_number = 0;
        if (!decode_frame_header(
                buf, len, ctx.layout.logical_width(), ctx.layout.logical_height(), frame_number)) {
            ESP_LOGW(
                kWsTag,
                "Dropped invalid/truncated frame message (len=%u, expected=%u)",
                static_cast<unsigned>(len),
                static_cast<unsigned>(ctx.expected_frame_msg_len)
            );
            return;
        }

        const size_t payload_len = len - kFrameHeaderBytes;
        if (xSemaphoreTake(ctx.frame_mutex, portMAX_DELAY) == pdTRUE) {
            ctx.pending.frame_number = frame_number;
            ctx.pending.palette = ctx.active_palette;  // Keep active palette paired with this frame
            std::memcpy(ctx.pending.payload.data(), buf + kFrameHeaderBytes, payload_len);
            ctx.pending.ready = true;
            xSemaphoreGive(ctx.frame_mutex);
            xTaskNotifyGive(ctx.display_task);
        }
        return;
    }

    ESP_LOGW(kWsTag, "Ignoring unknown message type 0x%02X (len=%u)", msg_type, static_cast<unsigned>(len));
}

inline void display_task_fn(void* arg) {
    auto& ctx = *static_cast<WsReceiverContext*>(arg);
    const int16_t width = ctx.layout.logical_width();
    const int16_t height = ctx.layout.logical_height();
    std::vector<uint8_t> local_payload(frame_payload_bytes(width, height), 0);

    while (true) {
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(500));

        uint32_t frame_number = 0;
        Palette local_palette{};
        bool have_frame = false;

        if (xSemaphoreTake(ctx.frame_mutex, portMAX_DELAY) == pdTRUE) {
            if (ctx.pending.ready) {
                frame_number = ctx.pending.frame_number;
                local_palette = ctx.pending.palette;
                std::memcpy(local_payload.data(), ctx.pending.payload.data(), local_payload.size());
                ctx.pending.ready = false;
                have_frame = true;
            }
            xSemaphoreGive(ctx.frame_mutex);
        }

        if (!have_frame) {
            if (!ctx.is_connected && ctx.disconnect_blank_sec > 0 && !ctx.blanked_while_disconnected &&
                ctx.disconnected_since_us > 0) {
                const int64_t elapsed_us = esp_timer_get_time() - ctx.disconnected_since_us;
                if (elapsed_us >= static_cast<int64_t>(ctx.disconnect_blank_sec) * 1000000LL) {
                    ctx.display->clearScreen();
                    ctx.display->flipDMABuffer();
                    ctx.display->clearScreen();
                    ctx.blanked_while_disconnected = true;
                    ESP_LOGI(
                        kWsTag,
                        "Disconnected for %d s — auto-blanked display",
                        ctx.disconnect_blank_sec
                    );
                }
            }
            continue;
        }

        const int64_t t0 = esp_timer_get_time();
        for (int16_t y = 0; y < height; ++y) {
            const size_t row_base = static_cast<size_t>(y) * static_cast<size_t>(width);
            for (int16_t x = 0; x < width; ++x) {
                const DmaCoord dma = ctx.layout.logical_to_dma(x, y);
                if (ctx.pixel_mask && ctx.pixel_mask->is_disabled(x, y)) {
                    ctx.display->drawPixelRGB888(dma.x, dma.y, 0, 0, 0);
                    continue;
                }
                const uint8_t color_idx = packed_pixel_at(local_payload.data(), row_base + static_cast<size_t>(x));
                const Rgb& c = local_palette[color_idx];
                ctx.display->drawPixelRGB888(dma.x, dma.y, c.r, c.g, c.b);
            }
        }
        ctx.display->flipDMABuffer();
        const int64_t draw_us = esp_timer_get_time() - t0;
        ctx.frames_presented++;

        ESP_LOGI(
            kWsTag,
            "Presented frame #%u (total=%u, draw=%lld us)",
            static_cast<unsigned>(frame_number),
            static_cast<unsigned>(ctx.frames_presented),
            static_cast<long long>(draw_us)
        );
    }
}

inline void ws_event_handler(
    void* handler_args,
    esp_event_base_t /*base*/,
    int32_t event_id,
    void* event_data
) {
    auto& ctx = *static_cast<WsReceiverContext*>(handler_args);
    const auto* data = static_cast<const esp_websocket_event_data_t*>(event_data);

    switch (event_id) {
        case WEBSOCKET_EVENT_CONNECTED: {
            reset_partial_rx(ctx);
            ctx.is_connected = true;
            ctx.disconnected_since_us = 0;
            ctx.blanked_while_disconnected = false;
            const auto hello = encode_hello(
                static_cast<uint16_t>(ctx.layout.logical_width()),
                static_cast<uint16_t>(ctx.layout.logical_height())
            );
            ESP_LOGI(
                kWsTag,
                "WebSocket connected; reporting dimensions %dx%d",
                ctx.layout.logical_width(),
                ctx.layout.logical_height()
            );
            esp_websocket_client_send_bin(
                ctx.client,
                reinterpret_cast<const char*>(hello.data()),
                static_cast<int>(hello.size()),
                pdMS_TO_TICKS(1000)
            );
            break;
        }
        case WEBSOCKET_EVENT_DISCONNECTED:
        case WEBSOCKET_EVENT_CLOSED:
            ESP_LOGW(kWsTag, "WebSocket closed/disconnected — discarding partial rx, holding last image");
            reset_partial_rx(ctx);
            ctx.is_connected = false;
            if (ctx.disconnected_since_us == 0) {
                ctx.disconnected_since_us = esp_timer_get_time();
            }
            if (ctx.session_events) {
                xEventGroupSetBits(ctx.session_events, kWsSessionEndedBit);
            }
            break;
        case WEBSOCKET_EVENT_ERROR:
            ESP_LOGW(kWsTag, "WebSocket error — discarding partial rx");
            reset_partial_rx(ctx);
            break;
        case WEBSOCKET_EVENT_DATA: {
            if (!data) {
                break;
            }
            // Only assemble binary (0x02) and continuation (0x00) frames; ignore ping/pong/close/text.
            if (data->op_code != 0x02 && data->op_code != 0x00) {
                break;
            }
            if (data->payload_offset == 0) {
                reset_partial_rx(ctx);
                ctx.rx_expected_len = static_cast<size_t>(data->payload_len);
                if (ctx.rx_expected_len > ctx.rx_buf.size()) {
                    ESP_LOGW(
                        kWsTag,
                        "Incoming message too large (%u > %u); dropping",
                        static_cast<unsigned>(ctx.rx_expected_len),
                        static_cast<unsigned>(ctx.rx_buf.size())
                    );
                    ctx.rx_overflow = true;
                }
            }
            if (!ctx.rx_overflow && data->data_len > 0) {
                const size_t offset = static_cast<size_t>(data->payload_offset);
                const size_t chunk = static_cast<size_t>(data->data_len);
                if (offset + chunk <= ctx.rx_buf.size()) {
                    std::memcpy(ctx.rx_buf.data() + offset, data->data_ptr, chunk);
                    ctx.rx_received = offset + chunk;
                } else {
                    ctx.rx_overflow = true;
                }
            }
            if (ctx.rx_expected_len > 0 && ctx.rx_received == ctx.rx_expected_len) {
                if (!ctx.rx_overflow) {
                    handle_complete_message(ctx, ctx.rx_buf.data(), ctx.rx_expected_len);
                }
                reset_partial_rx(ctx);
            }
            break;
        }
        default:
            break;
    }
}

inline esp_websocket_client_handle_t create_ws_client(WsReceiverContext& ctx, bool auto_reconnect) {
    esp_websocket_client_config_t ws_cfg = {};
    ws_cfg.uri = ctx.ws_uri.c_str();
    ws_cfg.reconnect_timeout_ms = 2000;
    ws_cfg.network_timeout_ms = 5000;
    ws_cfg.buffer_size = 4096;
    ws_cfg.disable_auto_reconnect = !auto_reconnect;
    ws_cfg.enable_close_reconnect = auto_reconnect;

    const bool use_tls = std::string_view(ctx.ws_uri).rfind("wss://", 0) == 0;
    if (use_tls) {
        ws_cfg.crt_bundle_attach = esp_crt_bundle_attach;
    }
    if (!ctx.auth_header.empty()) {
        ws_cfg.headers = ctx.auth_header.c_str();
    }
    if (ctx.ping_interval_sec > 0) {
        ws_cfg.ping_interval_sec = static_cast<size_t>(ctx.ping_interval_sec);
        ws_cfg.pingpong_timeout_sec = 10;
    }

    esp_websocket_client_handle_t client = esp_websocket_client_init(&ws_cfg);
    ESP_ERROR_CHECK(esp_websocket_register_events(client, WEBSOCKET_EVENT_ANY, &ws_event_handler, &ctx));
    return client;
}

inline void doorbell_supervisor_task(void* arg) {
    auto& ctx = *static_cast<WsReceiverContext*>(arg);
    const int poll_ms = (ctx.doorbell_poll_sec > 0 ? ctx.doorbell_poll_sec : 5) * 1000;

    while (true) {
        ESP_LOGI(
            kWsTag,
            "Idle: polling doorbell %s every %ds (Fly.io stays stopped)",
            ctx.doorbell_url.c_str(),
            poll_ms / 1000
        );
        while (!poll_doorbell_once(ctx.doorbell_url.c_str(), ctx.auth_token.c_str())) {
            vTaskDelay(pdMS_TO_TICKS(poll_ms));
        }

        ESP_LOGI(kWsTag, "Doorbell awake! Opening outbound WebSocket -> %s", ctx.ws_uri.c_str());
        xEventGroupClearBits(ctx.session_events, kWsSessionEndedBit);
        ctx.client = create_ws_client(ctx, /*auto_reconnect=*/false);
        ESP_ERROR_CHECK(esp_websocket_client_start(ctx.client));

        // Stay connected until the server closes the socket (idle-sleep) or drops.
        xEventGroupWaitBits(ctx.session_events, kWsSessionEndedBit, pdTRUE, pdTRUE, portMAX_DELAY);

        // Give the display task a moment to present any final blank frame sent before close.
        vTaskDelay(pdMS_TO_TICKS(250));
        esp_websocket_client_stop(ctx.client);
        esp_websocket_client_destroy(ctx.client);
        ctx.client = nullptr;
        ctx.has_palette = false;
        ctx.is_connected = false;
        ESP_LOGI(kWsTag, "WebSocket session ended; returning to doorbell idle poll");
        vTaskDelay(pdMS_TO_TICKS(1500));
    }
}

}  // namespace detail

inline void start_ws_receiver(
    MatrixPanel_I2S_DMA* display,
    const VerticalChainLayout& layout,
    const char* ws_uri,
    int disconnect_blank_sec = 10,
    const PixelMask* pixel_mask = nullptr,
    const char* auth_token = "",
    int ping_interval_sec = 20,
    const char* doorbell_url = "",
    int doorbell_poll_sec = 5
) {
    auto* ctx = new WsReceiverContext();
    ctx->display = display;
    ctx->layout = layout;
    ctx->pixel_mask = pixel_mask;
    ctx->disconnect_blank_sec = disconnect_blank_sec;
    ctx->ws_uri = ws_uri ? ws_uri : "";
    ctx->auth_token = auth_token ? auth_token : "";
    ctx->doorbell_url = doorbell_url ? doorbell_url : "";
    ctx->ping_interval_sec = ping_interval_sec;
    ctx->doorbell_poll_sec = doorbell_poll_sec;

    const size_t payload_len = frame_payload_bytes(layout.logical_width(), layout.logical_height());
    ctx->expected_frame_msg_len = kFrameHeaderBytes + payload_len;
    const size_t max_msg = ctx->expected_frame_msg_len > kPaletteMsgBytes
                               ? ctx->expected_frame_msg_len
                               : kPaletteMsgBytes;
    ctx->rx_buf.resize(max_msg, 0);
    ctx->pending.payload.resize(payload_len, 0);
    ctx->frame_mutex = xSemaphoreCreateMutex();

    if (!ctx->auth_token.empty()) {
        ctx->auth_header = "Authorization: Bearer " + ctx->auth_token + "\r\n";
    }

    xTaskCreatePinnedToCore(
        &detail::display_task_fn,
        "hypestar_disp",
        4096,
        ctx,
        5,
        &ctx->display_task,
        1
    );

    if (!ctx->doorbell_url.empty()) {
        ctx->session_events = xEventGroupCreate();
        xTaskCreatePinnedToCore(
            &detail::doorbell_supervisor_task,
            "hypestar_bell",
            6144,
            ctx,
            4,
            nullptr,
            0
        );
        return;
    }

    ctx->client = detail::create_ws_client(*ctx, /*auto_reconnect=*/true);
    const bool use_tls = std::string_view(ctx->ws_uri).rfind("wss://", 0) == 0;
    ESP_LOGI(
        detail::kWsTag,
        "Starting outbound WebSocket client -> %s (tls=%s, auth=%s, ping=%ds)",
        ctx->ws_uri.c_str(),
        use_tls ? "cert-bundle" : "none",
        !ctx->auth_header.empty() ? "bearer" : "none",
        ping_interval_sec
    );
    ESP_ERROR_CHECK(esp_websocket_client_start(ctx->client));
}

}  // namespace hypestar
