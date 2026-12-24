import json
from dataclasses import replace

import pytest

from openmarquee.models import GameIdentity
from openmarquee.sources.mister import SourceError
from openmarquee.sources.mister_monitor import parse_snapshot
from openmarquee.sources.mister_ssh import SECOND_NS, Snapshot, StateFile, identify


def state(value: str, seconds: int = 0) -> StateFile:
    return StateFile(value, seconds * SECOND_NS)


def test_ssh_arcade_uses_loaded_mra_and_rejects_stale_state() -> None:
    empty = state("")
    snapshot = Snapshot(
        state("example", 100),
        state("/media/fat/_Arcade/Example (Japan).mra", 99),
        state("active", 101),
        state("Highlighted Game.mra", 101),
        state("/media/fat/_Arcade", 101),
        empty,
    )
    assert identify(snapshot).game == GameIdentity(
        "mister",
        "arcade",
        "Example (Japan)",
        mra_name="Example (Japan).mra",
        rom_name="example.zip",
    )
    assert identify(replace(snapshot, core=state("Menu", 120))).state == "idle"
    assert identify(replace(snapshot, core=state("", 120))).state == "unknown"
    assert identify(replace(snapshot, core=state("NES", 140))).state == "unknown"
    loading = replace(snapshot, start=state("/_Arcade/Next Game.mra", 101))
    assert identify(loading).state == "unknown"
    slow = replace(snapshot, core=state("example", 140), game_id=state("Serial: example", 139))
    assert identify(slow).game == identify(snapshot).game
    conflict = identify(replace(snapshot, game_id=state("Serial: other", 100))).game
    assert conflict and conflict.rom_name is None


def test_mame_set_does_not_change_mra_cache_identity() -> None:
    mra = "Street Fighter II' Champion Edition (World 920513).mra"
    empty = state("")
    snapshot = Snapshot(
        state("SF2CE", 100),
        state("/_Arcade/" + mra, 99),
        empty,
        empty,
        empty,
        state("Serial: sf2ce", 100),
    )
    game = identify(snapshot).game
    assert game and game.rom_name == "sf2ce.zip" and game.mra_name == mra
    original = replace(game, rom_name=None)
    assert game.key == original.key and game.artwork_key == original.artwork_key


def test_ssh_console_requires_a_fresh_rom_selection() -> None:
    snapshot = Snapshot(
        state("NES", 101),
        state("/media/fat/_Console/NES.rbf", 100),
        state("selected", 108),
        state("Example.nes", 105),
        state("/media/fat/games/NES", 105),
        state(""),
    )
    assert identify(snapshot).game == GameIdentity(
        "mister", "nes", "Example", rom_name="Example.nes"
    )
    for value in ("active", "cancelled"):
        assert identify(replace(snapshot, selection=state(value, 109))).state == "unknown"
    assert identify(replace(snapshot, current=state("Other.nes", 109))).state == "unknown"
    assert identify(replace(snapshot, start=state("NES.rbf", 106))).state == "unknown"
    assert identify(replace(snapshot, current=state("Filter.ini", 105))).state == "unknown"
    assert (
        identify(replace(snapshot, full=state("/media/fat/games/NES/Other.nes", 105))).state
        == "unknown"
    )


def test_monitor_normalizes_game_identity_and_keeps_arcade_variants() -> None:
    base = {"seq": 2, "core": "Arcade", "game": "Example", "is_arcade": True}
    japan = parse_snapshot(json.dumps({**base, "game_path": "/a/Example (Japan).mra"}).encode())
    world = parse_snapshot(json.dumps({**base, "game_path": "/a/Example (World).mra"}).encode())
    assert japan.game == GameIdentity("mister", "arcade", "Example", mra_name="Example (Japan).mra")
    assert world.game is not None and world.game.key != japan.game.key
    for raw, expected in (("WOFJ", "wofj.zip"), ("Arcade", None), ("../wofj", None), (3, None)):
        payload = dict(base, core_raw=raw, game_path="/a/Example.mra")
        game = parse_snapshot(json.dumps(payload).encode()).game
        assert game and game.rom_name == expected
    console = {
        **base,
        "core": "Sega Genesis/Mega Drive",
        "game_system": "Nintendo NES/Famicom",
        "game_path": "/games/A.nes",
        "is_arcade": False,
    }
    assert parse_snapshot(json.dumps(console).encode()).game == GameIdentity(
        "mister", "nes", "Example", rom_name="A.nes"
    )


@pytest.mark.parametrize(
    ("data", "state"),
    [
        (b'{"seq":0,"core":"Menu","game":"","is_arcade":false}', "idle"),
        (b'{"seq":2,"core":"NES","game":"","is_arcade":false}', "unknown"),
    ],
)
def test_monitor_empty_game_state(data: bytes, state: str) -> None:
    assert parse_snapshot(data).state == state


@pytest.mark.parametrize("data", [b"{", b"[]", b'{"seq":3,"unchanged":true}'])
def test_monitor_rejects_bad_snapshots(data: bytes) -> None:
    with pytest.raises(SourceError):
        parse_snapshot(data)
