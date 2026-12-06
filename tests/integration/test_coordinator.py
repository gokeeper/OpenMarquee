import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from openmarquee.artwork.base import ArtworkResult
from openmarquee.coordinator import Coordinator
from openmarquee.displays.virtual import VirtualDisplay
from openmarquee.models import DisplaySpec, GameEvent, GameIdentity
from openmarquee.renderer import Renderer


def playing(title: str) -> GameEvent:
    return GameEvent("playing", GameIdentity("manual", "arcade", title), datetime.now(UTC))


class Artwork:
    def __init__(self) -> None:
        self.requests: list[str] = []

    async def resolve(self, game: GameIdentity) -> ArtworkResult | None:
        self.requests.append(game.title)
        return None


def test_duplicate_identity_and_unknown_hold_png(tmp_path: Path) -> None:
    async def scenario() -> None:
        spec = DisplaySpec(64, 16)
        output = tmp_path / "frame.png"
        uploaded = asyncio.Event()
        artwork = Artwork()
        calls = []

        class Display(VirtualDisplay):
            async def show(self, frame: Image.Image) -> None:
                await super().show(frame)
                calls.append(frame)
                uploaded.set()

        async def events() -> AsyncIterator[GameEvent]:
            yield playing("Game One")
            await uploaded.wait()
            yield playing("GAME ONE")
            yield GameEvent("unknown", None, datetime.now(UTC))
            yield playing("Game One")
            yield GameEvent("idle", None, datetime.now(UTC))

        await asyncio.wait_for(
            Coordinator(artwork, Renderer(spec), Display(spec, output)).run(events()), timeout=2
        )

        assert artwork.requests == ["Game One"]
        assert len(calls) == 1
        with Image.open(output) as png:
            assert png.size == (64, 16) and png.mode == "RGB"
            assert png.getbbox() is not None

    asyncio.run(scenario())


def test_new_game_cancels_stale_artwork() -> None:
    async def scenario() -> None:
        first_started = asyncio.Event()
        first_cancelled = asyncio.Event()
        spec = DisplaySpec()
        renderer = Renderer(spec)
        frames = []

        class SlowArtwork(Artwork):
            async def resolve(self, game: GameIdentity) -> ArtworkResult | None:
                if game.title == "Game A":
                    first_started.set()
                    try:
                        await asyncio.Future()
                    finally:
                        first_cancelled.set()
                return await super().resolve(game)

        class Display:
            async def connect(self) -> None:
                pass

            async def show(self, frame: Image.Image) -> None:
                frames.append(frame)

            async def disconnect(self) -> None:
                pass

        async def events() -> AsyncIterator[GameEvent]:
            yield playing("Game A")
            await first_started.wait()
            yield playing("Game B")
            yield playing("Game C")

        artwork = SlowArtwork()
        await asyncio.wait_for(Coordinator(artwork, renderer, Display()).run(events()), 2)
        assert first_cancelled.is_set()
        assert artwork.requests == ["Game C"]
        assert [frame.tobytes() for frame in frames] == [renderer.text("Game C").tobytes()]

    asyncio.run(scenario())


def test_display_retry_reconnects_and_replays_frame(tmp_path: Path) -> None:
    async def scenario() -> None:
        spec = DisplaySpec()
        renderer = Renderer(spec)
        output = tmp_path / "frame.png"
        attempts: list[str] = []

        class FlakyDisplay(VirtualDisplay):
            async def connect(self) -> None:
                attempts.append("connect")
                await super().connect()

            async def show(self, frame: Image.Image) -> None:
                attempts.append("show")
                if attempts.count("show") == 1:
                    raise OSError("temporary display failure")
                await super().show(frame)

            async def disconnect(self) -> None:
                attempts.append("disconnect")

        async def events() -> AsyncIterator[GameEvent]:
            yield playing("Replay")

        artwork = Artwork()
        await asyncio.wait_for(
            Coordinator(artwork, renderer, FlakyDisplay(spec, output)).run(events()), 2
        )
        assert attempts == ["connect", "show", "disconnect", "connect", "show", "disconnect"]
        assert artwork.requests == ["Replay"]
        with Image.open(output) as frame:
            assert frame.tobytes() == renderer.text("Replay").tobytes()

    asyncio.run(scenario())


def test_inflight_upload_finishes_before_latest_frame(tmp_path: Path) -> None:
    async def scenario() -> None:
        spec = DisplaySpec()
        renderer = Renderer(spec)
        started = asyncio.Event()
        release = asyncio.Event()
        calls: list[bytes] = []

        class BlockingDisplay(VirtualDisplay):
            async def show(self, frame: Image.Image) -> None:
                if not started.is_set():
                    started.set()
                    await release.wait()
                await super().show(frame)
                calls.append(frame.tobytes())

        async def events() -> AsyncIterator[GameEvent]:
            yield playing("First Game")
            await started.wait()
            yield playing("Interim Game")
            yield playing("Newest Game")
            release.set()

        await asyncio.wait_for(
            Coordinator(Artwork(), renderer, BlockingDisplay(spec, tmp_path / "frame.png")).run(
                events()
            ),
            2,
        )
        assert calls == [
            renderer.text("First Game").tobytes(),
            renderer.text("Newest Game").tobytes(),
        ]

    asyncio.run(scenario())


@pytest.mark.parametrize("idle", [False, True])
def test_disconnected_display_replays_when_source_is_quiet(
    idle: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("openmarquee.coordinator.LINK_CHECK_INTERVAL", 0.01)

    async def scenario() -> None:
        artwork = Artwork()
        frames: asyncio.Queue[bytes] = asyncio.Queue()

        class Display:
            is_connected = False

            async def connect(self) -> None:
                self.is_connected = True

            async def show(self, frame: Image.Image) -> None:
                await frames.put(frame.tobytes())

            async def disconnect(self) -> None:
                self.is_connected = False

        display = Display()

        async def events() -> AsyncIterator[GameEvent]:
            yield playing("Replay")
            initial = await frames.get()
            if idle:
                yield GameEvent("idle", None, datetime.now(UTC))
            await asyncio.sleep(0.03)
            display.is_connected = False
            assert await frames.get() == initial

        await asyncio.wait_for(
            Coordinator(artwork, Renderer(DisplaySpec()), display).run(events()), 2
        )
        assert artwork.requests == ["Replay"]

    asyncio.run(scenario())
