import asyncio
import logging
import re

from ..config import ScreenScraperSettings
from ..models import GameIdentity
from .base import ArtworkProvider, ArtworkResult
from .cache import ArtworkCache, cache_key
from .screenscraper import LookupUnavailable, ScreenScraper

log = logging.getLogger(__name__)
_REGIONS = {"japan": "jp", "usa": "us", "europe": "eu", "world": "wor"}


class ArtworkResolver:
    def __init__(
        self,
        local: ArtworkProvider,
        cache: ArtworkCache | None,
        settings: ScreenScraperSettings,
        remote: ScreenScraper | None,
    ) -> None:
        self.local = local
        self.cache = cache
        self.settings = settings
        self.remote = remote

    async def resolve(self, game: GameIdentity) -> ArtworkResult | None:
        if (local := await self.local.resolve(game)) is not None:
            return local

        game_id = self.settings.game_ids.get(game.artwork_key)
        if game_id is None:
            if match := re.fullmatch(r"screenscraper:([1-9][0-9]{0,9})", game.external_id or ""):
                value = int(match[1])
                if value <= 2**31 - 1:
                    game_id = value
        region = (game.region or "").casefold()
        region = _REGIONS.get(region, region)
        preferred = self.settings.region_preferences
        if re.fullmatch(r"[a-z0-9]{2,8}", region):
            preferred = tuple(dict.fromkeys((region, *preferred)))

        key = cache_key("screenscraper", game.key, game_id, preferred, self.settings.media_priority)
        if self.cache is not None:
            if (asset := await asyncio.to_thread(self.cache.asset, key)) is not None:
                log.info("artwork_cache_hit")
                return asset
        if self.remote is None:
            return None
        if self.cache is not None and await asyncio.to_thread(self.cache.missed, key):
            return None

        try:
            async with asyncio.timeout(10.0):
                asset = await self.remote.lookup(
                    game, game_id, preferred, self.settings.media_priority
                )
        except (LookupUnavailable, TimeoutError) as error:
            log.info(
                "screenscraper_unavailable",
                extra={"details": {"reason": str(error) or "lookup_timed_out"}},
            )
            return None
        if self.cache is not None:
            if asset is None:
                await asyncio.to_thread(self.cache.store_miss, key)
            else:
                await asyncio.to_thread(self.cache.store_asset, key, asset)
        return asset
