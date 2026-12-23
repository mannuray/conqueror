"""The picture models as the engine uses them (AI engine LLD §32): the `Models` port, and `LocalModels` - the
detector and the depth model in this process, in worker threads (the tests and the offline tools). The live
tools use `ModelClient` (adapters/model_process.py): the same port, the models in a child process, so CoreML
never holds this process's GIL."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from conqueror_ai.domain.camera import CameraModel
from conqueror_ai.domain.objects import Detector
from conqueror_ai.domain.see import DepthFn
from conqueror_ai.domain.types import Detection
from conqueror_ai.domain.vocabulary import Vocabulary

MakeDetector = Callable[[Path, Vocabulary], Detector]  # a taught word's model -> its detector (§22.4)


class ModelsDown(Exception):
    """No model result for this picture. failed: this picture's request failed (the child died or timed out) -
    the reader gets it as an error; otherwise the picture is just skipped (loading, restarting, down)."""

    def __init__(self, reason: str, failed: bool) -> None:
        super().__init__(reason)
        self.reason, self.failed = reason, failed


class ModelError(Exception):
    """A taught word's model that did not load: the teach fails, nothing changed."""


@dataclass(frozen=True)
class ModelOut:
    dets: list[Detection] = field(default_factory=list[Detection])
    inv: NDArray[np.floating] | None = None  # the picture's size, as DepthFn gives it; None: depth not run


class Models(Protocol):
    has_detector: bool
    has_depth: bool

    async def run(self, rgb: NDArray[np.uint8], cam: CameraModel | None, depth: bool) -> ModelOut: ...

    async def prepare(self, model: Path, vocab: Vocabulary) -> None: ...

    async def switch(self) -> None: ...

    async def discard(self) -> None: ...

    async def close(self) -> None: ...


class LocalModels:
    """The models in this process, each call in a worker thread (as Perception called them before §32)."""

    def __init__(
        self, det: Detector | None, depth: DepthFn | None, make_detector: MakeDetector | None = None
    ) -> None:
        self.det, self.depth, self.make_detector = det, depth, make_detector
        self.pending: Detector | None = None

    @property
    def has_detector(self) -> bool:
        return self.det is not None

    @property
    def has_depth(self) -> bool:
        return self.depth is not None

    async def run(self, rgb: NDArray[np.uint8], cam: CameraModel | None, depth: bool) -> ModelOut:
        det, fn = self.det, self.depth if depth else None
        if det is not None and fn is not None:
            dets, inv = await asyncio.gather(
                asyncio.to_thread(det.detect, rgb, cam), asyncio.to_thread(fn, rgb)
            )
            return ModelOut(dets, inv)
        if fn is not None:
            return ModelOut([], await asyncio.to_thread(fn, rgb))
        if det is not None:
            return ModelOut(await asyncio.to_thread(det.detect, rgb, cam), None)
        return ModelOut([], None)

    async def prepare(self, model: Path, vocab: Vocabulary) -> None:
        if self.make_detector is None:
            raise ModelError("no detector maker")
        try:
            self.pending = await asyncio.to_thread(self.make_detector, model, vocab)
        except Exception as e:
            raise ModelError(str(e)) from e

    async def switch(self) -> None:
        if self.pending is not None:
            self.det, self.pending = self.pending, None

    async def discard(self) -> None:
        self.pending = None

    async def close(self) -> None:
        return None
