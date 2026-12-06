import asyncio
import os
import signal
import subprocess
import sys
import time
from contextlib import aclosing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from PIL import Image

from openmarquee.cli import main
from openmarquee.models import DisplaySpec
from openmarquee.renderer import Renderer
from openmarquee.sources.mister_monitor import MAX_SNAPSHOT_BYTES, MonitorSource
from openmarquee.sources.mister_ssh import SSHSource

SOURCE = Path(__file__).resolve().parents[2] / "src"


def _check_daemon_frame(config: Path) -> None:
    output = config.parent / "preview.png"
    flags = ["-S"] if sys.flags.no_site else []
    paths = [str(SOURCE)]
    if existing := os.environ.get("PYTHONPATH"):
        paths.append(existing)
    with subprocess.Popen(
        [sys.executable, *flags, "-m", "openmarquee", "run", "--config", str(config)],
        cwd=config.parent,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(paths)},
    ) as process:
        try:
            deadline = time.monotonic() + 5
            while not output.exists():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise AssertionError("daemon did not render the MiSTer game event")
                time.sleep(0.02)
            with Image.open(output) as frame:
                assert frame.tobytes() == Renderer(DisplaySpec()).text("Example").tobytes()
        finally:
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                raise
        assert process.returncode == 0


def test_mister_monitor_probe_and_recovery(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    menu = b'{"seq":0,"core":"Menu","game":"","is_arcade":false}'
    playing = (
        b'{"seq":0,"core":"Arcade","game":"Example",'
        b'"game_path":"/arcade/Example.mra","is_arcade":true}'
    )
    response = (200, menu)
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            paths.append(self.path)
            status, data = response
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            config = tmp_path / "config.yaml"
            config.write_text(f"source:\n  type: mister_monitor\n  base_url: {base_url}\n")
            assert main(["doctor", "--config", str(config)]) == 0
            assert not paths
            assert main(["doctor", "--check-source", "--config", str(config)]) == 0
            assert "Source reachable, game state idle" in capsys.readouterr().out
            assert not (tmp_path / "preview.png").exists()

            async def scenario() -> None:
                nonlocal response
                async with aclosing(MonitorSource(base_url, 0.01, 1).events()) as events:
                    assert (await anext(events)).state == "idle"
                    response = (200, b"0" * (MAX_SNAPSHOT_BYTES + 1))
                    assert (await anext(events)).state == "unknown"
                    # Full snapshots remain valid even when the server restarts at a lower seq.
                    response = (200, playing)
                    event = await anext(events)
                    assert event.game is not None and event.game.mra_name == "Example.mra"
                    response = (503, b"offline")
                    assert (await anext(events)).state == "unknown"
                    response = (200, menu)
                    assert (await anext(events)).state == "idle"

            asyncio.run(asyncio.wait_for(scenario(), timeout=4))
            response = (200, playing)
            _check_daemon_frame(config)
            assert set(paths) == {"/status/snapshot"}
        finally:
            server.shutdown()
            worker.join()


def test_mister_ssh_reuses_session_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Run the real read-only shell command against a temporary MiSTer filesystem.
    remote = tmp_path / "remote"
    remote.mkdir()
    tools = tmp_path / "bin"
    tools.mkdir()
    calls = tmp_path / "ssh-pids"
    ssh = tools / "ssh"
    ssh.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        f"with open({str(calls)!r}, 'a') as log:\n"
        "    log.write(f'{os.getpid()}\\n')\n"
        f'command = sys.argv[-1].replace("/tmp/", {str(remote) + "/"!r})\n'
        'os.execl("/bin/sh", "sh", "-c", command)\n'
    )
    ssh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    (remote / "CORENAME").write_text("Menu")
    (remote / "FILESELECT").write_text("active")

    async def scenario() -> None:
        async with aclosing(SSHSource("mister", 0.01, 2).events()) as events:
            assert (await anext(events)).state == "unknown"
            assert (await anext(events)).state == "idle"
            (remote / "STARTPATH").write_text("/media/fat/_Arcade/Example.mra")
            (remote / "CORENAME").write_text("example")
            assert (await anext(events)).state == "unknown"
            event = await anext(events)
            assert event.game is not None and event.game.mra_name == "Example.mra"
            (pid,) = calls.read_text().splitlines()
            os.kill(int(pid), signal.SIGTERM)
            assert (await anext(events)).state == "unknown"
            assert (await anext(events)).game == event.game
            assert len(calls.read_text().splitlines()) == 2

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    config = tmp_path / "config.yaml"
    config.write_text("source: {type: mister_ssh, ssh_host: mister, poll_interval: 0.02}\n")
    _check_daemon_frame(config)
