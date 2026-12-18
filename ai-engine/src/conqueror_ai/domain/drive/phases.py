"""The skills' state words as types (review S-E8): the /ai page's sentences (`thinking.py`), the status line
and the logs key on them, so they are one StrEnum each - the same strings as before."""

from __future__ import annotations

from enum import StrEnum


class Phase(StrEnum):
    """Where a RouteFollower is (the drive to a map point)."""

    START = "start"  # standing with the camera ahead (stand_s), or not yet ticked
    DRIVE = "drive"
    RECOVER = "recover"  # the standard ways out
    DONE = "done"
    FAILED = "failed"


class RoamState(StrEnum):
    """Where a RoamSkill is (wander, explore, find; SETXY shows its RouteFollower's Phase)."""

    START = "start"  # standing at the start (find: the chase's look round)
    DRIVE = "drive"  # driving a route to a destination
    CHECK = "check"  # find: looking again at a candidate
    CHASE = "chase"  # find: the thing seen, going to it
    SECOND = "second"  # find: the second look at a glimpse
    RECOVER = "recover"  # the standard ways out
    DONE = "done"
    FAILED = "failed"
