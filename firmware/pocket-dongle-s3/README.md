# Pocket-Dongle-S3 N16R8

Use the [phone setup page](#phone-setup) to choose a panel and MiSTer source. With empty settings the dongle also runs diagnostics for the onboard LCD, microSD, USB and Bluetooth. Serial setup remains available.

## Build and flash

Use ESP-IDF **v5.4.4**, including its ESP32-S3 tools. Run these commands from this directory in an ESP-IDF shell. Component Manager fetches the versions recorded in `dependencies.lock`. [ESP-IDF setup](https://docs.espressif.com/projects/esp-idf/en/v5.4.4/esp32s3/get-started/linux-macos-setup.html)

```sh
idf.py build
idf.py -p /dev/ttyACM0 -b 115200 flash monitor
```

For an initial installation with a merged binary, flash it at offset `0x0`. This overwrites the settings partition. Use the `idf.py ... flash` command above for subsequent builds that should retain settings.

```sh
idf.py merge-bin -o build/pocket-dongle-s3-full.bin
python -m esptool --chip esp32s3 --port /dev/ttyACM0 --baud 115200 write_flash 0x0 build/pocket-dongle-s3-full.bin
```

Use `pocket-dongle-s3-gnpe-full.bin` in the flash command if you have the alternate GNPE LCD build. Both builds use the same initial SD map.

### Update an existing OpenMarquee installation

Close the serial monitor first. Both OpenMarquee N16R8 builds use the factory app partition at **0x10000** and store settings below it. To preserve Wi-Fi, SSH, panel and ScreenScraper settings, write only the application binary at that offset. Use the matching LCD profile. Do not erase the flash or use a merged `*-full.bin` for this procedure.

For the first web-enabled update on a standard GPIO 10–14 board, use a fresh build directory and SDK configuration. This picks up the larger HTTP header and socket limits. The SDK configuration is a build file on your computer. Your saved device settings remain on the dongle. Run from this directory in an ESP-IDF shell.

```sh
idf.py -B build/web -D SDKCONFIG="$PWD/build/web/sdkconfig" -p /dev/ttyACM0 -b 115200 app-flash
```

If you use custom pins, retain your existing hardware profile. In `idf.py menuconfig`, set `HTTPD_MAX_REQ_HDR_LEN` to 2048 and `LWIP_MAX_SOCKETS` to 16, then run `idf.py -p /dev/ttyACM0 -b 115200 app-flash`. For an already built application binary, use esptool directly.

```sh
esptool --chip esp32s3 --port /dev/ttyACM0 --baud 115200 write_flash 0x10000 build/openmarquee-pocket-dongle-s3.bin
esptool --chip esp32s3 --port /dev/ttyACM0 --baud 115200 verify_flash 0x10000 build/openmarquee-pocket-dongle-s3.bin
```

Replace `/dev/ttyACM0` with the dongle’s USB serial port. If it fails to enumerate, hold BOOT while plugging in or resetting the dongle. Open the monitor at 115200 and send each command followed by Enter.

## Phone setup

**Already configured** — Tap BOOT while the firmware is running. For one minute the LCD shows the local IP address and access code. On the same trusted Wi-Fi, open [openmarquee.local](http://openmarquee.local) or the address shown on the LCD. Enter the code. If your network isolates Wi-Fi clients, use the hotspot instead.

**New dongle or unavailable Wi-Fi** — The first boot opens a WPA2 hotspot. To reopen it, hold BOOT for five seconds while the dongle is running, then release it. The serial command `setup` also opens the hotspot.

1. Join **OpenMarquee-Setup** with the uppercase password on the LCD. Stay connected if your phone reports no internet.
2. Open [192.168.4.1](http://192.168.4.1) in a browser. Enter the same password as the LCD code.
3. Close the iPixel phone app. Choose **Scan Bluetooth**, select the LED panel, then choose **Test display**. The test temporarily takes over the panel and shows OPENMARQUEE.
4. Select a 2.4 GHz network if you want downloads or a network game source. USB is the default for new installations and still needs the [MiSTer helper](#direct-mister-usb). SSH and Monitor are available under **MiSTer connection**.
5. Under **ScreenScraper**, use the developer ID and standard password for new artwork. Blank saved credentials are preserved. Turning downloads off keeps the credentials and cached images.
6. Select **Save & reboot**. Rejoin your normal Wi-Fi after the hotspot closes. To see the current game, last frame, panel status and SD usage, tap BOOT again and open **Live status**.

The hotspot and local access window expire after 15 minutes. Codes change on reboot. The page is served locally over HTTP, so use the hotspot or a trusted network and keep port 80 private. The firmware does not return stored passwords, private keys or ScreenScraper credentials to the page. Settings are stored in unencrypted NVS.

## Board bring-up checklist

For a web setup bench test, open the hotspot and verify that a wrong code is rejected. Select the panel and test the display. After saving, tap BOOT, connect over your network, and check the live preview. Confirm that changing the game source leaves the saved Wi-Fi and artwork settings intact. To run the browser checks without hardware, use `python tests/portal.py` in an environment with Playwright and Chromium installed.

1. Insert a FAT32 microSD card and initially leave the marquee panel unplugged. The hotspot instructions take priority on the LCD for the first 15 minutes. Serial diagnostics are available immediately.
2. Send `status`. The console reports the chip revision, flash and PSRAM sizes, and configured pins. Check the dongle label or PCB revision separately. Confirm the LCD shows legible text and red, green, blue and white bars across the bottom. `LCD: DRAW PASS` reports the SPI write result. `USB: PASS` confirms the dongle has received a command.
3. Confirm `SD: PASS`. The firmware creates a temporary file, syncs it, checks every byte on readback, and removes it. Send `sd` in diagnostics mode to rerun the test.
4. Send `config {"wifi_ssid":"Your 2.4 GHz SSID","wifi_password":"Your password"}` followed by `reboot`. Use an empty password for an open network. Confirm `WIFI: PASS` and an assigned IP address on serial.
5. Send `scan` with a known advertising BLE device nearby. The LCD reports the candidate count and USB lists addresses, RSSI and advertised names when available.

| Interface | Default pin map | Alternate GNPE LCD map |
| --- | --- | --- |
| LCD SCLK / MOSI / CS / DC / RST | 10 / 11 / 12 / 13 / 14 | 1 / 3 / 4 / 2 / 5 |
| LCD backlight | 38, active high | 38, active high |
| SD CLK / MOSI / MISO / CS | 17 / 18 / 16 / 47 | Verify against the PCB |
| USB D− / D+ | 19 / 20, native USB Serial/JTAG | 19 / 20 |

The default LCD profile uses a 160×80 landscape window at column 1 and row 26, with BGR and inversion for the IPS panel. Some boards wire the backlight directly to power. Use **Pocket-Dongle-S3 hardware** in `idf.py menuconfig` to select the alternate LCD map or adjust the backlight, window, color order, and SD pins. For a hardwired backlight, set its GPIO to `-1`. The default profile passed the [physical bench test](../../docs/progress.md#physical-bench-test). The alternate GNPE map still needs hardware confirmation. [GPIO 10–14 board project](https://github.com/ouor/pocket-dongle-s3-0.96) · [GNPE LCD project](https://github.com/bcarroll/usbDisplay) · [GPIO 38 board configuration](https://github.com/ffrafat/t-dongle-lcd-esp32-s3)

## Serial setup

The console accepts one `config {JSON}` update per line. Each update merges with stored settings in flash NVS and applies on `reboot`. The firmware does not echo secrets or include them in `status`. The factory build uses unencrypted NVS. Use `clear` and then `reboot` to remove provisioned settings. Use `config {"source":"none"}` followed by `reboot` to return to diagnostics while keeping Wi-Fi setup.

Choose a source and enter the panel’s stable BLE address from the scan. Setting the first panel address without selecting a source defaults to USB. Existing SSH and Monitor selections are preserved.

### Direct MiSTer USB

Use a MiSTer USB **data** port. The helper reads MiSTer’s game state locally, so the dongle needs no MiSTer address, SSH account or Monitor server. Wi-Fi is optional for game detection, cached images and title text. New ScreenScraper downloads still need Wi-Fi and credentials.

1. Enable `log_file_entry=1` in the active MiSTer INI. Reload MiSTer if you changed the setting.
2. In the dongle’s serial monitor send the following commands, one per line. This keeps any configured panel, Wi-Fi and artwork settings. For a new panel include `"panel_address":"00:11:22:33:44:55"` in the same JSON object with your panel’s actual address.

   ```text
   config {"source":"usb"}
   reboot
   ```

3. Connect the dongle to MiSTer. Expect `MISTER: WAITING FOR USB` until the helper sends game state.
4. For a temporary test, run the following command from the repository root on your Linux computer. Replace `mister` with your SSH destination. This uses SSH only to run the helper for the test. It copies no files and leaves startup settings alone. Stop with Ctrl+C.

   ```sh
   ssh -t mister "bash -s -- --run <<'SCRIPT'
   $(cat mister/OpenMarquee.sh)
   SCRIPT"
   ```

   For local use without SSH, copy [OpenMarquee.sh](../../mister/OpenMarquee.sh) to `/media/fat/Scripts/` on the MiSTer SD card. Select **Scripts → OpenMarquee** once per boot. The script starts in the background and returns to the menu.
5. Look for `MISTER: MENU`, then launch a game and check for `MISTER: PLAYING`. USB uses the [same detection rules as SSH](../../docs/integrations/mister-ssh.md) for arcade MRA files and NES/SNES selections. Two matching samples about one second apart confirm a game. The panel holds the last frame while browsing and during outages. After six seconds without data the LCD returns to `MISTER: WAITING FOR USB`. The helper retries automatically.

The helper scans `/dev/ttyACM*` for Espressif USB Serial/JTAG (`303a:1001`) and waits for an OpenMarquee handshake before sending game data. For a one-shot check with the background helper stopped, use `bash OpenMarquee.sh --once` on MiSTer. You can append a specific port such as `/dev/ttyACM0`. Use `--run` for continuous foreground operation. To switch back to previously configured SSH, connect the dongle to the computer, send `config {"source":"ssh"}` and then `reboot`.

### MiSTer Monitor

```text
config {"source":"monitor","monitor_url":"http://192.0.2.10:8081","panel_address":"00:11:22:33:44:55"}
reboot
```

The dongle polls full `/status/snapshot` responses, including after Monitor restarts. Set up the MiSTer server and its game launch logging as described in the [MiSTer Monitor integration](../../docs/integrations/mister-monitor.md).

### Direct MiSTer SSH

Set `log_file_entry=1` in the active MiSTer INI and reload MiSTer. Use a host key you have already verified, such as the ECDSA or RSA public key obtained directly on your MiSTer. Convert that OpenSSH-format public key to the required 64-digit SHA-256 hex fingerprint.

```sh
awk 'NR == 1 {print $2}' verified-host-key.pub | base64 -d | sha256sum
```

Provision the MiSTer host, account, trusted fingerprint and its key type. Set `ssh_host_key_type` to `ecdsa` or `rsa` to select the key type. RSA selection uses RSA-SHA2. The default port is 22.

```text
config {"source":"ssh","ssh_host":"192.0.2.10","ssh_user":"root","ssh_host_key_type":"ecdsa","ssh_sha256":"REPLACE_WITH_64_HEX_DIGITS","ssh_password":"Your MiSTer password","panel_address":"00:11:22:33:44:55"}
reboot
```

For key authentication, provision an unencrypted RSA PEM private key in `ssh_key`, with newlines JSON-escaped as `\n`, and clear `ssh_password` with an empty string in the same command. Generate a dedicated key with `ssh-keygen -t rsa -b 3072 -m PEM -f openmarquee-mister` and add its public key to the MiSTer account. For authentication with this firmware leave the key’s passphrase empty. The bundled SSH backend supports RSA and ECDSA host keys. The dongle verifies the pinned key before authentication, runs the same fixed read-only command as Linux, and only accepts two matching snapshots. Direct SSH recognizes arcade MRA and NES/SNES selections. All three sources hold the previous panel frame during browsing, the menu and source outages. [Linux detection contract](../../docs/integrations/mister-ssh.md) · [ESP-IDF libssh2 port](https://components.espressif.com/components/skuodi/libssh2_esp)

### ScreenScraper

Once credentials are approved, provision them over the USB serial connection.

```text
config {"ss_devid":"Approved developer ID","ss_devpassword":"Approved developer password"}
reboot
```

Use the standard developer password in `ss_devpassword`. Optionally include `ss_user` and `ss_password` together. Live artwork needs a working network connection and clock sync for HTTPS. The device matches catalog titles within Arcade, NES or SNES and removes recognized region, revision, and arcade set tags from the search term. It requests the matched system’s advertised wheel or marquee at up to 512×256, trims transparent borders, and fits the PNG or baseline JPEG onto a black 128×32 frame. It saves the PNG with JSON attribution and a checksum under `/openmarquee` on microSD. The cache is checked first on later launches and after a reboot. While artwork is unavailable the panel displays the title using the firmware’s compact ASCII font. [ScreenScraper Web API](https://www.screenscraper.fr/webapi2.php)

For a new arcade game the dongle checks the MAME set from SSH `CORENAME` or Monitor `core_raw`. The serial log shows `ScreenScraper set HTTP 200` for a successful HTTP response. The dongle verifies the selected ZIP filename and arcade system before downloading media. Missing or mismatched sets fall back to the existing title search. Cached artwork remains keyed to the MRA. [API requirements and lookup order](../../docs/integrations/screenscraper.md)

Arcade games prefer cabinet marquees. Without a usable marquee, the dongle checks Japanese, US and World logos in that order. It selects the first logo at least three times as wide as it is tall after transparent borders are trimmed. Otherwise it uses the first available logo. NES and SNES still try regional logos first.

Leave the SD card in place when upgrading. The dongle displays a previously cached arcade logo immediately, then checks for a replacement when online. The serial console reports the selected media and game ID. New arcade cache files use the suffix `-v2`, so the older files remain available if an update fails. A cached cabinet marquee needs no upgrade.

If the panel stays on title text, send `status` over USB. In standalone mode the ScreenScraper line reports missing credentials, clock sync, search and download progress, or the last lookup result. A valid clock is required before the first request. A rejected login needs corrected settings and a reboot. Keep credentials and API URLs private.

Search and image logs include HTTP status, bytes read and elapsed time. HTTP 0 means the client did not receive a usable HTTP status. HTTP 200 can still be followed by a download error. The dongle allows 30 seconds for an image request, including connection setup, and limits the image to 1 MiB. It reports partial byte counts for troubleshooting and discards incomplete images. After a transfer error, leave the game running for at least a minute for an automatic retry.

## Standalone bench checks

- Start a game through each MiSTer source, browse or cancel another selection, and return to the menu. Confirm the LCD reports MiSTer state and the panel holds its last frame through transient snapshots.
- With an iPixel Color 128×32 panel connected, confirm the LCD reaches `PANEL: ACKNOWLEDGED`. Check image orientation and colors with a known image. Power-cycle the panel while the game is active and confirm that the current frame returns without relaunching the game.
- Fetch approved artwork once and confirm a PNG and its attribution JSON exist on microSD. Remove the ScreenScraper credentials or disconnect outbound internet while keeping MiSTer reachable, reboot the dongle and confirm the same game shows `ART: SD CACHE`. A game without cached artwork should show `ART: TITLE`.

The host checks compile the firmware’s snapshot parsing, artwork and iPixel packet code. They replay Monitor-format snapshots and SSH wire snapshots generated by running the shared command against a temporary fixture, simulate ScreenScraper and exercise PNG cache reuse across process restarts. Pass `--monitor-recording` or `--ssh-recording` to replay captured payloads. The host checks require Pillow, a C compiler, pkg-config, and libpng, zlib and OpenSSL development libraries. Run `idf.py build` first so the ESP-IDF components are available.

```sh
python tests/verify.py --idf-path "$IDF_PATH"
```
