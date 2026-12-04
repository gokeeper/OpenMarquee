from datetime import UTC, datetime, timedelta, timezone

import pytest

from openmarquee.models import GameEvent, GameIdentity
from openmarquee.sources.manual import parse_event


def test_event_normalizes_identity() -> None:
    event = parse_event(b'{"state":"playing","system":" Arcade ","title":"  Example   Game  "}')
    assert event.state == "playing"
    assert event.game == GameIdentity("manual", "arcade", "Example Game")
    assert event.observed_at.tzinfo is UTC


def test_namespaced_key_prioritizes_hash_and_keeps_mra_and_region() -> None:
    game = GameIdentity("manual", "arcade", "Game", rom_sha1="A" * 40, mra_name="Clone A.mra")
    same = GameIdentity(
        "manual",
        "arcade",
        "Different Title",
        rom_sha1="a" * 40,
        mra_name="clone a.MRA",
        rom_name="other.zip",
    )
    other_clone = GameIdentity(
        "manual", "arcade", "Game", rom_sha1="a" * 40, mra_name="Clone B.mra"
    )
    other_region = GameIdentity(
        "manual", "arcade", "Game", rom_sha1="a" * 40, mra_name="Clone A.mra", region="JP"
    )
    assert game.key == same.key
    assert len({game.key, other_clone.key, other_region.key}) == 3
    assert (
        GameIdentity("manual", "arcade", "Game").key != GameIdentity("mister", "arcade", "Game").key
    )
    assert GameIdentity("manual", "arcade", "Game").key != GameIdentity("manual", "nes", "Game").key
    assert other_region.artwork_key == "arcade/clone a.mra~jp"


def test_artwork_key_escapes_separators_and_preserves_punctuation() -> None:
    game = GameIdentity("manual", "arcade", "Game", rom_name="../a+b.zip")
    assert game.artwork_key == "arcade/..%2Fa%2Bb.zip"
    original = GameIdentity("manual", "arcade", "Gáme~JP")
    regional = GameIdentity("manual", "arcade", "Gáme", region="JP")
    assert original.artwork_key == "arcade/g%C3%A1me%7Ejp"
    assert original.artwork_key != regional.artwork_key


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"{}",
        b"[]",
        b'{"state":"idle","title":"Game"}',
        b'{"state":"playing","title":"Game"}',
        b'{"state":"playing","system":"../arcade","title":"Game"}',
        b'{"state":"playing","system":"nes","title":"Game","rom_crc32":"bad"}',
        b'{"state":"playing","system":"nes","title":42}',
        b'{"state":"playing","system":"nes","title":"Game","unknown":"value"}',
    ],
)
def test_invalid_manual_event(data: bytes) -> None:
    with pytest.raises(ValueError):
        parse_event(data)


def test_event_requires_a_timezone() -> None:
    with pytest.raises(ValueError, match="timezone"):
        GameEvent("idle", None, datetime(2026, 12, 4))
    local = datetime(2026, 12, 4, tzinfo=timezone(-timedelta(hours=5)))
    assert GameEvent("idle", None, local).observed_at.hour == 5
