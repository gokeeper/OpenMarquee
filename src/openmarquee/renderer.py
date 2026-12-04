from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .image_io import MAX_IMAGE_BYTES, ImageInputError
from .models import DisplaySpec

MAX_IMAGE_PIXELS = 16_000_000
Font = ImageFont.FreeTypeFont | ImageFont.ImageFont
Bounds = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class RenderSettings:
    margin: int = 0
    background: tuple[int, int, int] = (0, 0, 0)
    font_path: Path | None = None


def _font(path: Path | None, size: int) -> Font:
    if path is not None:
        if not path.is_file():
            raise OSError(f"not a regular font file: {path}")
        return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size=size)


class Renderer:
    def __init__(self, spec: DisplaySpec, settings: RenderSettings | None = None) -> None:
        if settings is None:
            settings = RenderSettings()
        if type(settings.margin) is not int or not 0 <= settings.margin * 2 < min(
            spec.width, spec.height
        ):
            raise ValueError("render.margin must leave at least one pixel on each axis")
        if settings.font_path is not None:
            _font(settings.font_path, 8)
        self.spec = spec
        self.settings = settings
        self.width = spec.width - 2 * settings.margin
        self.height = spec.height - 2 * settings.margin

    def blank(self) -> Image.Image:
        return Image.new("RGB", (self.spec.width, self.spec.height), self.settings.background)

    def image(self, data: bytes) -> Image.Image:
        if len(data) > MAX_IMAGE_BYTES:
            raise ImageInputError("image exceeds 16 MiB")
        try:
            with Image.open(BytesIO(data), formats=("PNG", "JPEG")) as source:
                if source.width * source.height > MAX_IMAGE_PIXELS:
                    raise ImageInputError("image exceeds 16 megapixels")
                art = ImageOps.exif_transpose(source).convert("RGBA")
        except ImageInputError:
            raise
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
            raise ImageInputError("cannot decode PNG or JPEG artwork") from error

        canvas = self.blank()
        bounds = art.getbbox()
        if bounds is None:
            return canvas
        art = art.crop(bounds)
        scale = min(self.width / art.width, self.height / art.height)
        size = (max(1, round(art.width * scale)), max(1, round(art.height * scale)))
        art = art.resize(size, Image.Resampling.LANCZOS)
        position = ((canvas.width - art.width) // 2, (canvas.height - art.height) // 2)
        result = canvas.convert("RGBA")
        result.alpha_composite(art, position)
        return result.convert("RGB")

    def text(self, title: str) -> Image.Image:
        canvas = self.blank()
        draw = ImageDraw.Draw(canvas)
        title = " ".join(title.split())
        if not title:
            return canvas
        for candidate in self._text_options(title):
            font = _font(self.settings.font_path, min(8, self.height))
            try:
                bounds = draw.multiline_textbbox((0, 0), candidate, font=font, align="center")
            except UnicodeEncodeError:
                title = title.encode("ascii", errors="replace").decode("ascii")
                return self.text(title)
            if self._fits(bounds):
                break
        else:
            candidate = title
            for length in range(len(candidate), 0, -1):
                shortened = candidate[:length].rstrip() + "..."
                bounds = draw.multiline_textbbox((0, 0), shortened, font=font, align="center")
                if self._fits(bounds):
                    candidate = shortened
                    break
            else:
                return canvas

        # Search for the largest fitting font for the chosen line layout.
        low, high = min(8, self.height) + 1, self.height * 2
        while low <= high:
            size = (low + high) // 2
            trial = _font(self.settings.font_path, size)
            trial_bounds = draw.multiline_textbbox((0, 0), candidate, font=trial, align="center")
            if self._fits(trial_bounds):
                font, bounds = trial, trial_bounds
                low = size + 1
            else:
                high = size - 1
        left, top, right, bottom = bounds
        position = (
            (canvas.width - (right - left)) // 2 - left,
            (canvas.height - (bottom - top)) // 2 - top,
        )
        ink = "black" if sum(self.settings.background) > 384 else "white"
        draw.multiline_text(position, candidate, fill=ink, font=font, align="center")
        return canvas

    def _fits(self, bounds: Bounds) -> bool:
        left, top, right, bottom = bounds
        return right - left <= self.width and bottom - top <= self.height

    @staticmethod
    def _text_options(title: str) -> tuple[str, ...]:
        spaces = [index for index, char in enumerate(title) if char == " "]
        if spaces:
            middle = min(spaces, key=lambda index: abs(len(title) // 2 - index))
            return title, f"{title[:middle]}\n{title[middle + 1 :]}"
        return (title,)
