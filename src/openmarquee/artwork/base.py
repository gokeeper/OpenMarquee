from dataclasses import dataclass
from typing import Protocol

from ..models import GameIdentity


@dataclass(frozen=True, slots=True)
class ArtworkResult:
    data: bytes
    media_type: str
    provider: str
    asset_id: str
    provenance: str
    region: str | None = None
    attribution: str | None = None


class ArtworkProvider(Protocol):
    async def resolve(self, game: GameIdentity) -> ArtworkResult | None: ...
