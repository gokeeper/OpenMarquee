import asyncio
import json
import logging
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from ..models import IDENTITY_FIELDS, GameEvent, GameIdentity, GameState

MAX_EVENT_BYTES = 16 * 1024
log = logging.getLogger(__name__)


def parse_event(data: bytes) -> GameEvent:
    try:
        payload = json.loads(data)
    except (ValueError, RecursionError) as error:
        raise ValueError("event file must contain a JSON object") from error
    if not isinstance(payload, dict):
        raise ValueError("event file must contain a JSON object")
    state = payload.pop("state", None)
    if state not in ("playing", "idle", "unknown"):
        raise ValueError("event state must be playing, idle, or unknown")
    game = None
    if state == "playing":
        if payload.keys() - set(IDENTITY_FIELDS):
            raise ValueError("playing event contains unknown fields")
        if not {"system", "title"} <= payload.keys():
            raise ValueError("playing event requires system and title")
        game = GameIdentity(source="manual", **payload)
    elif payload:
        raise ValueError("idle and unknown events cannot contain game fields")
    return GameEvent(cast(GameState, state), game, datetime.now(UTC))


class ManualSource:
    def __init__(self, path: Path, poll_interval: float) -> None:
        self.path = path
        self.poll_interval = poll_interval

    def _read(self) -> bytes:
        if not self.path.is_file():
            raise OSError("event file is missing or is not a regular file")
        with self.path.open("rb") as stream:
            data = stream.read(MAX_EVENT_BYTES + 1)
        if len(data) > MAX_EVENT_BYTES:
            raise ValueError("event file exceeds 16 KiB")
        return data

    async def events(self) -> AsyncGenerator[GameEvent, None]:
        last_data: bytes | None = None
        last_error: str | None = None
        while True:
            try:
                data = await asyncio.to_thread(self._read)
                event = parse_event(data) if data != last_data or last_error is not None else None
            except (OSError, ValueError) as error:
                last_data = None
                message = str(error) if isinstance(error, ValueError) else type(error).__name__
                if message != last_error:
                    log.warning("source_unavailable", extra={"details": {"reason": message}})
                    last_error = message
                    yield GameEvent("unknown", None, datetime.now(UTC))
            else:
                if last_error is not None:
                    log.info("source_recovered")
                last_error = None
                last_data = data
                if event is not None:
                    yield event
            await asyncio.sleep(self.poll_interval)
