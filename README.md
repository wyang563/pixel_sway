# pixel_sway (Hypestar HUB75 Display)

Wireless 16-color pixel display server on Ubuntu Linux driving **3 vertically stacked 64×32 Waveshare HUB75 panels** (`64×96` total) via a **Waveshare ESP32-S3 RGB Matrix Driver Board**.

- **Panel stack:** Board 1 top (`180°`, connected to ESP32) → Board 2 middle (`0°`) → Board 3 bottom (`180°`).
- **Wire protocol (outbound binary WebSocket from ESP32):** `0x03` hello (`w, h`), `0x01` 49-byte 16-color palette, `0x02` big-endian frame `#` + packed 4-bit pixels (`3,077` bytes at `64×96`).

## 1. Local Preview & Unit Tests (Step 1)

```sh
uv run preview.py                        # Generate 64x96 preview + palette.bin + frame.bin (--panels 1|2|3)
xdg-open build/preview/preview.png       # View 8x nearest-neighbor PNG preview
python3 -m unittest -v test_frames       # Run wire format & 3-panel layout unit tests
```

## 2. Browser LED Emulator (Preview Without Hardware)

Acts as a virtual ESP32 WebSocket client with LED-dot rendering, Board 1–3 seams, FPS/p95 stats, and live palette swatches:

```sh
# Terminal 1: start emulator UI (opens http://127.0.0.1:8080)
uv run emulator.py

# Terminal 2: run any display server (auto-connects to ws://127.0.0.1:8766)
uv run play_animation.py                 # Built-in 8-bit SpongeBob walking loop
uv run play_animation.py --gif anim.gif  # Stream any animated GIF (auto-quantized to 16 colors)
uv run server.py                         # Step 4 test picture + Red<->Cyan palette swap
```

> Tip: pass `--port 8767` to the server and set `ws://127.0.0.1:8767` in the emulator to preview without waking up a powered physical board.

## 3. Live Wireless Streaming to the Physical Board (Step 4+)

With the ESP32-S3 powered by 5V (USB optional) on the same 2.4 GHz Wi-Fi:

```sh
uv run play_animation.py                 # Stream SpongeBob walking at 10 FPS (Ctrl+C blanks panels)
uv run play_animation.py --gif anim.gif --fps 12
uv run server.py --test-interrupt        # Test palette swap + truncated-frame reconnect recovery
uv run play_animation.py --blank-once    # Immediately send an all-black frame and exit
```

- Clean `Ctrl+C` / `SIGTERM` sends a black frame immediately.
- If the server drops for > 10s, the ESP32 auto-blanks both DMA buffers (configurable in `menuconfig`).

## 4. ESP32-S3 Firmware Build, Configure & Flash

One-time Ubuntu serial access: `sudo usermod -aG dialout "$USER"` (log out/in once).

```sh
source ~/esp/esp-idf/export.sh
cd firmware
idf.py menuconfig                        # Hypestar Configuration -> Run Mode, Wi-Fi, WS URI, Brightness
idf.py -p /dev/ttyACM0 flash monitor     # Build, flash, and view serial logs (Ctrl+] exits monitor)
```

- **Run modes in `menuconfig`:**
  - `Step 2`: Local RGB/White full-screen pixel test + C64 pattern + mirror + seam sweep (no Wi-Fi needed).
  - `Step 3`: Wi-Fi + two-way TCP probe (`nc -l <ubuntu-ip> 3333` or `uv run tcp_test_server.py`).
  - `Step 4+`: Outbound WebSocket live HUB75 display (default).
- **Check Ubuntu LAN IP:** `ip -4 -brief addr show up scope global`
- **Halt board over USB without erasing flash:**
  ```sh
  ~/.espressif/python_env/idf5.4_py3.12_env/bin/esptool.py --chip esp32s3 -p /dev/ttyACM0 --before=default_reset --after=no_reset chip_id
  ```

## Key Files

| File | Purpose |
| --- | --- |
| `DESIGN.md` | Full 7-step architecture and bring-up plan |
| `frames.py`, `test_frames.py`, `preview.py` | Wire codec, C64 palette, 3-panel mapper, PNG preview & tests |
| `server.py`, `play_animation.py` | Step 4 test server & live animation/GIF WebSocket streamer |
| `emulator.py`, `emulator.html` | Browser-based virtual ESP32 LED matrix emulator |
| `tcp_test_server.py` | Step 3 host-side TCP test listener |
| `firmware/main/` | ESP-IDF C++17 firmware (`main.cpp`, `panel_layout.hpp`, `wire_format.hpp`, `wifi_station.hpp`, `ws_receiver.hpp`) |
