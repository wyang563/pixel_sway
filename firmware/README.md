# Hypestar ESP32-S3 Firmware (Step 2 Bring-Up)

Targets the **Waveshare ESP32-S3 RGB Matrix Driver Board** (`esp32s3`, 32MB Flash / 16MB PSRAM, built-in HUB75) driving up to **3 vertically stacked 64 × 32 HUB75 panels** (`64 × 96` total):

| Board | Physical Position | Mounting | Logical Rows | DMA Chain Slot (3 panels) |
| --- | --- | --- | --- | --- |
| Board 1 | Top (plugged into ESP32) | Upside down (180°) | `y = 0..31` | Slot 2 (`dma_x = 128..191`) |
| Board 2 | Middle | Right side up (0°) | `y = 32..63` | Slot 1 (`dma_x = 64..127`) |
| Board 3 | Bottom (end of chain) | Upside down (180°) | `y = 64..95` | Slot 0 (`dma_x = 0..63`) |

## Prerequisites on Ubuntu

1. **Serial port permissions** (one-time, then log out and back in):
   ```sh
   sudo usermod -aG dialout "$USER"
   ```
2. **Install & activate ESP-IDF (v5.x)** if not already installed:
   Follow the [ESP-IDF Linux setup](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/get-started/linux-macos-setup.html), then activate your terminal:
   ```sh
   source ~/esp/esp-idf/export.sh
   ```

## Build, Flash, and Verify (1 → 2 → 3 panels)

> **Power note:** Keep `HYPESTAR_BRIGHTNESS` low (`64`, default) during bring-up and connect a dedicated 5V power supply to the HUB75 panels when lighting multiple boards.

1. Match the Ubuntu preview to the number of panels you are testing:
   ```sh
   uv run preview.py --panels 1   # or 2, or 3 (default)
   xdg-open build/preview/preview.png
   ```
2. Configure and flash from `firmware/`:
   ```sh
   cd firmware
   idf.py set-target esp32s3
   idf.py menuconfig   # Hypestar HUB75 Display Configuration -> set PANEL_CHAIN (1, 2, or 3)
   idf.py -p /dev/ttyACM0 flash monitor
   ```
3. **What to check on the LEDs and serial monitor:**
   - Serial logs report the configured panel count, logical resolution (`64×32`, `64×64`, or `64×96`), DMA strip dimensions, and each board's orientation.
   - The display alternates between the canonical test picture (white corner mark at top-left, 4 × 4 C64 color grid, alternating white/black bottom edge) and its horizontal mirror every 2.5 seconds (exercising both DMA double buffers).
   - A bright horizontal white marker sweeps smoothly from top to bottom (`y = 0` → `logical_height - 1`), crossing from Board 1 → Board 2 → Board 3 in order without jumping or flipping.
