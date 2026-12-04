from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from openmarquee.image_io import ImageInputError
from openmarquee.models import DisplaySpec
from openmarquee.renderer import Renderer, RenderSettings


def png(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


@pytest.mark.parametrize("size", [(64, 16), (96, 16), (128, 32), (37, 21), (1, 1)])
def test_rgb_dimensions(size: tuple[int, int]) -> None:
    frame = Renderer(DisplaySpec(*size)).image(png(Image.new("RGB", (8, 4), "red")))
    assert frame.mode == "RGB"
    assert frame.size == size


@pytest.mark.parametrize(
    ("art_size", "bounds"), [((40, 10), (2, 5, 62, 20)), ((10, 40), (29, 2, 35, 24))]
)
def test_contain_trims_transparent_padding_and_preserves_ratio(
    art_size: tuple[int, int], bounds: tuple[int, int, int, int]
) -> None:
    image = Image.new("RGBA", (100, 100), (27, 90, 12, 0))
    width, height = art_size
    ImageDraw.Draw(image).rectangle((20, 30, 19 + width, 29 + height), fill=(200, 100, 40, 128))
    frame = Renderer(DisplaySpec(64, 26), RenderSettings(margin=2)).image(png(image))
    assert frame.getbbox() == bounds
    assert frame.getpixel((32, 13)) == (100, 50, 20)


def test_jpeg_exif_orientation() -> None:
    image = Image.new("RGB", (40, 12), "red")
    exif = image.getexif()
    exif[274] = 6
    buffer = BytesIO()
    image.save(buffer, "JPEG", exif=exif)
    frame = Renderer(DisplaySpec(64, 32)).image(buffer.getvalue())
    assert frame.getbbox() == (27, 0, 37, 32)


def test_empty_and_invalid_images() -> None:
    renderer = Renderer(DisplaySpec())
    assert renderer.image(png(Image.new("RGBA", (80, 80)))).getbbox() is None
    with pytest.raises(ImageInputError):
        renderer.image(b"bad image")


@pytest.mark.parametrize(
    "title",
    [
        "Short",
        "Very long title with many words and a very long subtitle",
        "タイトル with accents Éléphant and naïve",
        "Unbroken" * 20,
    ],
)
def test_text_is_deterministic_and_inside_the_margin(title: str) -> None:
    renderer = Renderer(DisplaySpec(64, 16), RenderSettings(margin=1))
    frame = renderer.text(title)
    assert frame.tobytes() == renderer.text(title).tobytes()
    assert (bounds := frame.getbbox()) is not None
    assert 1 <= bounds[0] < bounds[2] <= 63
    assert 1 <= bounds[1] < bounds[3] <= 15
