"""Generate a transparent, synthetic logo for the offline quickstart."""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artwork/arcade/example game.png"))
    output = parser.parse_args().output
    image = Image.new("RGBA", (520, 160))
    draw = ImageDraw.Draw(image)
    draw.polygon([(25, 80), (80, 25), (135, 80), (80, 135)], fill="#22dfc4")
    draw.polygon([(55, 86), (91, 48), (84, 76), (105, 76), (68, 113), (76, 86)], fill="#0c2855")
    draw.text(
        (152, 78), "EXAMPLE GAME", fill="#fcd768", font=ImageFont.load_default(size=46), anchor="lm"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, format="PNG")
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
