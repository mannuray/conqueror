"""One depth picture through Seeing, and when one is due (AI engine LLD §18.4; moved out of the cq-objects
tool so the World stays pure, review 2026-12-14 S-E5)."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from numpy.typing import NDArray

from conqueror_ai.domain.camera import CameraModel, FloatArray
from conqueror_ai.domain.depth import Seeing, Seen
from conqueror_ai.domain.objects import ObjectPipeline

DepthFn = Callable[[NDArray[np.uint8]], FloatArray]  # RGB -> relative inverse depth (the depth model)


def depth_due(used: int, every_n: int) -> bool:
    """Depth on every n-th picture used (config depth.every_n), the same rule in every loop."""
    return used % every_n == 0


def see(seeing: Seeing, p: ObjectPipeline, cam: CameraModel, inv: FloatArray, t_us: int) -> Seen:
    """One depth picture: the tilt fix goes to every picture from now on (the ball's distance too)."""
    seen = seeing.see(cam, inv, t_us)
    p.set_tilt_fix(seen.fix.tilt_fix_deg)
    return seen


def camera_of(cam: CameraModel | str) -> CameraModel | None:
    """The picture's camera for the detectors; None (all of it, no size check) for a picture the gate skips -
    its boxes are only shown, never placed."""
    return None if isinstance(cam, str) else cam
