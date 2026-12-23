"""The moves (AI engine LLD §29.5, Plan N11 Task 8): GOTO, SPIN and LOOKSTILL taken out of RoamSkill, on the
rooms the Z6-Z10 tests drive in (open floor, a pocket, marks)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

import numpy as np
import pytest
import yaml

from conqueror_ai.app.run_book import RunBook
from conqueror_ai.app.word_questions import WorldSnapshot, answer
from conqueror_ai.app.words import SkillCall, word_skill
from conqueror_ai.domain.depth import Marks
from conqueror_ai.domain.drive.chase import LOST_AFTER_S
from conqueror_ai.domain.drive.costmap import CostSettings
from conqueror_ai.domain.drive.costmaps import CostMaps
from conqueror_ai.domain.drive.curves import STOP, Command, XYTh
from conqueror_ai.domain.drive.goal import TargetFix
from conqueror_ai.domain.drive.goals import VISIT_CELL_M, VISIT_NEAR_M, frontier
from conqueror_ai.domain.drive.limits import DRIVE_TILT_DEG, Limits
from conqueror_ai.domain.drive.moves import (
    CONFIRMED_S,
    GOTO_COAST_M,
    GOTO_DONE_M,
    LOOK_SLACK_S,
    PERSON_STOP_M,
    SPIN_COAST_S,
    ApproachMove,
    CheckMove,
    GotoMove,
    LookStillMove,
    SpinMove,
    person_too_close,
)
from conqueror_ai.domain.drive.planner import Planner, bearing_deg
from conqueror_ai.domain.drive.roam import POINT_DONE_M, RoamSkill
from conqueror_ai.domain.drive.route import RoutePlanner
from conqueror_ai.domain.drive.route_follower import RouteFollower
from conqueror_ai.domain.drive.search_book import RunMemo, SearchBook, looked_key
from conqueror_ai.domain.drive.sim import SimTank
from conqueror_ai.domain.drive.skill import Result, Skill, SkillOut, make_input
from conqueror_ai.domain.objects import Glimpse
from conqueror_ai.domain.person import PersonEst
from conqueror_ai.domain.room_map import MapSnapshot, RoomMap
from conqueror_ai.domain.types import Pose
from tests.test_drive_roam import POSE, area, open_snap, pocket, room_with_marks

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


def test_goto_ends_within_5_cm() -> None:
    """GOTO's own finish (design-notes §283): the centre within ~5 cm, not SETXY's 15 cm."""
    outs, tank = drive(goto((1.0, 0.0)), open_snap(), 30.0)
    assert end(outs).ended == "done"
    assert tank.at[0] >= 1.0 - GOTO_COAST_M - 1e-6
    assert math.dist(tank.at[:2], (1.0, 0.0)) <= GOTO_DONE_M + 1e-6


def point_skill(coast_m: float | None) -> RoamSkill:
    p = Planner(LIM)
    if coast_m is None:
        f = RouteFollower(p, (1.0, 0.0), stand_s=0.0)
    else:
        f = RouteFollower(p, (1.0, 0.0), stand_s=0.0, done_m=GOTO_DONE_M, coast_m=coast_m)
    return RoamSkill(p, "point", follower=f)


@pytest.mark.parametrize(
    ("at", "done"),
    [
        ((0.90, 0.0, 0.0), False),  # 10 cm short
        ((0.98, 0.02, 0.0), True),  # within the coast, 2 cm beside
        ((0.98, 0.08, 0.0), False),  # within the coast but 8 cm beside: not there yet
        ((1.08, 0.08, 0.0), True),  # passed it 8 cm beside: no turning back
        ((1.08, 0.20, 0.0), False),  # passed it 20 cm beside: still to go
    ],
)
def test_goto_finish_rule(at: XYTh, done: bool) -> None:
    out = point_skill(GOTO_COAST_M).tick(0.0, make_input(at=at, snap=open_snap(), map_ok=True))
    assert (out.result is not None) == done


def test_setxy_finish_unchanged() -> None:
    """SETXY (no coast_m) keeps the centre-within-15-cm finish."""
    s = point_skill(None)
    assert s.tick(
        0.0, make_input(at=(1.0 - POINT_DONE_M + 0.01, 0.0, 0.0), snap=open_snap(), map_ok=True)
    ).result


def test_goto_turns_round_over_unseen_floor_to_a_spot_behind() -> None:
    """After a SPIN nothing round the tank is seen: a spot behind is turned to on the spot, not driven away
    from in a wide loop (floor run 2026-12-16, design-notes §292)."""
    outs, tank = drive(goto((0.3, 0.0)), open_snap(seen=False), 20.0, tank=SimTank(th=math.pi))
    first = next(o.cmd for o in outs if o.cmd != STOP)
    assert first.v_cms == 0.0 and first.w_dps != 0.0  # a turn on the spot first
    assert end(outs).ended == "done"
    assert math.dist(tank.at[:2], (0.3, 0.0)) <= 0.08


def test_goto_turns_round_only_where_the_map_has_room() -> None:
    """Things on the map still stop the turn on the spot (only unseen floor counts as free)."""
    snap = room_with_marks(area(-0.3, 0.17, 0.3, 0.3) + area(-0.3, -0.3, 0.3, -0.17))
    m = goto((0.3, 0.0))
    o = m.tick(0.0, make_input(at=(0.0, 0.0, math.pi), snap=snap, map_ok=True))
    assert not (o.cmd.v_cms == 0.0 and o.cmd.w_dps != 0.0)


def test_goto_ends_seen_mid_route() -> None:
    """A sighting of the LOOKFOR thing on the way ends the move `seen` (the program decides what next)."""
    fix = TargetFix(1, 0.8, 0.9, 0.0)
    outs, tank = drive(goto((2.0, 0.0), look_for=True), open_snap(), 30.0, fix=fix, from_s=2.0)
    o = end(outs)
    assert o.ended == "seen" and o.result == Result.DONE
    assert math.dist(tank.at[:2], (2.0, 0.0)) > 0.5  # mid-route


def test_goto_a_sighting_from_before_the_move_does_not_end_it() -> None:
    """Review (2026-12-13): the goal's fix lasts between words; one seen before the move started (here 1 s
    old at its first tick) does not end it `seen` - only a sighting since it started does."""
    m = goto((2.0, 0.0), look_for=True)
    old = TargetFix(1, 0.8, 0.9, 1.0)
    out = m.tick(0.0, make_input(at=(0.0, 0.0, 0.0), snap=open_snap(), map_ok=True, fix=old))
    assert m.ended is None and out.ended is None
    new = TargetFix(1, 0.8, 0.9, 0.05)  # a picture taken after the start
    assert m.tick(0.2, make_input(at=(0.0, 0.0, 0.0), snap=open_snap(), map_ok=True, fix=new)).ended == "seen"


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
def coast(tank: SimTank) -> None:
    """The sim has no coast: the real tank turns on ~SPIN_COAST_S at the spin rate after the stop (§283.5)."""
    tank.step(Command(0.0, -LIM.spin_dps), SPIN_COAST_S)


def test_spin_turns_right_by_deg_then_done() -> None:
    outs, tank = drive(SpinMove(Planner(LIM), 90.0), open_snap(), 10.0)
    coast(tank)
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


def test_spin_turns_over_unseen_floor() -> None:
    """At a program's start nothing beside or behind is seen: SPIN still turns (design-notes §283)."""
    outs, tank = drive(SpinMove(Planner(LIM), 90.0), open_snap(seen=False), 10.0)
    coast(tank)
    assert end(outs).ended == "done"
    assert -100.0 <= math.degrees(tank.at[2]) <= -85.0


def spin_at_rate(deg: float, rate_dps: float, still_s: float = 0.0) -> list[tuple[float, SkillOut]]:
    """SPIN deg (right), the heading turning at rate_dps after still_s; (turned, out) per tick to the end."""
    m, snap = SpinMove(Planner(LIM), deg), open_snap()
    outs: list[tuple[float, SkillOut]] = []
    for i in range(60):
        t = i * TICK
        turned = max(0.0, t - still_s) * rate_dps
        o = m.tick(t, make_input(at=(0.0, 0.0, -math.radians(turned)), snap=snap, map_ok=True))
        outs.append((turned, o))
        if o.result is not None:
            break
    return outs


def test_spin_stops_early_by_its_coast() -> None:
    """Turning at 80 deg/s it stops ~16 deg early (design-notes §283.5), not at 85 deg."""
    turned, o = spin_at_rate(90.0, 80.0)[-1]
    assert (o.ended, o.cmd) == ("done", STOP)
    assert 70.0 <= turned <= 80.0


def test_spin_not_cut_before_it_moves() -> None:
    """Still for its first 0.3 s: it keeps turning, never ends at once."""
    outs = spin_at_rate(30.0, 80.0, still_s=0.3)
    assert all(o.result is None and o.cmd.w_dps < 0 for _, o in outs[1:4])
    assert outs[-1][1].ended == "done"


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


# ---- APPROACH, CHECK and the person rule (Plan N11 Task 9; design-notes §275.4)
def person_at(at: XYTh, p: tuple[float, float], seen: bool = True) -> PersonEst:
    """What PersonWatch would say of a person standing at p: the distance from the tank's front edge."""
    fx, fy = at[0] + LIM.body_front_m * math.cos(at[2]), at[1] + LIM.body_front_m * math.sin(at[2])
    b = math.degrees(math.atan2(p[1] - fy, p[0] - fx) - at[2])
    return PersonEst(seen, math.dist((fx, fy), p), (b + 180.0) % 360.0 - 180.0, 0, 1.0 if seen else 0.0, 0)


def front_gap(at: XYTh, p: tuple[float, float]) -> float:
    d = person_at(at, p).d_m
    assert d is not None
    return d


def walk(
    m: Skill,
    seconds: float,
    fix: Callable[[float], TargetFix | None] = lambda _: None,
    person: tuple[float, float] | None = None,
    person_from_s: float = 0.0,
    maybes: Callable[[float], Sequence[tuple[float, float]]] = lambda _: (),
    tank: SimTank | None = None,
    t0: float = 0.0,
) -> tuple[list[SkillOut], SimTank, float]:
    """Ticks on open floor with a fix and maybes by time and a person standing at `person` from
    `person_from_s`; the nearest the front edge came to the person."""
    snap, outs, nearest = open_snap(), list[SkillOut](), math.inf
    tank = tank or SimTank()
    for i in range(round(seconds / TICK)):
        t = t0 + i * TICK
        here = person is not None and t >= person_from_s - 1e-9
        est = person_at(tank.at, person) if here and person is not None else None
        inp = make_input(
            at=tank.at, snap=snap, map_ok=True, fix=fix(t - t0), maybes=maybes(t - t0), person=est
        )
        o = m.tick(t, inp)
        outs.append(o)
        if o.result is not None:
            break
        tank.step(o.cmd, TICK)
        if here and person is not None:
            nearest = min(nearest, front_gap(tank.at, person))
    return outs, tank, nearest


def test_approach_done_at_cm() -> None:
    ball = (1.5, 0.3)
    outs, tank, _ = walk(ApproachMove(Planner(LIM), 0.5), 40.0, lambda _: TargetFix(1, *ball, 0.0))
    o = end(outs)
    assert (o.result, o.ended, o.cam) == (Result.DONE, "done", (0.0, DRIVE_TILT_DEG))
    # the chase's own stop (unchanged, Z1): it slows from in range, so it ends up to ~12 cm short when it
    # curves in (sim: 0.38 for 0.5 with the ball off to the side, 0.18 for today's 0.28)
    assert 0.5 - 0.13 <= Planner(LIM).lens_distance(tank.at, ball) <= 0.5 + 0.05


def test_approach_lost_leaves_maybe() -> None:
    """Seen for a second, then never again: `lost`, its last spot a maybe in the run's memory (Z9 / Z10)."""
    book = SearchBook()
    outs, _, _ = walk(
        ApproachMove(Planner(LIM), 0.4, book=book), 60.0, lambda t: TargetFix(1, 1.5, 0.0, max(0.0, t - 1.0))
    )
    assert end(outs).ended == "lost"
    assert [c.spot for c in book.candidates.pending()] == [(1.5, 0.0)]


def test_approach_not_seen_at_all_is_lost() -> None:
    outs, _, _ = walk(ApproachMove(Planner(LIM), 0.4), 60.0)
    assert end(outs).ended == "lost"


def test_approach_stops_for_a_person() -> None:
    ball, person = (2.0, 0.0), (1.0, 0.1)
    m = ApproachMove(Planner(LIM), 0.3)
    outs, _, nearest = walk(m, 40.0, lambda _: TargetFix(1, *ball, 0.0), person=person)
    assert end(outs).ended == "person" and nearest >= PERSON_STOP_M


def test_goto_near_stops_for_a_person() -> None:
    """Review Focus 5: a person walks in during a 20 cm GOTO.NEAR - it ends `person`, never within 30 cm."""
    outs, _, nearest = walk(goto((1.6, 0.0), near_m=0.2), 40.0, person=(1.0, -0.05), person_from_s=2.0)
    assert end(outs).ended == "person" and nearest >= PERSON_STOP_M


def test_goto_passes_a_person_behind_it() -> None:
    outs, _, _ = walk(goto((1.0, 0.0)), 30.0, person=(-0.3, 0.0))
    assert end(outs).ended == "done"


def test_spin_not_stopped_by_a_person() -> None:
    outs, _, _ = walk(SpinMove(Planner(LIM), 90.0), 10.0, person=(0.3, 0.0))
    assert end(outs).ended == "done"


def test_person_rule() -> None:
    def p(d: float | None, bearing: float = 0.0, seen: bool = True, sure: float = 1.0) -> PersonEst:
        return PersonEst(seen, d, bearing, 0, sure, 0)

    assert person_too_close(p(0.35), 0.1) and not person_too_close(p(0.45), 0.1)
    assert person_too_close(p(0.30), 0.0) and not person_too_close(p(0.31), 0.0)
    assert not person_too_close(None, 0.1) and not person_too_close(p(None), 0.1)
    assert not person_too_close(p(0.2, bearing=150.0), 0.1)  # behind: driving on takes it away
    assert person_too_close(p(0.2, seen=False, sure=0.4), 0.0)  # just out of sight: still there
    assert not person_too_close(p(0.2, seen=False, sure=0.0), 0.0)  # long gone


def test_person_rule_outside_game_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """The World hands every skill the person, game mode or not (LLD §29.5): a GOTO stops for one."""
    from tests.test_world import world

    w = world()
    est = PersonEst(True, 0.25, 0.0, 0, 1.0, 0)

    def latest(*_: object) -> PersonEst:
        return est

    monkeypatch.setattr(w.person, "latest", latest)
    monkeypatch.setattr(w.map_run.p, "pose", lambda: Pose(1, 0.0, 0.0, 0.0, 0.0, 0.0))
    inp = w.input(0.0, 0.0, True)
    assert inp.person == est
    o = goto((1.0, 0.0)).tick(0.0, replace(inp, snap=open_snap(), map_ok=True))
    assert o.ended == "person" and o.cmd == STOP


def check(spot: tuple[float, float], book: SearchBook | None = None) -> CheckMove:
    return CheckMove(LIM, spot, book=book or SearchBook())


def test_check_found_on_two_close_pictures_remembered() -> None:
    spot = (0.45, 0.1)
    m = check(spot)
    outs, _, _ = walk(m, 5.0, maybes=lambda t: [(0.46, 0.1)] if t >= 0.2 else [])
    o = end(outs)
    assert (o.result, o.ended, o.value) == (Result.DONE, "done", True)
    assert m.found == (0.46, 0.1)  # the serve remembers it (remember_found)
    assert end(outs).found == (0.46, 0.1)  # on its last out: the serve needs no isinstance (review S-E7)
    assert (len(outs) - 1) * TICK <= 2.0 + 1e-6


def test_remember_found_puts_it_in_memory() -> None:
    from conqueror_ai.app.words import remember_found
    from conqueror_ai.domain.memory import ThingMemory

    mem = ThingMemory([])
    remember_found(mem, "ball", (0.46, 0.1), 123.0, "r7")
    remember_found(mem, "ball", (0.47, 0.1), 124.0, "r7")  # the same spot again: one thing, moved
    (r,) = mem.things()
    assert (r.word, r.x_m, r.y_m, r.seen_wall_s, r.run_id, r.gone) == ("ball", 0.47, 0.1, 124.0, "r7", False)


def test_check_not_found_rules_nothing_out() -> None:
    """Nothing there: FALSE - ruling it out is the program's RULEOUT (Spec 11 §4.1), not the check's."""
    book = SearchBook()
    book.candidates.add((0.45, 0.1))
    outs, _, _ = walk(check((0.45, 0.1), book), 10.0)
    o = end(outs)
    assert o.value is False and 1.0 <= (len(outs) - 1) * TICK <= 2.0 + LOOK_SLACK_S
    assert [c.spot for c in book.candidates.pending()] == [(0.45, 0.1)] and not book.candidates.ruled_out()


def test_check_from_far_is_false() -> None:
    """Hits count only from near (Z9 final review I1): from 1.5 m two pictures do not confirm it."""
    outs, _, _ = walk(check((1.5, 0.0)), 10.0, maybes=lambda _: [(1.5, 0.0)])
    assert end(outs).value is False


def test_check_a_tracker_fix_at_the_spot_is_found() -> None:
    m = check((0.45, 0.1))
    outs, _, _ = walk(m, 5.0, fix=lambda _: TargetFix(1, 0.47, 0.12, 0.0))
    assert end(outs).value is True and m.found == (0.47, 0.12)


def test_check_camera_stays_on_spot() -> None:
    spot = (0.3, 0.4)
    outs, tank, _ = walk(check(spot), 5.0)
    assert outs[0].cam == (pytest.approx(-bearing_deg(tank.at, spot)), DRIVE_TILT_DEG)
    assert all(o.cmd == STOP for o in outs) and end(outs).cam is None


def test_goto_near_then_check_confirms() -> None:
    """Design-notes §277.1: GOTO.NEAR and CHECK measure near the same way (from the lens) - a GOTO.NEAR 50
    to a maybe, then CHECK with the maybe in the pictures, confirms it."""
    spot = (1.6, 0.3)
    outs, tank, _ = walk(goto(spot, near_m=0.5), 40.0)
    assert end(outs).ended == "done"
    m = check(spot)
    outs, _, _ = walk(m, 5.0, maybes=lambda _: [spot], tank=tank)
    assert end(outs).value is True


def test_check_from_beyond_50_cm_of_the_lens_is_false() -> None:
    spot = (0.0 + LIM.cam_x_m + 0.53, 0.0)  # the lens 53 cm from the spot
    outs, _, _ = walk(check(spot), 5.0, maybes=lambda _: [spot])
    assert end(outs).value is False


# ---- the run's memory kept by the moves (Plan S2 Task 1, AI engine LLD §31.2)
def _run_book() -> RunBook:
    b = RunBook()
    b.start(1)
    b.on_pose(Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0))
    return b


def _ask(q: str, b: RunBook, snap: MapSnapshot, at: XYTh, now_s: float = 100.0) -> object:
    pose = Pose(0, at[0], at[1], at[2], 0.0, 0.0)
    return answer(q, None, WorldSnapshot(pose, snap, CostSettings(), LIM, [], [], [], now_s), b)


def _map_spot(v: object) -> tuple[float, float]:
    """A run-frame answer [x, y] cm (origin facing map +x) as a map point."""
    assert isinstance(v, list)
    x, y = cast("list[int]", v)
    return y / 100, -x / 100


def _forced_end(m: GotoMove, result: Result) -> None:
    """The route follower ends this way at its next tick (a sonar stop, no route): only GotoMove's own end."""
    m.follower.tick = lambda now_s, inp: SkillOut(STOP, None, result)  # type: ignore[method-assign]


def test_a_goto_records_visits_and_wanderspot_avoids_them() -> None:
    b = _run_book()
    outs, tank = drive(goto((1.5, 0.0), book=b.search_book(None)), open_snap(), 30.0)
    assert end(outs).ended == "done"
    visits = b.visited.visits
    centres = [((i + 0.5) * VISIT_CELL_M, (j + 0.5) * VISIT_CELL_M) for i, j in visits]
    assert any(c[0] < 0.4 for c in centres) and any(0.6 < c[0] < 1.0 for c in centres)  # along the way
    p = _map_spot(_ask("wanderspot", b, open_snap(), tank.at, now_s=len(outs) * TICK))
    assert min(math.dist(p, c) for c in centres) > VISIT_NEAR_M - 0.15


@pytest.mark.parametrize("kind", ["goto", "spin", "lookstill"])
def test_the_floor_under_a_move_is_looked_at_and_reached(kind: str) -> None:
    at = (0.7, 0.3, 0.0)
    book = SearchBook()
    m: GotoMove | SpinMove | LookStillMove = (
        goto((2.0, 0.3), book=book)
        if kind == "goto"
        else SpinMove(Planner(LIM), 90.0, book=book)
        if kind == "spin"
        else LookStillMove(LIM, 30.0, 800, book=book)
    )
    m.tick(0.0, make_input(at=at, snap=open_snap(), map_ok=True))
    assert looked_key(at[:2]) in book.looked.cells
    assert looked_key(at[:2]) in book.edges_reached


def _edge_room() -> tuple[MapSnapshot, tuple[float, float]]:
    """Seen floor up to x = 2 m, unseen beyond: a frontier spot ahead on the x axis."""
    room = RoomMap()
    room.seen[:] = True
    room.seen.reshape(-1)[room.cells(np.array(area(2.0, -1.5, 3.5, 1.5)))] = False
    room.update_picture(Marks(np.zeros((0, 2)), np.zeros((0, 2)), np.zeros((0, 2)), np.zeros((0, 2))), 0)
    snap = room.snapshot(0, POSE, False, True)
    planner = RoutePlanner(LIM)
    cost = CostMaps.of(None, snap, CostSettings(), None).base()
    edges, grid = frontier(cost, planner.half_w), planner.grid(cost)
    cells = [grid.centre(int(i), int(j)) for i, j in zip(*np.nonzero(edges), strict=True)]
    return snap, min(cells, key=lambda p: math.dist(p, (2.0, 0.0)))


@pytest.mark.parametrize("how", ["done", "no_route", "blocked", "outside_area"])
def test_a_goto_to_an_edge_marks_it_reached(how: str) -> None:
    snap, target = _edge_room()
    b = _run_book()
    m = GotoMove(
        Planner(LIM),
        target,
        area=(0.0, 0.0, 1.0) if how == "outside_area" else None,
        book=b.search_book(None),
    )
    if how in ("no_route", "blocked"):
        drive(m, snap, 0.3)
        _forced_end(m, Result.NO_WAY if how == "no_route" else Result.BLOCKED)
    outs, tank = drive(m, snap, 30.0)
    assert end(outs).ended == how
    assert looked_key(target) in b.edges_reached
    got = [looked_key(_map_spot(s)) for s in cast("list[object]", _ask("edges", b, snap, tank.at))]
    assert looked_key(target) not in got


def test_a_goto_with_no_route_gives_its_target_up() -> None:
    """Review Focus 1: a spot UNSEEN gives that the move cannot get to is not given again."""
    b = _run_book()
    target = (1.2, 0.3)
    skip = looked_key(target)
    b.looked.cells = {(i, j) for i in range(-12, 12) for j in range(-12, 12)} - {skip}
    first = _map_spot(_ask("unseen", b, open_snap(), (0.0, 0.0, 0.0)))
    assert looked_key(first) == skip
    m = goto(first, book=b.search_book(None))
    drive(m, open_snap(), 0.3)
    _forced_end(m, Result.NO_WAY)
    outs, tank = drive(m, open_snap(), 1.0)
    assert end(outs).ended == "no_route"
    again = _ask("unseen", b, open_snap(), tank.at)
    assert again == [] or looked_key(_map_spot(again)) != skip


def test_a_spin_past_a_ball_leaves_a_maybe() -> None:
    book = SearchBook()
    outs, _ = drive(
        SpinMove(Planner(LIM), 90.0, look_for=True, book=book),
        open_snap(),
        10.0,
        maybes=[(0.0, -0.8)],
        from_s=0.5,
    )
    assert end(outs).ended == "done"
    assert [c.spot for c in book.candidates.pending()] == [(0.0, -0.8)]


def test_a_glimpse_ends_a_move_at_most_once_per_3_s() -> None:
    book = SearchBook(memo=RunMemo())
    g1 = Glimpse("ball", (0.0, 0.0), math.radians(60), math.radians(80), 0)
    outs, tank = drive(goto((3.0, 0.0), look_for=True, book=book), open_snap(), 1.0, t0=10.0, glimpses=[g1])
    assert end(outs).ended == "glimpse" and len(outs) == 1
    assert book.last_glimpse_s == 10.0
    m = goto((3.0, 0.0), look_for=True, book=book)
    g2 = Glimpse("ball", (0.0, 0.0), math.radians(-80), math.radians(-60), 0)
    outs, tank = drive(m, open_snap(), 2.0, tank, t0=11.0, glimpses=[g2])
    assert all(o.result is None for o in outs)  # drives on: a glimpse ended a move 1 s ago
    g3 = Glimpse("ball", tank.at[:2], math.radians(100), math.radians(120), 0)
    outs, _ = drive(m, open_snap(), 1.0, tank, t0=13.1, glimpses=[g3])
    assert end(outs).ended == "glimpse" and len(outs) == 1


# ---- CHECK's confirmation carried into APPROACH (Plan S2 Task 2, AI engine LLD §31.2)
DIM_BALL = (0.55, 0.1)  # CHECK confirms it from the start (the lens 0.48 m away); APPROACH 28 cm drives on


def _checked(book: SearchBook) -> tuple[SimTank, float]:
    outs, tank, _ = walk(CheckMove(LIM, DIM_BALL, book=book, word="ball"), 5.0, maybes=lambda _: [DIM_BALL])
    assert end(outs).value is True
    return tank, (len(outs) - 1) * TICK


def test_check_true_on_a_dim_ball_then_approach_reaches_it() -> None:
    """Seen only as maybes (no tracker fix): CHECK says TRUE, and APPROACH right after chases the spot."""
    book = SearchBook(memo=RunMemo())
    tank, t_end = _checked(book)
    a = ApproachMove(Planner(LIM), 0.28, book=book, word="ball")
    outs, tank, _ = walk(a, 20.0, maybes=lambda _: [DIM_BALL], tank=tank, t0=t_end + TICK)
    assert end(outs).ended == "done"
    assert Planner(LIM).lens_distance(tank.at, DIM_BALL) <= 0.28 + 0.05


def test_an_old_confirmation_is_not_chased() -> None:
    book = SearchBook(memo=RunMemo())
    tank, t_end = _checked(book)
    a = ApproachMove(Planner(LIM), 0.28, book=book, word="ball")
    outs, _, _ = walk(a, 20.0, maybes=lambda _: [DIM_BALL], tank=tank, t0=t_end + CONFIRMED_S + 0.1)
    assert end(outs).ended == "lost"


def test_another_things_confirmation_is_not_chased() -> None:
    book = SearchBook(memo=RunMemo())
    tank, t_end = _checked(book)
    a = ApproachMove(Planner(LIM), 0.28, book=book, word="cup")
    outs, _, _ = walk(a, 20.0, maybes=lambda _: [DIM_BALL], tank=tank, t0=t_end + TICK)
    assert end(outs).ended == "lost"


# ---- OUTSIDE? and the waiting AREA (Plan S2 Task 3, AI engine LLD §31.2)
def test_a_maybe_outside_counts_too() -> None:
    """A move's fresh maybe outside the play area is not a candidate (as today) but the book knows of it."""
    b = _run_book()
    book = b.search_book("ball")
    m = goto((0.8, 0.0), look_for=True, area_c=(0.0, 0.0, 1.0), book=book)
    drive(m, open_snap(), 1.0, maybes=[(1.6, 0.0)])
    assert not book.candidates.pending()
    assert "ball" in b.outside


def test_a_check_true_inside_clears_outside() -> None:
    b = _run_book()
    b.saw_outside("ball", 1.0)
    book = b.search_book("ball")
    outs, _, _ = walk(CheckMove(LIM, DIM_BALL, book=book, word="ball"), 5.0, maybes=lambda _: [DIM_BALL])
    assert end(outs).value is True
    assert "ball" not in b.outside


def test_an_approach_done_clears_outside() -> None:
    b = _run_book()
    b.saw_outside("ball", 1.0)
    book = b.search_book("ball")
    ball = (1.5, 0.3)
    outs, _, _ = walk(
        ApproachMove(Planner(LIM), 0.5, book=book, word="ball"), 40.0, lambda _: TargetFix(1, *ball, 0.0)
    )
    assert end(outs).ended == "done"
    assert "ball" not in b.outside


def test_a_move_started_before_the_first_pose_keeps_a_waiting_area() -> None:
    """The S1 review's minor: AREA asked before any pose, a GOTO built at once (no centre yet) - at its first
    tick at (2, 0) the area is round there, and the run book's ring is the same one."""
    b = RunBook()
    b.start(1)
    b.ask_area(1.0, None)
    call = SkillCall("goto", None, None, (3.5, 0.0), 1.0, None)
    m = word_skill(call, LIM, None, None, 0, b.search_book(None))
    assert isinstance(m, GotoMove)
    b.on_pose(Pose(0, 2.0, 0.0, 0.0, 0.0, 0.0))
    o = m.tick(0.0, make_input(at=(2.0, 0.0, 0.0), snap=open_snap(), map_ok=True))
    assert o.ended == "outside_area"
    assert m.area == (2.0, 0.0, 1.0) and b.area == (2.0, 0.0, 1.0)


@pytest.mark.parametrize("skill", ["spin", "lookstill", "approach", "check", "goto_near"])
def test_every_move_keeps_a_waiting_area(skill: str) -> None:
    call = SkillCall(skill, "ball", None, (0.5, 0.0), 1.0, None, deg=90.0, pan=0.0, ms=800, near_m=0.5)
    m = word_skill(call, LIM, None, None, 0, SearchBook())
    m.tick(0.0, make_input(at=(2.0, 0.0, 0.0), snap=open_snap(), map_ok=True))
    assert m.area == (2.0, 0.0, 1.0)  # type: ignore[attr-defined]


# ---- owner 2026-12-22 (Plan S2 round 2): a GOTO whose ways out give up ends no_route, not blocked
def test_a_goto_whose_ways_out_give_up_ends_no_route() -> None:
    """Nothing in front: the route follower's recovery gave up. `blocked` stays for something in front (the
    sonar), which ends FIND 7024 (owner §279.3); the library moves on from a no_route spot."""
    m = goto((1.5, 0.0))
    drive(m, open_snap(), 0.3)
    m.follower.recovery.step = "blocked"  # the ways out ended without getting free
    m.follower.phase = "recover"  # type: ignore[assignment]
    outs, _ = drive(m, open_snap(), 1.0, t0=0.3)
    assert end(outs).ended == "no_route"


def test_a_goto_stopped_by_the_sonar_ends_blocked() -> None:
    m = goto((1.5, 0.0))
    o = None
    for i in range(10):
        o = m.tick(i * TICK, make_input(at=(0.0, 0.0, 0.0), snap=open_snap(), map_ok=True, sonar_m=0.05))
        if o.result is not None:
            break
    assert o is not None and o.ended == "blocked"


# ---- the final review (Plan S2): a wide glimpse is looked at again by a look at each end
def test_a_wide_glimpse_looked_at_both_ends_is_looked_at_again() -> None:
    """The real camera's glimpses span its sweep (45-180 deg); the library looks at both ends of one wider
    than 50 deg (mid -/+ half), never at its middle - two such looks from where it was seen count, one not."""
    book = SearchBook()
    g = Glimpse("ball", (0.3, 0.0), math.radians(-60), math.radians(60), 0)
    book.glimpses.looks.append(((0.3, 0.0), math.radians(-60), 1.0))
    assert not book.glimpses.looked_again(g)
    book.glimpses.looks.append(((0.3, 0.0), math.radians(60), 2.0))
    assert book.glimpses.looked_again(g)


# ---- Plan S2 follow-up tuning: a GOTO.NEAR that ends done looked at its spot from near
def test_a_goto_near_done_marks_its_spot_looked_at() -> None:
    """The lens ends near the spot with the camera on it: UNSEEN moves on (the library's floor search
    reaches a spot from ~40 cm, as today's FIND)."""
    book = SearchBook()
    spot = (1.2, 0.6)
    outs, _ = drive(goto(spot, near_m=0.35, book=book), open_snap(), 30.0)
    assert end(outs).ended == "done"
    assert looked_key(spot) in book.looked.cells


def test_a_goto_near_already_near_marks_its_spot_looked_at() -> None:
    """Sim round 4: the lens already within near_m of a spot beside it ends `done` at once, before the camera
    has turned to it - the spot is still looked at, or UNSEEN offers it again and the library loops."""
    book = SearchBook()
    spot = (0.0, 0.3)
    outs, tank = drive(goto(spot, near_m=0.35, book=book), open_snap(), 5.0)
    assert end(outs).ended == "done"
    assert math.dist(tank.at[:2], (0.0, 0.0)) < 0.05  # it did not drive
    assert looked_key(spot) in book.looked.cells


def test_a_goto_adds_no_edge_maybe_where_the_run_gave_up() -> None:
    """Sim round 5: the edge spot of a thing seen outside the area was checked and ruled out; seen outside
    again on the way, the GOTO made it a maybe afresh and ended `nearer` ~600 times - MAYBES never offers a
    spot given up, and the move does not make one there either."""
    book = SearchBook(given_up=[(1.2, 0.0)])  # the edge spot toward (3, 0), EDGE_IN_M inside the 1.5 m area
    fix = TargetFix(1, 3.0, 0.0, 0.0)
    outs, _ = drive(
        goto((-1.0, 0.0), look_for=True, area_c=(0.0, 0.0, 1.5), book=book), open_snap(), 30.0, fix=fix
    )
    assert end(outs).ended == "done"
    assert book.candidates.pending() == []


def test_a_glimpse_toward_the_gotos_own_spot_is_not_new() -> None:
    """Sim round 5: driving to a spot toward the thing, glimpses of it ended the move every 3 s (~55 times);
    as RoamSkill, a glimpse at the spot being driven to is that one, not something new."""
    g = Glimpse("ball", (0.3, 0.0), math.radians(-10), math.radians(10), 0)
    outs, _ = drive(goto((2.0, 0.0), look_for=True), open_snap(), 30.0, glimpses=[g], from_s=1.0)
    assert end(outs).ended == "done"


def test_a_words_log_keeps_the_spots_given_up() -> None:
    """A replay starts from the same memory: the spots given up change what a move does (sim round 5)."""
    book = SearchBook(given_up=[(1.2, 0.0)])
    assert SearchBook.from_json(book.to_json([]), []).given_up == [(1.2, 0.0)]


def test_a_glimpse_toward_the_things_own_fix_is_not_new() -> None:
    """Sim round 6: the ball seen outside the area (its edge spot given up), each glimpse of it ended the move
    (~55 times) - a glimpse toward where the thing was last fixed is that thing, not something new."""
    book = SearchBook(given_up=[(1.2, 0.0)])
    fix = TargetFix(1, 3.0, 0.0, 0.0)
    g = Glimpse("ball", (0.0, 0.0), math.radians(-5), math.radians(5), 0)
    m = goto((0.0, -1.0), look_for=True, area_c=(0.0, 0.0, 1.5), book=book)
    outs, _ = drive(m, open_snap(), 30.0, fix=fix, glimpses=[g], from_s=1.0)
    assert end(outs).ended == "done"


def _held(m: GotoMove, snap: MapSnapshot, seconds: float) -> list[SkillOut]:
    """Ticks with the tank held where it is (a thing in front not on the map yet): it gets stuck."""
    at = (0.0, 0.0, 0.0)
    outs: list[SkillOut] = []
    for i in range(round(seconds / TICK)):
        o = m.tick(i * TICK, make_input(at=at, snap=snap, map_ok=True))
        outs.append(o)
        if o.result is not None:
            break
    return outs


def test_goto_near_to_an_edge_stuck_ends_no_route_without_the_ways_out() -> None:
    """design-notes §307: an edge is a place to look from - stuck short of it, it is given up at once."""
    snap, target = _edge_room()
    b = _run_book()
    m = GotoMove(Planner(LIM), target, near_m=0.35, book=b.search_book(None))
    outs = _held(m, snap, CostSettings().stuck_s + 1.0)
    assert end(outs).ended == "no_route"
    assert len(outs) * TICK <= CostSettings().stuck_s + 0.3  # on the tick it got stuck: no way out ran
    assert outs[-1].cmd == STOP
    assert looked_key(target) in b.looked.cells
    assert looked_key(target) in b.edges_reached


def test_goto_to_an_edge_stuck_keeps_the_ways_out() -> None:
    """A child's GOTO (and GOTO.FOR) keeps its patience and the ways out (design-notes §307)."""
    snap, target = _edge_room()
    m = GotoMove(Planner(LIM), target, book=_run_book().search_book(None))
    outs = _held(m, snap, CostSettings().stuck_s + 1.0)
    assert outs[-1].result is None
    assert m.follower.phase == "recover"


def test_goto_near_to_a_spot_not_on_an_edge_stuck_keeps_the_ways_out() -> None:
    m = GotoMove(Planner(LIM), (1.5, 0.0), near_m=0.35, book=SearchBook())
    outs = _held(m, open_snap(), CostSettings().stuck_s + 1.0)
    assert outs[-1].result is None
    assert m.follower.phase == "recover"


# ---- a floor spot looked at (design-notes §307, Plan S3 Task 4)
FLOOR_SPOT = (2.0, 0.0)


def _near_end(m: GotoMove, snap: MapSnapshot, to: tuple[float, float]) -> float:
    """Drive the move to its end (done); the lens's distance from the spot then."""
    outs, tank = drive(m, snap, 40.0)
    assert end(outs).ended == "done"
    return Planner(LIM).lens_distance(tank.at, to)


def test_goto_near_looking_for_ends_done_once_its_floor_spot_is_looked_at() -> None:
    book = SearchBook()
    m = GotoMove(Planner(LIM), FLOOR_SPOT, near_m=0.35, look_for=True, book=book)
    assert _near_end(m, open_snap(), FLOOR_SPOT) > 0.6
    assert looked_key(FLOOR_SPOT) in book.looked.cells


def test_goto_near_without_lookfor_drives_to_near_m() -> None:
    m = GotoMove(Planner(LIM), FLOOR_SPOT, near_m=0.35, book=SearchBook())
    assert _near_end(m, open_snap(), FLOOR_SPOT) <= 0.35 + 0.05


def test_goto_near_looking_for_to_an_edge_drives_to_near_m() -> None:
    snap, target = _edge_room()
    m = GotoMove(Planner(LIM), target, near_m=0.35, look_for=True, book=_run_book().search_book(None))
    assert _near_end(m, snap, target) <= 0.35 + 0.05


def test_goto_near_looking_for_to_a_maybe_drives_to_near_m() -> None:
    book = SearchBook()
    book.candidates.add((2.1, 0.0))
    m = GotoMove(Planner(LIM), FLOOR_SPOT, near_m=0.45, look_for=True, book=book)
    assert _near_end(m, open_snap(), FLOOR_SPOT) <= 0.45 + 0.05


def test_goto_near_looking_for_to_a_remembered_thing_drives_to_near_m() -> None:
    m = GotoMove(
        Planner(LIM), FLOOR_SPOT, near_m=0.45, look_for=True, book=SearchBook(), keep_near=[(2.0, 0.1)]
    )
    assert _near_end(m, open_snap(), FLOOR_SPOT) <= 0.45 + 0.05


def test_goto_near_looking_for_a_spot_already_looked_at_drives_to_near_m() -> None:
    book = SearchBook()
    book.looked.cells.add(looked_key(FLOOR_SPOT))
    m = GotoMove(Planner(LIM), FLOOR_SPOT, near_m=0.35, look_for=True, book=book)
    assert _near_end(m, open_snap(), FLOOR_SPOT) <= 0.35 + 0.05


def test_a_goto_near_word_keeps_near_the_remembered_things_of_its_kind() -> None:
    from conqueror_ai.domain.memory import Remembered, ThingMemory

    memory = ThingMemory(
        [
            Remembered("ball:red", 2.0, 0.1, 0.0, "r"),
            Remembered("cup", 1.0, 1.0, 0.0, "r"),
            Remembered("ball:red", 3.0, 0.0, 0.0, "r", gone=True),
        ]
    )
    call = SkillCall("goto_near", None, None, FLOOR_SPOT, None, None, near_m=0.45, look_for="ball")
    m = word_skill(call, LIM, None, memory, 0, SearchBook())
    assert isinstance(m, GotoMove)
    assert _near_end(m, open_snap(), FLOOR_SPOT) <= 0.45 + 0.05
