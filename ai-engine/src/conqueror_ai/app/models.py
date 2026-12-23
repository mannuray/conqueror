"""The picture models as the engine uses them (AI engine LLD §32): the `Models` port, and `LocalModels` - the
detector and the depth model in this process, in worker threads (the tests and the offline tools). The live
tools use `ModelClient` (adapters/model_process.py): the same port, the models in a child process, so CoreML
never holds this process's GIL."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import numpy as np
from numpy.typing import NDArray

from conqueror_ai.domain.camera import CameraModel
from conqueror_ai.domain.model_types import ModelError, ModelOut, ModelsDown
from conqueror_ai.domain.objects import Detector
from conqueror_ai.domain.see import DepthFn
from conqueror_ai.domain.vocabulary import Vocabulary

if TYPE_CHECKING:
    from conqueror_ai.adapters.model_process import ModelClient

__all__ = ["LocalModels", "MakeDetector", "ModelError", "ModelOut", "Models", "ModelsDown", "start_models"]

MakeDetector = Callable[[Path, Vocabulary], Detector]  # a taught word's model -> its detector (§22.4)


class Models(Protocol):
    @property
    def has_detector(self) -> bool: ...

    @property
    def has_depth(self) -> bool: ...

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


async def start_models(
    model: Path | None, vocab: Vocabulary, balls: Path, depth_model: Path | None
) -> ModelClient:
    """The live tools' models (cq-drive serve, cq-drive, cq-map --live, cq-objects --live): a child process
    with the detector (None: none, cq-map) and the depth model (None: none, --no-depth), ready to use.
    RuntimeError: the child could not load them (the message says why)."""
    from conqueror_ai.adapters.model_process import ModelClient, ModelSpec

    client = ModelClient(ModelSpec(model, vocab, balls, depth_model))
    await client.start()
    return client
