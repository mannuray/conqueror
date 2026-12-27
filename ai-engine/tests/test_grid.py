"""The one grid (Plan K5, AI engine LLD §41): a point's cell and back, the map's edges, the coarser grid."""

from __future__ import annotations

import math

import numpy as np

from conqueror_ai.domain.grid import Grid, cell_key

G = Grid.of(160, 0.05)


def test_of_puts_the_middle_at_zero() -> None:
    assert G.half_m == 4.0
    assert G.cell(0.0, 0.0) == (80, 80)
    assert G.cell(-4.0, -4.0) == (0, 0)


def test_cell_and_centre_round_trip() -> None:
    rng = np.random.default_rng(1)
    for x, y in rng.uniform(-3.99, 3.99, (500, 2)):
        i, j = G.cell(float(x), float(y))
        cx, cy = G.centre(i, j)
        assert abs(cx - x) <= G.cell_m / 2 + 1e-12 and abs(cy - y) <= G.cell_m / 2 + 1e-12
        assert G.cell(cx, cy) == (i, j)


def test_inside_at_the_edges() -> None:
    assert G.inside(0, 0) and G.inside(159, 159)
    assert not G.inside(-1, 5) and not G.inside(5, 160) and not G.inside(160, 0)
    assert G.cell(4.0, 0.0)[0] == 160  # the map's far edge belongs to the cell beyond it


def test_cells_matches_cell_and_marks_off_the_map() -> None:
    rng = np.random.default_rng(2)
    xy = np.concatenate([rng.uniform(-4.3, 4.3, (1000, 2)), [[math.nan, 0.0], [math.inf, 1.0]]])
    ij, inside = G.cells(xy)
    for (x, y), (i, j), ok in zip(
        xy[:1000].tolist(), ij[:1000].tolist(), inside[:1000].tolist(), strict=True
    ):
        want = G.cell(x, y)
        assert ok == G.inside(*want)
        assert (i, j) == (want if ok else (0, 0))
    assert not inside[1000] and not inside[1001]  # a broken point is off the map
    assert np.array_equal(G.floors(xy[:1000]), np.array([G.cell(x, y) for x, y in xy[:1000].tolist()]))


def test_centres_and_corners_are_the_scalar_ones() -> None:
    ij = np.array([[0, 0], [3, 159], [80, 7]])
    assert np.array_equal(G.centres(ij), np.array([G.centre(i, j) for i, j in ij.tolist()]))
    assert G.corners(np.array([0, 160])).tolist() == [-4.0, 4.0]


def test_coarsen_keeps_whole_cells() -> None:
    c = Grid.of(161, 0.05).coarsen(2)
    assert (c.n, c.cell_m, c.half_m) == (80, 0.1, Grid.of(161, 0.05).half_m)


def test_cell_key_is_origin_zero() -> None:
    assert cell_key((0.0, 0.0), 0.3) == (0, 0)
    assert cell_key((-0.01, 0.31), 0.3) == (-1, 1)


def test_on_map_cell_is_cell_when_inside() -> None:
    rng = np.random.default_rng(4)
    for x, y in rng.uniform(-4.3, 4.3, (2000, 2)).tolist():
        ij = G.cell(x, y)
        assert G.on_map(x, y) == (ij if G.inside(*ij) else None)
