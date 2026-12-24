import asyncio
import hashlib
import json
import logging
import os
import re
import unicodedata
from collections import deque
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from importlib.resources import files
from time import monotonic
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from ..image_io import MAX_IMAGE_BYTES, ImageInputError, decode_artwork
from ..models import GameIdentity, mame_filename
from .base import ArtworkResult

API_ROOT = "https://api.screenscraper.fr/api2/"
SYSTEM_IDS = {"arcade": 75, "nes": 3, "snes": 4}
ARCADE_SYSTEMS = frozenset(
    map(int, files(__package__).joinpath("screenscraper-arcade-systems.txt").read_text().split())
)
MAX_JSON_BYTES = 12 * 1024 * 1024
METADATA_TIMEOUT = 18.0
ROM_TIMEOUT = 35.0
MEDIA_TIMEOUT = 6.0
MEDIA_SIZE: dict[str, int | str] = {"maxwidth": 512, "maxheight": 256, "outputformat": "png"}
LOOKUP_TIMEOUT = 25.0
_REGION = (
    r"usa|japan|europe|world|asia|korea|australia|canada|brazil|china|taiwan|hong kong|"
    r"france|germany|spain|italy|sweden|uk"
)
_ROM_TAG = re.compile(
    rf"(?:{_REGION}|nes|snes|rev\.?\s+[a-z0-9]+|"
    r"v\d+(?:\.\d+)*|set\s+\d+[a-z]?)",
    re.IGNORECASE,
)
_ARCADE_SET = re.compile(r"set\s+\d+[a-z]?", re.IGNORECASE)
_ARCADE_DATE = re.compile(
    rf"(?:{_REGION}) [0-9]{{2}}(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01])", re.IGNORECASE
)
_ARCADE_SUBTITLE = re.compile(
    r"^(\S+(?: \S+)+? (?:II|III|IV|V|VI|VII|VIII|IX|X))(':?)? (?=[a-z0-9])", re.IGNORECASE
)
_TRAILING_TAG = re.compile(r"\s+\(([^()]+)\)$")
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


def catalog_title(game: GameIdentity) -> str:
    title = game.title
    while match := _TRAILING_TAG.search(title):
        tags = [tag.strip() for tag in match[1].split(",")]
        if all(
            _ROM_TAG.fullmatch(tag) or (game.system == "arcade" and _ARCADE_DATE.fullmatch(tag))
            for tag in tags
        ) or (game.system == "arcade" and len(tags) == 2 and _ARCADE_SET.fullmatch(tags[-1])):
            title = title[: match.start()]
        else:
            break
    return title


def arcade_rom(game: GameIdentity) -> str | None:
    name = game.rom_name or ""
    if game.system == "arcade" and name.lower().endswith(".zip"):
        return mame_filename(name[:-4])
    return None


def _search_term(query: str, system_id: int) -> str:
    # MRA filenames may omit a catalog colon after a sequel number. Keep the
    # entire cleaned title for ranking, including every word of the subtitle.
    if system_id == SYSTEM_IDS["arcade"] and (match := _ARCADE_SUBTITLE.match(query)):
        if match[2]:
            # Keep the edition in the search to avoid a multi-megabyte series result.
            return f"{match[1]}' : {query[match.end():]}"
        return match[1]
    return query


def _title_words(title: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", _title(title)))


def _names(game: dict[str, object]) -> list[str]:
    value = game.get("noms")
    if isinstance(value, list):
        names = [_object(item).get("text") for item in value]
    elif isinstance(value, dict):
        names = list(value.values())
    elif value is None and isinstance(game.get("nom"), str):
        names = [game["nom"]]
    else:
        raise LookupUnavailable("invalid_response")
    if not all(isinstance(name, str) for name in names):
        raise LookupUnavailable("invalid_response")
    return [name for name in names if isinstance(name, str)]


def _media_system(game: dict[str, object], system_id: int) -> int | None:
    assigned = _required_id(_object(game.get("systeme")).get("id"))
    if assigned == system_id or (system_id == SYSTEM_IDS["arcade"] and assigned in ARCADE_SYSTEMS):
        return assigned
    return None


def _match_game(
    value: object,
    title: str,
    query: str,
    system_id: int,
) -> dict[str, object] | None:
    if not isinstance(value, list):
        raise LookupUnavailable("invalid_response")
    if value == [{}]:  # ScreenScraper also uses a single empty record for no results.
        return None
    exact, cleaned, words = _title(title), _title(query), _title_words(query)
    ranked: dict[int, dict[int, dict[str, object]]] = {}
    for candidate in value:
        game = _object(candidate)
        if _media_system(game, system_id) is None:
            continue
        names = [_title(name) for name in _names(game)]
        if exact in names:
            rank = 3
        elif cleaned in names:
            rank = 2
        elif words and any(_title_words(name) == words for name in names):
            rank = 1
        else:
            continue
        ranked.setdefault(rank, {})[_required_id(game.get("id"))] = game
    if not ranked:
        return None
    best = ranked[max(ranked)]
    if len(best) == 1:
        return next(iter(best.values()))
    log.info("screenscraper_ambiguous_match")
    return None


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


def _inspect_image(data: bytes, arcade: bool) -> tuple[str, bool]:
    image, media_type = decode_artwork(data)
    if not arcade:
        return media_type, False
    bounds = image.getbbox()
    if not bounds:
        raise ImageInputError("empty artwork")
    left, top, right, bottom = bounds
    return media_type, right - left >= 3 * (bottom - top)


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
        metadata = limit == MAX_JSON_BYTES
        self._reserve_request(metadata=metadata)
        timeout = METADATA_TIMEOUT if metadata else MEDIA_TIMEOUT
        if "romnom" in fields:
            timeout = ROM_TIMEOUT
        try:
            async with (
                asyncio.timeout(timeout),
                self._client.stream(
                    "GET",
                    API_ROOT + endpoint,
                    params={**self._auth, **fields},
                    headers={"Accept-Encoding": "identity"},
                    follow_redirects=False,
                    timeout=timeout,
                ) as response,
            ):
                status = response.status_code
                if status == 404:
                    if metadata and self._remaining_misses is not None:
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
                if (declared_size := _number(response.headers.get("Content-Length"))) is not None:
                    if declared_size > limit:
                        raise LookupUnavailable("response_too_large")
                content = bytearray()
                async for chunk in response.aiter_raw():
                    if len(content) + len(chunk) > limit:
                        raise LookupUnavailable("response_too_large")
                    content.extend(chunk)
                return bytes(content)
        except (TimeoutError, httpx.RequestError) as error:
            self._blocked_until = monotonic() + 30
            raise LookupUnavailable("connection_error") from error

    async def _response(
        self, endpoint: str, fields: dict[str, str | int]
    ) -> dict[str, object] | None:
        data = await self._request(endpoint, {"output": "json", **fields}, MAX_JSON_BYTES)
        if data is None:
            return None
        if data.lstrip().lower().startswith(b"erreur de login"):
            self._blocked_until = float("inf")
            raise LookupUnavailable("credentials_or_client_rejected")
        try:
            payload = _object(await asyncio.to_thread(json.loads, data))
        except (ValueError, RecursionError) as error:
            raise LookupUnavailable("invalid_response") from error
        response = _object(payload.get("response"))
        self._observe_quota(response.get("ssuser"))
        return response

    async def _metadata(
        self,
        game: GameIdentity,
        system_id: int,
        game_id: int | None,
        regions: tuple[str, ...],
        priority: tuple[str, ...],
    ) -> dict[str, object] | None:
        if game_id is not None:
            response = await self._response("jeuInfos.php", {"gameid": game_id})
            if response is None:
                return None
            result = _object(response.get("jeu"))
            if _required_id(result.get("id")) != game_id:
                raise LookupUnavailable("invalid_response")
            return result

        if filename := arcade_rom(game):
            response = await self._response(
                "jeuInfos.php", {"systemeid": system_id, "romtype": "rom", "romnom": filename}
            )
            candidate = response.get("jeu") if response else None
            result = candidate if isinstance(candidate, dict) else {}
            # Only the selected ROM identifies the match. The full roms array
            # can list hundreds of clones from other regions and revisions.
            rom = result.get("rom")
            found = rom.get("romfilename") if isinstance(rom, dict) else None
            system = result.get("systeme")
            assigned = _number(system.get("id")) if isinstance(system, dict) else None
            if (
                isinstance(found, str)
                and found.lower() == filename
                and assigned is not None
                and assigned in ARCADE_SYSTEMS
                and _number(result.get("id"))
                and _media(result.get("medias") or [], regions, priority)
            ):
                return result
            log.info("screenscraper_set_unmatched")

        query = catalog_title(game)
        response = await self._response(
            "jeuRecherche.php",
            {"systemeid": system_id, "recherche": _search_term(query, system_id)},
        )
        if response is None:
            return None
        return _match_game(response.get("jeux"), game.title, query, system_id)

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
            details = await self._metadata(game, system_id, game_id, regions, priority)
            if details is None:
                return None
            found_id = _required_id(details.get("id"))
            if (media_system := _media_system(details, system_id)) is None:
                raise LookupUnavailable("mismatched_system")
            fallback: ArtworkResult | None = None
            arcade = game.system == "arcade"
            invalid = False
            for kind, region in _media(details.get("medias", []), regions, priority):
                if kind == "marquee" and fallback is not None:
                    # An explicit wheel-first order takes precedence over the marquee.
                    return fallback
                name = f"{kind}({region})" if region else kind
                try:
                    data = await self._request(
                        "mediaJeu.php",
                        {"systemeid": media_system, "jeuid": found_id, "media": name, **MEDIA_SIZE},
                        MAX_IMAGE_BYTES,
                    )
                except LookupUnavailable:
                    if fallback is not None:
                        return fallback
                    raise
                if data is None or data.strip() == b"NOMEDIA":
                    continue
                try:
                    media_type, wide = await asyncio.to_thread(_inspect_image, data, arcade)
                except ImageInputError as error:
                    if not arcade:
                        raise LookupUnavailable("invalid_image") from error
                    invalid = True
                    continue
                asset = ArtworkResult(
                    data,
                    media_type,
                    "screenscraper",
                    hashlib.sha256(data).hexdigest(),
                    f"https://www.screenscraper.fr/gameinfos.php?gameid={found_id}",
                    region,
                    "ScreenScraper and contributors",
                )
                if not arcade or kind == "marquee" or wide:
                    return asset
                fallback = fallback or asset
            if invalid and fallback is None:
                raise LookupUnavailable("invalid_image")
            return fallback
