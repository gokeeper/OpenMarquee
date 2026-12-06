import os
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image, ImageOps

MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000


class ImageInputError(ValueError):
    """Image data cannot be safely read or decoded."""


def decode_artwork(data: bytes) -> tuple[Image.Image, str]:
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageInputError("image exceeds 16 MiB")
    try:
        with Image.open(BytesIO(data), formats=("PNG", "JPEG")) as source:
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise ImageInputError("image exceeds 16 megapixels")
            media_type = "image/png" if source.format == "PNG" else "image/jpeg"
            return ImageOps.exif_transpose(source).convert("RGBA"), media_type
    except ImageInputError:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        raise ImageInputError("cannot decode PNG or JPEG artwork") from error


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
