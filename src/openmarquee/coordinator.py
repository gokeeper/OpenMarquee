import asyncio
import hashlib
import logging
import random
from collections.abc import AsyncIterable
from time import monotonic

from PIL import Image
from PIL import __version__ as pillow_version

from .artwork.base import ArtworkProvider, ArtworkResult
from .artwork.cache import ArtworkCache, cache_key
from .displays.base import ConnectionAwareDisplay, DisplayBackend, DisplayConfigurationError
from .image_io import ImageInputError
from .models import GameEvent, GameIdentity, IdlePolicy
from .renderer import IMAGE_RENDER_VERSION, Renderer

log = logging.getLogger(__name__)
LINK_CHECK_INTERVAL = 1.0


class Coordinator:
    def __init__(
        self,
        artwork: ArtworkProvider,
        renderer: Renderer,
        display: DisplayBackend,
        idle_policy: IdlePolicy = "hold",
        cache: ArtworkCache | None = None,
    ) -> None:
        self.artwork = artwork
        self.renderer = renderer
        self.display = display
        self.idle_policy = idle_policy
        self.cache = cache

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
                return await asyncio.to_thread(self._render_asset, asset), asset.provider
        except (OSError, ImageInputError) as error:
            log.warning("artwork_unavailable", extra={"details": {"error": type(error).__name__}})
        return await asyncio.to_thread(self.renderer.text, game.title), "text"

    def _render_asset(self, asset: ArtworkResult) -> Image.Image:
        if self.cache is None:
            return self.renderer.image(asset.data)
        spec = self.renderer.spec
        settings = self.renderer.settings
        size = (spec.width, spec.height)
        key = cache_key(
            IMAGE_RENDER_VERSION,
            pillow_version,
            hashlib.sha256(asset.data).hexdigest(),
            size,
            settings.margin,
            settings.background,
            spec.color_mode,
        )
        if (pixels := self.cache.frame(key)) is not None and len(
            pixels
        ) == spec.width * spec.height * 3:
            return Image.frombytes(spec.color_mode, size, pixels)
        frame = self.renderer.image(asset.data)
        self.cache.store_frame(key, frame.tobytes())
        return frame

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
        desired: tuple[Image.Image, bytes] | None = None
        displayed: tuple[Image.Image, bytes] | None = None
        failure: OSError | DisplayConfigurationError | None = None
        link = self.display if isinstance(self.display, ConnectionAwareDisplay) else None
        try:
            async with asyncio.TaskGroup() as group:
                receiver = group.create_task(receive())
                while failure is None and not (finished and latest is processed):
                    if link is not None and connected:
                        # The driver updates local connection state from the BLE callback.
                        try:
                            await asyncio.wait_for(changed.wait(), timeout=LINK_CHECK_INTERVAL)
                        except TimeoutError:
                            pass
                        if not link.is_connected:
                            await self._disconnect()
                            connected = False
                            last_hash = None
                    else:
                        await changed.wait()
                    changed.clear()
                    event = latest
                    if event is None:
                        continue
                    if event is not processed:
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
                            desired = displayed if link is not None else None
                        else:
                            desired = (frame, hashlib.sha256(frame.tobytes()).digest())
                    if desired is None:
                        continue
                    frame, digest = desired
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
                                displayed = desired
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
                        except DisplayConfigurationError as error:
                            await self._disconnect()
                            connected = False
                            failure = error
                            receiver.cancel()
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
                            if link is not None:
                                delay *= random.uniform(0.8, 1.0)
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
