import asyncio
import json
from collections.abc import AsyncGenerator
from functools import partial

import httpx

from ..models import GameEvent
from .mister import SourceError, game_event, poll_events, state_event, system_key

MAX_SNAPSHOT_BYTES = 64 * 1024


def parse_snapshot(data: bytes) -> GameEvent:
    try:
        snapshot = json.loads(data)
    except (ValueError, RecursionError) as error:
        raise SourceError("Monitor returned invalid JSON") from error
    if not isinstance(snapshot, dict) or type(snapshot.get("seq")) is not int:
        raise SourceError("Monitor returned an invalid snapshot")
    core = snapshot.get("core")
    title = snapshot.get("game")
    arcade = snapshot.get("is_arcade")
    path = snapshot.get("game_path", "")
    system = snapshot.get("game_system", "")
    if (
        not isinstance(core, str)
        or not isinstance(title, str)
        or type(arcade) is not bool
        or not isinstance(path, str)
        or not isinstance(system, str)
    ):
        raise SourceError("Monitor returned invalid game fields")
    if core.strip().casefold() == "menu":
        return state_event("unknown" if title.strip() else "idle")
    if not core.strip() or not title.strip():
        return state_event("unknown")
    key = "arcade" if arcade else system_key(system.strip() or core)
    raw = snapshot.get("core_raw")
    return game_event(
        key, title, path, arcade=arcade, set_name=raw.strip() if isinstance(raw, str) else ""
    )


class MonitorSource:
    def __init__(self, base_url: str, poll_interval: float, timeout: float) -> None:
        self.url = f"{base_url.rstrip('/')}/status/snapshot"
        self.poll_interval = poll_interval
        self.timeout = timeout

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.timeout, trust_env=False, headers={"Accept-Encoding": "identity"}
        )

    async def _poll(self, client: httpx.AsyncClient) -> GameEvent:
        try:
            async with asyncio.timeout(self.timeout), client.stream("GET", self.url) as response:
                response.raise_for_status()
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise SourceError("Monitor returned an unsupported content encoding")
                data = bytearray()
                async for chunk in response.aiter_raw():
                    if len(data) + len(chunk) > MAX_SNAPSHOT_BYTES:
                        raise SourceError("Monitor snapshot exceeds 64 KiB")
                    data.extend(chunk)
        except (TimeoutError, httpx.TimeoutException) as error:
            raise SourceError("Monitor request timed out") from error
        except httpx.HTTPStatusError as error:
            raise SourceError(f"Monitor returned HTTP {error.response.status_code}") from error
        except (httpx.RequestError, httpx.InvalidURL) as error:
            raise SourceError("could not reach the Monitor snapshot endpoint") from error
        return parse_snapshot(bytes(data))

    async def probe(self) -> GameEvent:
        async with self._client() as client:
            return await self._poll(client)

    async def events(self) -> AsyncGenerator[GameEvent, None]:
        async with self._client() as client:
            async for event in poll_events(
                "mister_monitor", partial(self._poll, client), self.poll_interval
            ):
                yield event
