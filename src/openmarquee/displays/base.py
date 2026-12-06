from typing import Protocol, runtime_checkable

from PIL import Image


class DisplayConfigurationError(ValueError):
    """The connected display does not match its configuration."""


class DisplayBackend(Protocol):
    async def connect(self) -> None: ...
    async def show(self, frame: Image.Image) -> None: ...
    async def disconnect(self) -> None: ...


@runtime_checkable
class ConnectionAwareDisplay(Protocol):
    @property
    def is_connected(self) -> bool: ...
