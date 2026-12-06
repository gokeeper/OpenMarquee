import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from openmarquee.artwork import cache as cache_module
from openmarquee.artwork.base import ArtworkResult
from openmarquee.artwork.cache import ArtworkCache


def test_cache_persists_and_clears_only_selected_entries(tmp_path: Path) -> None:
    cache = ArtworkCache(tmp_path, 8192, 3600, 60)
    asset = ArtworkResult(
        b"image", "image/png", "screenscraper", "id", "provenance", "jp", "credit"
    )
    cache.store_miss("missing")
    cache.store_asset("lookup", asset)
    cache.store_frame("render", b"pixels")
    (tmp_path / "keep.txt").write_text("keep")

    restored = ArtworkCache(tmp_path, 8192, 3600, 60)
    assert restored.asset("lookup") == asset
    assert restored.frame("render") == b"pixels"
    assert restored.missed("missing")
    assert restored.stats()["frames"] == {"entries": 1, "payload_bytes": 6}
    assert restored.clear("frames") == 1
    assert restored.frame("render") is None and restored.asset("lookup") == asset
    assert restored.clear("all") == 2
    assert (tmp_path / "keep.txt").read_text() == "keep"


def test_cache_expires_misses_and_evicts_old_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 1000.0
    monkeypatch.setattr(cache_module, "time", lambda: now)
    cache = ArtworkCache(tmp_path, 600, 100, 5)
    cache.store_frame("old", b"x" * 250)
    now += 1
    cache.store_frame("new", b"y" * 250)
    assert cache.frame("old") is None
    assert cache.frame("new") == b"y" * 250
    cache.store_miss("missing")
    assert cache.missed("missing")
    now += 6
    assert not cache.missed("missing")
    assert cache.frame("new") is not None
    now += 100
    assert cache.frame("new") is None


def test_cache_rejects_corrupt_payload(tmp_path: Path) -> None:
    cache = ArtworkCache(tmp_path, 8192, 3600, 60)
    cache.store_frame("k", b"pixels")
    with closing(sqlite3.connect(cache.path)) as db, db:
        db.execute("UPDATE openmarquee_entries SET contents = ?", (b"broken",))
    assert cache.frame("k") is None
