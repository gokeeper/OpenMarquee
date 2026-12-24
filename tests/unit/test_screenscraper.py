import asyncio
import json
from io import BytesIO

import httpx
import pytest
from PIL import Image

from openmarquee.artwork import screenscraper
from openmarquee.artwork.screenscraper import LookupUnavailable, ScreenScraper
from openmarquee.models import GameIdentity

GAME = GameIdentity("mister", "nes", "Example")
AUTH = {"devid": "mock-id", "devpassword": "mock-secret", "softname": "OpenMarquee"}
PREFS = ("jp", "us", "wor")
MEDIA = ("wheel", "marquee")


def entry(game_id: int, *, system_id: int = 3, title: str = "Example") -> dict:
    return {
        "id": str(game_id),
        "systeme": {"id": str(system_id)},
        "noms": [{"region": "us", "text": title}],
        "medias": [
            {"type": "wheel", "region": "us", "url": "https://ignored.invalid/media"},
            {"type": "wheel", "region": "jp"},
            {"type": "marquee"},
        ],
    }


def response(payload: dict) -> httpx.Response:
    return httpx.Response(200, stream=httpx.ByteStream(json.dumps({"response": payload}).encode()))


def test_unique_match_and_region_fallback_use_only_official_endpoints() -> None:
    requests = []
    image = BytesIO()
    Image.new("RGB", (3, 1), "red").save(image, "PNG")

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("jeuRecherche.php"):
            assert request.url.params["systemeid"] == "3"
            assert request.url.params["recherche"] == "Example"
            return response(
                {"jeux": [entry(100, system_id=4), entry(101), entry(102, title="Other")]}
            )
        assert request.url.path.endswith("mediaJeu.php")
        assert request.url.params["jeuid"] == "101"
        assert request.url.params["maxwidth"] == "512"
        assert request.url.params["maxheight"] == "256"
        assert request.url.params["outputformat"] == "png"
        if request.url.params["media"] == "wheel(jp)":
            return httpx.Response(200, stream=httpx.ByteStream(b"NOMEDIA"))
        assert request.url.params["media"] == "wheel(us)"
        return httpx.Response(200, stream=httpx.ByteStream(image.getvalue()))

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            asset = await ScreenScraper(client, AUTH).lookup(GAME, None, PREFS, MEDIA)
        assert asset is not None and asset.region == "us"
        assert asset.media_type == "image/png" and asset.provenance.endswith("gameid=101")
        assert len(requests) == 3
        assert {request.url.host for request in requests} == {"api.screenscraper.fr"}

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "entries", [[], [{}], [entry(1, title="Similar Example")], [entry(1), entry(2)]]
)
def test_missing_and_ambiguous_titles_skip_downloads(entries: list[dict]) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("jeuRecherche.php")
        return response({"jeux": entries})

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            assert await ScreenScraper(client, AUTH).lookup(GAME, None, PREFS, MEDIA) is None

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("system", "title", "expected"),
    [
        ("arcade", "Warriors of Fate (World 921031)", "Warriors of Fate"),
        ("arcade", "Sangokushi II (Asia 921005)", "Sangokushi II"),
        ("arcade", "Game (Japan 921332)", "Game (Japan 921332)"),
        ("arcade", "Game (Revision 921031)", "Game (Revision 921031)"),
        ("nes", "Game (Japan 921031)", "Game (Japan 921031)"),
    ],
)
def test_arcade_release_tags(system: str, title: str, expected: str) -> None:
    assert screenscraper.catalog_title(GameIdentity("mister", system, title)) == expected


def test_arcade_subtitle_is_required_after_shorter_search() -> None:
    title = "Tenchi wo Kurau II Sekiheki no Tatakai (Japan 921031)"
    cleaned = screenscraper.catalog_title(GameIdentity("mister", "arcade", title))
    assert cleaned == "Tenchi wo Kurau II Sekiheki no Tatakai"
    assert screenscraper._search_term(cleaned, 75) == "Tenchi wo Kurau II"
    assert screenscraper._search_term(cleaned, 3) == cleaned
    candidates = [
        entry(1, system_id=6, title="Tenchi wo Kurau II"),
        entry(2, system_id=6, title="Tenchi wo Kurau II: Another Subtitle"),
    ]
    assert screenscraper._match_game(candidates, title, cleaned, 75) is None
    for game_id in (3, 4):
        candidates.append(
            entry(game_id, system_id=6, title="Tenchi wo Kurau II: Sekiheki no Tatakai")
        )
    assert screenscraper._match_game(candidates, title, cleaned, 75) is None


@pytest.mark.parametrize("revision", ["920313", "920513", "920803"])
def test_champion_edition_search_keeps_full_edition(revision: str) -> None:
    title = f"Street Fighter II' Champion Edition (World {revision})"
    cleaned = screenscraper.catalog_title(GameIdentity("mister", "arcade", title))
    catalog = "Street Fighter II' : Champion Edition"
    assert screenscraper._search_term(cleaned, 75) == catalog
    assert screenscraper._search_term(catalog, 75) == catalog
    assert screenscraper._search_term(cleaned, 3) == cleaned
    others = [
        entry(37378, system_id=6, title="Street Fighter II' : Hyper Fighting"),
        entry(42982, system_id=6, title="Street Fighter II : The World Warrior"),
    ]
    assert screenscraper._match_game(others, title, cleaned, 75) is None
    ce = entry(37377, system_id=6, title=catalog)
    assert screenscraper._match_game([*others, ce], title, cleaned, 75) == ce


def test_explicit_id_reads_details_and_honors_reported_daily_quota() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("jeuInfos.php")
        assert request.url.params["gameid"] == "101"
        assert "romnom" not in request.url.params
        return response(
            {
                "jeu": entry(101),
                "ssuser": {"requeststoday": "10", "maxrequestsperday": "10"},
            }
        )

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            with pytest.raises(LookupUnavailable, match="daily_quota"):
                await ScreenScraper(client, AUTH).lookup(GAME, 101, PREFS, MEDIA)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("game", "query", "search_system", "media_system", "candidates", "expected_id"),
    [
        (
            GameIdentity(
                "mister", "arcade", "Tenchi wo Kurau II Sekiheki no Tatakai (Japan 921031)"
            ),
            "Tenchi wo Kurau II",
            "75",
            "6",
            [
                entry(1, system_id=6, title="Tenchi wo Kurau II"),
                {
                    **entry(44111, system_id=6),
                    "noms": [
                        {"region": "wor", "text": "Warriors of Fate"},
                        {"region": "jp", "text": "Tenchi wo Kurau II: Sekiheki no Tatakai"},
                    ],
                },
            ],
            "44111",
        ),
        (
            GameIdentity("mister", "arcade", "Galaga (Midway, Set 1)"),
            "Galaga",
            "75",
            "155",
            [
                entry(1, system_id=168, title="Galaga"),
                entry(2, system_id=3, title="Galaga"),
                entry(3, system_id=155, title="Galaga"),
                entry(4, system_id=155, title="Galaga '88"),
            ],
            "3",
        ),
        (
            GameIdentity("mister", "nes", "Super Mario Bros. (USA) (Rev 1)"),
            "Super Mario Bros.",
            "3",
            "3",
            [
                entry(1, title="Super Mario Bros"),
                entry(2, title="Super Mario Bros."),
                entry(3, title="Super Mario Bros. 2"),
            ],
            "2",
        ),
    ],
)
def test_screen_scraper_matches_large_catalog_responses(
    game: GameIdentity,
    query: str,
    search_system: str,
    media_system: str,
    candidates: list[dict],
    expected_id: str,
) -> None:
    requests = []
    image = BytesIO()
    Image.new("RGBA", (512, 128), "red").save(image, "PNG")

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            assert request.url.path.endswith("jeuRecherche.php")
            assert request.url.params["recherche"] == query
            assert request.url.params["systemeid"] == search_system
            return response(
                {"jeux": [{"irrelevant": "z" * (3 * 1024**2), **candidates[0]}, *candidates[1:]]}
            )
        assert request.url.path.endswith("mediaJeu.php")
        assert request.url.params["systemeid"] == media_system
        assert request.url.params["jeuid"] == expected_id
        return httpx.Response(200, stream=httpx.ByteStream(image.getvalue()))

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            asset = await ScreenScraper(client, AUTH).lookup(game, None, PREFS, MEDIA)
        assert asset is not None and asset.provenance.endswith(f"gameid={expected_id}")
        assert len(requests) == 2

    asyncio.run(scenario())


def test_screen_scraper_rejects_oversized_responses_and_plaintext_login_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(screenscraper, "MAX_JSON_BYTES", 64)

    async def scenario(body: bytes, reason: str) -> None:
        def handle(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=httpx.ByteStream(body))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            with pytest.raises(LookupUnavailable, match=reason):
                await ScreenScraper(client, AUTH).lookup(GAME, None, PREFS, MEDIA)

    asyncio.run(scenario(b"z" * 65, "response_too_large"))
    asyncio.run(scenario(b"Erreur de login", "credentials_or_client_rejected"))


@pytest.mark.parametrize(
    ("status", "failure"),
    [
        (429, "rate_limit"),
        (430, "daily_quota"),
        (403, "credentials_or_client_rejected"),
        (302, "http_302"),
        (503, "http_503"),
    ],
)
def test_errors_back_off_and_never_follow_redirects(status: int, failure: str) -> None:
    calls = 0

    def handle(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            status, headers={"Retry-After": "120", "Location": "https://untrusted.invalid"}
        )

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            provider = ScreenScraper(client, AUTH)
            with pytest.raises(LookupUnavailable, match=failure):
                await provider.lookup(GAME, None, PREFS, MEDIA)
            with pytest.raises(LookupUnavailable, match="backoff"):
                await provider.lookup(GAME, None, PREFS, MEDIA)
        assert calls == 1

    asyncio.run(scenario())


def test_retry_after_expires_and_network_error_does_not_look_like_a_miss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 20.0
    monkeypatch.setattr(screenscraper, "monotonic", lambda: now)
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": "120"})
        raise httpx.ConnectError("connection refused", request=request)

    async def scenario() -> None:
        nonlocal now
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            provider = ScreenScraper(client, AUTH)
            with pytest.raises(LookupUnavailable, match="rate_limit"):
                await provider.lookup(GAME, None, PREFS, MEDIA)
            now = 139
            with pytest.raises(LookupUnavailable, match="backoff"):
                await provider.lookup(GAME, None, PREFS, MEDIA)
            now = 141
            with pytest.raises(LookupUnavailable, match="connection_error"):
                await provider.lookup(GAME, None, PREFS, MEDIA)
        assert calls == 2

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("marquee", "us_width", "expected", "attempts"),
    [
        ("available", 96, None, ["marquee"]),
        ("missing", 96, "us", ["marquee", "wheel(jp)", "wheel(us)"]),
        ("invalid", 95, "jp", ["marquee", "wheel(jp)", "wheel(us)"]),
        ("missing", 0, "jp", ["marquee", "wheel(jp)", "wheel(us)"]),
    ],
)
def test_arcade_marquee_then_wide_then_regional_logo(
    marquee: str, us_width: int, expected: str | None, attempts: list[str]
) -> None:
    game = GameIdentity("mister", "arcade", "Example")
    requested = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("jeuRecherche.php"):
            return response({"jeux": [entry(1, system_id=6)]})
        media = request.url.params["media"]
        requested.append(media)
        if media == "marquee" and marquee != "available":
            return httpx.Response(
                200, stream=httpx.ByteStream(b"NOMEDIA" if marquee == "missing" else b"bad image")
            )
        if media == "wheel(us)" and not us_width:
            return httpx.Response(429)
        width = {"marquee": 88, "wheel(jp)": 48, "wheel(us)": us_width}[media]
        image = Image.new("RGBA", (128, 32))
        image.paste("blue", (0, 0, width, 32))
        data = BytesIO()
        image.save(data, "PNG")
        return httpx.Response(200, stream=httpx.ByteStream(data.getvalue()))

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            asset = await ScreenScraper(client, AUTH).lookup(
                game, None, PREFS, ("marquee", "wheel")
            )
        assert asset and asset.region == expected
        assert requested == attempts

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("exact", ["sf2ce.zip", "marquee"]),
        ("alias", ["sf2ce.zip", "Example", "marquee"]),
        ("missing", ["sf2ce.zip", "Example", "marquee"]),
        ("no_media", ["sf2ce.zip", "Example", "marquee"]),
        ("wrong_system", ["sf2ce.zip", "Example", "marquee"]),
        ("unavailable", ["sf2ce.zip"]),
        ("explicit", ["id", "marquee"]),
        ("unsafe", ["Example", "marquee"]),
    ],
)
def test_arcade_set_lookup_and_fallback(scenario: str, expected: list[str]) -> None:
    rom = "../sf2ce.zip" if scenario == "unsafe" else "SF2CE.zip"
    game = GameIdentity("mister", "arcade", "Example", rom_name=rom, mra_name="Example.mra")
    requests = []
    image = BytesIO()
    Image.new("RGB", (16, 4), "blue").save(image, "PNG")

    def handle(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if request.url.path.endswith("jeuInfos.php"):
            if "gameid" in params:
                assert params["gameid"] == "123" and "romnom" not in params
                requests.append("id")
                return response({"jeu": entry(123, system_id=6)})
            assert params["systemeid"] == "75" and params["romtype"] == "rom"
            requests.append(params["romnom"])
            if scenario == "missing":
                return httpx.Response(404)
            if scenario == "unavailable":
                return httpx.Response(429)
            record = entry(37377, system_id=3 if scenario == "wrong_system" else 6, title="Other")
            record["rom"] = {"romfilename": "other.zip" if scenario == "alias" else "SF2CE.ZIP"}
            record["roms"] = [{"romfilename": "sf2ce.zip"}]
            if scenario == "no_media":
                record["medias"] = [{"type": "video"}]
            return response({"jeu": record})
        if request.url.path.endswith("jeuRecherche.php"):
            requests.append(params["recherche"])
            return response({"jeux": [entry(123, system_id=6)]})
        assert request.url.path.endswith("mediaJeu.php")
        assert params["jeuid"] == ("37377" if scenario == "exact" else "123")
        assert params["systemeid"] == "6"
        requests.append(params["media"])
        return httpx.Response(200, stream=httpx.ByteStream(image.getvalue()))

    async def scenario_test() -> None:
        game_id = 123 if scenario == "explicit" else None
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            provider = ScreenScraper(client, AUTH)
            if scenario == "unavailable":
                with pytest.raises(LookupUnavailable, match="rate_limit"):
                    await provider.lookup(game, game_id, PREFS, ("marquee", "wheel"))
            else:
                asset = await provider.lookup(game, game_id, PREFS, ("marquee", "wheel"))
                assert asset and asset.data == image.getvalue()
        assert requests == expected

    asyncio.run(scenario_test())
