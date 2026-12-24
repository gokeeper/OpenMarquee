import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import quote

MAX_DIMENSION = 2048
IDENTITY_FIELDS = (
    "system",
    "title",
    "rom_name",
    "rom_crc32",
    "rom_sha1",
    "mra_name",
    "region",
    "external_id",
)
GameState = Literal["playing", "idle", "unknown"]
IdlePolicy = Literal["hold", "blank"]


def mame_filename(set_name: str) -> str | None:
    """Turn an arcade set identifier into a ZIP basename, never a path."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", set_name):
        return None
    if set_name.lower() in {"menu", "arcade", "unknown"}:
        return None
    return set_name.lower() + ".zip"


def _normalized_name(value: str) -> str:
    return unicodedata.normalize("NFC", value.casefold())


def _component(value: str) -> str:
    return quote(_normalized_name(value), safe=" ").replace("~", "%7E")


@dataclass(frozen=True, slots=True)
class GameIdentity:
    source: str
    system: str
    title: str
    rom_name: str | None = None
    rom_crc32: str | None = None
    rom_sha1: str | None = None
    mra_name: str | None = None
    region: str | None = None
    external_id: str | None = None

    def __post_init__(self) -> None:
        for field in ("source", *IDENTITY_FIELDS):
            value = getattr(self, field)
            if value is None and field not in {"source", "system", "title"}:
                continue
            if not isinstance(value, str):
                raise ValueError(f"{field} must be a nonempty string")
            value = unicodedata.normalize("NFC", value.strip())
            if field == "title":
                value = " ".join(value.split())
            if (
                not value
                or len(value) > 256
                or any(unicodedata.category(char) in {"Cc", "Cs"} for char in value)
            ):
                raise ValueError(f"{field} must contain 1 to 256 characters without controls")
            if field in {"source", "system"}:
                value = value.lower()
                if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value):
                    raise ValueError(f"{field} must be a namespace such as 'arcade'")
            if field in {"rom_sha1", "rom_crc32"}:
                length = 40 if field == "rom_sha1" else 8
                if len(value) != length or not re.fullmatch(r"[a-fA-F0-9]+", value):
                    raise ValueError(f"{field} must contain {length} hexadecimal digits")
                value = value.lower()
            object.__setattr__(self, field, value)

    @property
    def key(self) -> str:
        for field in ("rom_sha1", "rom_crc32", "external_id", "mra_name", "rom_name", "title"):
            value = getattr(self, field)
            if value is not None:
                break
        # Keep MRA variants distinct even when they launch the same ROM.
        payload = (
            self.source,
            self.system,
            field,
            value if field == "external_id" else _normalized_name(value),
            _normalized_name(self.region or ""),
            _normalized_name(self.mra_name or ""),
        )
        return hashlib.sha256(json.dumps(payload).encode("ascii")).hexdigest()

    @property
    def artwork_key(self) -> str:
        name = _component(self.mra_name or self.rom_name or self.title)
        if self.region:
            name = f"{name}~{_component(self.region)}"
        # Leave room for the extension on filesystems with 255-byte components.
        if len(name) > 240:
            name = f"{name[:175]}~{hashlib.sha256(name.encode('ascii')).hexdigest()}"
        return f"{self.system}/{name}"


@dataclass(frozen=True, slots=True)
class GameEvent:
    state: GameState
    game: GameIdentity | None
    observed_at: datetime

    def __post_init__(self) -> None:
        if self.state not in ("playing", "idle", "unknown"):
            raise ValueError("state must be playing, idle, or unknown")
        if (self.state == "playing") != (self.game is not None):
            raise ValueError("only playing events must contain a game")
        if self.observed_at.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware")
        object.__setattr__(self, "observed_at", self.observed_at.astimezone(UTC))


@dataclass(frozen=True, slots=True)
class DisplaySpec:
    width: int = 128
    height: int = 32
    color_mode: Literal["RGB"] = "RGB"

    def __post_init__(self) -> None:
        for dimension in ("width", "height"):
            value = getattr(self, dimension)
            if type(value) is not int or not 1 <= value <= MAX_DIMENSION:
                raise ValueError(f"{dimension} must be an integer from 1 to {MAX_DIMENSION}")
        if self.color_mode != "RGB":
            raise ValueError("display color mode must be RGB")
