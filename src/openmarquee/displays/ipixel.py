import asyncio
from contextlib import suppress
from importlib import import_module
from io import BytesIO
from types import ModuleType

from PIL import Image

from ..config import IPixelSettings
from ..models import DisplaySpec
from .base import DisplayConfigurationError


def _optional_module(name: str) -> ModuleType:
    try:
        return import_module(name)
    except ImportError:
        raise DisplayConfigurationError(
            "Install the BLE extra from the repository with pip install '.[ipixel]'"
        ) from None


async def discover() -> list[tuple[str, str]]:
    scanner = _optional_module("pypixelcolor.scanner")
    bleak_error = _optional_module("bleak.exc").BleakError
    try:
        devices = await scanner.scan_devices()
    except (bleak_error, OSError, RuntimeError):
        raise OSError(
            "Bluetooth scan failed. Check that BlueZ and the adapter are available"
        ) from None
    return sorted((device.address, device.name) for device in devices)


class IPixelDisplay:
    def __init__(self, spec: DisplaySpec, settings: IPixelSettings) -> None:
        self._spec = spec
        self._settings = settings
        self._new_session = _optional_module("pypixelcolor.lib.device_session").DeviceSession
        self._commands = _optional_module("pypixelcolor.commands").COMMANDS
        self._bleak_error = _optional_module("bleak.exc").BleakError
        self._session = None
        self._brightness_applied = False

    @property
    def is_connected(self) -> bool:
        return self._session is not None and bool(self._session.is_connected)

    @property
    def controller_type(self) -> int:
        if self._session is None or not self.is_connected:
            raise OSError("iPixel Color panel disconnected")
        return self._session.get_device_info().device_type

    async def connect(self) -> None:
        if self.is_connected:
            return
        self._session = session = self._new_session(self._settings.address)
        self._brightness_applied = False
        try:
            info = await session.connect()
        except asyncio.CancelledError:
            with suppress(OSError):
                await self.disconnect()
            raise
        except (self._bleak_error, RuntimeError, OSError, ValueError):
            raise OSError(
                "Could not connect to the iPixel Color panel or read its dimensions"
            ) from None
        if (info.width, info.height) != (self._spec.width, self._spec.height):
            raise DisplayConfigurationError(
                f"iPixel panel reported {info.width}x{info.height}, "
                f"configured display is {self._spec.width}x{self._spec.height} "
                f"(controller 0x{info.device_type:02X})"
            )

    async def show(self, frame: Image.Image) -> None:
        session = self._session
        if session is None or not session.is_connected:
            raise OSError("iPixel Color panel disconnected")
        size = (self._spec.width, self._spec.height)
        if frame.mode != self._spec.color_mode or frame.size != size:
            raise DisplayConfigurationError(
                "Frame must match the iPixel Color panel dimensions and RGB mode"
            )
        encoded = BytesIO()
        frame.save(encoded, format="PNG")
        brightness = self._settings.brightness
        try:
            if brightness is not None and not self._brightness_applied:
                if not await session.execute_command(self._commands["set_brightness"], brightness):
                    raise RuntimeError("brightness command failed")
                self._brightness_applied = True
            if not await session.execute_command(
                self._commands["send_image_hex"], encoded.getvalue().hex(), ".png", save_slot=0
            ):
                raise RuntimeError("image command failed")
        except (self._bleak_error, OSError, RuntimeError):
            raise OSError("iPixel Color upload failed or was not acknowledged") from None

    async def disconnect(self) -> None:
        session, self._session = self._session, None
        if session is not None and session.is_connected:
            try:
                await session.disconnect()
            except (self._bleak_error, OSError, RuntimeError):
                raise OSError("Could not close the iPixel Color connection") from None
