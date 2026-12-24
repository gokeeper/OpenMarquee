"""A first physical check of the standalone firmware's 128x32 panel target."""

import json
from time import perf_counter

from PIL import Image, ImageDraw, ImageFont

from .config import IPixelSettings, panel_address
from .displays import ipixel
from .models import DisplaySpec


def pattern() -> Image.Image:
    """Keep the reference frame pixel-exact, independent of artwork and render settings."""
    frame = Image.new("RGB", (128, 32))
    draw = ImageDraw.Draw(frame)
    draw.rectangle((0, 0, 127, 31), outline="white")
    frame.paste("red", (0, 0, 8, 8))
    frame.paste("lime", (120, 0, 128, 8))
    frame.paste("blue", (0, 24, 8, 32))
    frame.paste("yellow", (120, 24, 128, 32))
    for y in range(8, 24):
        for x in range(5, 21):
            if (x + y) % 2:
                draw.point((x, y), fill="white")
    draw.text((64, 16), "128x32", font=ImageFont.load_default(size=20), fill="white", anchor="mm")
    draw.rectangle((105, 14, 115, 17), fill="white")
    draw.polygon([(115, 8), (123, 16), (115, 23)], fill="white")
    return frame


async def run_panel_test(address: str | None) -> None:
    if address is None:
        print("Scanning for iPixel panels for 5 seconds...")
        devices = await ipixel.discover()
        if not devices:
            raise OSError(
                "No LED candidates. Power on the panel and close the phone app. "
                "For other names use panel-test --address with the Bluetooth address."
            )
        for index, (candidate, name) in enumerate(devices, 1):
            print(f"{index}. {json.dumps(name)} ({candidate})")
        try:
            choice = input("Choose a panel number to send the test pattern, or Enter to cancel: ")
        except EOFError:
            return
        if not choice:
            return
        if not choice.isdecimal() or not 1 <= int(choice) <= len(devices):
            raise ValueError("Invalid panel number")
        address = devices[int(choice) - 1][0]

    display = ipixel.IPixelDisplay(
        DisplaySpec(128, 32), IPixelSettings(panel_address(address), None)
    )
    print("Connecting and checking dimensions...")
    try:
        await display.connect()
        print(f"Controller 0x{display.controller_type:02X}, 128x32 RGB")
        frame = pattern()
        start = perf_counter()
        await display.show(frame)
        print(f"Test pattern acknowledged in {(perf_counter() - start) * 1000:.0f} ms")
    finally:
        await display.disconnect()
    print("Check red/green above blue/yellow, checkerboard on left, arrow pointing right.")
