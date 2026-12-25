"""Routes on the cost map (AI engine LLD §18.13.3, Plan Z6): A* on a 10 cm grid (each cell the worst of its
2 x 2 map cells: the nearest obstacle, the dearest cost), 8-connected. A cell is closed only where the tank's
centre is nearer than its half-width to a known obstacle (the body would overlap it going straight); every
step costs its length x (1 + route_cost_w x the cell's centre cost), so a route keeps room to turn round, and
off unknown floor, where it can - no rules (design-notes §166). The start cell is always open."""

from __future__ import annotations

import heapq
import itertools
import math
from collections.abc import Callable
from typing import cast

import cv2
import numpy as np
from numpy.typing import NDArray

from conqueror_ai.domain.camera import FloatArray
from conqueror_ai.domain.drive.costmap import CostMap
from conqueror_ai.domain.drive.limits import Limits

XY = tuple[float, float]

GRID_M = 0.10
SQRT2 = math.sqrt(2.0)
STEPS = (
    (1, 0, 1.0),
    (-1, 0, 1.0),
    (0, 1, 1.0),
    (0, -1, 1.0),
    (1, 1, SQRT2),
    (1, -1, SQRT2),
    (-1, 1, SQRT2),
    (-1, -1, SQRT2),
)


class RouteGrid:
    """The 10 cm grid of one cost map: per cell the step factor per metre, inf where closed. Built once per
    cost map and body half-width, kept on the cost map (`RoutePlanner.grid`, review E-E8)."""

    def __init__(self, cost: CostMap, half_w: float) -> None:
        k = max(1, round(GRID_M / cost.cell_m))
        self.k, self.g = k, cost.n // k
        self.cell_m = cost.cell_m * k
        self.half_m = cost.half_m
        g = self.g
        d = cost.dist[: g * k, : g * k].reshape(g, k, g, k).min(axis=(1, 3))
        cc = cost.centre_cost(half_w)[: g * k, : g * k].reshape(g, k, g, k).max(axis=(1, 3))
        self.factor: FloatArray = np.where(d >= half_w, 1.0 + cost.settings.route_cost_w * cc, np.inf)
        # The searches run on flat lists over the grid padded with closed cells (LLD §27.2): no bounds check,
        # the cell numbers in today's order (row, then column), the eight steps as offsets in STEPS' order.
        self.w = g + 2
        self.padded: list[float] = np.pad(self.factor, 1, constant_values=np.inf).ravel().tolist()
        self.steps: list[tuple[int, float]] = [(di * self.w + dj, ln * self.cell_m) for di, dj, ln in STEPS]
        self._labels: NDArray[np.int32] | None = None

    def pad(self, i: int, j: int) -> int:
        return (i + 1) * self.w + j + 1

    def unpad(self, k: int) -> tuple[int, int]:
        i, j = divmod(k, self.w)
        return i - 1, j - 1

    def octile_from(self, t: tuple[int, int], k2: float) -> list[float]:
        """Per padded cell the octile distance to cell t in metres (A*'s h without a reach, LLD §27.2)."""
        idx = np.arange(-1, self.g + 1)
        dx = np.abs(idx - t[0])[:, None]
        dy = np.abs(idx - t[1])[None, :]
        h = self.cell_m * (np.maximum(dx, dy) + k2 * np.minimum(dx, dy))
        return h.ravel().tolist()

    def labels(self) -> NDArray[np.int32]:
        """The 8-connected parts of the open cells, numbered (0: closed) - a step goes to any open neighbour,
        diagonals too, so the parts are what a search reaches. Made at the first ask, kept (review 2026-12-25
        P2.2: a route with no way searched the whole grid)."""
        if self._labels is None:
            open_ = np.isfinite(self.factor).astype(np.uint8)
            self._labels = cast("NDArray[np.int32]", cv2.connectedComponents(open_, connectivity=8)[1])
        return self._labels

    def no_way(self, s: tuple[int, int], t: tuple[int, int], goal_ok: bool, reach: float) -> bool:
        """True only when the search from s cannot end: no cell it may end at (t, or with a reach any open
        cell within `reach` cells of t, or the start itself) is in a part the start reaches. The start cell is
        open (the tank is there), so a closed start reaches its open neighbours' parts; a closed goal allowed
        (`goal_ok`) is reached from a neighbour's. False when in doubt (the search decides)."""
        if max(abs(s[0] - t[0]), abs(s[1] - t[1])) <= 1:
            return False  # the goal is the start or beside it
        lab = self.labels()
        mine = _parts(lab, s)
        if (lab[t] or goal_ok) and mine & _parts(lab, t):  # the goal's part (allowed closed: a neighbour's)
            return False
        if reach > 0 and math.hypot(s[0] - t[0], s[1] - t[1]) <= reach + 1e-6:
            return False  # the start itself within reach (a hair more: the search's own floats decide)
        return not (reach > 0 and mine and bool(np.isin(_within(lab, t, reach), list(mine)).any()))

    def search_from(self, s: tuple[int, int]) -> list[float]:
        """The padded step factors for a search from cell s: the start cell open (the tank is there)."""
        f = self.padded.copy()
        k = self.pad(*s)
        if math.isinf(f[k]):
            f[k] = 1.0
        return f

    def of(self, x: float, y: float) -> tuple[int, int] | None:
        i, j = math.floor((x + self.half_m) / self.cell_m), math.floor((y + self.half_m) / self.cell_m)
        return (i, j) if 0 <= i < self.g and 0 <= j < self.g else None

    def centre(self, i: int, j: int) -> XY:
        return ((i + 0.5) * self.cell_m - self.half_m, (j + 0.5) * self.cell_m - self.half_m)

    def cell(self, x: float, y: float) -> tuple[int, int]:
        """The grid cell of a room point (to read `costs()` / `reachable()`); ValueError off the map."""
        ij = self.of(x, y)
        if ij is None:
            raise ValueError(f"({x}, {y}) is outside the map")
        return ij


class RoutePlanner:
    def __init__(self, lim: Limits | None = None) -> None:
        """lim: the tank's body (its half-width closes cells). No state: each cost map keeps its own grid."""
        self.half_w = (lim or Limits()).body_half_w_m

    def grid(self, cost: CostMap) -> RouteGrid:
        """The cost map's 10 cm grid for this body: made at the first use, then kept on the cost map (review
        E-E8: was one grid cached here, rebuilt whenever a tick switched maps)."""
        return cost.memo(("route_grid", self.half_w), lambda: RouteGrid(cost, self.half_w))

    def route(
        self, cost: CostMap, start: XY, goal: XY, goal_ok: bool = False, near_m: float = 0.0
    ) -> list[XY] | None:
        """Room points from start to goal (both exact at the ends), or None: no way, or an end off the map.
        goal_ok: the goal's own cell is allowed whatever its cost (the chase's ball). near_m: the way may
        end at any allowed cell this near the goal (the chase stops that far off anyway; review I2: a ball
        against a sofa has no open cell beside it)."""
        grid = self.grid(cost)
        s, t = grid.of(*start), grid.of(*goal)
        if s is None or t is None:
            return None
        step, steps, w = grid.cell_m, grid.steps, grid.w
        factor = grid.search_from(s)
        si, ti = grid.pad(*s), grid.pad(*t)
        if not goal_ok and math.isinf(factor[ti]):
            return None
        reach = near_m / step  # in cells
        if grid.no_way(s, t, goal_ok, reach):  # the whole grid searched for nothing, else
            return None
        factor[ti] = factor[ti] if math.isfinite(factor[ti]) else 1.0
        n = len(factor)
        tx, ty = t
        k2 = SQRT2 - 1.0
        hypot, inf, push, pop = math.hypot, math.inf, heapq.heappush, heapq.heappop
        best = [inf] * n
        best[si] = 0.0
        came = [0] * n
        end: int | None = None
        if reach <= 0:  # h of every cell at once: the same sums as one by one, so the same floats
            hs = grid.octile_from(t, k2)
            heap = [(hs[si], 0.0, si)]
            while heap:
                _, so_far, cur = pop(heap)
                if cur == ti:
                    end = cur
                    break
                if so_far > best[cur]:
                    continue
                for off, ln in steps:
                    nxt = cur + off
                    f = factor[nxt]
                    if f == inf:
                        continue
                    c = so_far + ln * f
                    if c < best[nxt]:
                        best[nxt] = c
                        came[nxt] = cur
                        push(heap, (c + hs[nxt], c, nxt))
        else:  # h: the straight line to the reach circle, never more than the real cost (factor >= 1); each
            # cell's h kept once worked out (-1: not yet); within reach exactly where h is 0
            hc = [-1.0] * n
            hc[si] = step * max(0.0, hypot(s[0] - tx, s[1] - ty) - reach)
            heap = [(hc[si], 0.0, si)]
            while heap:
                _, so_far, cur = pop(heap)
                if cur == ti or hc[cur] == 0.0:
                    end = cur
                    break
                if so_far > best[cur]:
                    continue
                for off, ln in steps:
                    nxt = cur + off
                    f = factor[nxt]
                    if f == inf:
                        continue
                    c = so_far + ln * f
                    if c < best[nxt]:
                        best[nxt] = c
                        came[nxt] = cur
                        hn = hc[nxt]
                        if hn < 0.0:
                            ni, nj = divmod(nxt, w)
                            hn = hc[nxt] = step * max(0.0, hypot(ni - 1 - tx, nj - 1 - ty) - reach)
                        push(heap, (c + hn, c, nxt))
        if end is None:
            return None
        cells = [end]
        while cells[-1] != si:
            cells.append(came[cells[-1]])
        cells.reverse()
        mid = [grid.centre(*grid.unpad(c)) for c in cells[1:-1]]
        if end != ti:  # ended within reach: its cell, then the goal itself (to steer at)
            mid.append(grid.centre(*grid.unpad(end)))
        return [start, *mid, goal]

    def nearest(self, cost: CostMap, start: XY, accept: Callable[[int, int], bool]) -> tuple[int, int] | None:
        """The cheapest-to-reach 10 cm grid cell that `accept` takes (Dijkstra, stopping at the first one -
        no whole-map search), or None when none is reachable."""
        grid = self.grid(cost)
        s = grid.of(*start)
        if s is None:
            return None
        return self._dijkstra(grid, s, accept)[1]

    def reachable(self, cost: CostMap, start: XY) -> NDArray[np.bool_]:
        """Per 10 cm grid cell whether a route from start reaches it - `costs()` finite, without the costs
        (review E-E6): the 8-connected part of the open cells the start's cell is in (a step goes to any open
        neighbour, diagonals too, so the parts are what the search reaches); all False off the map."""
        grid = self.grid(cost)
        g = grid.g
        s = grid.of(*start)
        if s is None:
            return np.zeros((g, g), np.bool_)
        lab = grid.labels()
        out = np.isin(lab, list(_parts(lab, s)))  # the start cell open: a closed one joins its neighbours'
        out[s] = True
        return out

    def costs(self, cost: CostMap, start: XY) -> FloatArray:
        """The route cost from start to every 10 cm grid cell (Dijkstra), inf where unreachable."""
        grid = self.grid(cost)
        g = grid.g
        s = grid.of(*start)
        if s is None:
            return np.full((g, g), np.inf)
        best, _ = self._dijkstra(grid, s, None)
        return np.array(best).reshape(g + 2, g + 2)[1:-1, 1:-1].copy()

    @staticmethod
    def _dijkstra(
        grid: RouteGrid, s: tuple[int, int], accept: Callable[[int, int], bool] | None
    ) -> tuple[list[float], tuple[int, int] | None]:
        """From cell s: the cost so far to every padded cell, and the first cell `accept` takes in cost order
        (None: no accept, or none reachable - then the costs are complete)."""
        factor, steps = grid.search_from(s), grid.steps
        inf, push, pop = math.inf, heapq.heappush, heapq.heappop
        si, w = grid.pad(*s), grid.w
        best = [inf] * len(factor)
        best[si] = 0.0
        heap = [(0.0, si)]
        while heap:
            so_far, cur = pop(heap)
            if so_far > best[cur]:
                continue
            if accept is not None:
                ci, cj = divmod(cur, w)
                if accept(ci - 1, cj - 1):
                    return best, (ci - 1, cj - 1)
            for off, ln in steps:
                nxt = cur + off
                f = factor[nxt]
                if f != inf:
                    c = so_far + ln * f
                    if c < best[nxt]:
                        best[nxt] = c
                        push(heap, (c, nxt))
        return best, None


def _parts(lab: NDArray[np.int32], c: tuple[int, int]) -> set[int]:
    """The open parts cell c is in: its own, or for a closed cell (taken as open) its open neighbours'."""
    if lab[c]:
        return {int(lab[c])}
    near = lab[max(0, c[0] - 1) : c[0] + 2, max(0, c[1] - 1) : c[1] + 2]
    return {int(v) for v in np.unique(near) if v}


def _within(lab: NDArray[np.int32], t: tuple[int, int], reach: float) -> NDArray[np.int32]:
    """The part numbers of the cells within `reach` cells of t (a hair more than the search's own test)."""
    g, r = lab.shape[0], math.ceil(reach) + 1
    i0, i1, j0, j1 = max(0, t[0] - r), min(g, t[0] + r + 1), max(0, t[1] - r), min(g, t[1] + r + 1)
    ii, jj = np.ogrid[i0:i1, j0:j1]
    return lab[i0:i1, j0:j1][np.hypot(ii - t[0], jj - t[1]) <= reach + 1e-6]


def aim_point(route: list[XY], at: XY, ahead_m: float = 0.5) -> XY:
    """The point ahead_m along the route from the route point nearest the tank (the last when shorter)."""
    if len(route) == 1:
        return route[0]
    near = min(range(len(route)), key=lambda i: math.dist(route[i], at))
    left = ahead_m
    for a, b in itertools.pairwise(route[near:]):
        seg = math.dist(a, b)
        if seg >= left > 0:
            f = left / seg
            return (a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]))
        left -= seg
    return route[-1]
