import argparse
import asyncio
import json
import logging
import os
import signal
import sys
from collections.abc import AsyncIterable, AsyncIterator, Sequence
from contextlib import aclosing
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from .artwork.local import LocalArtwork
from .config import Config, ConfigError, ManualSettings, MonitorSettings, SSHSettings, load_config
from .coordinator import Coordinator
from .displays.virtual import VirtualDisplay
from .image_io import read_image_file, write_png
from .models import IDENTITY_FIELDS, MAX_DIMENSION, DisplaySpec, GameEvent, GameIdentity
from .renderer import Renderer, RenderSettings
from .sources.base import GameSource
from .sources.manual import ManualSource
from .sources.mister_monitor import MonitorSource
from .sources.mister_ssh import SSHSource


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(
            {
                "time": datetime.fromtimestamp(record.created, UTC).isoformat(
                    timespec="milliseconds"
                ),
                "level": record.levelname,
                "logger": record.name,
                "event": record.getMessage(),
                **getattr(record, "details", {}),
            }
        )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="openmarquee", description="Render an arcade marquee")
    commands = parser.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="validate configuration and local paths")
    doctor.add_argument("--check-source", action="store_true", help="probe the configured MiSTer")
    render = commands.add_parser("render", help="fit a PNG or JPEG onto an RGB canvas")
    show = commands.add_parser("show", help="display one manual game")
    run = commands.add_parser("run", help="watch the configured game source")
    for command in (doctor, render, show, run):
        command.add_argument("--config", type=Path, help="configuration YAML file")
    render.add_argument("--input", type=Path, required=True)
    render.add_argument("--output", type=Path, required=True)
    render.add_argument("--width", type=int)
    render.add_argument("--height", type=int)
    render.add_argument(
        "--scale", type=int, default=1, help="integer nearest-neighbor preview scale"
    )
    for field in IDENTITY_FIELDS:
        show.add_argument(f"--{field.replace('_', '-')}", required=field in {"system", "title"})
    return parser


def _check_directory(path: Path, access: int, field: str) -> None:
    original = path
    while not path.exists() and not path.is_symlink() and path.parent != path:
        path = path.parent
    if not path.is_dir() or not os.access(path, access | os.X_OK):
        raise ConfigError(f"{field} directory is inaccessible: {original}")


def _make_source(
    settings: ManualSettings | SSHSettings | MonitorSettings,
) -> ManualSource | SSHSource | MonitorSource:
    if isinstance(settings, SSHSettings):
        return SSHSource(settings.ssh_host, settings.poll_interval, settings.timeout)
    if isinstance(settings, MonitorSettings):
        return MonitorSource(settings.base_url, settings.poll_interval, settings.timeout)
    return ManualSource(settings.event_file, settings.poll_interval)


def _doctor(config: Config, check_source: bool) -> None:
    Renderer(config.display, config.render)
    _check_directory(config.output.parent, os.W_OK, "display.output")
    _check_directory(config.artwork_directory, os.R_OK, "artwork.local_directory")
    if config.output.exists() and not config.output.is_file():
        raise ConfigError("display.output must be a regular file")
    print(f"Configuration {config.path or '(defaults)'}")
    if isinstance(config.source, ManualSettings):
        event = config.source.event_file
        _check_directory(event.parent, os.R_OK, "source.event_file")
        if (event.exists() or event.is_symlink()) and (
            not event.is_file() or not os.access(event, os.R_OK)
        ):
            raise ConfigError("source.event_file must be a readable regular file")
        print(f"Manual source {event}" + ("" if event.exists() else " (waiting for first event)"))
    else:
        source = _make_source(config.source)
        if isinstance(source, SSHSource):
            print(f"MiSTer SSH source {source.host}")
        else:
            print("MiSTer Monitor source")
        if check_source and isinstance(source, (SSHSource, MonitorSource)):
            event_status = asyncio.run(source.probe())
            print(f"Source reachable, game state {event_status.state}")
    print(f"Virtual display {config.display.width}x{config.display.height} RGB at {config.output}")
    print(f"Local artwork {config.artwork_directory}")


def _render(args: argparse.Namespace) -> None:
    if args.config is not None:
        config = load_config(args.config)
        defaults, settings = config.display, config.render
    else:
        defaults, settings = DisplaySpec(), RenderSettings()
    spec = DisplaySpec(
        defaults.width if args.width is None else args.width,
        defaults.height if args.height is None else args.height,
    )
    if not 1 <= args.scale <= 32 or max(spec.width, spec.height) * args.scale > MAX_DIMENSION * 2:
        raise ValueError("preview scale must be 1 to 32 and neither axis may exceed 4096 pixels")
    frame = Renderer(spec, settings).image(read_image_file(args.input))
    if args.scale != 1:
        frame = frame.resize(
            (spec.width * args.scale, spec.height * args.scale), Image.Resampling.NEAREST
        )
    write_png(frame, args.output)
    print(f"Wrote {frame.width}x{frame.height} PNG to {args.output}")


async def _one_game(game: GameIdentity) -> AsyncIterator[GameEvent]:
    yield GameEvent("playing", game, datetime.now(UTC))


async def _run(config: Config, events: AsyncIterable[GameEvent]) -> None:
    coordinator = Coordinator(
        LocalArtwork(config.artwork_directory, config.overrides),
        Renderer(config.display, config.render),
        VirtualDisplay(config.display, config.output),
        config.idle_policy,
    )
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    terminating = False

    def terminate() -> None:
        nonlocal terminating
        terminating = True
        if task is not None:
            task.cancel()

    loop.add_signal_handler(signal.SIGTERM, terminate)
    try:
        await coordinator.run(events)
    except asyncio.CancelledError:
        if not terminating:
            raise
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


async def _run_source(config: Config, source: GameSource) -> None:
    async with aclosing(source.events()) as events:
        await _run(config, events)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        if args.command == "render":
            _render(args)
            return 0
        config = load_config(args.config)
        if args.command == "doctor":
            _doctor(config, args.check_source)
        elif args.command == "show":
            identity = {field: getattr(args, field) for field in IDENTITY_FIELDS}
            game = GameIdentity("manual", **identity)
            asyncio.run(_run(config, _one_game(game)))
            print(f"Wrote {game.title} marquee to {config.output}")
        else:
            asyncio.run(_run_source(config, _make_source(config.source)))
    except (OSError, ValueError) as error:
        print(f"openmarquee: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
