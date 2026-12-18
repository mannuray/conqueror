"""One snapshot's cost maps (AI engine LLD §19.3, review F6): built once per snapshot and key, the play area
always in them - a skill can't forget it. A newer snapshot whose map layers are the same as the last one's
gets the same cost maps (review E-E8): the costs, and the route grids kept on them, are built again only when
the map changed."""

from __future__ import annotations

import numpy as np

from conqueror_ai.domain.drive.costmap import CostMap, CostSettings
from conqueror_ai.domain.room_map import BoolArray, MapSnapshot

Area = tuple[float, float, float]
IGNORING_KEEP = 8  # cost maps with a thing's marks set aside kept per map (the chase's moving target)


def _same(a: BoolArray | None, b: BoolArray | None) -> bool:
    if a is b:
        return True
    return a is not None and b is not None and np.array_equal(a, b)


def same_layers(a: MapSnapshot, b: MapSnapshot) -> bool:
    """Everything a cost map is made from is the same in both snapshots (the pose, time and flags aside)."""
    return (
        a.cell_m == b.cell_m
        and _same(a.blocked, b.blocked)
        and _same(a.high, b.high)
        and _same(a.seen, b.seen)
        and _same(a.driven, b.driven)
    )


class _Made:
    """The cost maps made for one map (shared by its snapshots' CostMaps)."""

    def __init__(self) -> None:
        self.base: CostMap | None = None
        self.ignoring: dict[tuple[float, float, float], CostMap] = {}


class CostMaps:
    def __init__(self, snap: MapSnapshot, settings: CostSettings | None, area: Area | None) -> None:
        """area = (x, y, r): the play area (None: anywhere)."""
        self.snap = snap
        self.settings = settings
        self._area = area
        self._made = _Made()

    @staticmethod
    def of(
        prev: CostMaps | None, snap: MapSnapshot, settings: CostSettings | None, area: Area | None
    ) -> CostMaps:
        """This snapshot's cost maps: `prev` itself when it is this snapshot's; the cost maps already made
        for `prev` when only the pose, time or flags changed (same layers, area and settings); else new."""
        if prev is None or prev.settings != settings or prev.area != area:
            return CostMaps(snap, settings, area)
        if prev.snap is snap:
            return prev
        if not same_layers(prev.snap, snap):
            return CostMaps(snap, settings, area)
        again = CostMaps(snap, settings, area)
        again._made = prev._made  # the same map: the same costs
        return again

    @property
    def area(self) -> Area | None:
        return self._area

    def base(self) -> CostMap:
        m = self._made
        if m.base is None:
            m.base = CostMap(self.snap, self.settings, area=self._area)
        return m.base

    def ignoring(self, x: float, y: float, r: float) -> CostMap:
        """Marks within r of (x, y) set aside: a thing's own marks (the chase's target, a candidate). Built
        around the centre rounded to 1 cm, its key, so a map kept across ticks is the one a replay builds
        (review 2026-12-15)."""
        key = (round(x, 2), round(y, 2), r)
        made = self._made.ignoring
        if key not in made:
            if len(made) >= IGNORING_KEEP:  # kept across ticks while the map is the same: bounded
                del made[next(iter(made))]
            made[key] = CostMap(self.snap, self.settings, ignore=(key[0], key[1], r), area=self._area)
        return made[key]
