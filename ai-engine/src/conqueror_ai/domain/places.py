"""Names on the map (AI engine LLD §23.3, design-notes §211): the owner taps a red or amber block on the ROOM
tab and names it ("bed"). A name is a point and a word, not tied to the cells, so a block that fades or grows
keeps its name where it was. Names are labels and words for "where" only - no skill reads them, nothing drives
to a name except GO THERE, which is the page's own SETXY to the spot `go_spot` picks. Pure: no I/O."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np
from numpy.typing import NDArray

from conqueror_ai.domain.grid import Grid
from conqueror_ai.domain.person_guard import PERSON_WORDS
from conqueror_ai.domain.room_map import MapSnapshot
from conqueror_ai.domain.types import Pose

TAP_M = 0.15  # a tap names the block whose nearest cell is this close (to the cell's edge)
MAX_BLOCK = 4000  # cells: a block is at most this big (the flood fill stops)
MAX_PLACES = 50
MAX_BYTES = 24
GO_NEAR_M = 0.30  # GO THERE: the spot's distance to its block, from ...
GO_FAR_M = 0.45  # ... to
GO_CLEAR_M = 0.30  # and at least this far from any other block
NEAR_M = 1.0  # where words: "near the bed" within this
_NAME = re.compile(r"^[a-z][a-z -]*$")

NO_BLOCK = "Tap a red or amber block to name it."
BAD_NAME = "Names are letters, spaces and - (up to 24)."
NO_PEOPLE = "I don't name people."
FULL = "That's 50 names - take one off first."
NO_SUCH = "I can't find that name."


@dataclass(frozen=True)
class Place:
    id: int
    name: str
    x_m: float
    y_m: float


@dataclass(frozen=True)
class Refusal:
    msg: str


def name_check(name: str) -> str | Refusal:
    """The cleaned name (trimmed, one space between words, lower case), or why not."""
    clean = " ".join(name.split()).lower()
    if not clean or len(clean.encode()) > MAX_BYTES or not _NAME.match(clean):
        return Refusal(BAD_NAME)
    if any(part in PERSON_WORDS for part in clean.replace("-", " ").split()):
        return Refusal(NO_PEOPLE)
    return clean


Cells = NDArray[np.intp]  # (k, 2): ix, iy
Dist = NDArray[np.float64]


def _grid(snap: MapSnapshot) -> Grid:
    return Grid.of(snap.blocked.shape[0], snap.cell_m)  # the one cell maths (Plan K5)


def _centres(cells: Cells, g: Grid) -> Dist:
    """Cell centres as places has always worked them out - not `Grid.centres`, whose last digit differs: a
    name's point and a GO THERE spot are rounded to the cm and the centres sit on a half cm, and a distance
    exactly on a bound keeps these floats' rounding - so the names and spots stay today's (Plan K5 ruling,
    AI engine LLD §41.5). The cell a point is in comes from the grid."""
    return (cells.astype(np.float64) - g.n / 2 + 0.5) * g.cell_m


def _cell_of_mean(x: float, y: float, g: Grid) -> tuple[int, int]:
    """The cell of a mean of `_centres`, with their own rounding: such a mean often lies on a cell corner,
    and the grid's cell there would move a diagonal block's name point (Plan K5 final review, LLD §41.5)."""
    return math.floor(x / g.cell_m + g.n / 2), math.floor(y / g.cell_m + g.n / 2)


def _block_at(snap: MapSnapshot, x: float, y: float) -> Cells | None:
    """The blocked cells joined (8 neighbours) to the blocked cell nearest (x, y) within TAP_M of its edge."""
    n, cell = snap.blocked.shape[0], snap.cell_m
    reach = math.ceil((TAP_M + cell) / cell)
    cx, cy = _grid(snap).cell(x, y)
    i0, i1, j0, j1 = max(0, cx - reach), min(n, cx + reach + 1), max(0, cy - reach), min(n, cy + reach + 1)
    if i0 >= i1 or j0 >= j1:
        return None
    near = np.argwhere(snap.blocked[i0:i1, j0:j1]) + np.array([i0, j0])
    if near.size == 0:
        return None
    d = np.hypot(*(_centres(near, _grid(snap)) - np.array([x, y])).T)
    k = int(np.argmin(d))
    if d[k] > TAP_M + cell / 2:
        return None
    seed = (int(near[k, 0]), int(near[k, 1]))
    _, labels = cv2.connectedComponents(snap.blocked.astype(np.uint8), connectivity=8)
    whole = np.argwhere(labels == labels[seed])  # row-major: as sorted(seen) below
    if len(whole) <= MAX_BLOCK:  # the flood fill would find all of it
        return whole.astype(np.intp)
    seen = {seed}  # bigger: the flood fill's own MAX_BLOCK cells, as before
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


@dataclass(frozen=True)
class _Window:
    """Where a window of cells lies in the map: its first cell, and the map's grid."""

    at: tuple[int, int]
    grid: Grid


def _dist_m(targets: NDArray[np.bool_], win: _Window, bounds: Sequence[float]) -> Dist:
    """Each cell's distance (centre to centre, m) to the nearest target cell, exactly as the pairwise
    distances gave it: one exact Euclidean distance transform, O(cells) (review 2026-12-25 P2.1: the pairwise
    distances took up to 171 ms next to walls). `win`: where `targets` lies in the map. A distance that is a
    bound exactly (6 cells = 30 cm) keeps the pairwise floats' own rounding, so the spots are today's."""
    dt = cv2.distanceTransform(np.where(targets, 0, 1).astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    d2 = np.rint(dt.astype(np.float64) ** 2).astype(np.int64)  # whole cells squared
    d = np.sqrt(d2) * win.grid.cell_m
    for bound in bounds:
        t2 = (bound / win.grid.cell_m) ** 2
        if abs(t2 - round(t2)) < 1e-6:
            tie = np.argwhere(d2 == round(t2))
            d[tie[:, 0], tie[:, 1]] = _pairwise(tie, targets, round(t2), win)
    return d


def _pairwise(cells: Cells, targets: NDArray[np.bool_], t2: int, win: _Window) -> Dist:
    """The pairwise distance (its floats) from each cell to its nearest targets, all t2 cells squared away."""
    at, g = np.array(win.at), win.grid
    r = math.isqrt(t2)
    offs = [(a, b) for a in range(-r, r + 1) for b in range(-r, r + 1) if a * a + b * b == t2]
    out = np.full(len(cells), np.inf)
    here = _centres(cells + at, g)
    for a, b in offs:
        to = cells + np.array([a, b])
        inside = (
            (to[:, 0] >= 0) & (to[:, 0] < targets.shape[0]) & (to[:, 1] >= 0) & (to[:, 1] < targets.shape[1])
        )
        hit = np.zeros(len(cells), np.bool_)
        hit[inside] = targets[to[inside, 0], to[inside, 1]]
        there = _centres(to[hit] + at, g)
        d = np.hypot(here[hit, 0] - there[:, 0], here[hit, 1] - there[:, 1])
        out[hit] = np.minimum(out[hit], d)
    return out


class Places:
    def __init__(self, places: Sequence[Place] = ()) -> None:
        self._places: list[Place] = list(places)

    def all(self) -> list[Place]:
        return list(self._places)

    def name_at(self, snap: MapSnapshot, x: float, y: float, name: str) -> Place | Refusal:
        clean = name_check(name)
        if isinstance(clean, Refusal):
            return clean
        if len(self._places) >= MAX_PLACES:
            return Refusal(FULL)
        block = _block_at(snap, x, y)
        if block is None:
            return Refusal(NO_BLOCK)
        g = _grid(snap)
        mx, my = _centres(block, g).mean(axis=0)
        mi, mj = _cell_of_mean(float(mx), float(my), g)
        if not np.any((block[:, 0] == mi) & (block[:, 1] == mj)):  # the middle is off the block (an L)
            c = _centres(block, g)
            mx, my = c[int(np.argmin(np.hypot(c[:, 0] - mx, c[:, 1] - my)))]
        p = Place(
            max((q.id for q in self._places), default=0) + 1, clean, round(float(mx), 2), round(float(my), 2)
        )
        self._places.append(p)
        return p

    def rename(self, id: int, name: str) -> Place | Refusal:
        clean = name_check(name)
        if isinstance(clean, Refusal):
            return clean
        for k, q in enumerate(self._places):
            if q.id == id:
                self._places[k] = p = Place(id, clean, q.x_m, q.y_m)
                return p
        return Refusal(NO_SUCH)

    def unname(self, id: int) -> bool:
        before = len(self._places)
        self._places = [q for q in self._places if q.id != id]
        return len(self._places) != before

    def go_spot(self, snap: MapSnapshot, place: Place, pose: Pose | None) -> tuple[float, float] | None:
        """A spot on floor seen this run, GO_NEAR_M..GO_FAR_M from the name's block and GO_CLEAR_M from any
        other, nearest the tank (no pose: nearest the name); None if the block faded or there is none."""
        return nearest_spot(go_spots(snap, place), place, pose)


def go_spots(snap: MapSnapshot, place: Place) -> NDArray[np.float64] | None:
    """Every GO THERE spot of the name (k, 2), the pose aside (cached per map by the ROOM feed, worked out
    off the event loop); None if the block faded or there is none. Pure: reads only the snapshot."""
    block = _block_at(snap, place.x_m, place.y_m)
    if block is None:
        return None
    n, cell = snap.blocked.shape[0], snap.cell_m
    pad = math.ceil(GO_FAR_M / cell) + 1
    clear = math.ceil(GO_CLEAR_M / cell) + 1
    i0, j0 = max(0, int(block[:, 0].min()) - pad), max(0, int(block[:, 1].min()) - pad)
    i1, j1 = min(n, int(block[:, 0].max()) + pad + 1), min(n, int(block[:, 1].max()) + pad + 1)
    k0, l0 = max(0, i0 - clear), max(0, j0 - clear)  # the others count this much beyond the window
    k1, l1 = min(n, i1 + clear), min(n, j1 + clear)
    wide = _Window((k0, l0), _grid(snap))
    mine = np.zeros((k1 - k0, l1 - l0), np.bool_)
    mine[block[:, 0] - k0, block[:, 1] - l0] = True
    win = np.s_[i0 - k0 : i1 - k0, j0 - l0 : j1 - l0]  # the window inside the wider one
    blocked = snap.blocked[k0:k1, l0:l1]
    floor = snap.seen[k0:k1, l0:l1][win] & ~blocked[win]
    if not floor.any():
        return None
    d = _dist_m(mine, wide, (GO_NEAR_M, GO_FAR_M))[win]
    ok = floor & (d >= GO_NEAR_M) & (d <= GO_FAR_M)
    others = blocked & ~mine
    if others.any() and ok.any():
        ok &= _dist_m(others, wide, (GO_CLEAR_M,))[win] >= GO_CLEAR_M
    if not ok.any():
        return None
    return _centres(np.argwhere(ok) + np.array([i0, j0]), _grid(snap))


def nearest_spot(
    spots: NDArray[np.float64] | None, place: Place, pose: Pose | None
) -> tuple[float, float] | None:
    """The spot nearest the tank (no pose: nearest the name), rounded to the cm."""
    if spots is None:
        return None
    to = (pose.x_m, pose.y_m) if pose is not None else (place.x_m, place.y_m)
    best = spots[int(np.argmin(np.hypot(spots[:, 0] - to[0], spots[:, 1] - to[1])))]
    return round(float(best[0]), 2), round(float(best[1]), 2)


def where_words(
    x: float, y: float, places: Sequence[Place], things: Sequence[tuple[str, float, float]], home: bool
) -> str:
    """'near the bed' (the nearest name or other thing within NEAR_M), else the distance from home or the
    start."""
    near = [(math.dist((x, y), (p.x_m, p.y_m)), p.name) for p in places]
    near += [(math.dist((x, y), (tx, ty)), w) for w, tx, ty in things]
    if near:
        d, word = min(near)
        if d <= NEAR_M:
            return f"near the {word}"
    return f"{math.hypot(x, y):.1f} m from {'home' if home else 'the start'}"
