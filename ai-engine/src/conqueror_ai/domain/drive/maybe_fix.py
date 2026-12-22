"""A chase target made from maybes (Z9 §24.5; moved out of RoamSkill for APPROACH, Plan S2 Task 2): a thing
the detector names only weakly is followed by the maybes at it - each one within SAME_SPOT_M moves the fix
there and counts as seen now, but only from a new, still picture (a turning picture's maybe is placed
roughly; it makes candidates, not a chase target, §25)."""

from __future__ import annotations

import math
from collections.abc import Sequence

from conqueror_ai.domain.drive.goal import TargetFix
from conqueror_ai.domain.reach import SAME_SPOT_M

XY = tuple[float, float]


def maybe_fix(
    prev: TargetFix, seen_s: float, maybes: Sequence[XY], used: bool, now_s: float
) -> tuple[TargetFix, float]:
    """The fix this tick and when it was last seen, from the last fix and this tick's maybes."""
    near = [p for p in maybes if math.dist(p, (prev.x_m, prev.y_m)) <= SAME_SPOT_M]
    x, y = prev.x_m, prev.y_m
    if near and used:
        seen_s = now_s
        x, y = near[-1]
    return TargetFix(-1, x, y, max(0.0, now_s - seen_s)), seen_s
