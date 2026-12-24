import asyncio
import math
import re
from collections.abc import AsyncGenerator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import PurePosixPath

from ..models import GameEvent
from .mister import SourceError, game_event, poll_events, state_event, system_key

MAX_FIELD_BYTES = 2048
SECOND_NS = 1_000_000_000
ROM_EXTENSIONS = {"nes": {".nes"}, "snes": {".sfc", ".smc"}}

# Each request returns a timestamp and content pair for each fixed path.
# The command runs inside one OpenSSH session and ends when its input closes.
_READ_COMMAND = r"""
while IFS= read -r request; do
    [ "$request" = snapshot ] || exit 1
    for path in /tmp/CORENAME /tmp/STARTPATH /tmp/FILESELECT \
                /tmp/CURRENTPATH /tmp/FULLPATH /tmp/GAMEID; do
        if [ -f "$path" ] && [ -r "$path" ]; then
            stamp=$(stat -c '%Y:%y' "$path") || exit 1
            value=$(head -c 2049 "$path") || exit 1
            printf '%s\000%s\000' "$stamp" "$value"
        else
            printf '\000\000'
        fi
    done
done
"""


@dataclass(frozen=True, slots=True)
class StateFile:
    value: str
    changed_ns: int


@dataclass(frozen=True, slots=True)
class Snapshot:
    core: StateFile
    start: StateFile
    selection: StateFile
    current: StateFile
    full: StateFile
    game_id: StateFile


def _parse_file(stamp: bytes, data: bytes) -> StateFile:
    if not stamp and not data:
        return StateFile("", 0)
    try:
        epoch, _, readable = stamp.decode("ascii").partition(":")
        fraction = re.search(r"\d\d:\d\d:\d\d[.,]([0-9]{1,9})", readable)
        nanoseconds = int(fraction[1].ljust(9, "0")) if fraction else 0
        return StateFile(data.decode("utf-8").strip(), int(epoch) * SECOND_NS + nanoseconds)
    except ValueError as error:
        raise SourceError("SSH returned malformed MiSTer state") from error


def identify(snapshot: Snapshot) -> GameEvent:
    core = snapshot.core.value
    if core.casefold() == "menu":
        return state_event("idle")
    start = PurePosixPath(snapshot.start.value)
    if not core or not start.name or snapshot.start.changed_ns > snapshot.core.changed_ns:
        return state_event("unknown")
    if start.suffix.lower() == ".mra":
        # Recent firmware also writes the arcade set name to GAMEID.
        lines = snapshot.game_id.value.casefold().splitlines()
        fresh = snapshot.game_id.changed_ns >= snapshot.start.changed_ns
        matching = fresh and f"serial: {core.casefold()}" in lines
        if snapshot.start.changed_ns < snapshot.core.changed_ns - 30 * SECOND_NS and not matching:
            return state_event("unknown")
        conflict = fresh and not matching and any(line.startswith("serial:") for line in lines)
        return game_event(
            "arcade", start.stem, start.name, arcade=True, set_name="" if conflict else core
        )

    system = system_key(core)
    extensions = ROM_EXTENSIONS.get(system)
    if not extensions or snapshot.selection.value != "selected":
        return state_event("unknown")
    paths_changed = (snapshot.current.changed_ns, snapshot.full.changed_ns)
    if (
        min(paths_changed) < snapshot.start.changed_ns
        or max(paths_changed) > snapshot.selection.changed_ns
    ):
        return state_event("unknown")
    if not snapshot.current.value or not snapshot.full.value:
        return state_event("unknown")
    current = PurePosixPath(snapshot.current.value)
    full = PurePosixPath(snapshot.full.value)
    if current.suffix and current.suffix.lower() not in extensions:
        return state_event("unknown")
    if (
        current.suffix.lower() in extensions
        and full.suffix.lower() in extensions
        and current.name != full.name
    ):
        return state_event("unknown")
    rom = full if full.suffix.lower() in extensions else current
    if rom.suffix.lower() not in extensions:
        return state_event("unknown")
    return game_event(system, rom.stem, rom.name)


class _SSHConnection:
    def __init__(self, host: str, timeout: float) -> None:
        self.host = host
        self.timeout = timeout
        self.process: asyncio.subprocess.Process | None = None

    async def _start(self) -> asyncio.subprocess.Process:
        try:
            self.process = await asyncio.create_subprocess_exec(
                "ssh",
                "-T",
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                "ClearAllForwardings=yes",
                "-o",
                "ForwardAgent=no",
                "-o",
                f"ConnectTimeout={math.ceil(self.timeout)}",
                "--",
                self.host,
                _READ_COMMAND,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=MAX_FIELD_BYTES + 1,
            )
        except FileNotFoundError as error:
            raise SourceError("OpenSSH client (ssh) was not found") from error
        return self.process

    async def read(self) -> Snapshot:
        try:
            async with asyncio.timeout(self.timeout):
                process = self.process or await self._start()
                assert process.stdin is not None and process.stdout is not None
                process.stdin.write(b"snapshot\n")
                await process.stdin.drain()
                fields = []
                for _ in range(6):
                    stamp = (await process.stdout.readuntil(b"\0"))[:-1]
                    data = (await process.stdout.readuntil(b"\0"))[:-1]
                    if len(data) > MAX_FIELD_BYTES:
                        raise SourceError("MiSTer state field exceeds 2 KiB")
                    fields.append(_parse_file(stamp, data))
                return Snapshot(*fields)
        except TimeoutError as error:
            raise SourceError("SSH snapshot timed out") from error
        except asyncio.LimitOverrunError as error:
            raise SourceError("MiSTer state field exceeds 2 KiB") from error
        except asyncio.IncompleteReadError as error:
            raise SourceError("SSH session closed before a snapshot was received") from error
        except SourceError:
            raise
        except OSError as error:
            raise SourceError("could not open or write to the SSH session") from error

    async def close(self) -> None:
        process, self.process = self.process, None
        if process is not None:
            with suppress(ProcessLookupError):
                process.kill()
            if process.stdin is not None:
                process.stdin.close()
            if process.stdout is not None:
                await process.stdout.read()
            await process.wait()


class SSHSource:
    def __init__(self, host: str, poll_interval: float, timeout: float) -> None:
        self.host = host
        self.poll_interval = poll_interval
        self.timeout = timeout

    async def probe(self) -> GameEvent:
        connection = _SSHConnection(self.host, self.timeout)
        try:
            return identify(await connection.read())
        finally:
            await connection.close()

    async def events(self) -> AsyncGenerator[GameEvent, None]:
        connection = _SSHConnection(self.host, self.timeout)
        previous: Snapshot | None = None

        async def poll() -> GameEvent:
            nonlocal previous
            try:
                snapshot = await connection.read()
            except SourceError:
                previous = None
                await connection.close()
                raise
            stable = snapshot == previous
            previous = snapshot
            # A core transition can update these files in separate writes.
            return identify(snapshot) if stable else state_event("unknown")

        try:
            async for event in poll_events("mister_ssh", poll, self.poll_interval):
                yield event
        finally:
            await connection.close()
