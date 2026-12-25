# OpenMarquee progress

## M0 and M1

The Linux virtual prototype is implemented. `openmarquee doctor` checks the YAML configuration and local paths. `show` writes a single marquee, `render` fits an image to the configured canvas, and `run` polls a JSON file for changes. The daemon suppresses duplicate game identities and identical frames, preserves the current frame during source errors, and retries failed display writes. Newer events supersede pending renders. An upload already in progress finishes before another starts.

Local PNG and JPEG artwork can be resolved by convention or an explicit override. Missing or unreadable artwork falls back to the game title. The renderer trims transparent padding, preserves aspect ratio and writes exactly the configured RGB dimensions. The quickstart uses the CC0 Duelyst wordmark. [Quickstart](../README.md)

### Verification

- Linux with Python 3.14.10 from the designated `.headless` environment. Built the wheel and installed it with the locked dependencies into a fresh temporary package directory. Checked the installed console entry point, `doctor` and the offline example.
- `ruff check .` and `ruff format --check .` passed.
- `pytest` passed all 48 tests. Coverage includes a subprocess daemon run with malformed JSON, duplicate suppression, text fallback and idle blanking, plus simulated display failure, reconnect and latest-frame delivery.
- `mypy src/openmarquee` reported no issues in 17 source files.

Python 3.11 is the declared minimum. Runtime execution was verified on 3.14 only. CI and fresh-host deployment are pending. The prototype requires no runtime network access and uses local artwork directly. Project naming and the original-code license remain release decisions.

## M2 MiSTer sources

The daemon accepts `mister_ssh` and `mister_monitor` alongside `manual`. SSH reads stock MiSTer state over a persistent connection. Monitor reads its HTTP snapshot. Both produce the same game events and hold the previous frame during source failures. The optional `doctor --check-source` probe checks the selected integration. [Direct SSH](integrations/mister-ssh.md), [MiSTer Monitor](integrations/mister-monitor.md)

All 66 tests passed with the pinned dependencies on Linux and Python 3.14. Both sources produced the expected virtual PNG through the CLI. The tests exercise SSH session reuse and recovery against a simulated MiSTer filesystem, and Monitor polling and recovery against a local HTTP server.

### Live validation

On December 6, 2026, both sources passed on a MiSTer running kernel `6.18.38-MiSTer` with a September 20, 2026 MiSTer binary. The HTTP test used MiSTer Monitor v2.12.0. The SSH adapter first passed with Monitor absent.

- Both adapters detected the Galaga arcade MRA, the NES 240p Test Suite launched via MGL, and an NES ROM selected through the on-screen file picker. Equivalent states produced pixel-identical 128×32 PNGs.
- Moving the highlight in the NES file picker and canceling the selection preserved the previous frame. Repeated polls of the same game produced one update per transition.
- Terminating the SSH reader and pausing the Monitor server exercised both recovery paths. The daemons reconnected without rewriting the current frame, then both returned to idle when the MiSTer loaded its main menu.

Example times from sending a launch command to seeing the local PNG update, with both poll intervals set to 250 ms. These are individual observations that include core loading time.

| Transition | Direct SSH | MiSTer Monitor |
| --- | ---: | ---: |
| Galaga MRA | 2.13 s | 3.26 s |
| NES 240p Test Suite via MGL | 1.66 s | 1.87 s |
| Return to main menu | 1.31 s | 1.14 s |

M2 passed its live validation for the arcade and NES paths above. SNES and other launch flows still need device testing. M2 was committed separately as `f9ade1c`.

## M3 ScreenScraper and artwork cache

The optional ScreenScraper provider uses explicit game IDs or unique exact title matches for arcade, NES, and SNES. The persistent cache stores artwork and provenance, short-lived misses, and rendered frames. Local artwork remains the first choice. A cache hit can serve the marquee across process restarts even with remote lookup disabled. [ScreenScraper configuration](integrations/screenscraper.md)

All 82 tests passed with the pinned dependencies. Verification uses synthetic artwork and mocked API responses. A fresh CLI process with network access blocked can render a cached game, honor local overrides and display dimensions, and fall back to text for an uncached game. Live Linux tests resolved Little Samson and Galaga by title and Super Mario Bros. by configured ID. Offline replay produced identical frames.

## M4 iPixel Color display

The confirmed target is a 128×32 flexible iPixel Color panel. The Linux backend accepts a configured Bluetooth address, verifies the reported dimensions before uploading, and waits for the panel's transfer acknowledgments. The optional `discover` command scans for candidates and `doctor --check-display` queries the configured panel. The daemon keeps the BLE session open and replays the latest frame after connection loss. [iPixel Color setup](integrations/ipixel-color.md)

All 100 tests passed with the BLE extra available. The CLI tests exercise the pinned upstream driver against simulated BLE responses. They cover the connection probe, PNG transfer, failure when acknowledgments are missing, and rejection of a panel that reports the wrong dimensions. Coordinator tests cover reconnecting while the source stays quiet, including idle hold. Physical testing of the Linux driver is pending. Use `bash panel-test.sh` from the project root for a first check.

## Pocket-Dongle-S3 firmware

ESP-IDF v5.4.4 builds a diagnostics and standalone image for the N16R8. With empty settings it shows board checks on the LCD and lists BLE candidates over USB. After serial provisioning it can poll MiSTer Monitor or direct SSH, look up and cache ScreenScraper artwork, and send acknowledged 128×32 PNGs to an iPixel Color panel. [Firmware setup and bench checklist](../firmware/pocket-dongle-s3/README.md)

Host verification exercised both MiSTer wire formats against the Linux adapters, simulated ScreenScraper metadata and media responses, reopened the rendered cache from a fresh process, and checked iPixel framing and acknowledgment codes.

### Physical bench test

The Pocket-Dongle-S3 reported ESP32-S3 chip revision 2, 16 MiB flash and 8 MiB PSRAM. The default LCD and microSD pin maps worked. USB serial, SD write and readback, Wi-Fi and BLE discovery passed. The iPixel controller identified itself as `0x8C` (128×32).

| Test | Observed result |
| --- | --- |
| Launch Galaga (Midway, Set 1) on MiSTer using direct SSH for detection | The panel showed the title fallback, then displayed the full-color Galaga logo after the ScreenScraper firmware update. |
| Reboot the dongle with Galaga active | The LCD reported `ART: SD CACHE`. |
| Power-cycle only the panel with Galaga still active | The dongle reconnected automatically and the logo returned without relaunching the game. |
| Launch Warriors of Fate (Japan, `wofj`) using the Tenchi wo Kurau II MRA | The panel displayed the full-color Japanese logo after the firmware update in `27987d5`. |

For `wofj`, a host replay of the ScreenScraper response matched game `44111` and selected `wheel(jp)`. The 181,571-byte PNG took 8.95 seconds over a simulated slow connection. The old six-second limit interrupted the transfer. With the 30-second limit, the firmware rendered the logo and read it back from cache. The logo fills the frame vertically and occupies the center 48×32 pixels, leaving 40 black columns on each side to preserve its proportions.

A later physical test displayed the wide blue Captain Commando logo for the World 911202 set (`captcomm`). With cabinet marquees now preferred, host replays of both games selected the illustrated marquee on Linux and in the firmware. The visible artwork covered 126×32 pixels for Warriors of Fate and 105×32 for Captain Commando. Both replays read back the selected artwork offline. The Warriors of Fate cabinet marquee also passed the physical panel test.

For Street Fighter II' Champion Edition, the MRA title returned an empty ScreenScraper result. Restoring the catalog colon yielded a single match, game `37377`. Linux and firmware host replays selected and cached its 512×145 marquee for the World 920513 and 920803 sets.

Live Linux filename lookups matched `sf2ce.zip` and `sf2ceec.zip` to game 37377, `wofj.zip` to 44111 and `captcomm.zip` to 37358. The firmware host replay used the captured responses with renamed MRA files, selected the cabinet marquee in each case and read back the cached frame. Physical testing of the new set lookup is pending.

Physical testing of MiSTer Monitor on the dongle, the alternate GNPE pin map and end-to-end timing remains open.

### Direct USB game detection

The [MiSTer helper](../mister/OpenMarquee.sh) detected a physical Pocket-Dongle-S3 running firmware `8e7a136` on `/dev/ttyACM0`. The ESP32 reported `MISTER: PLAYING` and `SD cache` for Galaga (Midway, Set 1) and returned to `MISTER: MENU` when the game closed. Some transfers were rejected or went unacknowledged. With a fresh handshake and sample on retry, all 24 updates in a sustained test were acknowledged, five on the second attempt.

The ESP32-S3 emulator replayed MiSTer menu and Street Fighter II Champion Edition captures, loaded the marquee from microSD with Wi-Fi off and resumed after a USB timeout. Host tests compare USB and SSH detection and exercise the serial handshake, rejected frames and late acknowledgments through a pseudo-terminal. [USB setup](../firmware/pocket-dongle-s3/README.md#direct-mister-usb)

### Web setup

The [setup page](../firmware/pocket-dongle-s3/README.md#phone-setup) is embedded in the application. Chromium tests cover phone and desktop layouts with simulated networks and panels. A separate emulator build used local HTTP requests to check the page, rejected and accepted access codes, Wi-Fi scan, panel status, invalid settings and saving to NVS. A simulated upgrade loaded settings generated with the `8e7a136` configuration layout. The BOOT button, phone connection and panel test still need verification on a physical dongle.
