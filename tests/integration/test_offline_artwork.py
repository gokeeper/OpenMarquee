import json
import os
import subprocess
import sys
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from PIL import Image

from openmarquee.cli import main

SOURCE = Path(__file__).resolve().parents[2] / "src"
_NO_NETWORK = """
import socket
import sys
from openmarquee.cli import main

def audit(event, args):
    if event == "socket.getaddrinfo" or (
        event == "socket.__new__" and args[1] in (socket.AF_INET, socket.AF_INET6)
    ):
        raise AssertionError("unexpected network access in offline process")

sys.addaudithook(audit)
raise SystemExit(main(sys.argv[1:]))
"""


def _offline(args: list[str], home: Path) -> None:
    paths = [str(SOURCE)]
    if existing := os.environ.get("PYTHONPATH"):
        paths.append(existing)
    flags = ["-S"] if sys.flags.no_site else []
    subprocess.run(
        [sys.executable, *flags, "-c", _NO_NETWORK, *args],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(paths)},
        cwd=home,
        check=True,
        timeout=10,
    )


def test_screen_scraper_artwork_survives_restart_without_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        "cache: {directory: ./cache}\n"
        "artwork: {screenscraper: {enabled: true, game_ids: {nes/example: 321}}}\n"
    )
    output = tmp_path / "preview.png"
    args = ["--config", str(config)]
    show = [
        "show",
        "--system",
        "nes",
        "--title",
        "Example (USA)",
        "--rom-name",
        "Example (USA).nes",
        *args,
    ]
    image = BytesIO()
    Image.new("RGB", (16, 4), "red").save(image, "PNG")
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("jeuInfos.php"):
            assert request.url.params["gameid"] == "321"
            data = json.dumps(
                {
                    "response": {
                        "jeu": {
                            "id": "321",
                            "systeme": {"id": "3"},
                            "medias": [{"type": "wheel", "region": "wor"}],
                        }
                    }
                }
            ).encode()
        else:
            assert request.url.params["media"] == "wheel(wor)"
            data = image.getvalue()
        return httpx.Response(200, stream=httpx.ByteStream(data))

    monkeypatch.setenv("OPENMARQUEE_SS_DEV_ID", "mock-id")
    monkeypatch.setenv("OPENMARQUEE_SS_DEV_PASSWORD", "mock-secret")
    monkeypatch.delenv("OPENMARQUEE_SS_USER", raising=False)
    monkeypatch.delenv("OPENMARQUEE_SS_PASSWORD", raising=False)
    real_client = httpx.AsyncClient
    with monkeypatch.context() as patch:
        patch.setattr(
            httpx,
            "AsyncClient",
            lambda **options: real_client(transport=httpx.MockTransport(handle), **options),
        )
        assert main(show) == 0
    assert calls == ["/api2/jeuInfos.php", "/api2/mediaJeu.php"]
    assert Image.open(output).getpixel((64, 16)) == (255, 0, 0)

    capsys.readouterr()
    assert main(["cache", "stats", *args]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["assets"]["entries"] == stats["frames"]["entries"] == 1
    assert main(["cache", "clear", "--scope", "frames", *args]) == 0
    # Re-render from the stored original with the provider configured and sockets blocked.
    _offline(show, tmp_path)
    assert Image.open(output).getpixel((64, 16)) == (255, 0, 0)

    local = tmp_path / "artwork/nes/example %28usa%29.nes.png"
    local.parent.mkdir(parents=True)
    for color, expected in [("blue", (0, 0, 255)), ("green", (0, 128, 0))]:
        Image.new("RGB", (16, 4), color).save(local)
        _offline(show, tmp_path)
        assert Image.open(output).getpixel((64, 16)) == expected
    local.unlink()

    config.write_text(config.read_text().replace("enabled: true", "enabled: false"))
    _offline(show, tmp_path)
    assert Image.open(output).getpixel((64, 16)) == (255, 0, 0)
    config.write_text(config.read_text() + "display: {width: 64, height: 16}\n")
    _offline(show, tmp_path)
    with Image.open(output) as smaller:
        assert smaller.size == (64, 16)
        assert smaller.getpixel((32, 8)) == (255, 0, 0)
    _offline(["show", "--system", "nes", "--title", "Uncached", *args], tmp_path)
    with Image.open(output) as fallback:
        assert fallback.getbbox() is not None
        assert all(r == g == b for r, g, b in fallback.get_flattened_data())


def test_only_authoritative_miss_is_negative_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("cache: {directory: ./cache}\nartwork: {screenscraper: {enabled: true}}\n")
    monkeypatch.setenv("OPENMARQUEE_SS_DEV_ID", "mock-id")
    monkeypatch.setenv("OPENMARQUEE_SS_DEV_PASSWORD", "mock-secret")
    monkeypatch.delenv("OPENMARQUEE_SS_USER", raising=False)
    monkeypatch.delenv("OPENMARQUEE_SS_PASSWORD", raising=False)
    real_client = httpx.AsyncClient
    statuses = iter((503, 404))
    calls = 0

    def handle(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(next(statuses))

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **options: real_client(transport=httpx.MockTransport(handle), **options),
    )
    args = ["--config", str(config)]
    show = ["show", "--system", "nes", "--title", "Missing", *args]
    assert main(show) == 0
    assert main(show) == 0
    assert main(show) == 0
    assert calls == 2
    capsys.readouterr()
    assert main(["cache", "stats", *args]) == 0
    assert json.loads(capsys.readouterr().out)["misses"]["entries"] == 1
