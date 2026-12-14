"""A camera picture's JPEG to RGB (OpenCV; review 2026-12-14 S-E5: out of the cq-objects tool)."""

from __future__ import annotations

from typing import cast

import cv2
import numpy as np
from numpy.typing import NDArray

from conqueror_ai.domain.types import Frame


def decode(f: Frame) -> NDArray[np.uint8] | None:
    """RGB, or None for a broken JPEG (OpenCV returns None; its type hints do not say so)."""
    bgr = cast(
        "NDArray[np.uint8] | None", cv2.imdecode(np.frombuffer(f.jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
    )
    if bgr is None:
        return None
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.uint8)
