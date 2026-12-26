"""Perception: one camera and telemetry loop for every tool (AI engine LLD §19.5, review F2)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from conqueror_ai.adapters.bridge_ws import BridgeLink
from conqueror_ai.adapters.mjpeg_source import MjpegSource
from conqueror_ai.app.models import LocalModels, ModelOut, Models, ModelsDown
from conqueror_ai.app.perception import FrameHook, Perception
from conqueror_ai.app.tick_gate import TickGate
from conqueror_ai.app.world import World
from conqueror_ai.domain.camera import CameraModel
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.see import depth_due
from conqueror_ai.domain.types import Detection, Frame
from conqueror_ai.domain.vocabulary import Vocabulary
from tests.fake_bridge import FakeBridge
from tests.gates import held, let_go, take
from tests.test_map_app import CFG
from tests.test_objects import CAL
from tests.test_objects_app import GREY_JPEG


class SlowDetector:
    def detect(self, rgb: NDArray[np.uint8], cam: CameraModel | None) -> list[Detection]:
        time.sleep(0.5)  # a slow model, in its worker thread
        return []


def world() -> World:
    return World(CAL, CFG, None, frozenset(), {}, Limits(), None)


async def test_telemetry_flows_while_the_detector_runs() -> None:
    bridge = FakeBridge(jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0))
    await bridge.start()
    stop = asyncio.Event()
    p = Perception(
        BridgeLink("127.0.0.1", bridge.ws_port),
        MjpegSource("127.0.0.1", bridge.stream_port),
        world(),
        LocalModels(SlowDetector(), None),
        None,
    )
    try:
        p.start(stop)
        for _ in range(50):
            if p.last_telem_s > 0:
                break
            await asyncio.sleep(0.1)
        before = p.last_telem_s
        await p.next_picture(2.0)  # 0.5 s in the detector
        assert p.last_telem_s - before >= 0.3  # telemetry kept arriving meanwhile
    finally:
        stop.set()
        await p.close()
        await bridge.stop()


async def test_a_crashed_link_is_reported() -> None:
    cam = MjpegSource("127.0.0.1", 1)

    async def broken(stop: asyncio.Event) -> None:
        raise OSError("stream closed")

    cam.run = broken  # type: ignore[method-assign]
    stop = asyncio.Event()
    p = Perception(BridgeLink("127.0.0.1", 1), cam, world(), LocalModels(None, None), None)
    p.start(stop)
    await asyncio.sleep(0.2)
    failed = p.failure()
    stop.set()
    await p.close()
    assert failed is not None and "stream closed" in failed


async def test_one_picture_goes_through_once() -> None:
    bridge = FakeBridge(
        jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0), frames_for_s=0.15
    )  # a picture or so, then none
    await bridge.start()
    stop = asyncio.Event()
    p = Perception(
        BridgeLink("127.0.0.1", bridge.ws_port),
        MjpegSource("127.0.0.1", bridge.stream_port),
        world(),
        LocalModels(None, None),
        None,
    )
    try:
        p.start(stop)
        got = [await p.next_picture(1.0) for _ in range(6)]
        assert any(g is not None for g in got) and got[-1] is None  # the stream stopped: a timeout, no repeat
    finally:
        stop.set()
        await p.close()
        await bridge.stop()


async def test_an_undecodable_picture_is_no_picture() -> None:
    """Plan Z7 final review minor 4: a picture that doesn't decode returned "undecodable" and the tools
    redrew the previous frame as a new one; now it is no picture (None), as a timeout."""
    from tests.fake_bridge import JPEG

    bridge = FakeBridge(jpeg=JPEG, pan_tilt=(90.0, 90.0))  # not a real JPEG
    await bridge.start()
    stop = asyncio.Event()
    p = Perception(
        BridgeLink("127.0.0.1", bridge.ws_port),
        MjpegSource("127.0.0.1", bridge.stream_port),
        world(),
        LocalModels(None, None),
        None,
    )
    try:
        p.start(stop)
        got = [await p.next_picture(0.5) for _ in range(3)]
        assert got == [None, None, None] and p.world.last_frame is None
    finally:
        stop.set()
        await p.close()
        await bridge.stop()


class PersonAndToyDetector:
    def detect(self, rgb: NDArray[np.uint8], cam: CameraModel | None) -> list[Detection]:
        return [
            Detection("person", 0.9, (100.0, 0.0, 300.0, 400.0)),
            Detection("toy", 0.9, (150.0, 200.0, 200.0, 260.0)),  # inside the person
            Detection("box", 0.9, (400.0, 200.0, 450.0, 260.0)),
        ]


async def test_guard_runs_before_tracker() -> None:
    """A toy box over a person never reaches the tracker (design-notes §197)."""
    bridge = FakeBridge(jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0))
    await bridge.start()
    stop = asyncio.Event()
    w = world()
    seen: list[list[Detection]] = []
    real = w.on_picture

    def spy(
        f: Frame, rgb: NDArray[np.uint8], dets: list[Detection], cam: CameraModel | str | None = None
    ) -> CameraModel | str:
        seen.append(list(dets))
        return real(f, rgb, dets, cam)

    w.on_picture = spy  # type: ignore[method-assign]
    p = Perception(
        BridgeLink("127.0.0.1", bridge.ws_port),
        MjpegSource("127.0.0.1", bridge.stream_port),
        w,
        LocalModels(PersonAndToyDetector(), None),
        None,
    )
    try:
        p.start(stop)
        await p.next_picture(2.0)
        assert seen and [d.cls for d in seen[0]] == ["person", "box"]
        assert [d.cls for d in p.last_dets] == ["person", "box"]
    finally:
        stop.set()
        await p.close()
        await bridge.stop()


async def test_on_frame_called_with_depth_or_none() -> None:
    bridge = FakeBridge(jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0), frames_for_s=0.3)
    await bridge.start()
    stop = asyncio.Event()
    seen: list[tuple[int, tuple[int, ...], int, bool]] = []
    p = Perception(
        BridgeLink("127.0.0.1", bridge.ws_port),
        MjpegSource("127.0.0.1", bridge.stream_port),
        world(),
        LocalModels(None, None),
        None,
        on_frame=lambda cap_us, rgb, dets, inv, _cls: seen.append(
            (cap_us, rgb.shape, len(dets), inv is None)
        ),
    )
    try:
        p.start(stop)
        for _ in range(4):
            await p.next_picture(1.0)
        assert seen and all(s[1][2] == 3 and s[3] for s in seen)  # no depth model: inv None every picture
    finally:
        stop.set()
        await p.close()
        await bridge.stop()


async def test_on_frame_after_seeing_with_its_classes() -> None:
    """Plan Z11 (LLD §26.2): with a depth model the hook gets the picture's class picture (seen first)."""
    from tests.test_map_app import FloorDepth

    bridge = FakeBridge(jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0), frames_for_s=0.3)
    await bridge.start()
    stop = asyncio.Event()
    got: list[bool] = []
    depth = FloorDepth()
    p = Perception(
        BridgeLink("127.0.0.1", bridge.ws_port),
        MjpegSource("127.0.0.1", bridge.stream_port),
        World(CAL, CFG, depth, frozenset(), {}, Limits(), None),
        LocalModels(None, depth),
        None,
        on_frame=lambda cap_us, rgb, dets, inv, classes: got.append(classes is not None),
    )
    try:
        p.start(stop)
        used: list[bool] = []
        for _ in range(6):
            u = await p.next_picture(1.0)
            used.append(u is not None and not isinstance(u, str))
        assert len(got) == 6  # once per picture, used or not
        assert any(used) and all(g == u for g, u in zip(got, used, strict=True))  # classes only when used
    finally:
        stop.set()
        await p.close()
        await bridge.stop()


async def test_the_picture_goes_to_the_page_even_when_seeing_fails() -> None:
    """Final review M2: an error in seeing still sends that picture to the feed (then the error ends it)."""
    from tests.test_map_app import FloorDepth

    bridge = FakeBridge(jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0), frames_for_s=0.3)
    await bridge.start()
    stop = asyncio.Event()
    got: list[bool] = []
    depth = FloorDepth()
    w = World(CAL, CFG, depth, frozenset(), {}, Limits(), None)

    def broken(*_: object) -> None:
        raise RuntimeError("seeing broke")

    w.see = broken  # type: ignore[method-assign]
    p = Perception(
        BridgeLink("127.0.0.1", bridge.ws_port),
        MjpegSource("127.0.0.1", bridge.stream_port),
        w,
        LocalModels(None, depth),
        None,
        on_frame=lambda cap_us, rgb, dets, inv, classes: got.append(classes is None),
    )
    try:
        p.start(stop)
        raised, pictures = False, 0
        for _ in range(8):
            try:
                pictures += (await p.next_picture(1.0)) is not None
            except RuntimeError:
                pictures, raised = pictures + 1, True
                break
        assert raised and len(got) == pictures and all(got)  # the failing one went out too, no classes
    finally:
        stop.set()
        await p.close()
        await bridge.stop()


# ---- Perception owns its picture loop (review S-E6)
async def test_pictures_go_into_the_world_with_no_reader() -> None:
    """Between serve's words nobody reads: the loop still puts each picture into the World."""
    bridge = FakeBridge(jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0))
    await bridge.start()
    stop = asyncio.Event()
    w = world()
    p = Perception(
        BridgeLink("127.0.0.1", bridge.ws_port),
        MjpegSource("127.0.0.1", bridge.stream_port),
        w,
        LocalModels(None, None),
        None,
    )
    try:
        p.start(stop)
        for _ in range(100):
            if w.last_frame is not None and p.last_picture_s > 0:
                break
            await asyncio.sleep(0.02)
        assert w.last_frame is not None and p.last_picture_s > 0
        got = await p.next_picture(1.0)  # one finished since the reader last read: at once
        assert got is not None
    finally:
        stop.set()
        await p.close()
        await bridge.stop()


async def test_a_picture_never_goes_into_the_world_while_the_guard_is_held() -> None:
    """The World changes only under the guard (serve: the skill's tick gate): a 'tick' holding it in its
    thread keeps every picture out until it lets go (review S-E6 requirement 1)."""
    bridge = FakeBridge(jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0))
    await bridge.start()
    stop = asyncio.Event()
    w = world()
    gate = TickGate()
    calls: list[tuple[float, bool]] = []  # when on_picture ran, and whether the guard was held then
    real = w.on_picture

    def spy(
        f: Frame, rgb: NDArray[np.uint8], dets: list[Detection], cam: CameraModel | str | None = None
    ) -> CameraModel | str:
        calls.append((time.monotonic(), held(gate)))
        return real(f, rgb, dets, cam)

    w.on_picture = spy  # type: ignore[method-assign]
    p = Perception(
        BridgeLink("127.0.0.1", bridge.ws_port),
        MjpegSource("127.0.0.1", bridge.stream_port),
        w,
        LocalModels(None, None),
        None,
    )
    p.guard(gate)
    holds: list[float] = []

    def tick() -> None:  # a skill's tick in its worker thread
        with gate.ticking():
            holds.append(time.monotonic())
            time.sleep(0.4)
            holds.append(time.monotonic())

    try:
        p.start(stop)
        assert await p.next_picture(2.0) is not None
        await asyncio.to_thread(tick)
        await p.next_picture(1.0)
        assert calls and all(locked for _, locked in calls)  # each under the guard (the loop held it)
        assert not [t for t, _ in calls if holds[0] < t < holds[1]]  # none while the tick held it
    finally:
        stop.set()
        await p.close()
        await bridge.stop()


async def test_closing_while_waiting_for_the_guard_leaves_it_free() -> None:
    """The loop waits for a ticking skill off the event loop; closed meanwhile, the guard is not kept held."""
    bridge = FakeBridge(jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0))
    await bridge.start()
    stop = asyncio.Event()
    gate = TickGate()
    p = Perception(
        BridgeLink("127.0.0.1", bridge.ws_port),
        MjpegSource("127.0.0.1", bridge.stream_port),
        world(),
        LocalModels(None, None),
        None,
    )
    p.guard(gate)
    take(gate)  # a long tick
    try:
        p.start(stop)
        await asyncio.sleep(0.5)  # a picture is waiting for the guard
        assert p.world.last_frame is None
        stop.set()
        await p.close()
    finally:
        let_go(gate)
        await bridge.stop()
    assert take(gate, 1.0)  # the waiting thread took it and let it go
    let_go(gate)


async def test_a_question_taking_the_guard_on_the_loop_never_hangs() -> None:
    """The guard is only ever held by a thread that lets go by itself or by code on the event loop that
    doesn't await: a picture waiting for a tick must not take it in a thread that needs the loop to let go,
    or a question's copy of the run's memory (a blocking take on the loop) would hang the engine."""
    bridge = FakeBridge(jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0))
    await bridge.start()
    stop = asyncio.Event()
    gate = TickGate()
    p = Perception(
        BridgeLink("127.0.0.1", bridge.ws_port),
        MjpegSource("127.0.0.1", bridge.stream_port),
        world(),
        LocalModels(None, None),
        None,
    )
    p.guard(gate)

    def tick() -> None:
        with gate.ticking():
            time.sleep(0.3)

    try:
        p.start(stop)
        assert await p.next_picture(2.0) is not None
        ticking = asyncio.create_task(asyncio.to_thread(tick))
        await asyncio.sleep(0.1)  # a picture now waits for the tick
        time.sleep(0.4)  # the loop busy (a question) while the tick lets go
        got = take(gate, 0.5)  # a blocking take on the loop
        if got:
            let_go(gate)
        assert got
        await ticking
    finally:
        stop.set()
        await p.close()
        await bridge.stop()


class _FailOnceCam:
    """A camera whose first picture fails, then goes quiet."""

    def __init__(self) -> None:
        self.n = 0

    async def next_frame(self) -> Frame:
        self.n += 1
        if self.n == 1:
            raise RuntimeError("one bad picture")
        await asyncio.sleep(3600)
        raise AssertionError


async def test_a_picture_error_from_before_a_word_does_not_fail_it() -> None:
    """Review 2026-12-15: an error between words was kept and failed the next word's first picture (main said
    it and went on). `begin()` (a word starts) drops an error already waiting; a later one still raises."""
    p = Perception(None, _FailOnceCam(), world(), None, None, None)  # type: ignore[arg-type]
    stop = asyncio.Event()
    task = asyncio.create_task(p._pictures(stop))  # pyright: ignore[reportPrivateUsage]
    await asyncio.sleep(0.5)  # between words: nobody reads
    p.begin()
    assert await p.next_picture(0.2) is None  # no picture, not the old error
    stop.set()
    task.cancel()


class FakeModels:
    """The Models port with scripted answers: each run takes the next of `outs` (an Exception is raised); the
    last one repeats. It writes down the depth flag and the World's picture count at each call."""

    def __init__(
        self, outs: list[ModelOut | Exception], w: World | None = None, has_depth: bool = False
    ) -> None:
        self.outs, self.w = outs, w
        self.has_detector, self.has_depth = True, has_depth
        self.asked: list[tuple[bool, int, bool]] = []  # depth asked, the World's count, a camera given

    async def run(self, rgb: NDArray[np.uint8], cam: CameraModel | None, depth: bool) -> ModelOut:
        self.asked.append((depth, -1 if self.w is None else self.w.map_run.used, cam is not None))
        out = self.outs.pop(0) if len(self.outs) > 1 else self.outs[0]
        if isinstance(out, Exception):
            raise out
        return out

    async def prepare(self, model: Path, vocab: Vocabulary) -> None: ...

    async def switch(self) -> None: ...

    async def discard(self) -> None: ...

    async def close(self) -> None: ...


async def _with(
    models: Models, w: World, fn: Callable[[Perception], Awaitable[None]], on_frame: FrameHook | None = None
) -> None:
    bridge = FakeBridge(jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0))
    await bridge.start()
    stop = asyncio.Event()
    link, cam = BridgeLink("127.0.0.1", bridge.ws_port), MjpegSource("127.0.0.1", bridge.stream_port)
    p = Perception(link, cam, w, models, None, on_frame)
    try:
        p.start(stop)
        await fn(p)
    finally:
        stop.set()
        await p.close()
        await bridge.stop()


async def test_a_skipped_picture_never_reaches_the_world_but_reaches_the_feed() -> None:
    w = world()
    fed: list[tuple[int, bool]] = []

    async def check(p: Perception) -> None:
        assert await p.next_picture(2.0) == "no model"
        assert w.map_run.used == 0 and w.last_frame is None and p.last_picture_s == 0.0
        assert fed and fed[0] == (0, True)

    await _with(
        FakeModels([ModelsDown("loading", failed=False)]),
        w,
        check,
        on_frame=lambda cap_us, rgb, dets, inv, _cls: fed.append((len(dets), inv is None)),
    )


async def test_a_failed_model_request_is_the_readers_error_once() -> None:
    w = world()

    async def check(p: Perception) -> None:
        with pytest.raises(ModelsDown):
            await p.next_picture(2.0)
        assert not isinstance(await p.next_picture(2.0), Exception)

    await _with(FakeModels([ModelsDown("died", failed=True), ModelOut([], None)]), w, check)


async def test_depth_is_asked_only_when_due() -> None:
    w = World(CAL, CFG, None, frozenset(), {}, Limits(), None, depth_elsewhere=True)
    models = FakeModels([ModelOut([], None)], w, has_depth=True)

    async def check(p: Perception) -> None:
        for _ in range(6):
            await p.next_picture(2.0)

    await _with(models, w, check)
    assert any(d for d, _, _ in models.asked)  # a picture the gate skips (no camera) gets no depth
    assert all(d == (cam and depth_due(used + 1, CFG.depth.every_n)) for d, used, cam in models.asked)
