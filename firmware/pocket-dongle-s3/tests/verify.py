"""Exercise firmware parsers and artwork without a dongle or API credentials."""

import argparse
import json
import os
import pty
import select
import shlex
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

PROJECT = Path(__file__).resolve().parents[1]
USB_HELPER = PROJECT.parents[1] / "mister" / "OpenMarquee.sh"
sys.path.insert(0, str(PROJECT.parents[1] / "src"))

from openmarquee.sources.mister_monitor import parse_snapshot  # noqa: E402
from openmarquee.sources.mister_ssh import (  # noqa: E402
    _READ_COMMAND,
    Snapshot,
    _parse_file,
    identify,
)


def compile_harness(idf: Path, build: Path) -> Path:
    host = PROJECT / "tests" / "host"
    main = PROJECT / "main"
    cjson = idf / "components" / "json" / "cJSON"
    jpeg = PROJECT / "managed_components" / "espressif__esp_jpeg" / "include"
    mjson = PROJECT / "managed_components" / "jef-sure__mjson" / "src"
    arcade = PROJECT.parents[1] / "src/openmarquee/artwork/screenscraper-arcade-systems.txt"
    catalog_source = build / "arcade_systems.c"
    catalog_source.write_text(
        "const char _binary_screenscraper_arcade_systems_txt_start[] = "
        + json.dumps(arcade.read_text())
        + ";\n"
    )
    libs = subprocess.check_output(
        ["pkg-config", "--cflags", "--libs", "libpng", "openssl", "zlib"], text=True
    )
    output = build / "verify"
    subprocess.run(
        [
            os.environ.get("CC", "cc"),
            "-std=gnu17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-Wno-unused-but-set-variable",  # mjson's local string/number counters
            "-DCJSON_NESTING_LIMIT=24",
            "-DMJSON_ENABLE_PRINT=0",
            "-DMJSON_ENABLE_BASE64=0",
            "-DMJSON_ENABLE_RPC=0",
            "-DMJSON_ENABLE_PRETTY=0",
            "-DMJSON_ENABLE_MERGE=0",
            "-DMJSON_ENABLE_NEXT=0",
            '-DSD_ROOT="sd"',
            *[f"-I{path}" for path in (host, main, cjson, jpeg, mjson)],
            str(host / "verify.c"),
            str(host / "http_client.c"),
            *[
                str(main / f"{name}.c")
                for name in (
                    "artwork",
                    "font",
                    "http",
                    "mister_parse",
                    "mister_usb",
                    "panel_protocol",
                    "screenscraper",
                    "screenscraper_parse",
                )
            ],
            str(cjson / "cJSON.c"),
            str(mjson / "mjson.c"),
            str(catalog_source),
            *shlex.split(libs),
            "-lm",
            "-o",
            str(output),
        ],
        check=True,
    )
    return output


def expected(event):
    number = {"unknown": 0, "idle": 1, "playing": 2}[event.state]
    if event.game is None:
        return f"{number}\n\n\n\n\n"
    game = event.game
    filename = game.mra_name or game.rom_name or ""
    arcade_rom = game.rom_name if game.system == "arcade" else None
    return f"{number}\n{game.system}\n{game.title}\n{filename}\n{arcade_rom or ''}\n"


def check_monitors(run, build: Path, recordings: list[Path]) -> None:
    # Replay snapshots in Monitor's wire format, including a sequence reset and a menu transition.
    arcade = {
        "seq": 11,
        "core": "Arcade",
        "game": "Galaga (Midway, Set 1)",
        "game_path": "/media/fat/_Arcade/Galaga (Midway, Set 1).mra",
        "is_arcade": True,
    }
    snapshots = [
        arcade,
        {**arcade, "core_raw": "GaLaGa"},
        {**arcade, "core_raw": "../galaga"},
        {**arcade, "core_raw": "a" * 65},
        {**arcade, "core_raw": "Arcade"},
        {**arcade, "game_path": "/_Arcade/Galaga (Namco).mra"},
        {
            "seq": 1,
            "core": "NES",
            "game_system": "Nintendo NES/Famicom",
            "game": "240pTestSuite",
            "game_path": "/media/fat/games/NES/240pTestSuite.nes",
            "is_arcade": False,
        },
        {"seq": 2, "core": "NES", "game": "", "is_arcade": False},
        {"seq": 3, "core": "Menu", "game": "", "is_arcade": False},
    ]
    path = build / "monitor.json"
    for snapshot in snapshots:
        data = json.dumps(snapshot).encode()
        path.write_bytes(data)
        assert run("monitor", path) == expected(parse_snapshot(data))
    for recording in recordings:
        assert run("monitor", recording) == expected(parse_snapshot(recording.read_bytes()))
    path.write_text('{"seq":3,"unchanged":true}')
    assert run("monitor", path, check=False).returncode == 2


def ssh_game(data: bytes):
    fields = data.split(b"\0")
    assert len(fields) == 13 and fields[-1] == b""
    return identify(Snapshot(*(_parse_file(fields[i], fields[i + 1]) for i in range(0, 12, 2))))


def check_serial(env: dict[str, str], frame: bytes, enabled: bool) -> None:
    master, slave = pty.openpty()

    def expect(data: bytes) -> None:
        received = b""
        while len(received) < len(data):
            assert select.select([master], [], [], 4)[0], "USB helper timed out"
            received += os.read(master, 4096)
        assert received == data

    try:
        with subprocess.Popen(
            ["bash", USB_HELPER, "--once", os.ttyname(slave)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as helper:
            try:
                expect(b"\nOM1?\n")
                if enabled:
                    os.write(master, b"boot messages\r\nOM1 READY\r\n")
                    expect(frame)
                    os.write(master, b"Command too long or contains a control character.\r\n")
                    expect(b"\nOM1?\n")
                    # A late acknowledgment must not count toward the two fresh samples.
                    os.write(master, b"OM1 OK\r\nOM1 READY\r\n")
                    expect(frame)
                    os.write(master, b"OM1 INVALID\r\n")
                    expect(b"\nOM1?\n")
                    os.write(master, b"OM1 READY\r\n")
                    for _ in range(2):
                        expect(frame)
                        os.write(master, b"OM1 OK\r\n")
                else:
                    os.write(master, b"OM1 DISABLED\r\n")
                assert helper.wait(timeout=4) == (0 if enabled else 1)
                assert not select.select([master], [], [], 0)[0]
            finally:
                if helper.poll() is None:
                    helper.kill()
    finally:
        os.close(master)
        os.close(slave)


def check_ssh_and_usb(run, build: Path, recordings: list[Path]) -> None:
    state = build / "mister-tmp"
    state.mkdir()
    command = _READ_COMMAND.replace("/tmp/", f"{state}/")
    env = {**os.environ, "OPENMARQUEE_STATE_DIR": str(state)}

    def capture(name, **files):
        for path in state.iterdir():
            path.unlink()
        for field, (sequence, value) in files.items():
            path = state / field
            path.write_text(value + "\n")
            timestamp = 1700000000 * 10**9 + sequence * 10000
            os.utime(path, ns=(timestamp, timestamp))
        path = build / name
        path.write_bytes(subprocess.check_output(["sh", "-c", command], input=b"snapshot\n"))
        frame = subprocess.check_output(["bash", USB_HELPER, "--snapshot"], env=env)
        assert frame == b"OM1 " + path.read_bytes().hex().encode() + b"\n"
        return path

    menu = capture("menu.wire", CORENAME=(1, "Menu"))
    mra = "/media/fat/_Arcade/Galaga (Midway, Set 1).mra"
    arcade = capture("arcade.wire", CORENAME=(3, "galaga"), STARTPATH=(2, mra))
    serial = capture(
        "serial.wire", CORENAME=(3, "GaLaGa"), STARTPATH=(2, mra), GAMEID=(3, "Serial: galaga")
    )
    conflict = capture(
        "conflict.wire", CORENAME=(3, "galaga"), STARTPATH=(2, mra), GAMEID=(3, "Serial: other")
    )
    loading = capture("loading.wire", CORENAME=(3, "galaga"), STARTPATH=(4, mra))
    nes = {
        "CORENAME": (9, "NES"),
        "STARTPATH": (8, "/media/fat/_Console/NES.rbf"),
        "CURRENTPATH": (10, "240pTestSuite.nes"),
        "FULLPATH": (10, "/media/fat/games/NES"),
    }
    playing = capture("nes.wire", **nes, FILESELECT=(11, "selected"))
    browsing = capture("browsing.wire", **nes, FILESELECT=(12, "active"))
    for path in (menu, arcade, serial, conflict, loading, playing, browsing, *recordings):
        wire = path.read_bytes()
        result = expected(ssh_game(wire))
        assert run("ssh", path, path) == result
        assert run("usb", wire.hex(), wire.hex()) == result
    for before, after in ((menu, arcade), (arcade, playing), (playing, browsing)):
        assert run("ssh", before, after) == "0\n\n\n\n\n"
        assert run("usb", before.read_bytes().hex(), after.read_bytes().hex()) == "0\n\n\n\n\n"
    quoted = capture("quoted.wire", CORENAME=(3, "sf2ce"), STARTPATH=(2, "SF II'\nclear\n.mra"))
    frame = b"OM1 " + quoted.read_bytes().hex().encode() + b"\n"
    check_serial(env, frame, enabled=False)
    check_serial(env, frame, enabled=True)


def check_artwork(run, build: Path) -> None:
    (build / "sd").mkdir()
    with Image.new("RGBA", (300, 60)) as image:
        image.paste((0, 255, 0, 255), (120, 0, 180, 60))
        image.save(build / "narrow.png")
    with Image.new("RGBA", (200, 100)) as image:
        image.paste((255, 100, 0, 128), (25, 25, 175, 75))
        image.save(build / "input.png")
    run("artwork")
    run("cache")
    assert (build / "rendered.png").read_bytes() == (build / "cached.png").read_bytes()
    metadata = list((build / "sd" / "openmarquee").glob("*.json"))
    assert len(metadata) == 1
    attribution = json.loads(metadata[0].read_text())
    assert attribution["source"] == "screenscraper"
    assert attribution["attribution"] == "ScreenScraper and contributors"
    assert attribution["url"].endswith("gameid=2")
    assert attribution["media"] == "wheel(us)"
    with Image.open(build / "rendered.png") as image:
        assert image.size == (128, 32)
        assert image.mode == "RGB"
        assert image.getpixel((0, 0)) == (0, 0, 0)
        assert image.getpixel((64, 16)) == (128, 50, 0)
        assert image.getbbox() == (16, 0, 112, 32)
    with Image.open(build / "title.png") as image:
        assert image.size == (128, 32) and image.getbbox()
    # Older firmware used an unsuffixed name. Show a cached wheel while upgrading.
    current = metadata[0]
    legacy = current.with_name(current.name.removesuffix("-v2.json") + ".json")
    legacy.write_bytes(current.read_bytes())
    current.with_suffix(".png").rename(legacy.with_suffix(".png"))
    run("legacy")
    assert (build / "rendered.png").read_bytes() == (build / "cached.png").read_bytes()
    legacy.write_text(json.dumps({**attribution, "media": "marquee"}))
    run("cache")
    legacy.with_suffix(".png").write_bytes(b"corrupted")
    run("corrupt-cache")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    idf_path = os.environ.get("IDF_PATH")
    parser.add_argument("--idf-path", type=Path, default=idf_path, required=not idf_path)
    parser.add_argument("--monitor-recording", type=Path, action="append", default=[])
    parser.add_argument("--ssh-recording", type=Path, action="append", default=[])
    args = parser.parse_args()
    with TemporaryDirectory(prefix="openmarquee-s3-verify-") as work:
        build = Path(work)
        binary = compile_harness(args.idf_path.resolve(), build)

        def run(*params, check=True):
            command = [binary, *params]
            if check:
                return subprocess.check_output(command, text=True, cwd=build)
            return subprocess.run(command, cwd=build, check=False)

        check_monitors(run, build, [p.resolve() for p in args.monitor_recording])
        check_ssh_and_usb(run, build, [p.resolve() for p in args.ssh_recording])
        run("http")
        check_artwork(run, build)
        run("sets")
        run("protocol")
    print("Passed MiSTer replay, HTTP streaming, ScreenScraper mocks, PNG cache and iPixel checks.")


if __name__ == "__main__":
    main()
