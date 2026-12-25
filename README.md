# OpenMarquee

OpenMarquee turns game changes into arcade marquee images. Run it on Linux with a MiSTer or a local game event file. It finds artwork or renders the game title and sends the result to a virtual PNG display or an iPixel Color BLE panel. Both default to 128×32.

The Pocket-Dongle-S3 N16R8 can read MiSTer game changes over USB and drive an iPixel panel over Bluetooth. A small MiSTer script sends the game state. No MiSTer IP address, SSH login or Monitor server is needed. Cached artwork and title text work offline. [Build the firmware](firmware/pocket-dongle-s3/README.md#build-and-flash) · [Set up from your phone](firmware/pocket-dongle-s3/README.md#phone-setup) · [MiSTer USB helper](firmware/pocket-dongle-s3/README.md#direct-mister-usb)

![Duelyst marquee enlarged from a 128×32 virtual frame](docs/duelyst-marquee.png)

The preview uses Counterplay Games’ original Duelyst wordmark from the CC0 release. [Source artwork](https://github.com/open-duelyst/duelyst/blob/df697549cad25dae6f7a2a863989e2e380841a5b/app/original_resources/ui/brand_duelyst.png) · [CC0 1.0](https://github.com/open-duelyst/duelyst/blob/df697549cad25dae6f7a2a863989e2e380841a5b/LICENSE)

## First milestone

M0 and M1 deliver the installable CLI and an offline virtual display. The daemon skips duplicate games and identical frames, holds the last frame when the event file is missing or malformed, and retries failed display writes.

The virtual display and manual source were verified on Linux with Python 3.14. Both MiSTer sources passed live tests for arcade and NES launches, browsing, return to the menu, and connection recovery. On the Pocket-Dongle-S3, direct MiSTer SSH drove a physical 128×32 iPixel panel. The Galaga logo returned automatically after the panel was power-cycled. [Milestone progress](docs/progress.md)

## Offline quickstart

Run these commands from the repository root with a Python 3.11 or newer virtual environment active. Installation may download dependencies. The example runs offline after installation.

```bash
pip install -c constraints.txt -e .
cp config.example.yaml config.yaml
mkdir -p artwork/pc
cp examples/artwork/pc/duelyst.png artwork/pc/
openmarquee doctor --config config.yaml
openmarquee show --config config.yaml --system pc --title Duelyst
```

Open `preview.png` to see the panel-sized frame. This command enlarges each pixel for inspection.

```bash
openmarquee render --input artwork/pc/duelyst.png --output preview-large.png \
  --width 128 --height 32 --scale 6 --config config.yaml
```

## Watch game changes

Run `openmarquee run --config config.yaml` from one terminal. In another, publish the latest event by replacing the JSON file atomically in the same directory.

```bash
event_tmp=$(mktemp ./game-event.XXXXXX)
printf '%s\n' '{"state":"playing","system":"pc","title":"Duelyst"}' > "$event_tmp"
mv "$event_tmp" game-event.json
```

Repeat with a new title to generate a new frame. A title without local artwork produces a text marquee. `{"state":"idle"}` holds the previous frame by default. Set `idle.policy: blank` to display the background color on idle. An `unknown` state, a missing file, and a malformed event preserve the last frame. The daemon processes the latest snapshot at each poll and suppresses duplicate game identities. Stop it with Ctrl+C. The latest PNG stays on disk.

`show` writes one frame and exits. Stop `run` before using `show` with the same output path.

## Use a MiSTer as the game source

For the Linux app, replace the `source` block in `config.yaml` with one of the following. The same artwork lookup and display settings apply to either source.

**Direct SSH.** Enable `log_file_entry=1` in the active MiSTer INI. Set up and verify key-based SSH access, then use your SSH host name or config alias. The reader uses a single SSH session for each connected run. Live validation covered arcade MRA launches and NES ROM selections. SNES selection is available and pending live validation. [SSH setup and detection details](docs/integrations/mister-ssh.md)

```yaml
source:
  type: mister_ssh
  ssh_host: mister
```

**MiSTer Monitor.** If its server is running, point OpenMarquee at the Monitor base URL. OpenMarquee polls the server's current-game snapshot. [MiSTer Monitor setup and contract](docs/integrations/mister-monitor.md)

```yaml
source:
  type: mister_monitor
  base_url: http://mister:8081
```

```bash
openmarquee doctor --config config.yaml --check-source
openmarquee run --config config.yaml
```

Both sources default to a one-second `poll_interval` and a three-second `timeout`. An ambiguous state or connection loss holds the current frame. Set `idle.policy: blank` to blank the marquee when the MiSTer returns to its main menu.

## Use an iPixel Color panel

For a first test on a Linux computer with Bluetooth, power on the panel, close the phone app and run `bash panel-test.sh` from this checkout. Select your panel to check the dimensions and send a temporary 128×32 test pattern. The launcher needs Python 3.11+, pip and BlueZ. It downloads dependencies into `build/` on first use. You can run it without a configuration file, MiSTer or ScreenScraper account.

The Linux BLE backend targets the 128×32 iPixel Color panel and has passed simulated transport tests. Physical validation of the Linux driver is pending. Install the optional dependencies and scan for nearby candidates from Linux with BlueZ and a Bluetooth adapter. [Panel setup and compatibility](docs/integrations/ipixel-color.md)

```bash
pip install -c constraints.txt -e '.[ipixel]'
openmarquee discover
```

Set `display.type: ipixel` and `display.address` to your panel's address in `config.yaml`. Remove `display.output` when switching from a virtual display. `openmarquee doctor --config config.yaml --check-display` queries the panel dimensions. Use the same `show` and `run` commands to display artwork on the panel.

## Configuration and artwork

`doctor`, `show`, and `run` look for `$XDG_CONFIG_HOME/openmarquee/config.yaml` or `~/.config/openmarquee/config.yaml`. When that file is absent they use defaults relative to the working directory. An explicit `--config` overrides that lookup, and paths in the YAML are relative to that file. Standalone `render` uses the built-in defaults unless given `--config`. See [config.example.yaml](config.example.yaml) for available settings.

- A playing event requires `system` and `title`. Optional fields include `rom_name`, `mra_name`, `rom_crc32`, `rom_sha1`, `region` and `external_id`. Idle and unknown events contain only `state`.
- Name artwork `artwork/<system>/<name>.png`, `.jpg` or `.jpeg`. The name comes from the MRA filename, ROM filename, or title, in that order. Filenames retain their original extension before the image extension. Keys use lowercase Unicode-normalized names and retain spaces. Reserved characters and non-ASCII bytes are percent-encoded. A region appends `~<region>`, as in `arcade/example.mra~jp.png`.
- Set `artwork.overrides` to a YAML mapping file to point a key at a different image. For example, `"arcade/example game": custom/alternate.png` refers to `artwork/custom/alternate.png`. Mapping entries must stay inside the configured artwork directory. Restart the daemon after editing the config or override map.
- PNG transparency is trimmed before scaling and composited onto the configured background. JPEG EXIF orientation is applied before fitting. Text uses Pillow's bundled font by default. Set `render.font_path` to a local TTF or OTF with the glyphs you need.

## ScreenScraper and offline artwork

OpenMarquee looks for local artwork first, then a cached image for the game. For arcade games, OpenMarquee asks ScreenScraper for the MAME set (such as `sf2ce.zip`) before trying a title search. It prefers a cabinet marquee, then a wide logo, then a regional logo. NES and SNES prefer regional logos by default. Games without artwork fall back to title text. The cache is enabled by default and stores its database under `$XDG_CACHE_HOME/openmarquee` or `~/.cache/openmarquee`.

ScreenScraper lookup is opt-in. Set `artwork.screenscraper.enabled: true` and supply approved developer credentials through `OPENMARQUEE_SS_DEV_ID` and `OPENMARQUEE_SS_DEV_PASSWORD`. Set it to `false` to use local artwork and cached downloads offline. [ScreenScraper setup and matching rules](docs/integrations/screenscraper.md)

```bash
openmarquee cache stats --config config.yaml
openmarquee cache clear --scope frames --config config.yaml
```

The clear command also supports `assets`, `misses` and `all`. It operates on the OpenMarquee cache database.

## Development

```bash
pip install -c constraints.txt -e '.[dev]'
ruff check .
ruff format --check .
python -m pytest
```

The suite uses synthetic images, local files and simulated MiSTer sources. Install `.[dev,ipixel]` to include the BLE transport tests. Runtime dependencies are Pillow (MIT-CMU), PyYAML (MIT) and HTTPX (BSD-3-Clause). The iPixel Color backend adds pypixelcolor (MIT) and Bleak (MIT).
