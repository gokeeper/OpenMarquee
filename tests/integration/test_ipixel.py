from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from openmarquee.cli import main

ADDRESS = "11:22:33:44:55:66"


class Panel:
    def __init__(self) -> None:
        self.active = 0
        self.connections = 0
        self.device_type = 134
        self.acknowledge_images = True
        self.brightness: list[int] = []
        self.images: list[bytes] = []


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch) -> Panel:
    session = pytest.importorskip("pypixelcolor.lib.device_session")
    panel = Panel()

    class Client:
        def __init__(self, address: str, disconnected_callback: Callable[..., None]) -> None:
            assert address == ADDRESS
            self.disconnected_callback = disconnected_callback
            self.notify: Callable[..., None]
            self.window = bytearray()

        async def connect(self) -> None:
            assert panel.active == 0
            panel.active += 1
            panel.connections += 1

        async def disconnect(self) -> None:
            panel.active -= 1
            self.disconnected_callback(self)

        async def start_notify(self, uuid: str, callback: Callable[..., None]) -> None:
            self.notify = callback

        async def stop_notify(self, uuid: str) -> None:
            pass

        async def write_gatt_char(self, uuid: str, data: bytes, *, response: bool) -> None:
            assert response and len(data) <= 244
            if not self.window and data[:4] == b"\x08\x00\x01\x80":
                self.notify(None, bytes([0, 0, 0, 0, panel.device_type]))
            elif not self.window and data[:4] == b"\x05\x00\x04\x80":
                panel.brightness.append(data[4])
                self.notify(None, b"\x05\x00\x00\x00\x00")
            else:
                self.window.extend(data)
                if len(self.window) == int.from_bytes(self.window[:2], "little"):
                    assert self.window[14] == 0  # Temporary image slot.
                    panel.images.append(bytes(self.window[15:]))
                    self.window.clear()
                    if panel.acknowledge_images:
                        self.notify(None, b"\x05\x00\x00\x00\x03")

    original = session.send_plan

    async def send_plan(client, plan, ack_mgr):
        return await original(client, plan, ack_mgr, ack_timeout=0.02)

    monkeypatch.setattr(session, "BleakClient", Client)
    monkeypatch.setattr(session, "send_plan", send_plan)
    return panel


@pytest.fixture
def ipixel_config(tmp_path: Path) -> list[str]:
    config = tmp_path / "config.yaml"
    config.write_text(
        f"display: {{type: ipixel, address: '{ADDRESS}', brightness: 25}}\n"
        "cache: {enabled: false}\n"
    )
    return ["--config", str(config)]


def test_ipixel_probe_and_show(
    panel: Panel, ipixel_config: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["doctor", *ipixel_config, "--check-display"]) == 0
    assert "Panel reachable, reported dimensions 128x32" in capsys.readouterr().out
    assert panel.brightness == [] and panel.images == [] and panel.active == 0

    assert main(["show", *ipixel_config, "--system", "arcade", "--title", "Marquee"]) == 0
    assert panel.connections == 2 and panel.active == 0
    assert panel.brightness == [25]
    with Image.open(BytesIO(panel.images[0])) as image:
        assert image.size == (128, 32) and image.mode == "RGB"
        assert image.getbbox() is not None


def test_ipixel_dimension_mismatch_disconnects_before_upload(
    panel: Panel, ipixel_config: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    panel.device_type = 133
    assert main(["show", *ipixel_config, "--system", "arcade", "--title", "Marquee"]) == 1
    assert "reported 64x20, configured display is 128x32" in capsys.readouterr().err
    assert panel.connections == 1 and panel.active == 0
    assert panel.brightness == [] and panel.images == []


def test_ipixel_missing_ack_retries_and_reports_failure(
    panel: Panel, ipixel_config: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    panel.acknowledge_images = False
    assert main(["show", *ipixel_config, "--system", "arcade", "--title", "Marquee"]) == 1
    result = capsys.readouterr()
    assert "upload failed" in result.err
    assert result.out == ""
    assert panel.connections == 3 and panel.active == 0
    assert len(panel.images) == 3 and len(set(panel.images)) == 1


def test_discovery_lists_only_scan_candidates(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    scanner = pytest.importorskip("pypixelcolor.scanner")

    async def scan(*, timeout: float) -> list[SimpleNamespace]:
        assert timeout == 5.0
        return [
            SimpleNamespace(address=ADDRESS, name="LED Matrix"),
            SimpleNamespace(address="22:33:44:55:66:77", name="Other device"),
        ]

    monkeypatch.setattr(scanner.BleakScanner, "discover", scan)
    assert main(["discover"]) == 0
    assert capsys.readouterr().out == f'{ADDRESS} "LED Matrix"\n'


@pytest.mark.parametrize("device_type", [134, 140])
def test_panel_pattern(
    panel: Panel,
    device_type: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    panel.device_type = device_type

    async def discover():
        return [("00:00:00:00:00:00", "LED 1"), (ADDRESS, "LED 2")]

    monkeypatch.setattr("openmarquee.displays.ipixel.discover", discover)
    monkeypatch.setattr("builtins.input", lambda _: "2")
    assert main(["panel-test"]) == 0
    output = capsys.readouterr().out
    assert f"Controller 0x{device_type:02X}, 128x32 RGB" in output
    assert "Test pattern acknowledged" in output
    assert panel.active == 0 and panel.brightness == [] and len(panel.images) == 1
    with Image.open(BytesIO(panel.images[0])) as frame:
        assert frame.mode == "RGB" and frame.size == (128, 32)
        assert frame.getpixel((0, 0)) == (255, 0, 0)
        assert frame.getpixel((127, 0)) == (0, 255, 0)
        assert frame.getpixel((0, 31)) == (0, 0, 255)
        assert frame.getpixel((127, 31)) == (255, 255, 0)
        for x in range(5, 21):
            for y in range(8, 24):
                assert frame.getpixel((x, y)) == (255 * ((x + y) % 2),) * 3


def test_panel_cancel_and_bad_selection(panel: Panel, monkeypatch: pytest.MonkeyPatch) -> None:
    async def discover():
        return [(ADDRESS, "LED 1")]

    monkeypatch.setattr("openmarquee.displays.ipixel.discover", discover)
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert main(["panel-test"]) == 0
    monkeypatch.setattr("builtins.input", lambda _: "0")
    assert main(["panel-test"]) == 1
    assert main(["panel-test", "--address", "invalid"]) == 1
    assert panel.connections == 0


def test_panel_direct_address_errors(panel: Panel, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["panel-test", "--address", ADDRESS]
    panel.device_type = 133
    assert main(args) == 1
    assert panel.images == [] and panel.active == 0
    assert "reported 64x20" in capsys.readouterr().err
    panel.device_type = 134
    panel.acknowledge_images = False
    assert main(args) == 1
    assert panel.active == 0 and len(panel.images) == 1
    result = capsys.readouterr()
    assert "acknowledged" not in result.out and "upload failed" in result.err
