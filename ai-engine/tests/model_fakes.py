"""Fake picture models for the model process's tests (Plan M1 Task 3), loaded in the child through
`ModelSpec.factory = "tests.model_fakes:make"`. The model path's name picks the fake:

- any name: a detector giving one box named after it, and a depth ramp (392 x 518)
- "nodepth": the detector only
- "slow": the detector takes 3 s every time
- "slowonce": the detector takes 3 s on the first picture of the test (a marker file at the spec's balls
  path, so a restarted child answers at once)
- "busy": the detector spins 0.3 s in pure Python (it holds the child's GIL)
- "bad": loading it fails
- "slowload": loading it takes 1 s"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

from conqueror_ai.domain.camera import CameraModel
from conqueror_ai.domain.types import Detection

if TYPE_CHECKING:
    from conqueror_ai.adapters.model_process import Loaded, ModelSpec

RAMP = np.linspace(0.0, 1.0, 392 * 518, dtype=np.float32).reshape(392, 518)


class Named:
    def __init__(self, name: str, marker: Path) -> None:
        self.name, self.marker = name, marker

    def detect(self, rgb: NDArray[np.uint8], cam: CameraModel | None) -> list[Detection]:
        if self.name == "slow":
            time.sleep(3.0)
        if self.name == "slowonce" and not self.marker.exists():
            self.marker.touch()
            time.sleep(3.0)
        if self.name == "busy":
            end = time.monotonic() + 0.3
            while time.monotonic() < end:
                pass
        return [Detection(self.name, 0.9, (1.0, 2.0, 3.0, 4.0))]


def ramp(rgb: NDArray[np.uint8]) -> NDArray[np.float32]:
    return RAMP.copy()


def make(spec: ModelSpec) -> Loaded:
    name = "boxes" if spec.model is None else spec.model.name
    if name == "bad":
        raise ValueError("bad model")
    if name == "slowload":
        time.sleep(1.0)
    depth = None if name == "nodepth" or spec.depth_model is None else ramp
    return Named(name, spec.balls), depth
