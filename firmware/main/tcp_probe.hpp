#pragma once

#include <cerrno>
#include <cstring>

#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/inet.h"
#include "lwip/sockets.h"

namespace hypestar {

// Step 3 TCP connectivity probe matching DESIGN.md:
// Connects to host_ip:port, sends "Message from ESP32\n", waits for a reply (e.g. "ok"),
// and prints the reply over serial. Retries cleanly if the listener isn't open yet.
inline void run_tcp_probe(const char* host_ip, int port) {
    constexpr const char* kTag = "hypestar_step3";
    constexpr const char* kPayload = "Message from ESP32\n";

    while (true) {
        sockaddr_in dest_addr = {};
        dest_addr.sin_family = AF_INET;
        dest_addr.sin_port = htons(static_cast<uint16_t>(port));
        if (inet_pton(AF_INET, host_ip, &dest_addr.sin_addr) != 1) {
            ESP_LOGE(kTag, "Invalid IPv4 host address: '%s'", host_ip);
            vTaskDelay(pdMS_TO_TICKS(5000));
            continue;
        }

        const int sock = socket(AF_INET, SOCK_STREAM, IPPROTO_IP);
        if (sock < 0) {
            ESP_LOGE(kTag, "Unable to create socket: errno=%d", errno);
            vTaskDelay(pdMS_TO_TICKS(2000));
            continue;
        }

        ESP_LOGI(kTag, "Connecting to %s:%d...", host_ip, port);
        if (connect(sock, reinterpret_cast<sockaddr*>(&dest_addr), sizeof(dest_addr)) != 0) {
            ESP_LOGW(kTag, "Connect failed (errno=%d: %s); retrying in 2s...", errno, std::strerror(errno));
            close(sock);
            vTaskDelay(pdMS_TO_TICKS(2000));
            continue;
        }

        ESP_LOGI(kTag, "Connected to %s:%d; sending greeting...", host_ip, port);
        const int sent = send(sock, kPayload, std::strlen(kPayload), 0);
        if (sent < 0) {
            ESP_LOGE(kTag, "send() failed: errno=%d", errno);
            close(sock);
            vTaskDelay(pdMS_TO_TICKS(2000));
            continue;
        }

        char rx_buf[128] = {};
        const int len = recv(sock, rx_buf, sizeof(rx_buf) - 1, 0);
        if (len < 0) {
            ESP_LOGE(kTag, "recv() failed: errno=%d", errno);
        } else if (len == 0) {
            ESP_LOGW(kTag, "Peer closed connection without sending a reply.");
        } else {
            rx_buf[len] = '\0';
            // Trim trailing CR/LF for cleaner serial log output.
            int end = len;
            while (end > 0 && (rx_buf[end - 1] == '\n' || rx_buf[end - 1] == '\r')) {
                rx_buf[--end] = '\0';
            }
            ESP_LOGI(kTag, "Received reply from Ubuntu (%d bytes): '%s'", len, rx_buf);
            ESP_LOGI(kTag, "Step 3 two-way TCP check PASSED!");
            shutdown(sock, 0);
            close(sock);
            return;
        }

        shutdown(sock, 0);
        close(sock);
        vTaskDelay(pdMS_TO_TICKS(2000));
    }
}

}  // namespace hypestar
