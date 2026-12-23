"""The Models port and the in-process models (AI engine LLD §32, Plan M1 Task 1)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from conqueror_ai.adapters.detector_config import save_ball
from conqueror_ai.app.models import LocalModels, ModelError, ModelOut
from conqueror_ai.app.objects import floor_classes
from conqueror_ai.domain.balls import BallColour
from conqueror_ai.domain.camera import CameraModel
from conqueror_ai.domain.objects import Detector
from conqueror_ai.domain.types import Detection
from conqueror_ai.domain.vocabulary import Vocabulary

RGB = np.zeros((480, 640, 3), dtype=np.uint8)
VOCAB = Vocabulary.from_dict({"words": [{"word": "toy", "floor": True}, {"word": "chair", "floor": False}]})


class FakeDetector:
    def __init__(self, boxes: list[Detection]) -> None:
        self.boxes = boxes

    def detect(self, rgb: NDArray[np.uint8], cam: CameraModel | None) -> list[Detection]:
        return list(self.boxes)


def ones(rgb: NDArray[np.uint8]) -> NDArray[np.float64]:
    return np.ones(rgb.shape[:2])


async def test_local_models_run_detects_and_gives_depth_when_asked() -> None:
    det = FakeDetector([Detection("ball", 0.9, (1, 2, 3, 4))])
    m = LocalModels(det, ones)
    assert m.has_detector and m.has_depth
    out = await m.run(RGB, None, depth=True)
    assert out.dets == det.boxes and out.inv is not None and out.inv.shape == (480, 640)
    assert (await m.run(RGB, None, depth=False)).inv is None


async def test_local_models_without_models_give_nothing() -> None:
    m = LocalModels(None, None)
    assert not m.has_detector and not m.has_depth
    assert await m.run(RGB, None, depth=True) == ModelOut([], None)


async def test_local_models_prepare_switch_and_discard() -> None:
    old, new = FakeDetector([]), FakeDetector([Detection("cup", 0.8, (0, 0, 1, 1))])
    m = LocalModels(old, None, make_detector=lambda path, vocab: new)
    await m.prepare(Path("/m"), VOCAB)
    assert (await m.run(RGB, None, False)).dets == []  # the old one until switch
    await m.discard()
    await m.switch()  # nothing prepared: no change
    assert (await m.run(RGB, None, False)).dets == []
    await m.prepare(Path("/m"), VOCAB)
    await m.switch()
    assert (await m.run(RGB, None, False)).dets == new.boxes


async def test_local_models_prepare_failing_raises_model_error_and_keeps_the_old() -> None:
    def bad(path: Path, vocab: Vocabulary) -> Detector:
        raise ValueError("the model has no 'cup'")

    m = LocalModels(FakeDetector([]), None, make_detector=bad)
    with pytest.raises(ModelError, match="no 'cup'"):
        await m.prepare(Path("/m"), VOCAB)
    await m.switch()
    assert (await m.run(RGB, None, False)).dets == []


def test_floor_classes_are_the_vocabulary_floor_words_and_the_balls(tmp_path: Path) -> None:
    balls = tmp_path / "balls.yaml"
    balls.write_text("names: [football]\nballs: []\n")
    save_ball(balls, BallColour("red", 0, 10, 80, 255))
    assert floor_classes(VOCAB, balls) == frozenset({"toy", "ball:red"})
