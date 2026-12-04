import asyncio
import hashlib
import logging
from collections.abc import AsyncIterable
from time import monotonic

from PIL import Image

from .artwork.base import ArtworkProvider
from .displays.base import DisplayBackend
from .image_io import ImageInputError
from .models import GameEvent, GameIdentity, IdlePolicy
from .renderer import Renderer

log = logging.getLogger(__name__)


class Coordinator:
    def __init__(
        self,
        artwork: ArtworkProvider,
        renderer: Renderer,
        display: DisplayBackend,
        idle_policy: IdlePolicy = "hold",
    ) -> None:
        self.artwork = artwork
        self.renderer = renderer
        self.display = display
        self.idle_policy = idle_policy

    async def _prepare(self, event: GameEvent) -> Image.Image | None:
        game = event.game
        if game is None:
            return self.renderer.blank() if self.idle_policy == "blank" else None
        started = monotonic()
        frame, provider = await self._render_game(game)
        log.info(
            "frame_rendered",
            extra={"details": {"provider": provider, "elapsed_ms": (monotonic() - started) * 1000}},
        )
        return frame

    async def _render_game(self, game: GameIdentity) -> tuple[Image.Image, str]:
        try:
            asset = await self.artwork.resolve(game)
            if asset is not None:
                return await asyncio.to_thread(self.renderer.image, asset.data), asset.provider
        except (OSError, ImageInputError) as error:
            log.warning("artwork_unavailable", extra={"details": {"error": type(error).__name__}})
        return await asyncio.to_thread(self.renderer.text, game.title), "text"

    async def _disconnect(self) -> None:
        try:
            await self.display.disconnect()
        except OSError as error:
            log.warning(
                "display_disconnect_failed", extra={"details": {"error": type(error).__name__}}
            )

    async def run(self, events: AsyncIterable[GameEvent]) -> None:
        changed = asyncio.Event()
        latest: GameEvent | None = None
        finished = False
        preparing: asyncio.Task[Image.Image | None] | None = None

        async def receive() -> None:
            nonlocal latest, finished
            previous: tuple[str, str | None] | None = None
            try:
                async for event in events:
                    if event.state == "unknown":
                        continue
                    key = (event.state, event.game.key if event.game else None)
                    if key == previous:
                        continue
                    previous = key
                    latest = event
                    if preparing is not None:
                        preparing.cancel()
                    changed.set()
                    log.info(
                        "game_changed",
                        extra={
                            "details": {
                                "state": event.state,
                                "title": event.game.title if event.game else None,
                            }
                        },
                    )
            finally:
                finished = True
                changed.set()

        async def show_if_current(event: GameEvent, frame: Image.Image) -> bool:
            if latest is not event:
                return False
            await self.display.show(frame)
            return True

        connected = False
        last_hash: bytes | None = None
        processed: GameEvent | None = None
        failure: OSError | None = None
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(receive())
                while not (finished and latest is processed):
                    await changed.wait()
                    changed.clear()
                    event = latest
                    if event is processed or event is None:
                        continue
                    preparing = asyncio.create_task(self._prepare(event))
                    try:
                        frame = await preparing
                    except asyncio.CancelledError:
                        task = asyncio.current_task()
                        if task is not None and task.cancelling():
                            raise
                        continue
                    finally:
                        preparing = None
                    if latest is not event:
                        continue
                    processed = event
                    if frame is None:
                        continue
                    digest = hashlib.sha256(frame.tobytes()).digest()
                    attempt = 0
                    while latest is event and digest != last_hash:
                        try:
                            if not connected:
                                await self.display.connect()
                                connected = True
                            started = monotonic()
                            upload = asyncio.create_task(show_if_current(event, frame))
                            try:
                                uploaded = await asyncio.shield(upload)
                            except asyncio.CancelledError:
                                await asyncio.gather(upload, return_exceptions=True)
                                raise
                            if uploaded:
                                last_hash = digest
                                log.info(
                                    "frame_displayed",
                                    extra={
                                        "details": {
                                            "elapsed_ms": (monotonic() - started) * 1000,
                                        }
                                    },
                                )
                            break
                        except OSError as error:
                            attempt += 1
                            log.warning(
                                "display_failed",
                                extra={
                                    "details": {
                                        "attempt": attempt,
                                        "error": type(error).__name__,
                                    }
                                },
                            )
                            await self._disconnect()
                            connected = False
                            last_hash = None
                            if latest is not event:
                                break
                            if finished and attempt >= 3:
                                failure = error
                                break
                            delay = min(0.25 * 2 ** min(attempt - 1, 5), 5.0)
                            try:
                                await asyncio.wait_for(changed.wait(), timeout=delay)
                            except TimeoutError:
                                pass
                            # Completion may wake a retry without changing the target.
                            if latest is event:
                                changed.clear()
        finally:
            if connected:
                await self._disconnect()
        if failure is not None:
            raise failure
