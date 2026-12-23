"""The real picture models in the child process (AI engine LLD §32.6, Plan M1 Task 4): the same results as in
the engine's process, and the event loop free meanwhile. Needs the model files (skipped without them)."""

from __future__ import annotations

import asyncio
import time

import cv2
import numpy as np
import pytest
from numpy.typing import NDArray

from conqueror_ai.adapters.detector_config import load_vocabulary
from conqueror_ai.app.models import LocalModels, start_models
from conqueror_ai.app.objects import detectors, load_depth
from conqueror_ai.app.paths import BALLS, DEPTH_MODEL, MODEL, VOCABULARY

pytestmark = pytest.mark.skipif(
    not (MODEL.exists() and DEPTH_MODEL.exists()), reason="no model files (ai-engine/models)"
)


def pictures(n: int) -> list[NDArray[np.uint8]]:
    rng = np.random.default_rng(7)
    out: list[NDArray[np.uint8]] = []
    for i in range(n):
        rgb = rng.integers(0, 255, (480, 640, 3), dtype=np.uint8)
        cv2.circle(rgb, (200 + 10 * i, 300), 60, (220, 30, 30), -1)
        out.append(rgb)
    return out


async def test_the_real_models_in_the_child_give_the_same_results_and_leave_the_loop_free() -> None:
    vocab = load_vocabulary(VOCABULARY)
    models = await start_models(MODEL, vocab, BALLS, DEPTH_MODEL)
    try:
        assert models.has_detector and models.has_depth
        late: list[float] = []
        done = asyncio.Event()

        async def probe() -> None:
            while not done.is_set():
                t = time.monotonic()
                await asyncio.sleep(0.005)
                late.append(time.monotonic() - t - 0.005)

        task = asyncio.create_task(probe())
        pics = pictures(20)
        outs = [await models.run(rgb, None, depth=True) for rgb in pics]
        done.set()
        await task
        late.sort()
        p95 = late[int(len(late) * 0.95)]
        print(f"event loop p95 late {p95 * 1000:.1f} ms over {len(late)} probes")
        assert p95 < 0.015, f"p95 {p95 * 1000:.1f} ms"
    finally:
        await models.close()
    det, _ = detectors(MODEL, vocab, BALLS)
    depth = load_depth(DEPTH_MODEL)
    assert depth is not None
    local = LocalModels(det, depth)
    for rgb, out in zip(pics[:3], outs[:3], strict=True):
        want = await local.run(rgb, None, depth=True)
        assert [d.cls for d in out.dets] == [d.cls for d in want.dets]
        for a, b in zip(out.dets, want.dets, strict=True):
            assert max(abs(x - y) for x, y in zip(a.box, b.box, strict=True)) <= 1.0
        assert out.inv is not None and want.inv is not None
        assert np.allclose(out.inv, want.inv, rtol=1e-3, atol=1e-3)
