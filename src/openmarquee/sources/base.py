from collections.abc import AsyncIterator
from typing import Protocol

from ..models import GameEvent


class GameSource(Protocol):
    def events(self) -> AsyncIterator[GameEvent]: ...
