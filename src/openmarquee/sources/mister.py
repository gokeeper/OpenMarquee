import asyncio
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from pathlib import PurePosixPath

from ..models import GameEvent, GameIdentity, GameState, mame_filename

log = logging.getLogger(__name__)

SYSTEM_ALIASES = {
    "gameboy": "gb",
    "game boy": "gb",
    "nintendo game boy": "gb",
    "gameboy color": "gbc",
    "game boy color": "gbc",
    "nintendo game boy color": "gbc",
    "megadrive": "genesis",
    "mega drive": "genesis",
    "sega genesis/mega drive": "genesis",
    "nintendo nes/famicom": "nes",
    "nintendo entertainment system": "nes",
    "super nintendo/super famicom": "snes",
    "super nintendo entertainment system": "snes",
}


class SourceError(OSError):
    """MiSTer state could not be read or interpreted."""


def state_event(state: GameState) -> GameEvent:
    return GameEvent(state, None, datetime.now(UTC))


def system_key(name: str) -> str:
    name = name.casefold().strip()
    return SYSTEM_ALIASES.get(name) or re.sub(r"[^a-z0-9]+", "-", name).strip("-")[:64]


def game_event(
    system: str, title: str, path: str = "", *, arcade: bool = False, set_name: str = ""
) -> GameEvent:
    filename = PurePosixPath(path).name
    mra = filename if arcade and filename.lower().endswith(".mra") else None
    rom = mame_filename(set_name) if mra else None
    if not arcade:
        rom = filename or None
    try:
        game = GameIdentity("mister", system, title, rom_name=rom, mra_name=mra)
    except ValueError as error:
        raise SourceError("MiSTer reported an invalid game identity") from error
    return GameEvent("playing", game, datetime.now(UTC))


async def poll_events(
    source: str, poll: Callable[[], Awaitable[GameEvent]], interval: float
) -> AsyncIterator[GameEvent]:
    previous: tuple[str, str | None] | None = None
    failures = 0
    while True:
        try:
            event = await poll()
        except (SourceError, TimeoutError) as error:
            if failures == 0:
                log.warning(
                    "source_unavailable",
                    extra={"details": {"source": source, "reason": str(error) or "timeout"}},
                )
            failures += 1
            event = state_event("unknown")
        else:
            if failures:
                log.info("source_recovered", extra={"details": {"source": source}})
            failures = 0

        key = (event.state, event.game.key if event.game else None)
        if key != previous:
            previous = key
            yield event
        delay = (
            interval if not failures else max(interval, min(30.0, interval * 2 ** min(failures, 5)))
        )
        await asyncio.sleep(delay)
