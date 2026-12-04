# OpenMarquee

OpenMarquee turns game changes into arcade marquee images. The Linux prototype watches a local game event file, resolves artwork or renders the title, and writes an RGB PNG. The virtual display defaults to 128×32.

![Duelyst marquee enlarged from a 128×32 virtual frame](docs/duelyst-marquee.png)

The preview uses Counterplay Games’ original Duelyst wordmark from the CC0 release. [Source artwork](https://github.com/open-duelyst/duelyst/blob/df697549cad25dae6f7a2a863989e2e380841a5b/app/original_resources/ui/brand_duelyst.png) · [CC0 1.0](https://github.com/open-duelyst/duelyst/blob/df697549cad25dae6f7a2a863989e2e380841a5b/LICENSE)

## First milestone

M0 and M1 deliver the installable CLI and an offline virtual display. The daemon skips duplicate games and identical frames, holds the last frame when the event file is missing or malformed, and retries failed display writes.

The installed CLI and 48 automated tests passed on Linux with Python 3.14. MiSTer detection is the next milestone. It requires live game and menu snapshots, and physical LED panel support remains pending. [Milestone progress](docs/progress.md) · [MiSTer Monitor source review](docs/integrations/mister-monitor.md)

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

## Configuration and artwork

`doctor`, `show`, and `run` look for `$XDG_CONFIG_HOME/openmarquee/config.yaml` or `~/.config/openmarquee/config.yaml`. When that file is absent they use defaults relative to the working directory. An explicit `--config` overrides that lookup, and paths in the YAML are relative to that file. Standalone `render` uses the built-in defaults unless given `--config`. See [config.example.yaml](config.example.yaml) for available settings.

- A playing event requires `system` and `title`. Optional fields include `rom_name`, `mra_name`, `rom_crc32`, `rom_sha1`, `region` and `external_id`. Idle and unknown events contain only `state`.
- Name artwork `artwork/<system>/<name>.png`, `.jpg` or `.jpeg`. The name comes from the MRA filename, ROM filename, or title, in that order. Filenames retain their original extension before the image extension. Keys use lowercase Unicode-normalized names and retain spaces. Reserved characters and non-ASCII bytes are percent-encoded. A region appends `~<region>`, as in `arcade/example.mra~jp.png`.
- Set `artwork.overrides` to a YAML mapping file to point a key at a different image. For example, `"arcade/example game": custom/alternate.png` refers to `artwork/custom/alternate.png`. Mapping entries must stay inside the configured artwork directory. Restart the daemon after editing the config or override map.
- PNG transparency is trimmed before scaling and composited onto the configured background. JPEG EXIF orientation is applied before fitting. Text uses Pillow's bundled font by default. Set `render.font_path` to a local TTF or OTF with the glyphs you need.

## Development

```bash
pip install -c constraints.txt -e '.[dev]'
ruff check .
ruff format --check .
python -m pytest
```

The suite uses synthetic images and local files. Runtime dependencies are Pillow (MIT-CMU) and PyYAML (MIT).
