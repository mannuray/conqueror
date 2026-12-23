"""The picture models in a child process (AI engine LLD §32.2-§32.5, Plan M1 Task 3): a real `spawn` child
with the fake models of tests/model_fakes.py."""

from __future__ import annotations

import asyncio
import os
import signal
import time
from collections.abc import AsyncIterator
from multiprocessing import shared_memory
from pathlib import Path

import cv2
import numpy as np
import pytest

from conqueror_ai.adapters import model_process
from conqueror_ai.adapters.model_process import ModelClient, ModelSpec, Result
from conqueror_ai.app.models import ModelError, ModelsDown
from conqueror_ai.domain.vocabulary import Vocabulary
from tests.model_fakes import RAMP

VOCAB = Vocabulary.from_dict({"words": [{"word": "toy"}]})
RGB = np.random.default_rng(0).integers(0, 255, (480, 640, 3), dtype=np.uint8)
FAKES = "tests.model_fakes:make"


def spec(name: str, depth: bool = True, marker: Path = Path("no-balls.yaml")) -> ModelSpec:
    """marker: the balls path, which the "slowonce" fake uses as its marker file."""
    return ModelSpec(Path(name), VOCAB, marker, Path("depth") if depth else None, factory=FAKES)


async def started(name: str, depth: bool = True, marker: Path = Path("no-balls.yaml")) -> ModelClient:
    c = ModelClient(spec(name, depth, marker))
    await c.start()
    return c


async def ready_again(c: ModelClient, within_s: float = 20.0) -> None:
    end = time.monotonic() + within_s
    while c.state != "ready":
        assert time.monotonic() < end, f"still {c.state}"
        await asyncio.sleep(0.05)


@pytest.fixture
async def boxes() -> AsyncIterator[ModelClient]:
    c = await started("boxes")
    try:
        yield c
    finally:
        await c.close()


async def test_run_gives_what_the_models_give_in_the_process(boxes: ModelClient) -> None:
    assert boxes.has_detector and boxes.has_depth
    out = await boxes.run(RGB, None, depth=True)
    assert [d.cls for d in out.dets] == ["boxes"] and out.dets[0].box == (1.0, 2.0, 3.0, 4.0)
    assert out.inv is not None and out.inv.shape == (480, 640) and out.inv.dtype == np.float64
    want = cv2.resize(RAMP, (640, 480), interpolation=cv2.INTER_LINEAR).astype(np.float64)
    assert np.allclose(out.inv, want)
    assert (await boxes.run(RGB, None, depth=False)).inv is None


async def test_ready_says_which_models_loaded() -> None:
    c = await started("nodepth")
    try:
        assert c.has_detector and not c.has_depth
        assert (await c.run(RGB, None, depth=True)).inv is None
    finally:
        await c.close()


async def test_a_late_reply_is_dropped(tmp_path: Path) -> None:
    c = await started("slowonce", marker=tmp_path / "slept")
    try:
        t0 = time.monotonic()
        with pytest.raises(ModelsDown) as e:
            await c.run(RGB, None, depth=False)
        assert e.value.failed and time.monotonic() - t0 < 2.2 + 0.5
        await ready_again(c)
        t1 = time.monotonic()
        out = await c.run(RGB, None, depth=False)
        assert [d.cls for d in out.dets] == ["slowonce"] and time.monotonic() - t1 < 1.0 + 3.0
        c.on_reply(Result(id=999_999, slot=0, dets=[], has_inv=False))  # nobody waits for it: dropped
    finally:
        await c.close()


async def test_child_killed_mid_request_fails_then_recovers(tmp_path: Path) -> None:
    c = await started("slowonce", marker=tmp_path / "slept")
    try:
        names = c.block_names
        waiting = asyncio.create_task(c.run(RGB, None, depth=True))
        await asyncio.sleep(0.3)
        os.kill(c.pid, signal.SIGKILL)
        with pytest.raises(ModelsDown) as e:
            await waiting
        assert e.value.failed
        with pytest.raises(ModelsDown) as skipped:
            await c.run(RGB, None, depth=True)
        assert not skipped.value.failed
        await ready_again(c)
        out = await c.run(RGB, None, depth=True)
        assert out.inv is not None and c.block_names == names
    finally:
        await c.close()


async def test_a_fourth_failure_in_a_minute_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """Restarted at most 3 times in 60 s (Spec 12 §4.3); the next failure is down."""
    monkeypatch.setattr(model_process, "DOWN_RETRY_S", 3600.0)
    c = await started("slow")
    try:
        for _ in range(model_process.RESTARTS + 1):
            await ready_again(c)
            with pytest.raises(ModelsDown):
                await c.run(RGB, None, depth=False)
        end = time.monotonic() + 20.0
        while c.state != "down":
            assert time.monotonic() < end, c.state
            await asyncio.sleep(0.05)
        t0 = time.monotonic()
        with pytest.raises(ModelsDown) as e:
            await c.run(RGB, None, depth=False)
        assert e.value.reason == "down" and not e.value.failed and time.monotonic() - t0 < 0.05
    finally:
        await c.close()


async def test_prepare_then_switch_uses_the_new_detector_from_the_next_picture(boxes: ModelClient) -> None:
    await boxes.prepare(Path("cup"), VOCAB)
    assert [d.cls for d in (await boxes.run(RGB, None, False)).dets] == ["boxes"]
    await boxes.switch()
    assert [d.cls for d in (await boxes.run(RGB, None, False)).dets] == ["cup"]


async def test_discard_keeps_the_old_detector(boxes: ModelClient) -> None:
    await boxes.prepare(Path("cup"), VOCAB)
    await boxes.discard()
    await boxes.switch()
    assert [d.cls for d in (await boxes.run(RGB, None, False)).dets] == ["boxes"]


async def test_a_bad_model_fails_prepare_and_changes_nothing(boxes: ModelClient) -> None:
    with pytest.raises(ModelError, match="bad model"):
        await boxes.prepare(Path("bad"), VOCAB)
    await boxes.switch()
    assert [d.cls for d in (await boxes.run(RGB, None, False)).dets] == ["boxes"]


async def test_prepare_while_down_fails_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(model_process, "RESTARTS", 0)  # the first failure is down
    monkeypatch.setattr(model_process, "DOWN_RETRY_S", 3600.0)
    c = await started("slowonce", marker=tmp_path / "slept")
    try:
        with pytest.raises(ModelsDown):
            await c.run(RGB, None, False)
        end = time.monotonic() + 10.0
        while c.state != "down":
            assert time.monotonic() < end, c.state
            await asyncio.sleep(0.05)
        with pytest.raises(ModelError):
            await c.prepare(Path("cup"), VOCAB)
    finally:
        await c.close()


async def test_a_picture_during_prepare_is_skipped(boxes: ModelClient) -> None:
    loading = asyncio.create_task(boxes.prepare(Path("slowload"), VOCAB))
    await asyncio.sleep(0.2)
    t0 = time.monotonic()
    with pytest.raises(ModelsDown) as e:
        await boxes.run(RGB, None, False)
    assert e.value.reason == "loading" and not e.value.failed and time.monotonic() - t0 < 0.05
    await loading
    assert boxes.state == "ready"


async def test_a_picture_of_another_size_is_skipped(boxes: ModelClient) -> None:
    with pytest.raises(ModelsDown) as e:
        await boxes.run(np.zeros((240, 320, 3), dtype=np.uint8), None, False)
    assert e.value.reason == "size" and not e.value.failed
    assert boxes.state == "ready"


async def test_close_unlinks_the_shared_memory() -> None:
    c = await started("boxes")
    names, pid = c.block_names, c.pid
    await c.close()
    await c.close()  # twice is fine
    for n in names:
        with pytest.raises(FileNotFoundError):
            shared_memory.SharedMemory(name=n)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


async def test_the_event_loop_is_free_while_the_child_works() -> None:
    c = await started("busy")
    try:
        late: list[float] = []
        waiting = asyncio.create_task(c.run(RGB, None, depth=True))
        while not waiting.done():
            t = time.monotonic()
            await asyncio.sleep(0.005)
            late.append(time.monotonic() - t - 0.005)
        await waiting
        assert len(late) > 20 and max(late) < 0.020
    finally:
        await c.close()
