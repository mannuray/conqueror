"""One grid for the room map's cells (Plan K5, AI engine LLD §41): a point to its cell, a cell to its centre,
the cell edges, whether a cell is on the map, and a coarser grid. The map's middle is (0, 0); cell (0, 0) is
the corner at (-half_m, -half_m). Every map, cost map, route grid and view takes its cells from here."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import cast

import numpy as np
from numpy.typing import ArrayLike, NDArray

XY = tuple[float, float]
FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]


@dataclass(frozen=True, slots=True)
class Grid:
    """n x n cells of cell_m; half_m is kept as given (each map keeps its exact half, LLD §41.2)."""

    n: int
    cell_m: float
    half_m: float

    @staticmethod
    def of(n: int, cell_m: float) -> Grid:
        return Grid(n, cell_m, n * cell_m / 2)

    def cell(self, x: float, y: float) -> tuple[int, int]:
        """The cell of a point, on the map or not (see `inside`)."""
        return math.floor((x + self.half_m) / self.cell_m), math.floor((y + self.half_m) / self.cell_m)

    def on_map(self, x: float, y: float) -> tuple[int, int] | None:
        """The cell of a point on the map, else None - one call, for the lookups made per route step."""
        i, j = math.floor((x + self.half_m) / self.cell_m), math.floor((y + self.half_m) / self.cell_m)
        return (i, j) if 0 <= i < self.n and 0 <= j < self.n else None

    def floors(self, xy: ArrayLike) -> IntArray:
        """`cell` for (..., 2) points, on the map or not."""
        return np.floor((np.asarray(xy, np.float64) + self.half_m) / self.cell_m).astype(np.int64)

    def cells(self, xy: ArrayLike) -> tuple[IntArray, BoolArray]:
        """(..., 2) points -> their cells (0, 0 where off the map, or not a number) and whether on the map."""
        f = np.floor((np.asarray(xy, np.float64) + self.half_m) / self.cell_m)
        inside = cast("BoolArray", np.all((f >= 0) & (f < self.n), axis=-1))
        return np.where(inside[..., None], f, 0.0).astype(np.int64), inside

    def centre(self, i: int, j: int) -> XY:
        return ((i + 0.5) * self.cell_m - self.half_m, (j + 0.5) * self.cell_m - self.half_m)

    def centres(self, ij: ArrayLike) -> FloatArray:
        """`centre` for an array of cell indices (any shape: a row of i, or (M, 2) pairs)."""
        return (np.asarray(ij) + 0.5) * self.cell_m - self.half_m

    def corners(self, i: ArrayLike) -> FloatArray:
        """The low edge of cell i (i + 1: its high edge), the same on both axes."""
        return np.asarray(i) * self.cell_m - self.half_m

    def inside(self, i: int, j: int) -> bool:
        return 0 <= i < self.n and 0 <= j < self.n

    def coarsen(self, k: int) -> Grid:
        """k x k cells as one; a part-block at the far edge is dropped (the route grid, LLD §27)."""
        return Grid(self.n // k, self.cell_m * k, self.half_m)


def cell_key(p: XY, size_m: float) -> tuple[int, int]:
    """The key of a point on an unbounded grid starting at (0, 0) - the looked-at and visited records, which
    keep their own alignment (not the map's cells, LLD §41.2)."""
    return math.floor(p[0] / size_m), math.floor(p[1] / size_m)
