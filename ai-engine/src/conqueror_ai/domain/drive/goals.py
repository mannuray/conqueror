"""Where to go (AI engine LLD §18.7, §18.13.12, spec 9 §4.1): wander picks seen, open, reachable floor a
little ahead, preferring places it hasn't been lately (so it drifts to the edge of what it has seen, and on),
now and then a new spot; explore picks the cheapest edge between seen floor and unseen space until none is
left; find's search picks the nearest reachable floor the camera hasn't looked at from near (design-notes
§188)."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Protocol, cast, runtime_checkable

import cv2
import numpy as np
from numpy.typing import NDArray

from conqueror_ai.domain.drive.costmap import CostMap
from conqueror_ai.domain.drive.curves import XYTh
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.planner import bearing_deg
from conqueror_ai.domain.drive.route import GRID_M, XY, RoutePlanner
from conqueror_ai.domain.drive.search_book import (
    LOOKED_M,
    VISIT_CELL_M,
    Cell,
    LookedFloor,
    VisitLog,
    looked_key,
)
from conqueror_ai.domain.grid import cell_key

REACHED_M = 0.4  # a destination this near counts as reached

WANDER_RADII_M = (1.5, 1.75, 2.0)
WANDER_NEAR_RADII_M = (0.5, 0.75, 1.0, 1.25)  # only when nothing that far is open (a play area, §174)
WANDER_STEP_DEG = 10
WANDER_NEW_S = 6.0
WANDER_NOISE = 0.3  # the score's random part (a standard deviation)
VISIT_NEAR_M = 0.5  # ... a spot this near a visit counts as visited ...
VISIT_FORGET_S = 60.0  # ... and forgotten over this long
ROOM_W = 0.5  # open room round a spot (up to 1 m) is worth half of it lying straight ahead
# never-visited counts this much: one to the side (0 + 2) beats a visited one ahead (1 + 0) by more than the
# noise's 2 sigma (0.6); behind (-1 + 2) ties with ahead, so the noise decides between those (Z6 review 8)
NOVEL_W = 2.0

EXPLORE_NEW_S = 3.0
UNSEEN_MIN_CELLS = 9  # unseen bits smaller than 30 x 30 cm are ignored (spec 9 §4.1)
FRONTIER_MIN_CELLS = 3  # a stretch of frontier shorter than 30 cm is ignored
VISITED_M = 0.30  # reached frontiers are remembered in cells this big


@runtime_checkable
class DestinationGoal(Protocol):
    """Where to drive next (LLD §19.4): wander, explore and find's search alike, chosen once per skill."""

    done: bool  # nothing left to go to (wander: never)

    def destination(self, now_s: float, at: XYTh, cost: CostMap, planner: RoutePlanner) -> XY | None: ...

    def drop(self) -> None: ...


class PointGoal:
    """SETXY (LLD §21.2): the one destination is the point itself. No route to it is the skill's matter (it
    ends no_way after NO_ROUTE_S), so there is nothing to drop."""

    def __init__(self, point: XY) -> None:
        self.done = False
        self.point = point

    def drop(self) -> None:
        pass

    def destination(self, now_s: float, at: XYTh, cost: CostMap, planner: RoutePlanner) -> XY | None:
        return self.point


class WanderGoal:
    def __init__(
        self, rng: random.Random, lim: Limits | None = None, visited: VisitLog | None = None
    ) -> None:
        """visited: where the tank has been - the run's (LLD §29.3), or its own."""
        self.done = False  # wander never runs out
        self.rng = rng
        self._sweep_r_m = (lim or Limits()).sweep_r_m
        self._dest: XY | None = None
        self._picked_s = 0.0
        self.visited = visited if visited is not None else VisitLog()  # visit cell -> when last in it

    def drop(self) -> None:
        """The current destination has no route: pick another next time."""
        self._dest = None

    def destination(self, now_s: float, at: XYTh, cost: CostMap, planner: RoutePlanner) -> XY | None:
        """The skill's: the visit, then the pick with its own random numbers, then kept."""
        self.visited.visits[self._visit_key(at[:2])] = now_s
        d, kept = self._choose(now_s, at, cost, planner, self.rng)
        if not kept:
            self.commit(d, now_s)
        return d

    def pick(
        self, now_s: float, at: XYTh, cost: CostMap, planner: RoutePlanner, rng: random.Random
    ) -> XY | None:
        """Where wander would go now (WANDERSPOT, LLD §29.4): nothing changes - no visit, no destination
        kept; the random numbers are drawn from `rng`."""
        return self._choose(now_s, at, cost, planner, rng)[0]

    def commit(self, spot: XY | None, now_s: float) -> None:
        """The spot is the destination now (kept for WANDER_NEW_S or until reached)."""
        self._dest, self._picked_s = spot, now_s

    def _choose(
        self, now_s: float, at: XYTh, cost: CostMap, planner: RoutePlanner, rng: random.Random
    ) -> tuple[XY | None, bool]:
        """The destination, and whether it is the one kept from before."""
        d = self._dest
        if d is not None and math.dist(d, at[:2]) > REACHED_M and now_s - self._picked_s < WANDER_NEW_S:
            return d, True
        # spots behind a wall are skipped, not tried and dropped
        reach = planner.reachable(cost, (at[0], at[1]))
        best: tuple[float, XY] | None = None
        for radii in (WANDER_RADII_M, WANDER_NEAR_RADII_M):
            if best is None:
                best = self._best(now_s, at, cost, planner, reach, radii, rng)
        return (None if best is None else best[1]), False

    def _best(
        self,
        now_s: float,
        at: XYTh,
        cost: CostMap,
        planner: RoutePlanner,
        reach: NDArray[np.bool_],
        radii: tuple[float, ...],
        rng: random.Random,
    ) -> tuple[float, XY] | None:
        """The best-scoring open, seen, reachable spot on these circles round the tank, or None."""
        open_m = self._sweep_r_m + cost.settings.keep_out_m  # a spot it can stand and turn on (~25 cm)
        grid = planner.grid(cost)
        best: tuple[float, XY] | None = None
        for r in radii:
            for k in range(0, 360, WANDER_STEP_DEG):
                a = at[2] + math.radians(k)
                p = (at[0] + r * math.cos(a), at[1] + r * math.sin(a))
                room = cost.dist_m(*p)
                if room < open_m or not cost.seen_at(*p) or not reach[grid.cell(*p)]:
                    continue
                score = math.cos(math.radians(bearing_deg(at, p))) + ROOM_W * min(room, 1.0)
                score += NOVEL_W * self._novelty(p, now_s) + rng.gauss(0.0, WANDER_NOISE)
                if best is None or score > best[0]:
                    best = (score, p)
        return best

    @staticmethod
    def _visit_key(p: XY) -> tuple[int, int]:
        return VisitLog.key(p)

    def _novelty(self, p: XY, now_s: float) -> float:
        """1 where the tank has never been near; after a visit, rising back to 1 over VISIT_FORGET_S."""
        i0, j0 = self._visit_key(p)
        n = math.ceil(VISIT_NEAR_M / VISIT_CELL_M)
        last = max(
            (
                t
                for i in range(i0 - n, i0 + n + 1)
                for j in range(j0 - n, j0 + n + 1)
                if (t := self.visited.visits.get((i, j))) is not None
                and math.dist(p, ((i + 0.5) * VISIT_CELL_M, (j + 0.5) * VISIT_CELL_M)) <= VISIT_NEAR_M
            ),
            default=None,
        )
        return 1.0 if last is None else min(1.0, (now_s - last) / VISIT_FORGET_S)


class ExploreGoal:
    def __init__(self) -> None:
        self.done = False
        self._dest: XY | None = None
        self._picked_s = 0.0
        self._visited: set[tuple[int, int]] = set()

    def drop(self) -> None:
        """The current target has no route (the map changed since it was picked): pick again next time."""
        self._dest = None

    @staticmethod
    def _key(p: XY) -> tuple[int, int]:
        return cell_key(p, VISITED_M)

    def destination(self, now_s: float, at: XYTh, cost: CostMap, planner: RoutePlanner) -> XY | None:
        """The cheapest reachable frontier; None (and done) when none is left."""
        d = self._dest
        if d is not None and math.dist(d, at[:2]) <= REACHED_M:
            self._visited.add(self._key(d))
            d = None
        if d is not None and now_s - self._picked_s < EXPLORE_NEW_S:
            return d
        edges = frontier(cost, planner.half_w)
        grid = planner.grid(cost)

        def accept(i: int, j: int) -> bool:  # an unvisited frontier cell; reached ones are remembered
            if not edges[i, j]:
                return False
            p = grid.centre(i, j)
            if math.dist(p, at[:2]) <= REACHED_M:
                self._visited.add(self._key(p))
                return False
            return self._key(p) not in self._visited

        # the cheapest frontier is the first an outward search reaches (review M1: no whole-map search)
        ij = planner.nearest(cost, (at[0], at[1]), accept)
        best = None if ij is None else (0.0, grid.centre(*ij))
        self._dest, self._picked_s = (None if best is None else best[1]), now_s
        self.done = best is None
        return self._dest


def reach_rule(at: XY, looked: LookedFloor, reached: set[Cell]) -> None:
    """The floor at the tank (AI engine LLD §31.2): every LOOKED_M cell whose centre is within REACHED_M of
    `at` is looked at and reached - the tank stands on it."""
    n = math.ceil(REACHED_M / LOOKED_M) + 1
    i0, j0 = looked_key(at)
    for i in range(i0 - n, i0 + n + 1):
        for j in range(j0 - n, j0 + n + 1):
            if math.dist(((i + 0.5) * LOOKED_M, (j + 0.5) * LOOKED_M), at) <= REACHED_M:
                looked.cells.add((i, j))
                reached.add((i, j))


def frontier(cost: CostMap, half_w: float) -> NDArray[np.bool_]:
    """Seen, open 10 cm cells next to unseen space (bits under 30 x 30 cm ignored); stretches of frontier
    under 30 cm dropped - explore's goal, find's edges of the unseen, the EDGES question. Made once per cost
    map and kept on it (read-only: copy before changing it)."""
    return cost.memo(("frontier", half_w), lambda: _frontier(cost, half_w))


def _frontier(cost: CostMap, half_w: float) -> NDArray[np.bool_]:
    k = max(1, round(GRID_M / cost.cell_m))
    g = cost.n // k
    seen = cast("NDArray[np.bool_]", cost.seen[: g * k, : g * k].reshape(g, k, g, k).any(axis=(1, 3)))
    dist = cast("NDArray[np.float64]", cost.dist[: g * k, : g * k].reshape(g, k, g, k).min(axis=(1, 3)))
    unseen_big = _big_parts(~seen, UNSEEN_MIN_CELLS).astype(np.uint8)
    near_unseen = cast("NDArray[np.uint8]", cv2.dilate(unseen_big, np.ones((3, 3), np.uint8))) > 0
    out = _big_parts(seen & (dist >= half_w) & near_unseen, FRONTIER_MIN_CELLS)
    out.flags.writeable = False
    return out


def _big_parts(mask: NDArray[np.bool_], min_cells: int) -> NDArray[np.bool_]:
    """The 8-connected parts of a mask with at least min_cells cells."""
    out = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    n, labels, stats = cast("tuple[int, NDArray[np.int32], NDArray[np.int32]]", out[:3])
    keep = np.zeros(n, np.bool_)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= min_cells
    return keep[labels]


@dataclass
class SearchPick:
    """One choice of find's search, and the cells it found looked at or reached on the way (the floor under
    the tank, the destination reached) - marked only when the skill commits it."""

    dest: XY | None
    edge: bool = False  # the destination is an edge of the unseen
    kept: bool = False  # the destination from before, still wanted
    looked: set[Cell] = field(default_factory=set[Cell])
    reached: set[Cell] = field(default_factory=set[Cell])


class SearchGoal:
    """Find's search (design-notes §188-§189): the nearest reachable seen floor not yet looked at from within
    SURE_REACH_M, or edge of unseen floor not yet reached (explore's frontier: floor hidden behind things gets
    seen, floor run c2); None (and done) when neither is left. The looked-at floor and the edges reached are
    the run's (LLD §29.3) when handed in."""

    def __init__(self, looked: LookedFloor | None = None, edges_reached: set[Cell] | None = None) -> None:
        self.done = False
        self._dest: XY | None = None
        self._picked_s = 0.0
        self._looked = looked if looked is not None else LookedFloor()
        self._edges_reached = edges_reached if edges_reached is not None else set[Cell]()  # frontiers been to
        self._dest_edge = False  # the destination is an edge of the unseen

    def drop(self) -> None:
        """The current target has no route: pick again next time."""
        self._dest = None

    def looked_cells(self) -> list[XY]:
        """The centres of the looked-at cells (for the viewer)."""
        return self._looked.centres()

    def looked(self, p: XY) -> bool:
        return self._looked.has(p)

    def look(self, at: XYTh, pan_deg: float, cam_x_m: float) -> None:
        """One still picture: the camera at the lens (cam_x_m ahead of the tank's centre), its axis pan_deg
        from the tank's heading (pan = -bearing); its near view is searched."""
        self._looked.mark(at, pan_deg, cam_x_m)

    def destination(self, now_s: float, at: XYTh, cost: CostMap, planner: RoutePlanner) -> XY | None:
        c = self.choose(now_s, at, cost, planner)
        self.commit(c, now_s)
        return c.dest

    def pick(self, now_s: float, at: XYTh, cost: CostMap, planner: RoutePlanner) -> XY | None:
        """Where the search would go now (UNSEEN, LLD §29.4): nothing is marked, nothing kept."""
        return self.choose(now_s, at, cost, planner).dest

    def commit(self, c: SearchPick, now_s: float) -> None:
        """The skill takes the choice: the cells it found looked at / reached are marked, the destination
        kept."""
        self._looked.cells |= c.looked
        self._edges_reached |= c.reached
        if not c.kept:
            self._dest, self._picked_s, self._dest_edge = c.dest, now_s, c.edge
            self.done = c.dest is None

    def choose(self, now_s: float, at: XYTh, cost: CostMap, planner: RoutePlanner) -> SearchPick:
        """The choice, without side effects (`commit` applies it)."""
        looked, reached = self._looked.cells, self._edges_reached
        new = SearchPick(None)
        d = self._dest
        if d is not None and math.dist(d, at[:2]) <= REACHED_M:  # there: its spot counts (the tank is on it)
            new.looked.add(looked_key(d))
            new.reached.add(looked_key(d))
            d = None
        if d is not None and now_s - self._picked_s < EXPLORE_NEW_S and self._still_wanted(d):
            new.dest, new.kept, new.edge = d, True, self._dest_edge
            return new
        edges = frontier(cost, planner.half_w)
        grid = planner.grid(cost)

        def accept(i: int, j: int) -> bool:  # seen floor not looked at, or an unreached edge of the unseen
            p = grid.centre(i, j)
            if not cost.seen_at(*p):
                return False
            k = looked_key(p)
            edge = bool(edges[i, j]) and k not in reached and k not in new.reached
            if (k in looked or k in new.looked) and not edge:
                return False
            if math.dist(p, at[:2]) <= REACHED_M:  # at the tank: looked at, and reached
                new.looked.add(k)
                new.reached.add(k)
                return False
            return True

        ij = planner.nearest(cost, (at[0], at[1]), accept)
        new.dest = None if ij is None else grid.centre(*ij)
        new.edge = ij is not None and bool(edges[ij])
        return new

    def _still_wanted(self, d: XY) -> bool:
        """An edge until reached; other floor until looked at."""
        k = looked_key(d)
        return k not in self._edges_reached if self._dest_edge else k not in self._looked.cells
