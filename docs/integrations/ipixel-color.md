# iPixel Color over Bluetooth LE

| Panel | Dimensions | Driver | Verification |
| --- | --- | --- | --- |
| Flexible iPixel Color panel | 128×32 | pypixelcolor 0.5.0 on Linux and BlueZ | Simulated BLE transport passed. Physical panel, firmware, and latency pending. |
| Flexible iPixel Color panel, controller `0x8C` | 128×32 | Pocket-Dongle-S3 with ESP-IDF NimBLE | Physical test passed for title text, color artwork and automatic image restoration after a panel power cycle. |

## First panel test on Linux

Power on the panel, enable Bluetooth and close the iPixel phone app. Stop any other client using the panel. With BlueZ, Python 3.11+ and pip available, run the following from the extracted project directory.

```bash
bash panel-test.sh
```

The first run downloads pinned packages into the project's `build/` directory. The launcher uses the active virtual environment when available. If you already installed OpenMarquee with the BLE extra, run `openmarquee panel-test` directly.

Select your panel by number. Enter alone cancels. If its name lacks `LED`, find the address with `bluetoothctl scan on` and use `bash panel-test.sh --address AA:BB:CC:DD:EE:FF` with your device's actual address. This skips the selection prompt.

The test reads the controller type and stops if its dimensions differ from 128×32. It sends one temporary PNG, preserves brightness and disconnects. The time printed includes PNG encoding, transfer and the final acknowledgment. Check the actual LEDs separately.

![Enlarged test pattern with colored corners, checkerboard and right arrow](../panel-test-preview.png)

Look for an unbroken outline, red and green above blue and yellow, a one-pixel checkerboard on the left, and an arrow pointing right. Note whether the pattern remains after disconnect. When reporting results, include the controller code, acknowledgment time or error, and any visual differences. Omit the scan list and Bluetooth addresses.

## Game display setup

Install from the repository root in the OpenMarquee virtual environment.

```bash
pip install -c constraints.txt -e '.[ipixel]'
openmarquee discover
```

Discovery reads advertisements and lists addresses and names with `LED` in the device name, following the upstream scanner. If your panel advertises under a different name, use `bluetoothctl scan on` to identify its address. Keep panel addresses out of public logs and repository config files. [Upstream scanner](https://github.com/lucagoc/pypixelcolor/blob/v0.5.0/src/pypixelcolor/scanner.py)

Replace the `display` block in a local `config.yaml`. Enter your own panel address. Omit `brightness` to keep the panel's current setting.

```yaml
display:
  type: ipixel
  address: '00:00:00:00:00:00'
  width: 128
  height: 32
  brightness: 25
```

```bash
openmarquee doctor --config config.yaml --check-display
openmarquee show --config config.yaml --system pc --title Duelyst
openmarquee run --config config.yaml
```

The check connects, queries dimensions and disconnects. The device must report the configured size before OpenMarquee applies brightness or sends an image. `show` exits after uploading one frame. Stop `run` before using `show` with the same panel.

The driver transfers a PNG with temporary slot `0` and waits for the panel's window and final acknowledgments. `run` keeps the session open, checks the local connection state while idle, and reconnects with bounded backoff on failures. A reconnect sends the latest frame even when the bytes match the previous upload. [Upstream image command](https://github.com/lucagoc/pypixelcolor/blob/v0.5.0/src/pypixelcolor/commands/send_image.py), [Upstream transport](https://github.com/lucagoc/pypixelcolor/blob/v0.5.0/src/pypixelcolor/lib/transport/send_plan.py)

On the physical panel, verify orientation with a 128×32 image with distinct colors in the four corners and verify single-pixel spacing with a checkerboard. Check for image retention after disconnect and power cycling, then measure the delay from MiSTer game launch to the new marquee. For reconnect testing, power-cycle the sign while the game remains active and verify that the same marquee returns.

## ESP32-S3 path

The Pocket-Dongle-S3 firmware uses the ESP-IDF NimBLE GATT client to verify a configured 128×32 panel, upload PNGs with window and final acknowledgments, and replay the latest frame after reconnecting. It can run from either MiSTer Monitor or direct SSH and resolve artwork on the dongle. The [physical bench test](../progress.md#physical-bench-test) used direct SSH. [Firmware and hardware checklist](../../firmware/pocket-dongle-s3/README.md)
