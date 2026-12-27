"""Names on the map, the GO THERE spot and where words (AI engine LLD §23.3)."""

from __future__ import annotations

import math
from collections.abc import Iterable

import numpy as np
import pytest
from numpy.typing import NDArray

from conqueror_ai.domain.places import (
    GO_CLEAR_M,
    GO_FAR_M,
    GO_NEAR_M,
    MAX_BLOCK,
    TAP_M,
    Place,
    Places,
    Refusal,
    name_check,
    where_words,
)
from conqueror_ai.domain.room_map import MapSnapshot
from conqueror_ai.domain.types import Pose

N, CELL = 160, 0.05


def ij(x: float, y: float) -> tuple[int, int]:
    return int(np.floor(x / CELL + N / 2)), int(np.floor(y / CELL + N / 2))


def centre(i: int, j: int) -> tuple[float, float]:
    return (i - N / 2 + 0.5) * CELL, (j - N / 2 + 0.5) * CELL


def box(x0: float, x1: float, y0: float, y1: float) -> list[tuple[int, int]]:
    """The cells whose centres lie in [x0, x1) x [y0, y1)."""
    i0, i1 = ij(x0, 0)[0], ij(x1, 0)[0]
    j0, j1 = ij(0, y0)[1], ij(0, y1)[1]
    return [(i, j) for i in range(i0, i1) for j in range(j0, j1)]


def snap(blocks: Iterable[tuple[int, int]], seen: Iterable[tuple[int, int]] = ()) -> MapSnapshot:
    b = np.zeros((N, N), np.bool_)
    s = np.zeros((N, N), np.bool_)
    for c in blocks:
        b[c] = True
    for c in seen:
        s[c] = True
    return MapSnapshot(0, None, CELL, b, np.zeros((N, N), np.bool_), s, False, True, True)


BLOCK = box(0.8, 1.2, -0.2, 0.2)  # a 40 x 40 cm block round (1, 0)
ALL_FLOOR = box(-1.0, 2.5, -1.5, 1.5)


def dist_to(cells: list[tuple[int, int]], p: tuple[float, float]) -> float:
    return min(math.dist(centre(*c), p) for c in cells)


def test_name_at_near_block() -> None:
    p = Places().name_at(snap(BLOCK), 1.0, 0.30, "bed")  # the block's edge is 0.10 m away
    assert isinstance(p, Place)
    assert p.name == "bed" and abs(p.x_m - 1.0) < 0.03 and abs(p.y_m) < 0.03


def test_name_at_too_far() -> None:
    r = Places().name_at(snap(BLOCK), 1.0, 0.40, "bed")  # 0.20 m away
    assert r == Refusal("Tap a red or amber block to name it.")


def test_name_l_shape() -> None:
    cells = box(0.0, 1.0, 0.0, 0.1) + box(0.9, 1.0, 0.1, 1.0)  # an L: its mean is off the block
    p = Places().name_at(snap(cells), 0.5, 0.05, "sofa")
    assert isinstance(p, Place)
    assert ij(p.x_m, p.y_m) in set(cells)


def test_name_rules() -> None:
    for bad in ["", "   ", "x" * 25, "bed2", "person", "kids", "my baby"]:
        assert isinstance(name_check(bad), Refusal), bad
    assert name_check("person") == Refusal("I don't name people.")
    assert name_check("  Toy   Box ") == "toy box"
    assert name_check("old-chair") == "old-chair"


def test_rename_unname() -> None:
    ps = Places()
    p = ps.name_at(snap(BLOCK), 1.0, 0.0, "bed")
    assert isinstance(p, Place)
    r = ps.rename(p.id, "Cot")
    assert isinstance(r, Place) and r.name == "cot" and ps.all() == [r]
    assert ps.rename(99, "x") == Refusal("I can't find that name.")
    assert ps.unname(p.id) and ps.all() == [] and not ps.unname(p.id)


def test_fifty_one() -> None:
    ps = Places([Place(i, f"thing {chr(97 + i % 26)}", 0.0, 0.0) for i in range(50)])
    assert ps.name_at(snap(BLOCK), 1.0, 0.0, "bed") == Refusal("That's 50 names - take one off first.")


def test_same_name_twice() -> None:
    ps = Places()
    a = ps.name_at(snap(BLOCK), 1.0, 0.0, "chair")
    b = ps.name_at(snap(BLOCK), 1.0, 0.0, "chair")
    assert isinstance(a, Place) and isinstance(b, Place) and a.id != b.id and len(ps.all()) == 2


def test_go_spot_open_floor() -> None:
    sn = snap(BLOCK, ALL_FLOOR)
    ps = Places()
    p = ps.name_at(sn, 1.0, 0.0, "box")
    assert isinstance(p, Place)
    g = ps.go_spot(sn, p, Pose(0, -0.5, 0.0, 0.0, 0.0, 0.0))
    assert g is not None
    d = dist_to(BLOCK, g)
    assert GO_NEAR_M - 1e-6 <= d <= GO_FAR_M + 1e-6
    assert g[0] < 0.8  # on the tank's side


def test_go_spot_unseen_side() -> None:
    seen = [c for c in ALL_FLOOR if centre(*c)[0] > 0.85]  # nothing seen on the tank's (-x) side
    sn = snap(BLOCK, seen)
    ps = Places()
    p = ps.name_at(sn, 1.0, 0.0, "box")
    assert isinstance(p, Place)
    g = ps.go_spot(sn, p, Pose(0, -0.5, 0.0, 0.0, 0.0, 0.0))
    assert g is not None and g[0] > 0.85


def test_go_spot_none() -> None:
    sn = snap(BLOCK)  # no floor seen round it
    ps = Places()
    p = ps.name_at(sn, 1.0, 0.0, "box")
    assert isinstance(p, Place)
    assert ps.go_spot(sn, p, Pose(0, -0.5, 0.0, 0.0, 0.0, 0.0)) is None
    assert ps.go_spot(snap([], ALL_FLOOR), p, Pose(0, -0.5, 0.0, 0.0, 0.0, 0.0)) is None  # the block faded


def test_go_spot_clear_of_others() -> None:
    other = box(0.3, 0.4, -0.2, 0.2)  # another block between the tank and the box
    sn = snap(BLOCK + other, ALL_FLOOR)
    ps = Places()
    p = ps.name_at(sn, 1.0, 0.0, "box")
    assert isinstance(p, Place)
    g = ps.go_spot(sn, p, Pose(0, -0.5, 0.0, 0.0, 0.0, 0.0))
    assert g is not None
    assert dist_to(other, g) >= GO_CLEAR_M - 1e-6


def test_where_near_name() -> None:
    assert where_words(1.0, 0.5, [Place(1, "bed", 1.0, 0.0)], [], True) == "near the bed"


def test_where_near_thing() -> None:
    assert where_words(1.0, 0.5, [], [("chair", 1.2, 0.5)], True) == "near the chair"


def test_where_nearest_of_two() -> None:
    w = where_words(1.0, 0.0, [Place(1, "bed", 1.8, 0.0)], [("chair", 1.3, 0.0)], True)
    assert w == "near the chair"


def test_where_far_home() -> None:
    assert where_words(1.2, 0.0, [Place(1, "bed", 3.0, 0.0)], [], True) == "1.2 m from home"


def test_where_far_start() -> None:
    assert where_words(0.0, -2.0, [], [], False) == "2.0 m from the start"


# ---- the GO THERE spot by distance transforms (review 2026-12-25 P2.1): the same spots, quick

F64 = NDArray[np.float64]


# The pre-review code, verbatim from dcf2ecb (`_block_at`, `_min_dist`, `Places.go_spot` as a function): the
# reference the quick one must match exactly, float rounding at the bounds included.


def _old_centres(cells: NDArray[np.intp], cell_m: float, n: int) -> F64:
    return (cells.astype(np.float64) - n / 2 + 0.5) * cell_m


def _old_block_at(snap: MapSnapshot, x: float, y: float) -> NDArray[np.intp] | None:
    n, cell = snap.blocked.shape[0], snap.cell_m
    reach = math.ceil((TAP_M + cell) / cell)
    cx, cy = math.floor(x / cell + n / 2), math.floor(y / cell + n / 2)
    i0, i1, j0, j1 = max(0, cx - reach), min(n, cx + reach + 1), max(0, cy - reach), min(n, cy + reach + 1)
    if i0 >= i1 or j0 >= j1:
        return None
    near = np.argwhere(snap.blocked[i0:i1, j0:j1]) + np.array([i0, j0])
    if near.size == 0:
        return None
    d = np.hypot(*(_old_centres(near, cell, n) - np.array([x, y])).T)
    k = int(np.argmin(d))
    if d[k] > TAP_M + cell / 2:
        return None
    seen = {(int(near[k, 0]), int(near[k, 1]))}
    todo = list(seen)
    while todo and len(seen) < MAX_BLOCK:
        i, j = todo.pop()
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                a, b = i + di, j + dj
                if 0 <= a < n and 0 <= b < n and (a, b) not in seen and snap.blocked[a, b]:
                    seen.add((a, b))
                    todo.append((a, b))
    return np.array(sorted(seen), np.intp)


def _old_min_dist(points: F64, to: F64) -> F64:
    out = np.full(len(points), np.inf)
    for s in range(0, len(to), 512):
        t = to[s : s + 512]
        d = np.hypot(points[:, None, 0] - t[None, :, 0], points[:, None, 1] - t[None, :, 1]).min(axis=1)
        out = np.minimum(out, d)
    return out


def _old_go_spot(snap: MapSnapshot, place: Place, pose: Pose | None) -> tuple[float, float] | None:
    block = _old_block_at(snap, place.x_m, place.y_m)
    if block is None:
        return None
    n, cell = snap.blocked.shape[0], snap.cell_m
    pad = math.ceil(GO_FAR_M / cell) + 1
    i0, j0 = max(0, int(block[:, 0].min()) - pad), max(0, int(block[:, 1].min()) - pad)
    i1, j1 = min(n, int(block[:, 0].max()) + pad + 1), min(n, int(block[:, 1].max()) + pad + 1)
    win = np.s_[i0:i1, j0:j1]
    offset = np.array([i0, j0])
    floor = np.argwhere(snap.seen[win] & ~snap.blocked[win]) + offset
    if floor.size == 0:
        return None
    pts = _old_centres(floor, cell, n)
    d = _old_min_dist(pts, _old_centres(block, cell, n))
    ok = (d >= GO_NEAR_M) & (d <= GO_FAR_M)
    mine = np.zeros((n, n), np.bool_)
    mine[block[:, 0], block[:, 1]] = True
    clear = math.ceil(GO_CLEAR_M / cell) + 1
    k0, l0 = max(0, i0 - clear), max(0, j0 - clear)
    k1, l1 = min(n, i1 + clear), min(n, j1 + clear)
    others = np.argwhere(snap.blocked[k0:k1, l0:l1] & ~mine[k0:k1, l0:l1]) + np.array([k0, l0])
    if others.size and ok.any():
        ok &= _old_min_dist(pts, _old_centres(others, cell, n)) >= GO_CLEAR_M
    if not ok.any():
        return None
    to = (pose.x_m, pose.y_m) if pose is not None else (place.x_m, place.y_m)
    cand = pts[ok]
    best = cand[int(np.argmin(np.hypot(cand[:, 0] - to[0], cand[:, 1] - to[1])))]
    return round(float(best[0]), 2), round(float(best[1]), 2)


def _walled(seed: int) -> MapSnapshot:
    """A room: walls round, a few boxes (some joined to the walls), floor seen in most of it."""
    rng = np.random.default_rng(seed)
    b = np.zeros((N, N), np.bool_)
    b[10, 10:150] = b[149, 10:150] = b[10:150, 10] = b[10:150, 149] = True
    for _ in range(int(rng.integers(2, 7))):
        i, j = (int(v) for v in rng.integers(11, 140, 2))
        h, w = (int(v) for v in rng.integers(2, 25, 2))
        b[i : i + h, j : j + w] = True
    s = np.zeros((N, N), np.bool_)
    s[11:149, 11:149] = rng.random((138, 138)) > 0.1
    return MapSnapshot(0, None, CELL, b, np.zeros((N, N), np.bool_), s, False, True, True)


@pytest.mark.parametrize("seed", range(12))
def test_go_spot_same_as_the_pairwise_one(seed: int) -> None:
    sn = _walled(seed)
    blocked = np.argwhere(sn.blocked)
    rng = np.random.default_rng(100 + seed)
    for k in rng.choice(len(blocked), 5, replace=False).tolist():
        x, y = centre(int(blocked[k, 0]), int(blocked[k, 1]))
        place = Place(1, "box", round(x, 2), round(y, 2))
        for pose in (Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0), Pose(0, -2.5, 1.7, 0.0, 0.0, 0.0), None):
            assert Places().go_spot(sn, place, pose) == _old_go_spot(sn, place, pose), (seed, k, pose)


@pytest.mark.parametrize("seed", range(3))
def test_go_spot_same_on_the_tests_own_maps(seed: int) -> None:
    other = box(0.3, 0.4, -0.2, 0.2)
    for sn in (snap(BLOCK, ALL_FLOOR), snap(BLOCK + other, ALL_FLOOR), snap(BLOCK)):
        place = Place(1, "box", 1.0, 0.0)
        pose = Pose(0, -0.5 + 0.3 * seed, 0.1 * seed, 0.0, 0.0, 0.0)
        assert Places().go_spot(sn, place, pose) == _old_go_spot(sn, place, pose)


def test_go_spot_on_a_block_joined_to_the_walls_is_quick() -> None:
    """Measured 171 ms pairwise (review 2026-12-25 engine-app F2); a distance transform is O(window)."""
    import time

    b = np.zeros((N, N), np.bool_)
    b[0, :] = b[-1, :] = b[:, 0] = b[:, -1] = True  # the room's walls: the window is the whole map
    b[1:40, 70:90] = True  # a bed joined to the wall
    s = np.zeros((N, N), np.bool_)
    s[1:-1, 1:-1] = True
    s &= ~b
    sn = MapSnapshot(0, None, CELL, b, np.zeros((N, N), np.bool_), s, False, True, True)
    place = Place(1, "bed", *centre(20, 80))
    ps = Places()
    assert ps.go_spot(sn, place, POSE0) is not None  # warm (imports, first calls)
    t0 = time.perf_counter()
    best = min(_timed(ps, sn, place) for _ in range(3))
    assert best < 0.020, f"{(time.perf_counter() - t0) * 1e3:.0f} ms for 3"


POSE0 = Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0)


def _timed(ps: Places, sn: MapSnapshot, place: Place) -> float:
    import time

    t = time.perf_counter()
    ps.go_spot(sn, place, POSE0)
    return time.perf_counter() - t


def test_a_tap_on_a_cell_edge_takes_the_shared_rule() -> None:
    """Plan K5: a tap exactly on a cell edge names the block the one grid's cell is in (the tap's window is
    TAP_M wide, so the old formula's cell before names it too - this guards that it still does)."""
    from conqueror_ai.domain.grid import Grid

    g = Grid.of(N, CELL)
    k = next(
        k
        for k in range(1, N)
        if math.floor(float(g.corners(k)) / CELL + N / 2) != g.cell(float(g.corners(k)), 0)[0]
    )
    x = float(g.corners(k))
    i, j = g.cell(x, 0.32)
    p = Places().name_at(snap([(i, j)]), x, 0.32, "edge")
    assert isinstance(p, Place)
    assert (p.x_m, p.y_m) == (round(g.centre(i, j)[0], 2), round(g.centre(i, j)[1], 2))


def test_a_diagonal_block_keeps_its_name_point() -> None:
    """Plan K5 final review: the middle of a diagonal block lies on a cell corner; which cell that is must
    come from places' own centre rounding (as before), or the name's point moves up to half a cell."""
    cells = [(21, 50), (22, 51)]
    mx = (centre(*cells[0])[0] + centre(*cells[1])[0]) / 2
    my = (centre(*cells[0])[1] + centre(*cells[1])[1]) / 2
    p = Places().name_at(snap(cells), mx, my, "x")
    assert isinstance(p, Place)
    assert (p.x_m, p.y_m) == (-2.93, -1.48)
