idf_component_register(
    SRCS "main.cpp"
    INCLUDE_DIRS "."
    REQUIRES ESP32-HUB75-MatrixPanel-DMA driver esp_wifi esp_netif esp_event nvs_flash lwip esp_websocket_client esp_http_client esp_timer json mbedtls
    EMBED_TXTFILES "../../disabled_pixels.json"
)

target_compile_features(${COMPONENT_LIB} PRIVATE cxx_std_17)

# Upstream ESP32-HUB75-MatrixPanel-DMA uses %u for uint32_t in ESP_LOG calls on GCC 14.
idf_component_get_property(hub75_lib ESP32-HUB75-MatrixPanel-DMA COMPONENT_LIB)
target_compile_options(${hub75_lib} PRIVATE -Wno-error=format)
