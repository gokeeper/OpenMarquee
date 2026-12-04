import asyncio
from pathlib import Path

from PIL import Image

from openmarquee.artwork.local import LocalArtwork
from openmarquee.models import GameIdentity


def test_override_priority_and_content_identity(tmp_path: Path) -> None:
    root = tmp_path / "artwork"
    (root / "arcade").mkdir(parents=True)
    Image.new("RGB", (3, 2), "red").save(root / "arcade/game.png")
    override = root / "other.jpg"
    Image.new("RGB", (3, 2), "blue").save(override)
    game = GameIdentity("manual", "arcade", "Game")
    provider = LocalArtwork(root, {"arcade/game": Path("other.jpg")})

    first = asyncio.run(provider.resolve(game))
    assert first is not None
    assert first.provenance == "other.jpg"
    assert first.media_type == "image/jpeg"
    Image.new("RGB", (3, 2), "green").save(override)
    second = asyncio.run(provider.resolve(game))
    assert second is not None and second.asset_id != first.asset_id
    override.unlink()
    fallback = asyncio.run(provider.resolve(game))
    assert fallback is not None and fallback.provenance == "arcade/game.png"


def test_symlink_cannot_escape_root(tmp_path: Path) -> None:
    root = tmp_path / "artwork"
    (root / "arcade").mkdir(parents=True)
    outside = tmp_path / "private.png"
    Image.new("RGB", (3, 2), "red").save(outside)
    (root / "arcade/game.png").symlink_to(outside)
    provider = LocalArtwork(root, {})
    assert asyncio.run(provider.resolve(GameIdentity("manual", "arcade", "Game"))) is None
