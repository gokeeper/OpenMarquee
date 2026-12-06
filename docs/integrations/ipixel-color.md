# iPixel Color over Bluetooth LE

| Panel | Dimensions | Driver | Verification |
| --- | --- | --- | --- |
| Flexible iPixel Color panel | 128×32 | pypixelcolor 0.5.0 on Linux and BlueZ | Simulated BLE transport passed. Physical panel, firmware, and latency pending. |

Install from the repository root in the OpenMarquee virtual environment. Enable Bluetooth on the Linux host and close the phone app before connecting from Linux.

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

The Pocket-Dongle-S3 firmware uses the ESP-IDF NimBLE GATT client to verify a configured 128×32 panel, upload PNGs with window and final acknowledgments, and replay the latest frame after reconnecting. It can run from either MiSTer Monitor or direct SSH and resolve artwork on the dongle. Physical panel verification is pending. [Firmware and hardware checklist](../../firmware/pocket-dongle-s3/README.md)
