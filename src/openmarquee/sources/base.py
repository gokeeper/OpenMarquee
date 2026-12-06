from collections.abc import AsyncGenerator
from typing import Protocol

from ..models import GameEvent


class GameSource(Protocol):
    def events(self) -> AsyncGenerator[GameEvent, None]: ...
