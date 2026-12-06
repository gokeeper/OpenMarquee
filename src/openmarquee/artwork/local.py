import asyncio
import hashlib
import logging
from collections.abc import Mapping
from pathlib import Path

from ..image_io import ImageInputError, decode_artwork, read_image_file
from ..models import GameIdentity
from .base import ArtworkResult

log = logging.getLogger(__name__)
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")


class LocalArtwork:
    def __init__(self, directory: Path, overrides: Mapping[str, Path]) -> None:
        self.directory = directory
        self.overrides = overrides

    async def resolve(self, game: GameIdentity) -> ArtworkResult | None:
        return await asyncio.to_thread(self._resolve, game)

    def _resolve(self, game: GameIdentity) -> ArtworkResult | None:
        key = game.artwork_key
        candidates = [Path(f"{key}{suffix}") for suffix in IMAGE_SUFFIXES]
        if (override := self.overrides.get(key)) is not None:
            candidates.insert(0, override)
        try:
            root = self.directory.resolve()
        except (OSError, RuntimeError) as error:
            log.warning("artwork_unreadable", extra={"details": {"error": type(error).__name__}})
            return None
        for candidate in dict.fromkeys(candidates):
            try:
                path = (root / candidate).resolve()
                if not path.is_relative_to(root):
                    log.warning("artwork_outside_root")
                    continue
                if not path.is_file():
                    continue
                data = read_image_file(path)
                _, media_type = decode_artwork(data)
            except (OSError, RuntimeError, ImageInputError) as error:
                log.warning(
                    "artwork_unreadable", extra={"details": {"error": type(error).__name__}}
                )
                continue
            return ArtworkResult(
                data=data,
                media_type=media_type,
                provider="local",
                asset_id=hashlib.sha256(data).hexdigest(),
                provenance=path.relative_to(root).as_posix(),
                region=game.region,
            )
        return None
