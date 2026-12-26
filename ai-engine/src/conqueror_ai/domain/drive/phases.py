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


class EscapePhase(StrEnum):
    """Where ESCAPE is (AI engine LLD §39.3)."""

    START = "start"  # waiting for a fresh sighting in view
    WATCH = "watch"  # farther than ESCAPE_FROM_M: facing them
    BACK = "back"  # straight back BACK_OFF_M
    TURN = "turn"  # a run try's turn on the spot
    RUN = "run"  # a run try's drive away
    PASS = "pass"  # round them (LLD §33)
    SEARCH = "search"  # turn to where they were, then FACE
    DONE = "done"
    FAILED = "failed"


class FaceState(StrEnum):
    """Where FACE is (LLD §28.2)."""

    START = "start"
    LOOK = "look"  # the camera's sweep for someone not in view
    WATCH = "watch"  # facing them
    TURN = "turn"  # turning to them
    DONE = "done"
    FAILED = "failed"


class OrbitState(StrEnum):
    """Where ESCAPE's orbit round the person is (LLD §33)."""

    START = "start"
    PASS = "pass"
    DONE = "done"
    FAILED = "failed"


class FollowState(StrEnum):
    """Where FOLLOW is (LLD §28.2)."""

    START = "start"
    NEAR = "near"  # within its stop distance: standing
    WATCH = "watch"  # no curve reaches the spot: holding, the camera on them
    FOLLOW = "follow"
    DONE = "done"
    FAILED = "failed"
