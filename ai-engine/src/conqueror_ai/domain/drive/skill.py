"""The skill interface (AI engine LLD §19.4, review F3): one input, one output, fixed results. Inputs are
assembled in one place, `make_input` - the run's World and the sims both use it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from conqueror_ai.domain.drive.costmap import CostSettings
from conqueror_ai.domain.drive.costmaps import CostMaps
from conqueror_ai.domain.drive.curves import Command, XYTh
from conqueror_ai.domain.drive.goal import TargetFix
from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.drive.route import XY
from conqueror_ai.domain.objects import Glimpse
from conqueror_ai.domain.person import PersonEst
from conqueror_ai.domain.room_map import MapSnapshot


class Result(StrEnum):
    """How a skill ended - the words the CLI prints and (Plan Z2) skill_failed maps to Logo codes."""

    DONE = "done"
    NOT_FOUND = "not_found"
    LOST = "lost"
    BLOCKED = "blocked"
    STALE = "stale"
    CANCELLED = "cancelled"
    REFUSED = "refused"
    FAILED = "failed"
    OUTSIDE_AREA = "outside_area"  # find: the thing was seen, but outside the play area (§196)
    NO_WAY = "no_way"  # setxy: no route to the point (§21.2)
    UNKNOWN_THING = "unknown_thing"  # the word names nothing the engine knows (Plan Z2a)
    CAUGHT = "caught"  # the bridge ended the lease "caught" (LLD §28.3): not an error, the program goes on


@dataclass(frozen=True)
class SkillInput:
    at: XYTh | None  # the pose (x, y, th); None: none yet
    snap: MapSnapshot | None  # the room map
    costs: CostMaps | None  # the snapshot's cost maps, the play area in them (None with no snapshot)
    fix: TargetFix | None  # the thing sought (find only)
    sonar_m: float | None  # the echo from the tank's front (None: none)
    map_ok: bool  # pictures and telemetry fresh
    cam_still: bool  # the newest picture wasn't skipped for the camera moving
    used: bool  # a picture arrived this tick and was used (detected, placed)
    maybes: tuple[XY, ...] = ()  # this picture's sightings of the thing sought, sure or not (find only)
    fresh: bool = False  # the maybes are from a new picture: used, or taken while turning (LLD §25 A1)
    glimpses: tuple[Glimpse, ...] = ()  # the thing's, while the camera moved, since the last tick (§25 A2)
    person: PersonEst | None = None  # the game's person, pessimistic (LLD §28.2); None: nobody seen yet
    person_vel: XY | None = None  # their floor velocity, m/s (LLD §33.2); None: not known


@dataclass(frozen=True)
class SkillOut:
    cmd: Command
    cam: tuple[float, float] | None = None  # (pan, tilt) to send, or None
    result: Result | None = None
    detail: str = ""  # what failed, for the CLI and (Plan Z2) skill_failed
    ended: str | None = None  # a move's end word (Tank Logo LLD §29.3), with result DONE
    value: bool | None = None  # LOOKSTILL / CHECK's answer
    found: tuple[float, float] | None = None  # CHECK's thing confirmed here: the serve remembers it


class TickSink(Protocol):
    """Takes each tick after its command went out: the decisions log, the viewer, the /ai pages (review
    2026-12-14 S-E9: one protocol for all three)."""

    def tick(self, now_s: float, inp: SkillInput, out: SkillOut, state: str, notes: SkillNotes) -> None: ...


@runtime_checkable
class Skill(Protocol):
    @property
    def state(self) -> str: ...  # where the skill is (for the status line and the log)

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut: ...

    def cancel(self) -> SkillOut: ...

    def notes(self) -> SkillNotes: ...  # what the page, the ROOM tab, the viewer and the log read (§40.2)


def make_input(
    *,
    at: XYTh | None,
    snap: MapSnapshot | None,
    map_ok: bool,
    area: tuple[float, float, float] | None = None,
    settings: CostSettings | None = None,
    fix: TargetFix | None = None,
    sonar_m: float | None = None,
    cam_still: bool = True,
    used: bool = True,
    maybes: Sequence[XY] = (),
    fresh: bool | None = None,
    glimpses: Sequence[Glimpse] = (),
    person: PersonEst | None = None,
    person_vel: XY | None = None,
    prev_costs: CostMaps | None = None,
) -> SkillInput:
    """fresh: None = as `used` (every picture used was a new one before Plan Z10). prev_costs: the last
    tick's cost maps - kept when the map has not changed since (review E-E8)."""
    costs = None if snap is None else CostMaps.of(prev_costs, snap, settings, area)
    return SkillInput(
        at,
        snap,
        costs,
        fix,
        sonar_m,
        map_ok,
        cam_still,
        used,
        tuple(maybes),
        used if fresh is None else fresh,
        tuple(glimpses),
        person,
        person_vel,
    )
