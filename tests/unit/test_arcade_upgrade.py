import asyncio
import json
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image

from openmarquee.artwork.base import ArtworkResult
from openmarquee.artwork.cache import ArtworkCache, cache_key
from openmarquee.artwork.local import LocalArtwork
from openmarquee.artwork.resolver import ArtworkResolver
from openmarquee.artwork.screenscraper import ScreenScraper
from openmarquee.config import ScreenScraperSettings
from openmarquee.models import GameIdentity


def test_old_logo_survives_outage_then_upgrades_once(tmp_path: Path) -> None:
    game = GameIdentity("mister", "arcade", "Captain Commando (World 911202)")
    local = LocalArtwork(tmp_path, {})
    cache = ArtworkCache(tmp_path, 1_000_000, 86400, 600)
    regions = ("jp", "us", "wor")
    priority = ("wheel", "marquee")
    settings = ScreenScraperSettings(True, regions, priority, {})
    old_key = cache_key("screenscraper", game.key, None, regions, priority)
    old = ArtworkResult(b"old", "image/png", "screenscraper", "logo", "source", region="wor")
    cache.store_asset(old_key, old)
    calls = []
    data = BytesIO()
    Image.new("RGB", (512, 156), "blue").save(data, "PNG")

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params.get("media", "search"))
        if len(calls) == 1:
            return httpx.Response(503)
        if request.url.path.endswith("jeuRecherche.php"):
            entry = {
                "id": 37358,
                "systeme": {"id": 6},
                "nom": "Captain Commando",
                "medias": [{"type": "wheel", "region": "wor"}, {"type": "marquee"}],
            }
            payload = json.dumps({"response": {"jeux": [entry]}}).encode()
            return httpx.Response(200, stream=httpx.ByteStream(payload))
        return httpx.Response(200, stream=httpx.ByteStream(data.getvalue()))

    async def scenario() -> None:
        offline = ArtworkResolver(local, cache, settings, None)
        assert await offline.resolve(game) == old
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:

            def connected() -> ArtworkResolver:
                return ArtworkResolver(local, cache, settings, ScreenScraper(client, {}))

            assert await connected().resolve(game) == old
            updated = await connected().resolve(game)
            assert updated and updated.data == data.getvalue()
            assert await connected().resolve(game) == await offline.resolve(game) == updated
            assert calls == ["search", "search", "marquee"]

    asyncio.run(scenario())
