"""Plan K5's pin (AI engine LLD §41.4): the cells and centres every copy of the grid maths gives today, for
5 000 points - random, exactly on cell edges, a hair off them, and beyond the map - digested. The one grid
must give the same. `places` and the map picture are pinned only on points off the cell edges (§41.2)."""

from __future__ import annotations

import hashlib
import math
from typing import cast

import numpy as np
from numpy.typing import NDArray

from conqueror_ai.domain import map_view
from conqueror_ai.domain.drive.costmap import CostMap
from conqueror_ai.domain.drive.goals import ExploreGoal
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.drive.route import RouteGrid
from conqueror_ai.domain.drive.search_book import VisitLog, looked_key
from conqueror_ai.domain.drive.trusted import _strip  # pyright: ignore[reportPrivateUsage]
from conqueror_ai.domain.grid import Grid
from conqueror_ai.domain.places import _block_at, _centres  # pyright: ignore[reportPrivateUsage]
from conqueror_ai.domain.room_map import Pose, RoomMap
from tests.grid_pins import PINS


def points() -> NDArray[np.float64]:
    r = RoomMap()
    rng = np.random.default_rng(5)
    h, c = r.half_m, r.cell_m
    uniform = rng.uniform(-h - 0.2, h + 0.2, (3000, 2))
    k = rng.integers(0, r.n + 1, (1000, 2))
    edges = k * c - h
    near = edges[rng.integers(0, 1000, 1000)] + rng.choice([-1e-12, 1e-12], (1000, 2))
    return cast("NDArray[np.float64]", np.concatenate([uniform, edges, near]))


def off_edges(pts: NDArray[np.float64]) -> NDArray[np.float64]:
    r = RoomMap()
    frac = (pts + r.half_m) / r.cell_m
    return pts[np.all(np.abs(frac - np.round(frac)) > 1e-6, axis=1)]


def pairs(a: NDArray[np.float64]) -> list[tuple[float, float]]:
    rows = cast("list[list[float]]", a.tolist())
    return [(x, y) for x, y in rows]


def room() -> RoomMap:
    r = RoomMap()
    r.low[70:76, 90:95] = 5.0  # a box
    r.high[100:102, 40:60] = 5.0  # a wall's top
    r.seen[:, :] = True
    return r


def dg(*parts: object) -> str:
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


def measure() -> dict[str, str]:
    pts = points()
    p2 = pairs(pts)
    r = room()
    out: dict[str, str] = {}
    cells = r.cells(pts)
    out["room.cells"] = dg(cells.tolist())
    out["room.is_blocked"] = dg([r.is_blocked(x, y) for x, y in p2])
    out["room._near"] = dg(r._near(cells, (0.3, 0.2)).tolist())  # pyright: ignore[reportPrivateUsage]
    rng = np.random.default_rng(9)
    for k, (x, y, th) in enumerate(rng.uniform([-3.5, -3.5, -math.pi], [3.5, 3.5, math.pi], (20, 3))):
        r.body_over(Pose(0, float(x), float(y), float(th), 0.0, 0.0), 0.12, 0.1, 0.09, 1_000_000 * (k + 1))
    out["room.body_over"] = dg(r.free_us.tolist(), r.driven.tolist(), r.low.tolist())
    snap = room().snapshot(0, None, False, True)
    cost = CostMap(snap, ignore=(0.5, 0.5, 0.4), area=(0.2, -0.1, 3.0))
    out["cost.lethal"] = dg(cost.lethal.tolist())
    of = [cost.cell_of(x, y) for x, y in p2]
    out["cost.cell_of"] = dg(of)
    out["cost.centre"] = dg([None if ij is None else cost.centre(*ij) for ij in of])
    i, j, inside = cost.cells(pts)
    out["cost.cells"] = dg(i.tolist(), j.tolist(), inside.tolist())
    boxes = rng.uniform(-4.3, 4.3, (40, 4))
    out["cost.marks_within"] = dg(
        [cost.marks_within(*map(float, b), skip_driven=s).tolist() for b in boxes for s in (False, True)]
    )
    grid = RouteGrid(cost, 0.1)
    rof = [grid.of(x, y) for x, y in p2]
    out["route.of"] = dg(rof)
    out["route.centre"] = dg([None if ij is None else grid.centre(*ij) for ij in rof])
    poses = rng.uniform([-4.0, -4.0, -math.pi], [4.0, 4.0, math.pi], (50, 3))
    strips = [_strip((float(a), float(b), float(t)), 0.3, Limits(), r.grid) for a, b, t in poses]
    out["trusted._strip"] = dg([None if s is None else s.tolist() for s in strips])
    explore_key = ExploreGoal._key  # pyright: ignore[reportPrivateUsage]
    out["keys"] = dg([looked_key(p) for p in p2], [VisitLog.key(p) for p in p2], [explore_key(p) for p in p2])
    off = pairs(off_edges(pts))
    blocks = [_block_at(snap, x, y) for x, y in off[:600]]
    out["places._block_at"] = dg([None if b is None else b.tolist() for b in blocks])
    ij = np.argwhere(snap.blocked)
    out["places._centres"] = dg(
        np.round(_centres(ij, Grid.of(snap.blocked.shape[0], snap.cell_m)), 9).tolist()
    )
    img = map_view.skill_image(snap, SkillNotes(pending=off[:800]))
    out["map_view"] = dg(img.tobytes())
    return out


def test_the_grid_is_pinned() -> None:
    assert measure() == PINS
