#pragma once

#include <cstring>
#include <string>

#include "esp_crt_bundle.h"
#include "esp_http_client.h"
#include "esp_log.h"

namespace hypestar {

// Polls the Cloudflare Worker doorbell (`GET /wake` with Authorization: Bearer <token>).
// Returns true iff the Worker replies HTTP 200 with body starting with '1' (someone is viewing /led).
inline bool poll_doorbell_once(const char* doorbell_url, const char* auth_token) {
    constexpr const char* kTag = "hypestar_doorbell";
    if (!doorbell_url || doorbell_url[0] == '\0') {
        return true;
    }

    esp_http_client_config_t cfg = {};
    cfg.url = doorbell_url;
    cfg.method = HTTP_METHOD_GET;
    cfg.timeout_ms = 5000;
    cfg.crt_bundle_attach = esp_crt_bundle_attach;

    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    if (!client) {
        ESP_LOGW(kTag, "esp_http_client_init failed");
        return false;
    }

    if (auth_token && auth_token[0] != '\0') {
        const std::string auth_val = std::string("Bearer ") + auth_token;
        esp_http_client_set_header(client, "Authorization", auth_val.c_str());
    }

    bool awake = false;
    esp_err_t err = esp_http_client_open(client, 0);
    if (err == ESP_OK) {
        const int64_t content_len = esp_http_client_fetch_headers(client);
        const int status = esp_http_client_get_status_code(client);
        char body[16] = {};
        const int read_len = esp_http_client_read(client, body, sizeof(body) - 1);
        if (status == 200 && read_len > 0 && body[0] == '1') {
            awake = true;
        } else if (status != 200) {
            ESP_LOGW(kTag, "Doorbell poll HTTP %d (content_len=%lld)", status, static_cast<long long>(content_len));
        }
        esp_http_client_close(client);
    } else {
        ESP_LOGW(kTag, "Doorbell poll error: %s", esp_err_to_name(err));
    }

    esp_http_client_cleanup(client);
    return awake;
}

}  // namespace hypestar
