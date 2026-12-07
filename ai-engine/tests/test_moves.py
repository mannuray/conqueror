"""The moves (AI engine LLD §29.5, Plan N11 Task 8): GOTO, SPIN and LOOKSTILL taken out of RoamSkill, on the
rooms the Z6-Z10 tests drive in (open floor, a pocket, marks)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

import pytest
import yaml

from conqueror_ai.domain.drive.chase import LOST_AFTER_S
from conqueror_ai.domain.drive.curves import STOP
from conqueror_ai.domain.drive.goal import TargetFix
from conqueror_ai.domain.drive.limits import DRIVE_TILT_DEG, Limits
from conqueror_ai.domain.drive.moves import GotoMove, LookStillMove, SpinMove
from conqueror_ai.domain.drive.planner import Planner, bearing_deg
from conqueror_ai.domain.drive.search_book import SearchBook
from conqueror_ai.domain.drive.sim import SimTank
from conqueror_ai.domain.drive.skill import Result, SkillOut, make_input
from conqueror_ai.domain.objects import Glimpse
from conqueror_ai.domain.room_map import MapSnapshot
from tests.test_drive_roam import area, open_snap, pocket, room_with_marks

LIM = Limits()
TICK = 0.1


def goto(
    to: tuple[float, float],
    near_m: float | None = None,
    for_s: float | None = None,
    look_for: bool = False,
    area_c: tuple[float, float, float] | None = None,
    book: SearchBook | None = None,
) -> GotoMove:
    return GotoMove(
        Planner(LIM),
        to,
        near_m=near_m,
        for_s=for_s,
        look_for=look_for,
        area=area_c,
        book=book or SearchBook(),
    )


def drive(
    m: GotoMove | SpinMove | LookStillMove,
    snap: MapSnapshot,
    seconds: float,
    tank: SimTank | None = None,
    t0: float = 0.0,
    fix: TargetFix | None = None,
    maybes: Sequence[tuple[float, float]] = (),
    glimpses: Sequence[Glimpse] = (),
    from_s: float = 0.0,
) -> tuple[list[SkillOut], SimTank]:
    """Ticks with a simulated tank following the commands; fix / maybes / glimpses from `from_s` on."""
    tank = tank or SimTank()
    outs: list[SkillOut] = []
    for i in range(round(seconds / TICK)):
        t = t0 + i * TICK
        on = t >= from_s - 1e-9
        inp = make_input(
            at=tank.at,
            snap=snap,
            map_ok=True,
            fix=fix if on else None,
            maybes=maybes if on else (),
            glimpses=glimpses if on else (),
        )
        o = m.tick(t, inp)
        outs.append(o)
        if o.result is not None:
            break
        tank.step(o.cmd, TICK)
    return outs, tank


def end(outs: list[SkillOut]) -> SkillOut:
    assert outs and outs[-1].result is not None, "the move did not end"
    return outs[-1]


# ---- GOTO
def test_goto_reaches_the_spot_done() -> None:
    outs, tank = drive(goto((1.0, 0.0)), open_snap(), 30.0)
    o = end(outs)
    assert (o.result, o.ended) == (Result.DONE, "done")
    assert math.dist(tank.at[:2], (1.0, 0.0)) <= 0.15 + 1e-6


def test_goto_ends_seen_mid_route() -> None:
    """A sighting of the LOOKFOR thing on the way ends the move `seen` (the program decides what next)."""
    fix = TargetFix(1, 0.8, 0.9, 0.0)
    outs, tank = drive(goto((2.0, 0.0), look_for=True), open_snap(), 30.0, fix=fix, from_s=2.0)
    o = end(outs)
    assert o.ended == "seen" and o.result == Result.DONE
    assert math.dist(tank.at[:2], (2.0, 0.0)) > 0.5  # mid-route


def test_goto_without_look_for_ignores_sightings() -> None:
    fix = TargetFix(1, 0.8, 0.9, 0.0)
    outs, _ = drive(goto((1.0, 0.0)), open_snap(), 30.0, fix=fix)
    assert end(outs).ended == "done"


def test_goto_ends_glimpse() -> None:
    g = Glimpse("ball", (0.3, 0.0), math.radians(60), math.radians(80), 0)
    outs, _ = drive(goto((2.0, 0.0), look_for=True), open_snap(), 30.0, glimpses=[g], from_s=1.0)
    assert end(outs).ended == "glimpse"


def test_goto_a_glimpse_looked_at_again_is_not_new() -> None:
    book = SearchBook()
    book.glimpses.looks.append(((0.3, 0.0), math.radians(70), 0.0))  # a LOOKSTILL looked that way from there
    g = Glimpse("ball", (0.3, 0.0), math.radians(60), math.radians(80), 0)
    outs, _ = drive(goto((1.0, 0.0), look_for=True, book=book), open_snap(), 30.0, glimpses=[g], from_s=1.0)
    assert end(outs).ended == "done"


def test_goto_ends_nearer() -> None:
    """A maybe much nearer than where it is going (LLD §25 B's rule): `nearer`; the maybe is in the book."""
    book = SearchBook()
    outs, tank = drive(
        goto((2.4, 0.0), look_for=True, book=book), open_snap(), 30.0, maybes=[(0.2, 0.6)], from_s=1.0
    )
    assert end(outs).ended == "nearer"
    assert [c.spot for c in book.candidates.pending()] == [(0.2, 0.6)]
    assert math.dist(tank.at[:2], (2.4, 0.0)) > 1.5


def test_goto_no_route_boxed_in() -> None:
    """Boxed in (floor run 2's pocket) with a spot beyond the things ahead: `no_route`, not an error."""
    outs, _ = drive(goto((1.5, 0.0)), pocket(behind_known=False), 60.0)
    o = end(outs)
    assert (o.result, o.ended) == (Result.DONE, "no_route")


def test_goto_for_ends_time() -> None:
    outs, _ = drive(goto((3.0, 0.0), for_s=2.0), open_snap(), 30.0)
    o = end(outs)
    assert o.ended == "time" and 2.0 - 1e-6 <= (len(outs) - 1) * TICK <= 2.0 + TICK


def test_goto_outside_area() -> None:
    outs, _ = drive(goto((2.0, 0.0), area_c=(0.0, 0.0, 1.0)), open_snap(), 5.0)
    o = end(outs)
    assert o.ended == "outside_area" and len(outs) == 1 and o.cmd == STOP


def test_goto_near_camera_on_spot() -> None:
    """GOTO.NEAR stops with the lens near_m from the spot and the camera on it."""
    spot = (1.2, 0.5)
    outs, tank = drive(goto(spot, near_m=0.5), open_snap(), 30.0)
    o = end(outs)
    assert o.ended == "done"
    lens = (tank.at[0] + LIM.cam_x_m * math.cos(tank.at[2]), tank.at[1] + LIM.cam_x_m * math.sin(tank.at[2]))
    assert math.dist(lens, spot) <= 0.5 + 0.05
    assert o.cam is not None
    assert o.cam == (pytest.approx(-bearing_deg(tank.at, spot)), DRIVE_TILT_DEG)


def test_goto_near_a_spot_on_a_thing_ends_done() -> None:
    """A spot on a mark (a maybe sits on its own marks): the way ends near it."""
    snap = room_with_marks(area(1.4, -0.1, 1.6, 0.1))
    outs, _ = drive(goto((1.5, 0.0), near_m=0.5), snap, 30.0)
    assert end(outs).ended == "done"


def test_goto_camera_ahead_at_end() -> None:
    for kw in ({}, {"for_s": 1.0}):
        outs, _ = drive(goto((1.0, 0.6), **kw), open_snap(), 30.0)  # type: ignore[arg-type]
        assert end(outs).cam == (0.0, DRIVE_TILT_DEG)


def test_goto_marks_looked_floor_and_keeps_maybes_inside_the_area() -> None:
    book = SearchBook()
    m = goto((1.0, 0.0), look_for=True, area_c=(0.0, 0.0, 1.5), book=book)
    drive(m, open_snap(), 2.0, maybes=[(0.5, 0.5), (3.0, 0.0)])
    assert book.looked.cells  # still pictures used while it went
    assert [c.spot for c in book.candidates.pending()] == [(0.5, 0.5)]


# ---- SPIN
def test_spin_turns_right_by_deg_then_done() -> None:
    outs, tank = drive(SpinMove(Planner(LIM), 90.0), open_snap(), 10.0)
    o = end(outs)
    assert (o.result, o.ended, o.cam) == (Result.DONE, "done", (0.0, DRIVE_TILT_DEG))
    assert all(x.cmd.w_dps <= 0 for x in outs)  # right: w - (w + = left)
    assert -100.0 <= math.degrees(tank.at[2]) <= -85.0


def test_spin_no_room_by_wall() -> None:
    """A wall beside the corner it would sweep: `no_room` at once, the tank still."""
    snap = room_with_marks(area(-0.3, 0.17, 0.3, 0.3) + area(-0.3, -0.3, 0.3, -0.17))
    outs, tank = drive(SpinMove(Planner(LIM), -90.0), snap, 5.0)
    o = end(outs)
    assert o.ended == "no_room" and len(outs) == 1 and o.cmd == STOP and tank.at == (0.0, 0.0, 0.0)


def test_spin_zero_is_done() -> None:
    outs, _ = drive(SpinMove(Planner(LIM), 0.0), open_snap(), 1.0)
    assert end(outs).ended == "done" and len(outs) == 1


# ---- LOOKSTILL
def test_lookstill_true_when_look_for_seen_camera_stays() -> None:
    book = SearchBook()
    m = LookStillMove(LIM, -40.0, 600, look_for=True, book=book)
    outs, _ = drive(m, open_snap(), 5.0, maybes=[(1.0, 0.8)], from_s=0.3)
    assert outs[0].cam == (-40.0, DRIVE_TILT_DEG) and all(o.cmd == STOP for o in outs)
    o = end(outs)
    assert (o.result, o.value, o.cam) == (Result.DONE, True, None)  # the camera stays at pan
    assert book.glimpses.looks and math.degrees(book.glimpses.looks[0][1]) == pytest.approx(40.0)  # left 40
    assert [c.spot for c in book.candidates.pending()] == [(1.0, 0.8)]


def test_lookstill_false_when_nothing_seen_and_waits_its_time() -> None:
    m = LookStillMove(LIM, 30.0, 1000, look_for=True, book=SearchBook())
    outs, _ = drive(m, open_snap(), 5.0)
    o = end(outs)
    assert o.value is False and (len(outs) - 1) * TICK >= 1.0 - 1e-6


def test_lookstill_a_fix_seen_counts() -> None:
    m = LookStillMove(LIM, 0.0, 300, look_for=True, book=SearchBook())
    outs, _ = drive(m, open_snap(), 5.0, fix=TargetFix(1, 1.0, 0.0, 0.0))
    assert end(outs).value is True


def test_lookstill_an_old_fix_does_not_count() -> None:
    m = LookStillMove(LIM, 0.0, 300, look_for=True, book=SearchBook())
    outs, _ = drive(m, open_snap(), 5.0, fix=TargetFix(1, 1.0, 0.0, LOST_AFTER_S + 5.0))
    assert end(outs).value is False


def test_moves_stop_on_a_stale_map_and_end_stale() -> None:
    m = goto((1.0, 0.0))
    o = m.tick(0.0, make_input(at=None, snap=None, map_ok=False))
    assert o.cmd == STOP and o.result is None
    o = m.tick(2.1, make_input(at=None, snap=None, map_ok=False))
    assert o.result == Result.STALE and o.ended is None


# ---- one driving tilt
def test_drive_tilt_equals_ahead_preset() -> None:
    words = Path(__file__).resolve().parents[2] / "logo" / "spec" / "words.yaml"
    ahead = yaml.safe_load(words.read_text())["look_deg"]["AHEAD"]
    assert ahead == [0, DRIVE_TILT_DEG] and LIM.drive_tilt_deg == DRIVE_TILT_DEG
    from conqueror_ai.app import person_walk

    assert person_walk.DRIVE_TILT_DEG == DRIVE_TILT_DEG
