import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from PIL import Image

SOURCE = Path(__file__).resolve().parents[2] / "src"


def wait_until(predicate: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 4
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("daemon did not reach the expected state")
        time.sleep(0.01)


def test_cli_offline_daemon_and_render(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        "source: {poll_interval: 0.02}\ndisplay: {width: 96, height: 16}\nidle: {policy: blank}\n"
    )
    art = tmp_path / "artwork/arcade/example game.png"
    art.parent.mkdir(parents=True)
    Image.new("RGB", (48, 8), "red").save(art)
    output = tmp_path / "preview.png"
    event = tmp_path / "game-event.json"
    flags = ["-S"] if sys.flags.no_site else []
    command = [sys.executable, *flags, "-m", "openmarquee"]
    paths = [str(SOURCE)]
    if existing := os.environ.get("PYTHONPATH"):
        paths.append(existing)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(paths)}

    def update(payload: dict[str, str]) -> None:
        temporary = event.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload))
        temporary.replace(event)

    doctor = subprocess.run(
        [*command, "doctor", "--config", str(config)],
        env=env,
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "96x16 RGB" in doctor.stdout and not output.exists()
    log_file = tmp_path / "daemon.log"
    update({"state": "playing", "system": "arcade", "title": "Example Game"})
    with (
        log_file.open("w") as log_stream,
        subprocess.Popen(
            [*command, "run", "--config", str(config)],
            env=env,
            cwd=tmp_path,
            stderr=log_stream,
        ) as process,
    ):
        try:
            wait_until(output.is_file)
            with Image.open(output) as frame:
                assert frame.size == (96, 16) and frame.mode == "RGB"
                assert frame.getpixel((48, 8)) == (255, 0, 0)
            timestamp = output.stat().st_mtime_ns
            event.write_text("{")
            wait_until(lambda: '"event": "source_unavailable"' in log_file.read_text())
            assert output.stat().st_mtime_ns == timestamp
            update({"state": "playing", "system": "arcade", "title": "EXAMPLE  GAME"})
            wait_until(lambda: '"event": "source_recovered"' in log_file.read_text())
            assert output.stat().st_mtime_ns == timestamp
            update({"state": "playing", "system": "arcade", "title": "Missing Game"})
            wait_until(lambda: output.stat().st_mtime_ns != timestamp)
            with Image.open(output) as frame:
                assert frame.getbbox() is not None
                assert all(r == g == b for r, g, b in frame.get_flattened_data())
            timestamp = output.stat().st_mtime_ns
            update({"state": "idle"})
            wait_until(lambda: output.stat().st_mtime_ns != timestamp)
            with Image.open(output) as frame:
                assert frame.getbbox() is None
        finally:
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                raise
    assert process.returncode == 0
    records = [json.loads(line) for line in log_file.read_text().splitlines()]
    assert sum(record["event"] == "frame_displayed" for record in records) == 3
    assert any(record["event"] == "source_unavailable" for record in records)
    assert any(record["event"] == "source_recovered" for record in records)
    subprocess.run(
        [
            *command,
            "show",
            "--config",
            str(config),
            "--system",
            "arcade",
            "--title",
            "Example Game",
        ],
        env=env,
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    with Image.open(output) as frame:
        assert frame.getpixel((48, 8)) == (255, 0, 0)
    enlarged = tmp_path / "enlarged.png"
    subprocess.run(
        [
            *command,
            "render",
            "--input",
            str(art),
            "--output",
            str(enlarged),
            "--width",
            "64",
            "--height",
            "16",
            "--scale",
            "3",
        ],
        env=env,
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    with Image.open(enlarged) as frame:
        assert frame.size == (192, 48)
