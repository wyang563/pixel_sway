# Hypestar game display

Run the game loop and renderer on the Linux Ubuntu machine. Draw 8-bit-style pixel art directly at the resolution of the assembled HUB75 panels, using one 16-color palette for the whole scene. The Ubuntu machine pushes each changed frame as packed four-bit color indices. The ESP32 looks up the colors and presents the finished frame. Updating a game requires changing only the Ubuntu software.

```text
Controller → Ubuntu game loop → panel-sized image → Wi-Fi → ESP32 → HUB75 DMA → LEDs
```

A controller on the Ubuntu machine follows the path above. If the controls are at the display, the board can send button changes upstream immediately on the same connection. In that arrangement a button press travels to the Ubuntu machine and the resulting frame travels back. This network round trip can dominate the feel of the game on a phone hotspot even when plenty of frames arrive every second.

## Incremental implementation

Use the same test picture on Ubuntu and on the LEDs. Give it a 4 × 4 grid of the 16 palette colors, a white mark in the top-left corner, and an alternating pair of pixels along the bottom edge. The grid catches swapped color channels, the corner catches rotation, and the alternating pixels catch a reversed packing order.

| Step | Build | How to check it |
| --- | --- | --- |
| 1. Preview the pixels on Ubuntu | Draw the test picture at panel resolution and show a nearest-neighbor preview. Encode the palette and frame using the wire format below, then decode those bytes back into the preview. Start at 64 × 64 if the panel size is still unknown. | Compare the decoded pixels with the source pixel by pixel. The pair of indices 8 and 10 must produce `0x8A`. At 64 × 64 the palette message must be 49 bytes and the complete frame message 2,053 bytes. |
| 2. Light one HUB75 panel | Identify the ESP32 board, panel dimensions, scan pattern, adapter pinout, and panel power supply. Configure the DMA driver and render the test picture from a built-in fixture. | The serial log reports the configured dimensions. Visually match all four corners, stripe order, and color placement to the Ubuntu preview. Alternate the picture with its mirror to exercise both display buffers. If using chained panels, add them one at a time and check that a moving pixel crosses each seam in order. |
| 3. Prove the home Wi-Fi connection | Put the Ubuntu machine and ESP32 on the same LAN. Run the TCP message exchange in [Connect the board to Ubuntu](#connect-the-board-to-ubuntu). | The ESP32 gets a DHCP address. The Ubuntu machine receives the board's message and the board prints Ubuntu's reply over serial. |
| 4. Send one picture from Ubuntu | Open the outbound WebSocket from the ESP32, report its dimensions, and send the palette followed by the test picture. Change two palette entries on Ubuntu and resend the same pixel indices. | The physical pattern matches step 2, then only the two chosen colors swap. Interrupt a frame mid-message. The panel should hold the last complete image and display the current palette and frame after reconnecting. |
| 5. Stream motion on home Wi-Fi | Move a numbered marker across the picture. Start at 10 FPS so skipped or reversed frames are visible, then try 30 and 60 FPS. Count buffer flips and log frame numbers on the ESP32. | Measure distinct presented FPS and the 95th-percentile interval between flips over a 60-second run. At 60 FPS the expected interval is 16.67 ms. Slow the receiver briefly, restore it, and check that it catches up to the current marker. Record the highest sustainable rate on the actual panel chain. |
| 6. Play Pong | Replace the moving marker on Ubuntu with paddles, a ball, collisions, and a score. Start with the keyboard on the Ubuntu machine. Use the same palette and frame messages as step 4. | Play a complete point. The keyboard moves the paddle, the ball bounces, and the score on the panel agrees with the Ubuntu preview. Measure button-to-light delay separately from FPS. If the final controls attach to the ESP32, add upstream button events next and repeat that test. |
| 7. Play through a phone hotspot | Leave the Ubuntu machine on home internet, put the ESP32 on the phone hotspot, and connect through the authenticated public WebSocket endpoint. | Play the same point and repeat the frame and input-delay measurements. Toggle the hotspot off and on. The ESP32 must rejoin, reinstall the palette, and show the Ubuntu machine's current game without a manual reset. |

The WLED trial below is an optional way to view pixels on a supported board. The seven steps exercise the receiver that will also work through the hotspot.

### Run the step 1 preview

Run these commands from the repository root on Ubuntu.

```sh
uv run preview.py
xdg-open build/preview/preview.png
```

The preview checks all 4,096 decoded indices and the palette against their source, then shows the 64 × 64 picture at 8× scale in the PNG. The same directory contains `palette.bin` (49 bytes) and `frame.bin` (2,053 bytes) for reuse during panel bring-up. Run `python3 -m unittest -v test_frames` to check the wire format, including a pair spanning a row boundary and padding after an odd final pixel.

## 8-bit art direction

For the first Pong game, start with the Commodore 64's 16 colors and draw each sprite with up to three visible colors plus transparency. Sprites, backgrounds, effects, and score text share the scene palette. The Ubuntu machine composites transparent sprite pixels before transmission, so all 16 entries are available as visible colors. A new game can supply its own palette, including PICO-8's, without changing the firmware. [Commodore 64 palette](https://raw.githubusercontent.com/VICE-Team/svn-mirror/master/vice/data/C64/colodore.vpl) · [PICO-8 palette reference](https://www.lexaloffle.com/dl/docs/pico-8_manual.html#Graphics)

Design sprites on the LED grid, with one art pixel per LED. Snap the final drawing position to whole pixels and use nearest-neighbor scaling for an enlarged Ubuntu preview. For a 64 × 64 Pong scene, draw a 2 × 2 white ball, solid paddles, and 3 × 5 score digits. Reserve a bright accent for a scoring flash.

## Receiver and frame format

For a LAN trial with zero custom board code, use the WLED HUB75 build for the actual controller if supported. Set the panel dimensions, chain layout, and scan pattern, and connect WLED to home Wi-Fi. For this trial the Ubuntu machine expands the indexed image to RGB and sends it by Distributed Display Protocol (DDP) to the board's LAN IP on UDP port 4048. WLED's inbound DDP listener needs a route from the sender to the board, which a remote phone hotspot typically cannot provide. [WLED HUB75 builds](https://kno.wled.ge/advanced/HUB75/) · [WLED DDP input](https://kno.wled.ge/interfaces/ddp/)

For one Hypestar firmware that works both at home and on a hotspot, use an **outbound binary WebSocket** and the existing HUB75 DMA driver. The Ubuntu machine listens and pushes frames on the open connection. [Espressif WebSocket client](https://docs.espressif.com/projects/esp-protocols/esp_websocket_client/docs/latest/index.html) · [HUB75 panel driver and compatibility](https://github.com/mrcodetastic/ESP32-HUB75-MatrixPanel-DMA)

1. **Install the palette.** On connection the board reports its logical width and height. The Ubuntu machine sends one binary message containing type byte `0x01` followed by 16 RGB triplets in index order (48 color bytes). On every connection and palette change, send the palette followed by the current full frame, even when its indices are unchanged.
2. **Receive a frame.** Type byte `0x02` is followed by a four-byte big-endian frame number and exactly `ceil(width × height / 2)` pixel bytes. Read left to right from the top row, continuing across row boundaries without padding. The first pixel occupies the high four bits and the next pixel the low four bits, so indices 8 and 10 pack as `0x8A`. For an odd pixel count, ignore the last byte's low four bits. Assemble each message in a preallocated buffer, validate its length, and accept frames only after a complete palette. Discard partial messages on disconnect. [Espressif WebSocket receive events](https://docs.espressif.com/projects/esp-protocols/esp_websocket_client/docs/latest/index.html#events)
3. **Present a complete image.** Keep the palette that was active when each pending frame arrived with that frame. One display task unpacks the indices, looks up their colors, and draws into the panel driver's back buffer. Flip once the image is complete. DMA continuously refreshes the visible buffer, including during a disconnect. [HUB75 buffer swap implementation](https://github.com/mrcodetastic/ESP32-HUB75-MatrixPanel-DMA/blob/master/src/ESP32-HUB75-MatrixPanel-I2S-DMA.h)
4. Keep only the newest unsent frame on the Ubuntu machine. If the sender is busy, replace its pending frame with the latest. Skip an unchanged image. On the receiver, a newer complete frame can supersede one still waiting to be drawn. Sample the last presented frame number periodically to detect accumulating lag and reduce the send rate. TCP can still stall behind a retransmission, and bytes already sent into the socket cannot be withdrawn.

## How much bandwidth the game uses

These are calculated pixel payloads at 60 distinct frames per second. Each frame also has five application header bytes, plus WebSocket and network overhead. The palette message is 49 bytes per connection or palette change. Double the pixel rates for 120 FPS.

| Total display | Packed bytes per frame | Pixel data at 60 FPS |
| --- | ---: | ---: |
| 64 × 32 | 1,024 | 0.49 Mbit/s |
| 64 × 64 | 2,048 | 0.98 Mbit/s |
| 128 × 64 | 4,096 | 1.97 Mbit/s |

For a 64 × 64 game, this saves 75% of the pixel bytes compared with RGB565. At 60 continuously changing frames per second, the packed pixels use about 0.44 GB per hour. Each frame can be drawn independently using its palette.

Consider changed rectangles only if measurements still call for fewer bytes and most of a frame stays static. Such updates depend on a previous image and require tracking that image across skipped frames and buffer flips. A full image on reconnect restores a known state. Starting with independently drawable frames keeps stale-frame handling simple. [Remote Framebuffer incremental updates](https://datatracker.ietf.org/doc/html/rfc6143#section-7.5.3)

## Connect the board to Ubuntu

First prove the board can exchange bytes with the Ubuntu machine independently of the panel wiring. Use a Wi-Fi-capable board and a network band it supports. The original ESP32 uses 2.4 GHz. [ESP32 datasheet](https://documentation.espressif.com/esp32_datasheet_en.html)

1. Put the Ubuntu machine on the same home LAN and find its IPv4 address using `ip -4 addr` (or **Settings → Network → active connection**). In a terminal, run `nc -l 192.168.1.42 3333`, substituting the Ubuntu machine's address. Leave this terminal open. Allow incoming connections on port `3333` if the Ubuntu firewall (`ufw`) is enabled.
2. In an activated ESP-IDF terminal, open the bundled TCP client example. Set the target to the chip printed on the module. The commands below assume an ESP32-S3. For the original ESP32 use `esp32`. [ESP-IDF setup](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/get-started/)

   ```sh
   cd "$IDF_PATH/examples/protocols/sockets/tcp_client"
   idf.py set-target esp32s3
   idf.py menuconfig
   ```

3. Under **Example Connection Configuration**, enable Wi-Fi and set the home SSID and password. Under **Example Configuration**, select IPv4, enter the **Ubuntu machine's** address, and set port `3333`. Save the settings locally. Run `idf.py -p /dev/ttyACM0 flash monitor` using the board's current serial port (for example, `/dev/ttyACM0` or `/dev/ttyUSB0`). Flashing the example replaces the board's running application. [Espressif TCP client example](https://github.com/espressif/esp-idf/tree/v6.1/examples/protocols/sockets/tcp_client)
4. The Ubuntu terminal should receive `Message from ESP32`. Type `ok` and press Return there. The ESP32 serial monitor should print `ok`. That proves Wi-Fi, DHCP, routing, and communication in both directions. If the board gets an IP but Ubuntu receives nothing, check the configured destination, the Ubuntu firewall (`ufw`), and whether guest Wi-Fi isolates clients.

For Hypestar, save home and hotspot credentials on the device. Use Wi-Fi station mode and open the socket after DHCP reports `IP_EVENT_STA_GOT_IP`. Reconnect with backoff after losing the network. At home, connect directly to the Ubuntu machine's LAN address. On the phone hotspot, use a band the board supports. [Espressif Wi-Fi station lifecycle](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-guides/wifi-driver/station-scenarios.html)

When the Ubuntu machine stays home and the board travels, run an outbound tunnel on Ubuntu and map its public hostname to the local WebSocket service. The ESP32 connects to that hostname with `wss`, verifies its certificate, and authenticates at the handshake. The same frame parser works on both routes. Keep the Ubuntu machine awake while playing. [Cloudflare Tunnel](https://developers.cloudflare.com/tunnel/) · [WebSocket support](https://developers.cloudflare.com/network/websockets/)

## How to tell whether 60 FPS is playable

Start with one panel and a moving ball rendered on Ubuntu. Then run a scene that changes the full screen. Count distinct frames presented, record the 95th-percentile interval between presentations, and measure time spent receiving, converting pixels, and waiting for a buffer flip. The budget at 60 FPS is 16.67 ms between successive game frames. A 60 FPS stream can still be several frames behind the controls. Film a button and a button-triggered color change together to measure that delay.

Run the same test on home Wi-Fi and through the phone hotspot with the Ubuntu machine at home. Try 120 FPS only if the measured frame interval and input delay meet the game's needs at 60. For a mains-powered board, test disabling Wi-Fi modem sleep to reduce receive latency. The exact ESP32, panel chain, color depth, and network path determine the achievable rate. [Espressif Wi-Fi performance and power saving](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-guides/wifi-driver/wifi-performance-and-power-save.html)
