"""One run's search memory (AI engine LLD §29.3): what a search knows across words, from one `skill_run` to
the next - the run's frame, its play area, the `LOOKFOR` thing, the floor looked at, the edges reached, the
maybes and glimpses of each thing, where the tank has been. The home's remembered things (`ThingMemory`) are
not in it: they outlive a run."""

from __future__ import annotations

import math

from conqueror_ai.domain.drive.candidates import Candidate, Candidates
from conqueror_ai.domain.drive.places import XY, RunFrame
from conqueror_ai.domain.drive.roam import CHECK_TRIES
from conqueror_ai.domain.drive.search_book import (
    RULE_M,
    Cell,
    GlimpseBook,
    LookedFloor,
    RunMemo,
    SearchBook,
    VisitLog,
    looked_key,
)
from conqueror_ai.domain.types import Pose

Area = tuple[float, float, float]  # the play area: centre x, y and radius, metres, in the map frame


class RunBook:
    def __init__(self) -> None:
        self.start(None)

    def start(self, run: int | None) -> None:
        """`skill_run`: a new run - everything of the old one goes; the next pose is the origin."""
        self.run = run
        self.frame: RunFrame | None = None
        self.area: Area | None = None
        self._area_r: float | None = None  # AREA asked before any pose: centred on the next one
        self.look_for: str | None = None  # the resolved word `LOOKFOR` set (World.goal follows it)
        self.looked = LookedFloor()
        self.edges_reached: set[Cell] = set()
        self.maybes: dict[str, Candidates] = {}
        self.glimpses: dict[str, GlimpseBook] = {}
        self.visited = VisitLog()
        self.outside: dict[str, float] = {}  # a thing seen outside the play area -> when (OUTSIDE?)
        self.memo = RunMemo()  # the glimpse pace and CHECK's confirmation, shared by every word (§31.2)
        # spots the run gave up on: every RULEOUT's, and one MISSED CHECK_TRIES times - MAYBES offers none
        # near them (its made-up edge spots and this picture's sightings too, Plan S2 sim and final review)
        self.given_up: list[XY] = []
        self._missed: dict[Cell, int] = {}
        self.ruled: dict[
            Cell, int
        ] = {}  # RULEOUTs per spot (a remembered thing is marked gone twice at most)

    def on_pose(self, pose: Pose) -> None:
        """A pose from the filter: the first one of a run is its origin."""
        if self.run is not None and self.frame is None:
            self.frame = RunFrame(pose)
        if self.run is not None and self._area_r is not None:
            self.set_area(self._area_r, pose)

    def ready(self, run: int | None) -> bool:
        """A request of this run can be placed: its run is this one, its origin known (else no_frame)."""
        return run is not None and run == self.run and self.frame is not None

    @property
    def area_waiting_m(self) -> float | None:
        """An AREA asked before any pose, not yet centred (a word started now centres it on its own first
        pose)."""
        return self._area_r

    def set_area(self, r_m: float, pose: Pose) -> None:
        """`AREA r`: r metres round the tank now; 0 clears it."""
        self._area_r = None
        self.area = None if r_m <= 0 else (pose.x_m, pose.y_m, r_m)

    def ask_area(self, r_m: float, pose: Pose | None) -> None:
        """`skill_area`: round the pose now, or - none yet - round the next one (final review M4)."""
        if pose is None and r_m > 0:
            self.area, self._area_r = None, r_m
        else:
            self.area, self._area_r = None, None
            if pose is not None:
                self.set_area(r_m, pose)

    def maybes_of(self, kind: str) -> Candidates:
        return self.maybes.setdefault(kind, Candidates())

    def glimpses_of(self, kind: str) -> GlimpseBook:
        return self.glimpses.setdefault(kind, GlimpseBook())

    def search_book(self, word: str | None) -> SearchBook:
        """A skill's view of the run's memory: the thing's maybes and glimpses (none: its own)."""
        if word is None:
            return SearchBook(
                self.looked,
                self.edges_reached,
                visited=self.visited,
                memo=self.memo,
                outside=self.outside,
                given_up=self.given_up,
            )
        return SearchBook(
            self.looked,
            self.edges_reached,
            self.maybes_of(word),
            self.glimpses_of(word),
            self.visited,
            self.memo,
            self.outside,
            word,
            self.given_up,
        )

    def saw_outside(self, word: str, now_s: float) -> None:
        """The thing was seen outside the play area (a fix or a maybe): OUTSIDE? "thing is TRUE."""
        self.outside[word] = now_s

    def confirmed_inside(self, word: str) -> None:
        self.outside.pop(word, None)

    def ruleout(self, spot: XY) -> None:
        """`RULEOUT`: every thing's maybes near the spot are ruled out."""
        self.given_up.append(spot)
        for c in self._near(spot):
            c.state = "ruled_out"

    def missed(self, spot: XY) -> None:
        """`MISSED`: a try that could not get near the spot is counted on every maybe near it; the
        CHECK_TRIES-th rules it out (Z9; a remembered thing is not marked gone - design-notes §277.4)."""
        k = looked_key(spot)
        self._missed[k] = n = self._missed.get(k, 0) + 1
        if n == CHECK_TRIES:
            self.given_up.append(spot)
        for cs in self.maybes.values():
            for c in cs.pending():
                if math.dist(c.spot, spot) <= RULE_M:
                    c.tries += 1
                    if c.tries >= CHECK_TRIES:
                        cs.rule_out(c)

    def _near(self, spot: XY) -> list[Candidate]:
        return [c for cs in self.maybes.values() for c in cs.pending() if math.dist(c.spot, spot) <= RULE_M]
