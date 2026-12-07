"""One run's search memory (AI engine LLD §29.3): what a search knows across words, from one `skill_run` to
the next - the run's frame, its play area, the `LOOKFOR` thing, the floor looked at, the edges reached, the
maybes and glimpses of each thing, where the tank has been. The home's remembered things (`ThingMemory`) are
not in it: they outlive a run."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from conqueror_ai.domain.drive.candidates import Candidate, Candidates
from conqueror_ai.domain.drive.places import XY, RunFrame
from conqueror_ai.domain.types import Pose

Area = tuple[float, float, float]  # the play area: centre x, y and radius, metres, in the map frame
Cell = tuple[int, int]
RULE_M = 0.30  # RULEOUT / MISSED act on every maybe this near the spot (LLD §29.3)


@dataclass
class LookedFloor:
    """Floor the camera has looked at from near, in `goals.LOOKED_M` cells."""

    cells: set[Cell] = field(default_factory=set[Cell])


@dataclass
class GlimpseBook:
    """One thing's glimpses from turning pictures: (when, where the tank was, the bearings lo..hi)."""

    items: list[tuple[float, XY, float, float]] = field(default_factory=list[tuple[float, XY, float, float]])


@dataclass
class VisitLog:
    """Where the tank has been (wander's novelty): a visit cell -> when it was last there."""

    visits: dict[Cell, float] = field(default_factory=dict[Cell, float])


class RunBook:
    def __init__(self) -> None:
        self.start(None)

    def start(self, run: int | None) -> None:
        """`skill_run`: a new run - everything of the old one goes; the next pose is the origin."""
        self.run = run
        self.frame: RunFrame | None = None
        self.area: Area | None = None
        self.look_for: str | None = None  # the resolved word `LOOKFOR` set (World.goal follows it)
        self.looked = LookedFloor()
        self.edges_reached: set[Cell] = set()
        self.maybes: dict[str, Candidates] = {}
        self.glimpses: dict[str, GlimpseBook] = {}
        self.visited = VisitLog()

    def on_pose(self, pose: Pose) -> None:
        """A pose from the filter: the first one of a run is its origin."""
        if self.run is not None and self.frame is None:
            self.frame = RunFrame(pose)

    def ready(self, run: int | None) -> bool:
        """A request of this run can be placed: its run is this one, its origin known (else no_frame)."""
        return run is not None and run == self.run and self.frame is not None

    def set_area(self, r_m: float, pose: Pose) -> None:
        """`AREA r`: r metres round the tank now; 0 clears it."""
        self.area = None if r_m <= 0 else (pose.x_m, pose.y_m, r_m)

    def maybes_of(self, kind: str) -> Candidates:
        return self.maybes.setdefault(kind, Candidates())

    def glimpses_of(self, kind: str) -> GlimpseBook:
        return self.glimpses.setdefault(kind, GlimpseBook())

    def ruleout(self, spot: XY) -> None:
        """`RULEOUT`: every thing's maybes near the spot are ruled out."""
        for c in self._near(spot):
            c.state = "ruled_out"

    def missed(self, spot: XY) -> None:
        """`MISSED`: a try that could not get near the spot is counted on every maybe near it."""
        for c in self._near(spot):
            c.tries += 1

    def _near(self, spot: XY) -> list[Candidate]:
        return [c for cs in self.maybes.values() for c in cs.pending() if math.dist(c.spot, spot) <= RULE_M]
