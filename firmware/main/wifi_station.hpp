#pragma once

#include <cstring>
#include <string_view>

#include "esp_err.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "nvs_flash.h"

namespace hypestar {

namespace detail {

constexpr const char* kWifiTag = "hypestar_wifi";
constexpr EventBits_t kWifiConnectedBit = BIT0;

struct WifiState {
    EventGroupHandle_t events = nullptr;
    uint32_t reconnect_delay_ms = 500;
};

inline WifiState& wifi_state() {
    static WifiState state;
    return state;
}

inline void wifi_event_handler(
    void* /*arg*/,
    esp_event_base_t event_base,
    int32_t event_id,
    void* event_data
) {
    auto& st = wifi_state();
    if (event_base == WIFI_EVENT && event_id == WIFI_EVENT_STA_START) {
        ESP_LOGI(kWifiTag, "Wi-Fi station started; connecting...");
        esp_wifi_connect();
    } else if (event_base == WIFI_EVENT && event_id == WIFI_EVENT_STA_DISCONNECTED) {
        const auto* info = static_cast<const wifi_event_sta_disconnected_t*>(event_data);
        xEventGroupClearBits(st.events, kWifiConnectedBit);
        ESP_LOGW(
            kWifiTag,
            "Wi-Fi disconnected (reason=%d); reconnecting in %u ms...",
            info ? info->reason : -1,
            static_cast<unsigned>(st.reconnect_delay_ms)
        );
        vTaskDelay(pdMS_TO_TICKS(st.reconnect_delay_ms));
        if (st.reconnect_delay_ms < 10000) {
            st.reconnect_delay_ms *= 2;
        }
        esp_wifi_connect();
    } else if (event_base == IP_EVENT && event_id == IP_EVENT_STA_GOT_IP) {
        const auto* event = static_cast<const ip_event_got_ip_t*>(event_data);
        st.reconnect_delay_ms = 500;
        ESP_LOGI(
            kWifiTag,
            "Got DHCP IPv4: " IPSTR " (gw: " IPSTR ", mask: " IPSTR ")",
            IP2STR(&event->ip_info.ip),
            IP2STR(&event->ip_info.gw),
            IP2STR(&event->ip_info.netmask)
        );
        xEventGroupSetBits(st.events, kWifiConnectedBit);
    }
}

}  // namespace detail

// Initializes NVS, netif, and Wi-Fi station mode, then blocks until DHCP reports IP_EVENT_STA_GOT_IP.
inline esp_err_t wifi_connect_blocking(std::string_view ssid, std::string_view password) {
    if (ssid.empty()) {
        ESP_LOGE(detail::kWifiTag, "Wi-Fi SSID is empty! Set it via `idf.py menuconfig`.");
        return ESP_ERR_INVALID_ARG;
    }

    esp_err_t ret = nvs_flash_init();
    if (ret == ESP_ERR_NVS_NO_FREE_PAGES || ret == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        ret = nvs_flash_init();
    }
    ESP_ERROR_CHECK(ret);

    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();

    auto& st = detail::wifi_state();
    st.events = xEventGroupCreate();

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));

    ESP_ERROR_CHECK(esp_event_handler_instance_register(
        WIFI_EVENT, ESP_EVENT_ANY_ID, &detail::wifi_event_handler, nullptr, nullptr));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(
        IP_EVENT, IP_EVENT_STA_GOT_IP, &detail::wifi_event_handler, nullptr, nullptr));

    wifi_config_t wifi_config = {};
    const size_t ssid_len = ssid.size() < sizeof(wifi_config.sta.ssid) - 1
                                ? ssid.size()
                                : sizeof(wifi_config.sta.ssid) - 1;
    const size_t pass_len = password.size() < sizeof(wifi_config.sta.password) - 1
                                ? password.size()
                                : sizeof(wifi_config.sta.password) - 1;
    std::memcpy(wifi_config.sta.ssid, ssid.data(), ssid_len);
    std::memcpy(wifi_config.sta.password, password.data(), pass_len);
    wifi_config.sta.threshold.authmode = password.empty() ? WIFI_AUTH_OPEN : WIFI_AUTH_WPA2_PSK;

    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wifi_config));
    ESP_ERROR_CHECK(esp_wifi_start());

    ESP_LOGI(detail::kWifiTag, "Connecting to 2.4 GHz SSID '%.*s'...", static_cast<int>(ssid_len), ssid.data());
    xEventGroupWaitBits(st.events, detail::kWifiConnectedBit, pdFALSE, pdTRUE, portMAX_DELAY);
    return ESP_OK;
}

}  // namespace hypestar
