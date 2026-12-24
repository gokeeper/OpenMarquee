import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

import yaml  # type: ignore[import-untyped]

from .models import DisplaySpec, IdlePolicy
from .renderer import RenderSettings


class ConfigError(ValueError):
    """Configuration could not be loaded or validated."""


@dataclass(frozen=True, slots=True)
class ManualSettings:
    event_file: Path
    poll_interval: float


@dataclass(frozen=True, slots=True)
class SSHSettings:
    ssh_host: str
    poll_interval: float
    timeout: float


@dataclass(frozen=True, slots=True)
class MonitorSettings:
    base_url: str
    poll_interval: float
    timeout: float


@dataclass(frozen=True, slots=True)
class ScreenScraperSettings:
    enabled: bool
    region_preferences: tuple[str, ...]
    media_priority: tuple[str, ...]
    game_ids: dict[str, int]
    arcade_media_priority: tuple[str, ...] | None = None

    def priority_for(self, system: str) -> tuple[str, ...]:
        if system != "arcade":
            return self.media_priority
        if self.arcade_media_priority is not None:
            return self.arcade_media_priority
        # Retain the configured media types and wheel order.
        return tuple(sorted(self.media_priority, key=lambda kind: kind != "marquee"))


@dataclass(frozen=True, slots=True)
class CacheSettings:
    enabled: bool
    directory: Path
    max_size_mb: int
    max_age_days: int
    negative_ttl_seconds: int


@dataclass(frozen=True, slots=True)
class IPixelSettings:
    address: str
    brightness: int | None


def panel_address(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", value
    ):
        raise ConfigError("display.address must be a Bluetooth MAC address")
    return value.upper()


@dataclass(frozen=True, slots=True)
class Config:
    path: Path | None
    source: ManualSettings | SSHSettings | MonitorSettings
    display: DisplaySpec
    output: Path | None
    artwork_directory: Path
    overrides: dict[str, Path]
    render: RenderSettings
    idle_policy: IdlePolicy
    screenscraper: ScreenScraperSettings
    cache: CacheSettings
    ipixel: IPixelSettings | None = None


def _mapping(value: object, name: str, fields: set[str] | None = None) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ConfigError(f"{name} must be a mapping with string keys")
    if fields is not None and (unknown := value.keys() - fields):
        raise ConfigError(f"unknown fields in {name}: {', '.join(sorted(unknown))}")
    return cast(dict[str, object], value)


def _yaml_file(path: Path) -> dict[str, object]:
    try:
        if not path.is_file():
            raise OSError("expected a regular file")
        with path.open(encoding="utf-8") as stream:
            data = yaml.safe_load(stream)
    except (UnicodeError, OSError) as error:
        raise ConfigError(f"cannot read {path}: {error}") from error
    except yaml.YAMLError as error:
        line = getattr(error, "problem_mark", None)
        location = f" on line {line.line + 1}" if line is not None else ""
        raise ConfigError(f"invalid YAML in {path}{location}") from error
    return {} if data is None else _mapping(data, str(path))


def _path(value: object, name: str, base: Path) -> Path:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ConfigError(f"{name} must be a nonempty path")
    try:
        return base / Path(value).expanduser()
    except RuntimeError as error:
        raise ConfigError(f"{name} refers to an unknown home directory") from error


def _load_overrides(path: Path) -> dict[str, Path]:
    overrides: dict[str, Path] = {}
    for key, value in _yaml_file(path).items():
        system, separator, name = key.partition("/")
        if not separator or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", system):
            raise ConfigError("artwork override keys must use the system/name convention")
        if not name or "/" in name or not isinstance(value, str) or "\x00" in value:
            raise ConfigError("artwork overrides must map system/name keys to relative image paths")
        image = Path(value)
        if (
            image.is_absolute()
            or ".." in image.parts
            or image.suffix.lower() not in {".png", ".jpg", ".jpeg"}
        ):
            raise ConfigError("artwork override paths must be PNG or JPEG files inside artwork")
        overrides[key] = image
    return overrides


def _seconds(value: object, field: str, maximum: float) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not 0.01 <= value <= maximum
    ):
        raise ConfigError(f"source.{field} must be between 0.01 and {maximum:g} seconds")
    return float(value)


def _monitor_url(value: object) -> str:
    message = "source.base_url must be an HTTP(S) URL without credentials, query or fragment"
    if not isinstance(value, str) or any(char.isspace() or ord(char) < 32 for char in value):
        raise ConfigError(message)
    try:
        url = urlsplit(value)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username is not None
            or "?" in value
            or "#" in value
            or "\\" in value
            or url.port == 0
        ):
            raise ConfigError(message)
    except ValueError:
        raise ConfigError(message) from None
    return value.rstrip("/")


def _source_settings(value: object, base: Path) -> ManualSettings | SSHSettings | MonitorSettings:
    source = _mapping(value, "source")
    kind = source.get("type", "manual")
    fields = {"type", "poll_interval"}
    interval = _seconds(source.get("poll_interval", 1.0), "poll_interval", 3600)
    if kind == "manual":
        _mapping(source, "source", fields | {"event_file"})
        event = _path(source.get("event_file", "./game-event.json"), "source.event_file", base)
        return ManualSettings(event, interval)
    if kind == "mister_ssh":
        _mapping(source, "source", fields | {"ssh_host", "timeout"})
        host = source.get("ssh_host")
        if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,252}", host):
            raise ConfigError("source.ssh_host must be an SSH host name or config alias")
        return SSHSettings(host, interval, _seconds(source.get("timeout", 3.0), "timeout", 60))
    if kind == "mister_monitor":
        _mapping(source, "source", fields | {"base_url", "timeout"})
        url = _monitor_url(source.get("base_url"))
        return MonitorSettings(url, interval, _seconds(source.get("timeout", 3.0), "timeout", 60))
    raise ConfigError("source.type must be manual, mister_ssh, or mister_monitor")


def _enabled(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{field} must be true or false")
    return value


def _positive_integer(value: object, field: str, max_value: int) -> int:
    if type(value) is not int or not 1 <= value <= max_value:
        raise ConfigError(f"{field} must be an integer from 1 to {max_value}")
    return value


def _priority(value: object, field: str, pattern: str) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(item, str) or not re.fullmatch(pattern, item) for item in value)
    ):
        raise ConfigError(f"{field} contains an invalid preference")
    return tuple(dict.fromkeys(value))


def _screenscraper_settings(artwork: dict[str, object]) -> ScreenScraperSettings:
    settings = _mapping(
        artwork.get("screenscraper", {}),
        "artwork.screenscraper",
        {"enabled", "region_preferences", "game_ids"},
    )
    ids = _mapping(settings.get("game_ids", {}), "artwork.screenscraper.game_ids")
    game_ids = {
        key: _positive_integer(value, "artwork.screenscraper.game_ids value", 2**31 - 1)
        for key, value in ids.items()
    }
    if any(not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}/[^/]+", key) for key in game_ids):
        raise ConfigError("artwork.screenscraper.game_ids keys must use the system/name convention")
    return ScreenScraperSettings(
        _enabled(settings.get("enabled", False), "artwork.screenscraper.enabled"),
        _priority(
            settings.get("region_preferences", ["jp", "us", "wor"]),
            "artwork.screenscraper.region_preferences",
            r"[a-z0-9]{2,8}",
        ),
        _priority(
            artwork.get("media_priority", ["wheel", "marquee"]),
            "artwork.media_priority",
            r"wheel|wheel-hd|marquee",
        ),
        game_ids,
        _priority(
            artwork["arcade_media_priority"],
            "artwork.arcade_media_priority",
            r"wheel|wheel-hd|marquee",
        )
        if "arcade_media_priority" in artwork
        else None,
    )


def _cache_settings(value: object, base: Path) -> CacheSettings:
    settings = _mapping(
        value,
        "cache",
        {"enabled", "directory", "max_size_mb", "max_age_days", "negative_ttl_seconds"},
    )
    xdg = Path(os.environ.get("XDG_CACHE_HOME") or "~/.cache").expanduser()
    if not xdg.is_absolute():
        xdg = Path.home() / ".cache"
    return CacheSettings(
        _enabled(settings.get("enabled", True), "cache.enabled"),
        _path(settings.get("directory", str(xdg / "openmarquee")), "cache.directory", base),
        _positive_integer(settings.get("max_size_mb", 512), "cache.max_size_mb", 16_384),
        _positive_integer(settings.get("max_age_days", 30), "cache.max_age_days", 3650),
        _positive_integer(
            settings.get("negative_ttl_seconds", 600), "cache.negative_ttl_seconds", 86400
        ),
    )


def load_config(path: Path | None = None) -> Config:
    if path is None:
        xdg = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser()
        if not xdg.is_absolute():
            xdg = Path.home() / ".config"
        default_path = xdg / "openmarquee" / "config.yaml"
        if default_path.exists() or default_path.is_symlink():
            path = default_path
    path = path.expanduser().absolute() if path is not None else None
    base = path.parent if path else Path.cwd()
    data = _mapping(
        _yaml_file(path) if path else {},
        "config",
        {"source", "display", "artwork", "render", "idle", "cache"},
    )
    source = _source_settings(data.get("source", {}), base)
    display = _mapping(data.get("display", {}), "display")
    display_fields = {"type", "width", "height"}
    output = None
    ipixel = None
    match display.get("type", "virtual"):
        case "virtual":
            _mapping(display, "display", display_fields | {"output"})
            output = _path(display.get("output", "./preview.png"), "display.output", base)
        case "ipixel":
            _mapping(display, "display", display_fields | {"address", "brightness"})
            address = panel_address(display.get("address"))
            brightness = display.get("brightness")
            if brightness is not None and (
                type(brightness) is not int or not 0 <= brightness <= 100
            ):
                raise ConfigError("display.brightness must be an integer from 0 to 100")
            ipixel = IPixelSettings(address, brightness)
        case _:
            raise ConfigError("display.type must be virtual or ipixel")
    artwork = _mapping(
        data.get("artwork", {}),
        "artwork",
        {
            "local_directory",
            "overrides",
            "screenscraper",
            "media_priority",
            "arcade_media_priority",
        },
    )
    render = _mapping(
        data.get("render", {}), "render", {"margin", "background", "fit", "font_path"}
    )
    idle = _mapping(data.get("idle", {}), "idle", {"policy"})
    if render.get("fit", "contain") != "contain":
        raise ConfigError("render.fit must be contain")
    policy = idle.get("policy", "hold")
    if policy not in ("hold", "blank"):
        raise ConfigError("idle.policy must be hold or blank")

    width, height = display.get("width", 128), display.get("height", 32)
    if type(width) is not int:
        raise ConfigError("display.width must be an integer")
    if type(height) is not int:
        raise ConfigError("display.height must be an integer")
    try:
        spec = DisplaySpec(width, height)
    except ValueError as error:
        raise ConfigError(f"display.{error}") from error
    margin = render.get("margin", 0)
    if type(margin) is not int or not 0 <= margin * 2 < min(spec.width, spec.height):
        raise ConfigError("render.margin must leave at least one pixel on each axis")
    background = render.get("background", "#000000")
    if not isinstance(background, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", background):
        raise ConfigError("render.background must be a quoted '#RRGGBB' color")
    red, green, blue = bytes.fromhex(background[1:])
    font = _path(render["font_path"], "render.font_path", base) if "font_path" in render else None
    directory = _path(artwork.get("local_directory", "./artwork"), "artwork.local_directory", base)
    override_file = (
        _path(artwork["overrides"], "artwork.overrides", base) if "overrides" in artwork else None
    )
    event_file = source.event_file if isinstance(source, ManualSettings) else None
    try:
        if output is not None and any(
            input_path is not None and output.resolve() == input_path.resolve()
            for input_path in (event_file, path, font, override_file)
        ):
            raise ConfigError("display.output must differ from the configuration and input files")
    except (OSError, RuntimeError) as error:
        raise ConfigError("unable to resolve configured file paths") from error
    return Config(
        path,
        source,
        spec,
        output,
        directory,
        _load_overrides(override_file) if override_file else {},
        RenderSettings(margin, (red, green, blue), font),
        cast(IdlePolicy, policy),
        _screenscraper_settings(artwork),
        _cache_settings(data.get("cache", {}), base),
        ipixel,
    )
