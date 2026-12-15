"""CostMaps: one cost map per snapshot and key, the play area always in it (LLD §19.3, review F6)."""

from __future__ import annotations

import numpy as np

from conqueror_ai.domain.depth import Marks
from conqueror_ai.domain.drive.costmap import CostSettings
from conqueror_ai.domain.drive.costmaps import IGNORING_KEEP, CostMaps
from conqueror_ai.domain.room_map import MapSnapshot, RoomMap
from conqueror_ai.domain.types import Pose


def snap() -> MapSnapshot:
    r = RoomMap()
    r.seen[:] = True
    z = np.zeros((0, 2))
    r.update_picture(Marks(z, z, z, z), 0)
    return r.snapshot(0, Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0), False, True)


def test_one_build_per_snapshot_and_key() -> None:
    cm = CostMaps(snap(), None, None)
    assert cm.base() is cm.base()
    assert cm.ignoring(1.0, 0.0, 0.12) is cm.ignoring(1.0, 0.0, 0.12)
    assert cm.ignoring(1.0, 0.0, 0.12) is not cm.base()


def test_the_area_is_always_applied() -> None:
    cm = CostMaps(snap(), None, (0.0, 0.0, 1.0))
    assert cm.area == (0.0, 0.0, 1.0)
    for c in (cm.base(), cm.ignoring(0.5, 0.0, 0.12)):
        ij = c.cell_of(1.5, 0.0)
        assert ij is not None and bool(c.lethal[ij])
        inside = c.cell_of(0.5, 0.0)
        assert inside is not None and not bool(c.lethal[inside])


def _room() -> RoomMap:
    r = RoomMap()
    r.seen[:] = True
    z = np.zeros((0, 2))
    r.update_picture(Marks(z, z, z, z), 0)
    return r


def test_the_same_map_keeps_its_cost_maps_across_snapshots() -> None:
    """Review E-E8: a newer snapshot of an unchanged map (pose, time, flags new) gets the cost maps - and the
    route grids kept on them - already made; any change to a layer, the area or the settings builds new."""
    r = _room()
    a = r.snapshot(0, Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0), False, True)
    first = CostMaps.of(None, a, None, None)
    assert CostMaps.of(first, a, None, None) is first
    b = r.snapshot(5, Pose(5, 0.1, 0.0, 0.0, 0.0, 0.0), True, False)
    again = CostMaps.of(first, b, None, None)
    assert again.snap is b and again.base() is first.base()
    assert again.ignoring(1.0, 0.0, 0.12) is first.ignoring(1.0, 0.0, 0.12)
    assert CostMaps.of(first, b, None, (0.0, 0.0, 1.0)).base() is not first.base()
    assert CostMaps.of(first, b, CostSettings(unknown_cost=0.5), None).base() is not first.base()
    xy = np.array([[1.0, 0.5]])
    z = np.zeros((0, 2))
    for marks in (Marks(z, xy, z, z), Marks(z, z, xy, z)):  # a low mark, a high mark
        r2 = _room()
        before = CostMaps.of(None, r2.snapshot(0, None, False, True), None, None)
        for _ in range(3):
            r2.update_picture(marks, 1)
        after = CostMaps.of(before, r2.snapshot(1, None, False, True), None, None)
        assert after.base() is not before.base()
        assert bool(after.base().lethal.any()) and not bool(before.base().lethal.any())
    r3 = _room()
    r3.seen[:] = False
    seen0 = CostMaps.of(None, r3.snapshot(0, None, False, True), None, None)
    r3.seen[0, 0] = True  # seen floor only
    assert CostMaps.of(seen0, r3.snapshot(0, None, False, True), None, None).base() is not seen0.base()
    r4 = _room()
    d0 = CostMaps.of(None, r4.snapshot(0, None, False, True), None, None)
    r4.body_over(Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0), 0.13, 0.13, 0.1, 0)  # driven cells only
    assert CostMaps.of(d0, r4.snapshot(0, None, False, True), None, None).base() is not d0.base()


def test_the_chase_targets_kept_per_map_are_bounded() -> None:
    cm = CostMaps(snap(), None, None)
    for i in range(30):
        cm.ignoring(0.1 * i, 0.0, 0.12)
    assert len(cm._made.ignoring) <= IGNORING_KEEP  # pyright: ignore[reportPrivateUsage]


def _one_mark(t: int) -> MapSnapshot:
    n = 160
    b = np.zeros((n, n), np.bool_)
    b[102, 80] = True  # cell centre x = 1.125, y = 0.025
    return MapSnapshot(
        t, None, 0.05, b.copy(), np.zeros_like(b), np.ones_like(b), False, True, True, np.zeros_like(b)
    )


def test_a_kept_ignoring_map_is_the_one_a_replay_builds() -> None:
    """Review 2026-12-15: a map set aside around one tick's exact centre was handed to a later tick with
    the same rounded key; the replay built it from that tick's own centre and differed. Both now build it
    from the rounded centre."""
    s = CostSettings()
    live = CostMaps.of(None, _one_mark(1), s, None)
    live.ignoring(1.004, 0.025, 0.1205)  # tick 1
    s2 = _one_mark(2)
    reused = CostMaps.of(live, s2, s, None).ignoring(1.0049, 0.025, 0.1205)  # tick 2, the same map
    fresh = CostMaps(s2, s, None).ignoring(1.0049, 0.025, 0.1205)  # as the replay builds it
    assert np.array_equal(reused.lethal, fresh.lethal)
