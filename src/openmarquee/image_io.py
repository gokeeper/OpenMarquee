import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image

MAX_IMAGE_BYTES = 16 * 1024 * 1024


class ImageInputError(ValueError):
    """Image data cannot be safely read or decoded."""


def read_image_file(path: Path) -> bytes:
    if not path.is_file():
        raise OSError(f"not a regular image file: {path}")
    with path.open("rb") as stream:
        data = stream.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageInputError("image exceeds 16 MiB")
    return data


def write_png(frame: Image.Image, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and not output.is_file():
        raise OSError(f"PNG output is not a regular file: {output}")
    temporary = None
    try:
        with NamedTemporaryFile(dir=output.parent, prefix=".openmarquee-", delete=False) as stream:
            temporary = Path(stream.name)
            frame.save(stream, format="PNG")
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
