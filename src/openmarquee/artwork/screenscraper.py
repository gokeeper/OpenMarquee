import asyncio
import hashlib
import json
import logging
import os
import unicodedata
from collections import deque
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from time import monotonic
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from ..image_io import MAX_IMAGE_BYTES, ImageInputError, decode_artwork
from ..models import GameIdentity
from .base import ArtworkResult

API_ROOT = "https://api.screenscraper.fr/api2/"
SYSTEM_IDS = {"arcade": 75, "nes": 3, "snes": 4}
MAX_JSON_BYTES = 2 * 1024 * 1024
REQUEST_TIMEOUT = 5.0
log = logging.getLogger(__name__)


class LookupUnavailable(Exception):
    """A temporary or configuration failure that must not be cached as a miss."""


def credentials() -> dict[str, str] | None:
    dev_id = os.environ.get("OPENMARQUEE_SS_DEV_ID")
    dev_password = os.environ.get("OPENMARQUEE_SS_DEV_PASSWORD")
    user = os.environ.get("OPENMARQUEE_SS_USER")
    password = os.environ.get("OPENMARQUEE_SS_PASSWORD")
    if not dev_id or not dev_password or bool(user) != bool(password):
        return None
    result = {"devid": dev_id, "devpassword": dev_password, "softname": "OpenMarquee"}
    if user and password:
        result.update(ssid=user, sspassword=password)
    return result


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise LookupUnavailable("invalid_response")
    return value


def _number(value: object) -> int | None:
    if type(value) is int and 0 <= value <= 2**31 - 1:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 10:
        number = int(value)
        if number <= 2**31 - 1:
            return number
    return None


def _required_id(value: object) -> int:
    if not (number := _number(value)):
        raise LookupUnavailable("invalid_response")
    return number


def _title(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value.casefold()).split())


def _names(value: object) -> list[str]:
    if isinstance(value, list):
        names = [_object(item).get("text") for item in value]
    else:
        names = list(_object(value).values())
    if not all(isinstance(name, str) for name in names):
        raise LookupUnavailable("invalid_response")
    return [name for name in names if isinstance(name, str)]


def _exact_match(value: object, title: str, system_id: int) -> dict[str, object] | None:
    if not isinstance(value, list):
        raise LookupUnavailable("invalid_response")
    matches: dict[int, dict[str, object]] = {}
    for candidate in value:
        game = _object(candidate)
        if _required_id(_object(game.get("systeme")).get("id")) != system_id:
            continue
        if any(_title(name) == title for name in _names(game.get("noms"))):
            matches[_required_id(game.get("id"))] = game
    if len(matches) > 1:
        log.info("screenscraper_ambiguous_match")
    return next(iter(matches.values())) if len(matches) == 1 else None


def _media(
    value: object, regions: tuple[str, ...], priority: tuple[str, ...]
) -> list[tuple[str, str | None]]:
    available: set[tuple[object, object]] = set()
    if isinstance(value, list):
        for item in value:
            record = _object(item)
            kind = record.get("type")
            region = record.get("region")
            if isinstance(kind, str) and (region is None or isinstance(region, str)):
                available.add((kind, None if kind == "marquee" else region))
    elif isinstance(value, dict):
        if value.get("media_marquee"):
            available.add(("marquee", None))
        wheels = value.get("media_wheels", {})
        if isinstance(wheels, dict):
            available.update(
                ("wheel", region) for region in regions if wheels.get(f"media_wheel_{region}")
            )
    else:
        raise LookupUnavailable("invalid_response")
    return [
        (kind, region)
        for kind in priority
        for region in ((None,) if kind == "marquee" else regions)
        if (kind, region) in available
    ]


def _retry_after(value: str | None) -> float:
    if value is None:
        return 60.0
    if value.isascii() and value.isdecimal() and len(value) <= 12:
        return max(1.0, float(value))
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is not None:
            return max(1.0, (date - datetime.now(UTC)).total_seconds())
    except (OverflowError, ValueError):
        pass
    return 60.0


def _until_quota_reset() -> float:
    try:
        zone = ZoneInfo("Europe/Paris")
    except ZoneInfoNotFoundError:
        return 86_400.0
    now = datetime.now(zone)
    tomorrow = now.date() + timedelta(days=1)
    reset = datetime.combine(tomorrow, datetime.min.time(), zone)
    return reset.timestamp() - now.timestamp() + 60


class ScreenScraper:
    def __init__(self, client: httpx.AsyncClient, auth: dict[str, str]) -> None:
        self._client = client
        self._auth = auth
        self._lock = asyncio.Lock()
        self._blocked_until = 0.0
        self._requests: deque[float] = deque()
        self._requests_per_minute = 30
        self._remaining_daily: int | None = None
        self._remaining_misses: int | None = None

    def _observe_quota(self, user: object) -> None:
        if not isinstance(user, dict):
            return
        if per_minute := _number(user.get("maxrequestsperdmin")):
            self._requests_per_minute = per_minute
        maximum = _number(user.get("maxrequestsperday"))
        used = _number(user.get("requeststoday"))
        if maximum and used is not None:
            self._remaining_daily = max(0, maximum - used)
        maximum = _number(user.get("maxrequestskoperday"))
        used = _number(user.get("requestskotoday"))
        if maximum and used is not None:
            self._remaining_misses = max(0, maximum - used)

    def _reserve_request(self, metadata: bool) -> None:
        now = monotonic()
        while self._requests and self._requests[0] <= now - 60:
            self._requests.popleft()
        if now < self._blocked_until or len(self._requests) >= self._requests_per_minute:
            raise LookupUnavailable("backoff")
        if self._remaining_daily == 0 or (metadata and self._remaining_misses == 0):
            self._blocked_until = now + _until_quota_reset()
            self._remaining_daily = self._remaining_misses = None
            raise LookupUnavailable("daily_quota")
        self._requests.append(now)
        if self._remaining_daily is not None:
            self._remaining_daily -= 1

    async def _request(
        self, endpoint: str, fields: dict[str, str | int], limit: int
    ) -> bytes | None:
        self._reserve_request(metadata=limit == MAX_JSON_BYTES)
        try:
            async with (
                asyncio.timeout(REQUEST_TIMEOUT),
                self._client.stream(
                    "GET",
                    API_ROOT + endpoint,
                    params={**self._auth, **fields},
                    headers={"Accept-Encoding": "identity"},
                    follow_redirects=False,
                ) as response,
            ):
                status = response.status_code
                if status == 404:
                    if limit == MAX_JSON_BYTES and self._remaining_misses is not None:
                        self._remaining_misses -= 1
                    return None
                if status == 429:
                    self._blocked_until = monotonic() + _retry_after(
                        response.headers.get("Retry-After")
                    )
                    raise LookupUnavailable("rate_limit")
                if status in (430, 431):
                    self._blocked_until = monotonic() + _until_quota_reset()
                    self._remaining_daily = self._remaining_misses = None
                    raise LookupUnavailable("daily_quota")
                if status in (403, 426):
                    self._blocked_until = float("inf")
                    raise LookupUnavailable("credentials_or_client_rejected")
                if status != 200:
                    self._blocked_until = monotonic() + 60
                    raise LookupUnavailable(f"http_{status}")
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise LookupUnavailable("invalid_response")
                content = bytearray()
                async for chunk in response.aiter_raw():
                    if len(content) + len(chunk) > limit:
                        raise LookupUnavailable("response_too_large")
                    content.extend(chunk)
                return bytes(content)
        except (TimeoutError, httpx.RequestError) as error:
            self._blocked_until = monotonic() + 30
            raise LookupUnavailable("connection_error") from error

    async def _metadata(
        self, game: GameIdentity, system_id: int, game_id: int | None
    ) -> dict[str, object] | None:
        if game_id is None:
            data = await self._request(
                "jeuRecherche.php",
                {"output": "json", "systemeid": system_id, "recherche": game.title},
                MAX_JSON_BYTES,
            )
        else:
            data = await self._request(
                "jeuInfos.php", {"output": "json", "gameid": game_id}, MAX_JSON_BYTES
            )
        if data is None:
            return None
        try:
            payload = _object(json.loads(data))
        except (ValueError, RecursionError) as error:
            raise LookupUnavailable("invalid_response") from error
        response = _object(payload.get("response"))
        self._observe_quota(response.get("ssuser"))
        if game_id is None:
            return _exact_match(response.get("jeux"), _title(game.title), system_id)
        result = _object(response.get("jeu"))
        if _required_id(result.get("id")) != game_id:
            raise LookupUnavailable("invalid_response")
        return result

    async def lookup(
        self,
        game: GameIdentity,
        game_id: int | None,
        regions: tuple[str, ...],
        priority: tuple[str, ...],
    ) -> ArtworkResult | None:
        system_id = SYSTEM_IDS.get(game.system)
        if system_id is None:
            return None
        async with self._lock:
            details = await self._metadata(game, system_id, game_id)
            if details is None:
                return None
            found_id = _required_id(details.get("id"))
            media_system = _required_id(_object(details.get("systeme")).get("id"))
            for kind, region in _media(details.get("medias", []), regions, priority):
                name = f"{kind}({region})" if region else kind
                data = await self._request(
                    "mediaJeu.php",
                    {"systemeid": media_system, "jeuid": found_id, "media": name},
                    MAX_IMAGE_BYTES,
                )
                if data is None or data.strip() == b"NOMEDIA":
                    continue
                try:
                    _, media_type = await asyncio.to_thread(decode_artwork, data)
                except ImageInputError as error:
                    raise LookupUnavailable("invalid_image") from error
                return ArtworkResult(
                    data,
                    media_type,
                    "screenscraper",
                    hashlib.sha256(data).hexdigest(),
                    f"https://www.screenscraper.fr/gameinfos.php?gameid={found_id}",
                    region,
                    "ScreenScraper and contributors",
                )
        return None
