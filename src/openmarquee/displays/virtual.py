import asyncio
from pathlib import Path

from PIL import Image

from ..image_io import write_png
from ..models import DisplaySpec


class VirtualDisplay:
    def __init__(self, spec: DisplaySpec, output: Path) -> None:
        self.spec = spec
        self.output = output

    async def connect(self) -> None:
        await asyncio.to_thread(self.output.parent.mkdir, parents=True, exist_ok=True)

    async def show(self, frame: Image.Image) -> None:
        if frame.mode != self.spec.color_mode or frame.size != (self.spec.width, self.spec.height):
            raise ValueError("frame must match the display's RGB dimensions")
        await asyncio.to_thread(write_png, frame, self.output)

    async def disconnect(self) -> None:
        pass
