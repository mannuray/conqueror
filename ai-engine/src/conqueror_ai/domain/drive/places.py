"""Frames for places (AI engine LLD §21.2, §29.2): the map frame is x ahead, y left of where the map began;
a run's frame (Tank Logo's x and y) is x right, y ahead of the tank where the run began. One place for
both."""

from __future__ import annotations

import math
from dataclasses import dataclass

from conqueror_ai.domain.types import Pose

XY = tuple[float, float]


def to_map(x_m: float, y_m: float, heading_rad: float, fwd_cm: float, left_cm: float) -> XY:
    """The map point fwd_cm ahead and left_cm to the left of the pose (the engine's frame: heading 0 along +x,
    left = +y)."""
    f, left = fwd_cm / 100.0, left_cm / 100.0
    c, s = math.cos(heading_rad), math.sin(heading_rad)
    return (x_m + f * c - left * s, y_m + f * s + left * c)


@dataclass(frozen=True)
class RunFrame:
    """One run's frame (LLD §29.2): its origin is the tank's pose when the run began; a spot is [x, y] in cm,
    x to the right, y ahead (Spec 11 §3)."""

    origin: Pose

    def to_map(self, spot: XY) -> XY:
        """A run-frame spot (cm) as a map point (m)."""
        o = self.origin
        return to_map(o.x_m, o.y_m, o.th_rad, spot[1], -spot[0])

    def spot_of(self, p: XY) -> XY:
        """A map point (m) as a run-frame spot (cm), unrounded."""
        o = self.origin
        dx, dy = p[0] - o.x_m, p[1] - o.y_m
        c, s = math.cos(o.th_rad), math.sin(o.th_rad)
        fwd, left = dx * c + dy * s, -dx * s + dy * c
        return (-left * 100.0, fwd * 100.0)

    def to_run(self, pose: Pose) -> XY:
        """Where the tank is, in the run frame (cm)."""
        return self.spot_of((pose.x_m, pose.y_m))
