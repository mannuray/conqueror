"""A search's memory as the skills and the questions share it (AI engine LLD §29.3): the floor looked at from
near, the edges reached, the maybes of the thing, its glimpses and the second looks at them, where the tank
has been. The run's RunBook holds one per run (maybes and glimpses per thing); a skill made without one gets
its own, as before (cq-drive). Times are the skill's clock (`now_s`); only the skills write them."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from conqueror_ai.domain.drive.candidates import Candidate, Candidates
from conqueror_ai.domain.drive.curves import XYTh
from conqueror_ai.domain.memory import Remembered
from conqueror_ai.domain.objects import Glimpse
from conqueror_ai.domain.reach import SAME_SPOT_M, SURE_REACH_M

Cell = tuple[int, int]
XY = tuple[float, float]
RULE_M = 0.30  # RULEOUT / MISSED act on every maybe this near; MAYBES offers none (LLD §29.3)
# find's search (owner: option A, design-notes §188): a spot is searched once the camera looked at it from
# this near - z6 runs g4 / g5 / f1 / f3: a toy in view named in 58-68 % of pictures under 1 m, 16 % at
# 1-1.5 m, under 3 % beyond
LOOK_HALF_DEG = 35.0  # within this of the camera's axis (the lens sees ~41 deg each side)
LOOKED_M = 0.30  # looked-at floor remembered in cells this big
GLIMPSES_KEEP = 100  # a thing's newest glimpses kept for the GLIMPSES question (it answers at most 6)
GLIMPSE_SAME_DEG = 20.0  # a glimpse this near a bearing already looked at from within SAME_SPOT_M: looked at
GLIMPSE_KNOWN_M = 4.0  # a glimpse toward a spot being checked, or a candidate this near, is that one (Z10 I1)


def looked_key(p: XY) -> Cell:
    return math.floor(p[0] / LOOKED_M), math.floor(p[1] / LOOKED_M)


@dataclass
class LookedFloor:
    """Floor the camera has looked at from within SURE_REACH_M, in LOOKED_M cells."""

    cells: set[Cell] = field(default_factory=set[Cell])

    def __deepcopy__(self, memo: dict[int, object]) -> LookedFloor:
        """The cells are plain int pairs: a copy of the set is a deep copy (a question's copy, LLD §36)."""
        return LookedFloor(set(self.cells))

    def mark(self, at: XYTh, pan_deg: float, cam_x_m: float) -> None:
        """One still picture: the camera at the lens (cam_x_m ahead of the tank's centre), its axis pan_deg
        from the tank's heading (pan = -bearing, + right); its near view is looked at."""
        cx, cy = at[0] + cam_x_m * math.cos(at[2]), at[1] + cam_x_m * math.sin(at[2])
        axis = at[2] - math.radians(pan_deg)
        half = math.radians(LOOK_HALF_DEG)
        n = math.ceil(SURE_REACH_M / LOOKED_M) + 1
        i0, j0 = looked_key((cx, cy))
        for i in range(i0 - n, i0 + n + 1):
            for j in range(j0 - n, j0 + n + 1):
                x, y = (i + 0.5) * LOOKED_M, (j + 0.5) * LOOKED_M
                if math.dist((x, y), (cx, cy)) > SURE_REACH_M:
                    continue
                off = (math.atan2(y - cy, x - cx) - axis + math.pi) % (2 * math.pi) - math.pi
                if abs(off) <= half:
                    self.cells.add((i, j))

    def has(self, p: XY) -> bool:
        return looked_key(p) in self.cells

    def centres(self) -> list[XY]:
        """The centres of the looked-at cells (for the viewer)."""
        return [((i + 0.5) * LOOKED_M, (j + 0.5) * LOOKED_M) for i, j in sorted(self.cells)]


@dataclass
class GlimpseBook:
    """One thing's glimpses in the order they came (LLD §25 A2), and the second looks taken at glimpses:
    (where the tank was, the bearing looked at, when)."""

    glimpses: list[Glimpse] = field(default_factory=list[Glimpse])
    looks: list[tuple[XY, float, float]] = field(default_factory=list[tuple[XY, float, float]])

    def add(self, gs: Sequence[Glimpse]) -> None:
        if gs:
            self.glimpses[:] = [*self.glimpses, *gs][-GLIMPSES_KEEP:]

    def looked_again(self, g: Glimpse, since_s: float = -math.inf, here: XY | None = None) -> bool:
        """A look was taken toward the glimpse (its middle, or each of its ends, within GLIMPSE_SAME_DEG) from
        within SAME_SPOT_M of `here` (default: where it was seen) after `since_s` (RoamSkill forgets looks
        after a while and asks from where the tank is; the questions and the moves never forget)."""
        at = g.at if here is None else here
        looks = [b for p, b, t in self.looks if t > since_s and math.dist(at, p) <= SAME_SPOT_M]

        def toward(d: float) -> bool:
            return any(abs(math.degrees(math.remainder(d - b, math.tau))) <= GLIMPSE_SAME_DEG for b in looks)

        # its middle, or both its ends - a wide glimpse (the camera's whole sweep, up to 180 deg) is looked at
        # end by end (Plan S2 final review: the library never looks at its middle)
        return toward((g.lo_rad + g.hi_rad) / 2) or (toward(g.lo_rad) and toward(g.hi_rad))


def glimpse_known(g: Glimpse, spots: Sequence[XY]) -> bool:
    """The glimpse points at one of these spots (a candidate, the spot being checked) within GLIMPSE_KNOWN_M:
    that one, not something new - the camera following a spot in steps shows it moving (Z10 review I1)."""
    pad = math.radians(GLIMPSE_SAME_DEG)
    mid, half = (g.lo_rad + g.hi_rad) / 2, (g.hi_rad - g.lo_rad) / 2 + pad
    for p in spots:
        if math.dist(g.at, p) <= GLIMPSE_KNOWN_M:
            b = math.atan2(p[1] - g.at[1], p[0] - g.at[0])
            if abs(math.remainder(b - mid, math.tau)) <= half:
                return True
    return False


VISIT_CELL_M = 0.25  # where the tank has been, remembered in cells this big (WanderGoal's)


@dataclass
class VisitLog:
    """Where the tank has been (wander's novelty): a visit cell -> when it was last there."""

    visits: dict[Cell, float] = field(default_factory=dict[Cell, float])

    def __deepcopy__(self, memo: dict[int, object]) -> VisitLog:
        """Cells and times are plain values: a copy of the dict is a deep copy (LLD §36)."""
        return VisitLog(dict(self.visits))

    @staticmethod
    def key(p: XY) -> Cell:
        return math.floor(p[0] / VISIT_CELL_M), math.floor(p[1] / VISIT_CELL_M)

    def visit(self, at: XY, t: float) -> None:
        """The tank is at `at` at time t (the skills' clock)."""
        self.visits[self.key(at)] = t


@dataclass(frozen=True)
class Confirmed:
    """What CHECK last said TRUE to: the word, the spot (map frame) and when (the skills' clock)."""

    word: str
    spot: XY
    at_s: float


@dataclass
class RunMemo:
    """The run's small memory every word shares (AI engine LLD §31.2): when a move last ended on a glimpse
    (one such end per SECOND_LOOK_GAP_S), and what CHECK last confirmed (Plan S2 Task 2)."""

    last_glimpse_s: float = -math.inf
    confirmed: Confirmed | None = None


@dataclass
class SearchBook:
    """One thing's view of the run's memory: the floor, edges and visits are the run's, the maybes and the
    glimpses this thing's. The containers are shared, so what one word learns the next one knows."""

    looked: LookedFloor = field(default_factory=LookedFloor)
    edges_reached: set[Cell] = field(default_factory=set[Cell])
    candidates: Candidates = field(default_factory=Candidates)
    glimpses: GlimpseBook = field(default_factory=GlimpseBook)
    visited: VisitLog = field(default_factory=VisitLog)
    memo: RunMemo = field(default_factory=RunMemo)
    outside: dict[str, float] = field(default_factory=dict[str, float])  # the run's OUTSIDE? memory
    word: str | None = None  # the thing this view is of (None: no thing)
    given_up: list[XY] = field(default_factory=list[XY])  # the run's spots given up (RULEOUT, MISSED 3 times)

    def gave_up(self, p: XY) -> bool:
        """The run gave up on a spot within RULE_M of p: never offered again (MAYBES, a move's edge maybe)."""
        return any(math.dist(p, r) <= RULE_M for r in self.given_up)

    def saw_outside(self, now_s: float) -> None:
        """The thing was seen outside the play area (OUTSIDE?, AI engine LLD §31.2)."""
        if self.word is not None:
            self.outside[self.word] = now_s

    def confirmed_inside(self) -> None:
        """The thing was found inside the area (CHECK TRUE, APPROACH done): OUTSIDE? is FALSE again."""
        if self.word is not None:
            self.outside.pop(self.word, None)

    @property
    def last_glimpse_s(self) -> float:
        return self.memo.last_glimpse_s

    @property
    def confirmed(self) -> Confirmed | None:
        return self.memo.confirmed

    def to_json(self, remembered: list[Remembered]) -> dict[str, Any]:
        """For a word's decisions log (its first line): a replay starts from the same memory. A candidate
        from the memory of things names it by its index in `remembered` (the log's own list); one the memory
        no longer holds (pruned after a home save, review E-E9) is a plain spot - marking it gone changed
        nothing the memory still has."""

        def cand(c: Candidate) -> dict[str, Any]:
            r = (
                None
                if c.remembered is None
                else next((i for i, x in enumerate(remembered) if x is c.remembered), None)
            )
            return {"x": c.x_m, "y": c.y_m, "state": c.state, "tries": c.tries, "reopens": c.reopens, "r": r}

        return {
            "looked": sorted(self.looked.cells),
            "edges": sorted(self.edges_reached),
            "candidates": [cand(c) for c in self.candidates.all()],
            "glimpses": [[g.cls, list(g.at), g.lo_rad, g.hi_rad, g.t_us] for g in self.glimpses.glimpses],
            "looks": [[list(p), b, t] for p, b, t in self.glimpses.looks],
            "visits": [[i, j, t] for (i, j), t in sorted(self.visited.visits.items())],
            "given_up": [list(p) for p in self.given_up],
        }

    @classmethod
    def from_json(cls, d: dict[str, Any], remembered: list[Remembered]) -> SearchBook:
        b = cls()
        b.looked.cells = {(int(i), int(j)) for i, j in d["looked"]}
        b.edges_reached = {(int(i), int(j)) for i, j in d["edges"]}
        for c in d["candidates"]:
            r = None if c["r"] is None else remembered[int(c["r"])]
            b.candidates.restore(Candidate(c["x"], c["y"], c["state"], r, c["tries"], c["reopens"]))
        b.glimpses.glimpses = [Glimpse(c, (a[0], a[1]), lo, hi, t) for c, a, lo, hi, t in d["glimpses"]]
        b.glimpses.looks = [((p[0], p[1]), bb, t) for p, bb, t in d["looks"]]
        b.visited.visits = {(int(i), int(j)): float(t) for i, j, t in d["visits"]}
        b.given_up = [(float(x), float(y)) for x, y in d.get("given_up", [])]  # older logs: none
        return b
