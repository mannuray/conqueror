"""The room map (AI engine LLD §18.5, Plan Z4)."""

from __future__ import annotations

import time

import numpy as np
import pytest

from conqueror_ai.domain.camera import FloatArray
from conqueror_ai.domain.depth import Marks
from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.map_view import map_image
from conqueror_ai.domain.room_map import RoomMap
from conqueror_ai.domain.types import Pose

NONE = np.zeros((0, 2))
POSE = Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0)


def marks(
    floor: list[tuple[float, float]] | None = None,
    low: list[tuple[float, float]] | None = None,
    high: list[tuple[float, float]] | None = None,
    above: list[tuple[float, float]] | None = None,
) -> Marks:
    def arr(v: list[tuple[float, float]] | None) -> FloatArray:
        return NONE if not v else np.array(v, dtype=np.float64)

    return Marks(arr(floor), arr(low), arr(high), arr(above))


def at(room: RoomMap, x: float, y: float) -> tuple[int, int]:
    (c,) = room.cells(np.array([[x, y]]))
    return int(c // room.n), int(c % room.n)


def test_start_is_the_centre() -> None:
    room = RoomMap()
    assert room.n == 160
    assert at(room, 0.0, 0.0) == (80, 80)
    assert at(room, 3.99, -3.99) == (159, 0)
    assert len(room.cells(np.array([[4.01, 0.0]]))) == 0


def test_floor_point_misses_and_sees() -> None:
    room = RoomMap()
    room.update_picture(marks(floor=[(1.0, 0.0)]), 0)
    c = at(room, 1.0, 0.0)
    assert room.low[c] == pytest.approx(-0.4)
    assert room.high[c] == pytest.approx(-0.4)
    assert room.seen[c]
    assert int(room.seen.sum()) == 1
    assert int((room.low != 0).sum()) == 1


def test_low_and_high_hits() -> None:
    room = RoomMap()
    room.update_picture(marks(low=[(1.0, 0.0)], high=[(1.0, 0.5)]), 0)
    c, c2 = at(room, 1.0, 0.0), at(room, 1.0, 0.5)
    assert room.low[c] == pytest.approx(0.85)
    assert room.high[c2] == pytest.approx(0.85)
    assert room.seen[c] and room.seen[c2]
    assert room.blocked()[c] and room.blocked()[c2]


def test_above_only_sees() -> None:
    room = RoomMap()
    room.update_picture(marks(above=[(1.0, 0.0)]), 0)
    c = at(room, 1.0, 0.0)
    assert room.seen[c]
    assert room.low[c] == 0.0 and room.high[c] == 0.0


def test_one_step_per_cell_per_picture() -> None:  # Review Focus 1
    room = RoomMap()
    many = marks(low=[(1.01, 0.01)] * 5000)
    room.update_picture(many, 0)
    c = at(room, 1.01, 0.01)
    assert room.low[c] == pytest.approx(0.85)
    room.update_picture(many, 1)
    assert room.low[c] == pytest.approx(1.7)


def test_a_hit_beats_a_miss_in_the_same_picture() -> None:  # Review Focus 2
    room = RoomMap()
    room.update_picture(marks(floor=[(1.01, 0.01)] * 1000, low=[(1.02, 0.02)]), 0)
    c = at(room, 1.01, 0.01)
    assert room.low[c] == pytest.approx(0.85)
    assert room.high[c] == 0.0


def test_clamped() -> None:
    room = RoomMap()
    c = at(room, 1.0, 0.0)
    for i in range(10):
        room.update_picture(marks(low=[(1.0, 0.0)]), i)
    assert room.low[c] == pytest.approx(4.0)
    for i in range(20):
        room.update_picture(marks(floor=[(1.0, 0.0)]), 10 + i)
    assert room.low[c] == pytest.approx(-4.0)


def test_fades_only_where_seen() -> None:
    room = RoomMap()
    room.update_picture(marks(low=[(1.0, 0.0)]), 0)
    c = at(room, 1.0, 0.0)
    for i in range(50):
        room.update_picture(marks(floor=[(2.0, 0.0), (0.5, 0.5)]), 1 + i)
    assert room.blocked()[c]
    room.update_picture(marks(floor=[(1.0, 0.0)]), 100)
    room.update_picture(marks(floor=[(1.0, 0.0)]), 101)
    assert room.low[c] == pytest.approx(0.05, abs=1e-5)
    assert not room.blocked()[c]


def test_outside_ignored_edge_blocked() -> None:  # Review Focus 3
    room = RoomMap()
    room.update_picture(marks(floor=[(10.0, 0.0)], low=[(0.0, -9.0)], high=[(-5.0, 5.0)]), 0)
    assert not room.seen.any()
    assert not room.low.any() and not room.high.any()
    assert room.is_blocked(4.5, 0.0)
    assert room.is_blocked(0.0, -4.5)
    assert not room.is_blocked(0.0, 0.0)


def test_snapshot_copies_and_flags() -> None:  # Review Focus 4
    room = RoomMap()
    assert not room.snapshot(0, None, False, True).depth_ok
    room.update_picture(marks(low=[(1.0, 0.0)]), 1_000_000)
    snap = room.snapshot(1_500_000, POSE, False, True)
    assert snap.depth_ok and not snap.stale and snap.angle_trusted and snap.pose == POSE
    assert not room.snapshot(2_100_000, POSE, True, False).depth_ok
    late = room.snapshot(2_100_000, POSE, True, False)
    assert late.stale and not late.angle_trusted
    c = at(room, 1.0, 0.0)
    assert snap.blocked[c]
    for i in range(5):
        room.update_picture(marks(floor=[(1.0, 0.0)]), 2_000_000 + i)
    assert snap.blocked[c]  # a copy
    assert not snap.high[c]


def test_map_image_colours() -> None:
    room = RoomMap()
    room.update_picture(marks(floor=[(-1.0, 1.0)], low=[(1.0, 0.0)], high=[(1.0, 1.0)]), 0)
    img = map_image(room.snapshot(0, POSE, False, True))
    n = room.n
    assert img.shape == (n, n, 3) and img.dtype == np.uint8

    def px(x: float, y: float) -> tuple[int, ...]:
        ix, iy = at(room, x, y)
        return tuple(int(v) for v in img[n - 1 - ix, n - 1 - iy])

    assert px(1.0, 0.0) == (220, 40, 40)
    assert px(1.0, 1.0) == (255, 150, 0)
    assert px(-1.0, 1.0) == (110, 110, 110)
    assert px(-2.0, -2.0) == (0, 0, 0)
    assert px(0.0, 0.0) == (255, 255, 255)
    assert px(0.05, 0.05) == (255, 255, 255)  # a neighbour
    assert map_image(room.snapshot(0, None, False, True))[n - 1 - 80, n - 1 - 80].tolist() == [0, 0, 0]


def test_update_picture_is_quick() -> None:
    rng = np.random.default_rng(1)

    def pts(k: int) -> FloatArray:
        return rng.uniform(-3.9, 3.9, (k, 2))

    m = Marks(pts(20_000), pts(2_000), pts(2_000), pts(2_000))
    room = RoomMap()
    best = 1.0
    for i in range(5):
        t = time.perf_counter()
        room.update_picture(m, i)
        best = min(best, time.perf_counter() - t)
    assert best < 0.01


@pytest.mark.parametrize(("x", "y"), [(-4.2, 0.0), (0.0, -4.2), (4.3, 4.3), (-9.0, -9.0)])
def test_map_image_with_the_tank_off_the_map(x: float, y: float) -> None:  # final review I3
    room = RoomMap()
    img = map_image(room.snapshot(0, Pose(0, x, y, 0.0, 0.0, 0.0), False, True))
    assert int((img == 255).all(axis=2).sum()) == 0  # no tank marker, no white flood


def test_a_broken_pose_does_not_raise() -> None:  # Z4 review minor (deferred, now fixed)
    room = RoomMap()
    nan = float("nan")
    assert room.is_blocked(nan, 0.0)
    img = map_image(room.snapshot(0, Pose(0, nan, nan, 0.0, 0.0, 0.0), False, True))
    assert int((img == 255).all(axis=2).sum()) == 0


# ---- the body as a floor sensor (AI engine LLD §18.13.1, Plan Z6)
BODY = (0.13, 0.09, 0.115)  # front, rear, half-width (Limits)


def stand(room: RoomMap, x: float, y: float, th: float, times: int, t0_us: int = 0) -> int:
    """body_over every 100 ms, standing still; how many applied."""
    return sum(room.body_over(Pose(0, x, y, th, 0.0, 0.0), *BODY, t0_us + k * 100_000) for k in range(times))


def test_the_floor_under_the_body_is_seen_and_free() -> None:
    room = RoomMap()
    c = room.cells(np.array([(0.0, 0.0)]))
    room.hit(c, "low")
    room.hit(c, "low")
    assert room.is_blocked(0.0, 0.0)
    assert stand(room, 0.0, 0.0, 0.0, 3) == 3
    assert not room.is_blocked(0.0, 0.0) and room.seen[at(room, 0.0, 0.0)]
    assert room.seen[at(room, 0.08, 0.03)]  # a cell the body shrunk by 2 cm covers whole
    assert not room.seen[at(room, 0.0, 0.14)]  # beside it: not


def test_body_over_at_most_10_hz() -> None:
    room = RoomMap()
    pose = Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0)
    assert room.body_over(pose, *BODY, 0)
    assert not room.body_over(pose, *BODY, 50_000)
    assert room.body_over(pose, *BODY, 100_000)


def test_marks_just_outside_the_body_survive() -> None:  # Review Focus 2: pose drift
    room = RoomMap()
    c = room.cells(np.array([(0.0, 0.115 + 0.03)]))
    for _ in range(4):
        room.hit(c, "low")
    stand(room, 0.0, 0.0, 0.0, 600)  # a minute beside it
    assert room.is_blocked(0.0, 0.145)


@pytest.mark.parametrize("side", [1.0, -1.0])
@pytest.mark.parametrize("drift", [0.0, 0.01, 0.02])
def test_marks_3_cm_off_either_side_survive_drift(side: float, drift: float) -> None:  # review I3
    """Either side, the pose off by up to 2 cm toward the mark, at 10 cell alignments: a mark 3 cm outside
    the body is never erased (only cells the shrunk body fully covers are cleared)."""
    for k in range(10):
        room = RoomMap()
        x0, y0 = 0.005 * k, 0.005 * k
        mark = (x0, y0 + side * (0.115 + 0.03))
        c = room.cells(np.array([mark]))
        for _ in range(4):
            room.hit(c, "low")
        for j in range(100):
            room.body_over(Pose(0, x0, y0 + side * drift, 0.0, 0.0, 0.0), *BODY, j * 100_000)
        assert room.is_blocked(*mark), (k, drift, side)


# ---- seeing what the engine thinks (Plan Z8, LLD §20.7)
def test_the_overlay_paints_each_note() -> None:
    from conqueror_ai.domain import map_view as rm

    room = RoomMap()
    room.seen[:] = True
    snap = room.snapshot(0, None, False, True)
    n = room.n

    def px(x: float, y: float) -> tuple[int, int]:
        return n - 1 - int(np.floor(x / room.cell_m + n / 2)), n - 1 - int(np.floor(y / room.cell_m + n / 2))

    notes = SkillNotes(
        route=[(0.0, -1.0), (0.0, -0.5)],
        dest=(0.0, -0.5),
        pending=[(0.5, 0.5)],
        ruled_out=[(-0.5, 0.0)],
        check=(0.0, 0.8),
        looked=[(1.05, 1.05)],
    )
    img = rm.skill_image(snap, notes)
    assert tuple(img[px(0.5, 0.5)]) == rm.PENDING
    assert tuple(img[px(-0.5, 0.0)]) == rm.RULED_OUT
    assert tuple(img[px(0.0, 0.8)]) == rm.CHECK
    assert tuple(img[px(0.0, -0.5)]) == rm.DEST
    assert tuple(img[px(0.0, -0.75)]) == rm.ROUTE
    looked = img[px(1.05, 1.05)]
    assert looked[1] > rm.SEEN[1] and tuple(looked) != tuple(rm.SEEN)  # a faint green over the seen grey
    rm.skill_image(snap, SkillNotes(pending=[(10.0, 10.0)]))  # off the map: ignored


def test_seen_before_and_the_chase_target_are_shown() -> None:
    """Plan Z8 final review I3 / minor 5: what earlier runs saw is drawn (a dim blue-grey, never the seen
    grey), and the chase's target too."""
    from conqueror_ai.domain import map_view as rm

    room = RoomMap()
    room.seen_before[:, :] = True
    snap = room.snapshot(0, None, False, True)
    img = rm.map_image(snap, room.seen_before)
    assert tuple(img[5, 5]) == rm.SEEN_BEFORE
    img = rm.skill_image(snap, SkillNotes(target=(0.5, 0.0)), room.seen_before)
    n = room.n
    r, c = n - 1 - int(np.floor(0.5 / room.cell_m + n / 2)), n - 1 - int(np.floor(0.0 / room.cell_m + n / 2))
    assert tuple(img[r, c]) == rm.TARGET


# ---- Plan Z10d (LLD §25.10): where the tank's body has been, nothing stands
def test_a_full_mark_under_the_body_is_cleared_at_once() -> None:
    room = RoomMap()
    c = room.cells(np.array([(0.0, 0.0)]))
    for _ in range(10):  # at full strength
        room.hit(c, "low")
    assert room.is_blocked(0.0, 0.0)
    assert stand(room, 0.0, 0.0, 0.0, 1) == 1
    assert not room.is_blocked(0.0, 0.0)
    assert float(room.low.reshape(-1)[c][0]) == -room.settings.clamp


def test_the_driven_cells_are_the_whole_body_and_a_new_sighting_wins() -> None:
    room = RoomMap()
    stand(room, 0.0, 0.0, 0.0, 1)
    snap = room.snapshot(0, None, False, True)
    assert snap.driven is not None
    assert snap.driven[at(room, 0.0, 0.11)]  # under the body's edge, not whole under the shrunk body
    assert not snap.driven[at(room, 0.0, 0.2)]
    room.hit(room.cells(np.array([(0.0, 0.11)])), "low")  # seen there after: the sighting wins
    later = room.snapshot(0, None, False, True)
    assert later.driven is not None and not later.driven[at(room, 0.0, 0.11)]


def test_the_tank_marker_takes_the_shared_grid() -> None:
    """Plan K5: the map picture finds the tank's cell with the one grid - a tank exactly on a cell edge where
    the old `x / cell + n / 2` formula gave the cell before (16 of the 161 edges) is drawn where the cost map
    and the routes put it."""
    import math

    from conqueror_ai.domain.map_view import TANK

    room = RoomMap()
    g = room.grid
    k = next(
        k
        for k in range(40, 120)
        if math.floor(float(g.corners(k)) / g.cell_m + g.n / 2) != g.cell(float(g.corners(k)), 0)[0]
    )
    x = float(g.corners(k))
    img = map_image(room.snapshot(0, Pose(0, x, 0.32, 0.0, 0.0, 0.0), False, True))
    ix, iy = g.cell(x, 0.32)
    col = g.n - 1 - iy
    assert [tuple(img[g.n - 1 - (ix + d), col]) == TANK for d in (-2, -1, 0, 1, 2)] == [
        False,
        True,
        True,
        True,
        False,
    ]
