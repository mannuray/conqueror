"""The game skills FACE, ESCAPE and FOLLOW in a simulated room (AI engine LLD §28.3, Plan G2 Task 3).

The person is a point on the floor; the estimate is made geometrically from the tank's front edge, seen only
inside the camera's view and never while the tank spins faster than the map's gate (as World: no picture is
used then). The map is fed with where the tank was (the trusted floor's 1.5 m), never while spinning."""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import numpy as np
import pytest

from conqueror_ai.domain.drive import game_skills
from conqueror_ai.domain.drive.clock import STALE_GIVE_UP_S
from conqueror_ai.domain.drive.costmaps import CostMaps
from conqueror_ai.domain.drive.curves import STOP, Command, XYTh
from conqueror_ai.domain.drive.game_skills import (
    BACK_OFF_M,
    CAM_PAN_DPS,
    ESCAPE_FROM_M,
    FACE_LOOK_PAN_DEG,
    FACE_MIN_S,
    FACE_PAN_DEG,
    FOLLOW_MIN_M,
    GAME_RAMP_CMS2,
    GAME_V_CAP_CMS,
    LOST_S,
    PASS_CONFIRM,
    PASS_M,
    PASS_NEAR_SPARE_M,
    REACT_S,
    RUN_MAX_S,
    RUN_START_S,
    RUN_TRIES,
    RUN_TURN_MAX_S,
    START_WAIT_S,
    SWEEP_STILL_S,
    EscapeSkill,
    FaceSkill,
    FollowSkill,
    OrbitSkill,
    PassPlan,
    Progress,
    _wrap,  # pyright: ignore[reportPrivateUsage]
    game_limits,
    pass_plan,
)
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.route import XY
from conqueror_ai.domain.drive.route_follower import POINT_DONE_M, RouteFollower
from conqueror_ai.domain.drive.sim import Box, SimRoom, SimTank
from conqueror_ai.domain.drive.skill import Result, Skill, SkillInput, SkillOut, make_input
from conqueror_ai.domain.objects import GATE_DPS
from conqueror_ai.domain.person import PersonEst
from conqueror_ai.domain.room_map import RoomMap
from conqueror_ai.domain.types import Pose
from tests.test_room_map import marks

LIM = Limits()
FRONT_M = LIM.body_front_m
VIEW_DEG = 41.0
T0_S = 1.0  # the sim clock starts here: 0 is the map's "never"


@dataclass
class Play:
    result: Result | None = None
    cmds: list[Command] = field(default_factory=lambda: list[Command]())
    cams: list[tuple[float, float]] = field(default_factory=lambda: list[tuple[float, float]]())
    at: list[XYTh] = field(default_factory=lambda: list[XYTh]())
    gaps: list[float] = field(default_factory=lambda: list[float]())  # the front edge to the person, true
    room: RoomMap = field(default_factory=RoomMap)
    goals: list[float] = field(default_factory=lambda: list[float]())  # FOLLOW's goal: front to the person
    in_view: list[bool] = field(default_factory=lambda: list[bool]())  # the person in the camera's view
    unseen_turning: list[float] = field(default_factory=lambda: list[float]())  # s unseen, per turn
    states: list[str] = field(default_factory=lambda: list[str]())  # the skill's state per tick
    pans: list[float] = field(default_factory=lambda: list[float]())  # the camera's pan per tick

    @property
    def moved(self) -> bool:
        return any(c.v_cms != 0 or c.w_dps != 0 for c in self.cmds)


def front_gap(at: XYTh, p: tuple[float, float]) -> tuple[float, float]:
    """The person from the front edge's middle: distance (m) and bearing (deg, + left, tank frame)."""
    x, y, th = at
    fx, fy = x + FRONT_M * math.cos(th), y + FRONT_M * math.sin(th)
    b = math.degrees(math.atan2(p[1] - fy, p[0] - fx) - th)
    return math.dist((fx, fy), p), (b + 180.0) % 360.0 - 180.0


def seed_behind(room: RoomMap, at: XYTh, t_us: int) -> None:
    """The floor behind the tank seen free from where it stands (it looked back a moment ago)."""
    x, y, th = at
    pts = [
        (x + u * math.cos(th) - v * math.sin(th), y + u * math.sin(th) + v * math.cos(th))
        for u in np.arange(-0.7, 0.0, 0.02).tolist()
        for v in np.arange(-0.25, 0.26, 0.02).tolist()
    ]
    room.update_picture(marks(floor=pts), t_us, (x, y))


def play(
    skill: Skill,
    person: tuple[float, float] | None,
    limit_s: float = 30.0,
    start: XYTh = (0.0, 0.0, 0.0),
    boxes: list[Box] | None = None,
    trusted_behind: bool = False,
    hide_from_s: float | None = None,
    pan: float = 0.0,
    edge_clip: bool = False,
    always_edge: bool = False,
    known_bearing: float | None = None,
    known_d: float = 1.0,
    known_pics: int = 2,
    blind_spin: bool = False,
    blind_driving: bool = False,
    delay_s: float = 0.0,
    hide_after_turn_s: float | None = None,
    walk: tuple[float, float] = (0.0, 0.0),
    wall_behind_x: float | None = None,
    hold_spins_after_run: bool = False,
    seen_marks: list[tuple[float, float]] | None = None,
    hold_spins: bool = False,
    hide_until_s: float | None = None,
    walk_after_s: float = 0.0,
    stale: tuple[int, int] | None = None,
) -> Play:
    """edge_clip: a person up to 35 deg beyond the view is seen cut by the picture's side edge (their box's
    bottom centre at the edge, so the bearing reads short); always_edge: every sighting says edge; walk: the
    person's speed (m/s, x and y), from walk_after_s into the play; stale: the ticks [from, until) get map_ok
    False (frozen telemetry, LLD §30.1)."""
    sim = SimRoom(boxes or [], walls_m=2.5)
    tank = SimTank(*start)
    out = Play()
    known = (
        None
        if known_bearing is None
        else PersonEst(False, known_d, known_bearing, 0, 0.5, 0, pics=known_pics)
    )
    last: PersonEst | None = known
    cmd = Command(0.0, 0.0)
    t = T0_S
    seen_t = T0_S
    made: list[tuple[float, PersonEst | None]] = []  # every tick's estimate, handed over delay_s later
    turned_t: float | None = None  # when the first turn began
    if trusted_behind:
        seed_behind(out.room, start, round(t * 1e6))
    if seen_marks:
        out.room.update_picture(marks(high=seen_marks), round(t * 1e6), start[:2])
    ran = False  # the tank drove forward (hold_spins_after_run: the bridge holds every spin after it)
    while t < T0_S + limit_s:
        at = tank.at
        t_us = round(t * 1e6)
        turning = abs(cmd.w_dps) > GATE_DPS
        pose = Pose(t_us, at[0], at[1], at[2], 0.0, 0.0)
        if not turning:
            out.room.update_picture(sim.marks(at, pan_deg=pan), t_us, (at[0], at[1]))
        out.room.body_over(pose, LIM.body_front_m, LIM.body_rear_m, LIM.body_half_w_m, t_us)
        if person is not None:
            walking = t > T0_S + walk_after_s - 1e-9 and t > T0_S
            person = (person[0] + walk[0] * LIM.dt_s, person[1] + walk[1] * LIM.dt_s) if walking else person
            d, b = front_gap(at, person)
            out.gaps.append(d)
            hidden = (hide_from_s is not None and t >= hide_from_s) or (
                hide_until_s is not None and t < hide_until_s
            )
            hidden = hidden or (
                hide_after_turn_s is not None and turned_t is not None and t >= turned_t + hide_after_turn_s
            )
            hidden = hidden or (blind_spin and turning)  # the tank's pictures blur above GATE_DPS (§241)
            hidden = hidden or (blind_driving and cmd.v_cms != 0)  # lost from view on the leg (§241)
            in_view = abs(b + pan) <= VIEW_DEG and not hidden  # turning pictures count (design-notes §229)
            at_edge = edge_clip and not hidden and VIEW_DEG < abs(b + pan) <= VIEW_DEG + 35.0
            out.in_view.append(in_view)
            if in_view:
                last = PersonEst(True, d, b, 0, 0.9, t_us, 1 if always_edge else 0)
            elif at_edge:
                side = math.copysign(1.0, b + pan)
                last = PersonEst(True, d, side * (VIEW_DEG - 10.0) - pan, 0, 0.9, t_us, round(side))
            elif last is not None and last.seen:
                last = PersonEst(False, last.d_m, last.bearing_deg, 0, 0.5, last.t_us)
        snap = out.room.snapshot(t_us, pose, False, True)
        made.append((t, last))
        given = next((e for m_t, e in reversed(made) if m_t <= t - delay_s + 1e-9), made[0][1])  # the latency
        if given is not None and given.seen and given.t_us > 0:
            seen_t = given.t_us / 1e6  # the picture the bridge last saw them in
        vel = (walk if t > T0_S + walk_after_s - 1e-9 else (0.0, 0.0)) if person is not None else None
        ok = stale is None or not stale[0] <= len(out.cmds) < stale[1]
        inp = make_input(at=at, snap=snap, map_ok=ok, sonar_m=sim.sonar(at), person=given, person_vel=vel)
        o = skill.tick(t, inp)
        goal = getattr(skill, "_goal", None)
        if isinstance(goal, tuple) and person is not None:
            out.goals.append(math.dist(goal, person) - FRONT_M)  # type: ignore[arg-type]
        cmd = o.cmd
        if cmd.w_dps != 0:
            turned_t = t if turned_t is None else turned_t
            out.unseen_turning.append(t - seen_t)
        out.cmds.append(cmd)
        out.at.append(at)
        out.states.append(str(getattr(skill, "state", "")))
        if o.cam is not None:
            pan = o.cam[0]
            out.cams.append(o.cam)
        out.pans.append(pan)
        if o.result is not None:
            out.result = o.result
            break
        ran = ran or cmd.v_cms > 0
        held = (hold_spins or (hold_spins_after_run and ran)) and cmd.v_cms == 0 and cmd.w_dps != 0
        tank.step(Command(0.0, 0.0) if held else cmd, LIM.dt_s)
        if wall_behind_x is not None and tank.at[0] < wall_behind_x:
            tank.at = (wall_behind_x, tank.at[1], tank.at[2])  # against the wall: the tracks slip, no move
        t += LIM.dt_s
    return out


def at_bearing(d: float, b_deg: float, at: XYTh = (0.0, 0.0, 0.0)) -> tuple[float, float]:
    """A floor point d from the front edge at the bearing (+ left)."""
    x, y, th = at
    fx, fy = x + FRONT_M * math.cos(th), y + FRONT_M * math.sin(th)
    a = th + math.radians(b_deg)
    return fx + d * math.cos(a), fy + d * math.sin(a)


def heading_deg(at: XYTh) -> float:
    return (math.degrees(at[2]) + 180.0) % 360.0 - 180.0


# ---- FACE
def test_face_at_20_deg_pans_and_does_not_drive() -> None:
    p = play(FaceSkill(LIM), at_bearing(1.0, 20.0))
    assert p.result == Result.DONE and not p.moved
    assert p.cams and p.cams[-1][0] == pytest.approx(-20.0, abs=2.0)  # pan + = right: the person is left


def test_face_already_facing_lasts_half_a_second() -> (
    None
):  # design-notes §251: a tight loop flooded the bridge
    p = play(FaceSkill(LIM), at_bearing(0.5, 0.0))
    assert p.result == Result.DONE and not p.moved
    assert len(p.cmds) * LIM.dt_s >= FACE_MIN_S - 1e-9  # not done at once
    assert len(p.cmds) * LIM.dt_s <= FACE_MIN_S + 2 * LIM.dt_s


@pytest.mark.parametrize("side", [1.0, -1.0])
def test_face_at_60_deg_turns_towards_them_until_within_10(side: float) -> None:
    person = at_bearing(1.0, 60.0 * side)
    p = play(FaceSkill(LIM), person, pan=-35.0 * side)  # the camera already their way (60 deg is out of view)
    assert p.result == Result.DONE
    spins = [c.w_dps for c in p.cmds if c.w_dps != 0]
    assert spins and all(math.copysign(1.0, w) == side for w in spins)  # left for + (counter-clockwise)
    assert all(c.v_cms == 0 for c in p.cmds)
    tank = SimTank(*p.at[-1])
    end = tank.step(p.cmds[-1], LIM.dt_s)
    assert abs(front_gap(end, person)[1]) <= 10.0 + 6.5  # within 10 deg (+ one tick's spin)


def test_face_close_beyond_the_pan_only_pans() -> None:  # R34.14: no turn on the spot nearer than 15 cm
    p = play(FaceSkill(LIM), at_bearing(0.12, 60.0), pan=-35.0)
    assert p.result == Result.DONE and not p.moved
    assert p.cams[-1][0] == pytest.approx(-35.0, abs=0.5)


def test_face_never_seen_sweeps_the_camera_then_is_lost_without_moving() -> None:  # §248
    p = play(FaceSkill(LIM), at_bearing(1.0, 150.0), limit_s=5.0)  # behind: never in view, nothing last seen
    assert p.result == Result.LOST and not p.moved
    assert [c[0] for c in p.cams] == [0.0, -FACE_LOOK_PAN_DEG, FACE_LOOK_PAN_DEG]  # ahead, left, right
    assert len(p.cmds) * LIM.dt_s <= 3.0  # inside the bridge's 3 s not-found sweep (R34.14)


def sweep_cams(cam_still: Callable[[float], bool], limit_s: float = 6.0) -> list[tuple[float, float]]:
    """FACE with nobody in view, the tank still: (time, pan) of each camera command; cam_still(t) per tick."""
    f = FaceSkill(LIM, pan_deg=0.0)
    sent: list[tuple[float, float]] = []
    t = 0.0
    while t < limit_s:
        o = f.tick(t, make_input(at=(0.0, 0.0, 0.0), snap=None, map_ok=True, cam_still=cam_still(t)))
        if o.cam is not None:
            sent.append((t, o.cam[0]))
        if o.result is not None:
            sent.append((t, math.nan))  # the end
            break
        t = round(t + LIM.dt_s, 6)
    return sent


def test_face_sweep_looks_count_from_when_the_camera_can_be_there() -> None:
    """Floor 2026-12-16: "look right" came 0.37 s after the camera reached left, and "ahead" before it got
    there - each look counts its time from when the camera can have arrived (design-notes §293)."""
    sent = sweep_cams(lambda t: True)
    for (t0, _), (t1, _) in itertools.pairwise(sent):
        assert t1 - t0 >= SWEEP_STILL_S - 1e-9
    pans = [p for _, p in sent if not math.isnan(p)]
    assert pans == [0.0, -FACE_LOOK_PAN_DEG, FACE_LOOK_PAN_DEG]
    t_left = sent[1][0]
    t_right = sent[2][0]
    assert t_right - t_left >= FACE_LOOK_PAN_DEG / CAM_PAN_DPS + SWEEP_STILL_S - 1e-9
    assert sent[-1][0] - t_right >= 2 * FACE_LOOK_PAN_DEG / CAM_PAN_DPS + SWEEP_STILL_S - 1e-9


def test_face_sweep_waits_while_the_camera_moves() -> None:
    """The camera still moving (cam_moving) holds the look: it counts from when it stops."""
    sent = sweep_cams(lambda t: not (1.0 <= t < 2.5))  # the left look's camera moves until 2.5 s
    t_left = next(t for t, p in sent if p == -FACE_LOOK_PAN_DEG)
    t_right = next(t for t, p in sent if p == FACE_LOOK_PAN_DEG)
    assert t_left < 2.5 and t_right >= 2.5 + SWEEP_STILL_S - 1e-9


def test_face_after_a_long_turn_does_not_end_lost_on_arrival() -> None:
    p = play(FaceSkill(LIM), at_bearing(1.2, 100.0), pan=-60.0)
    assert p.result == Result.DONE  # ~90 deg at 65 deg/s is ~1.4 s unseen while spinning: not lost


@pytest.mark.parametrize("side", [1.0, -1.0])
def test_face_on_a_side_edge_sighting_turns_the_tank(side: float) -> None:  # design-notes §236
    person = at_bearing(1.0, 70.0 * side)  # seen cut by the edge: it reads ~31 deg
    p = play(FaceSkill(LIM), person, edge_clip=True)
    assert p.result == Result.DONE and p.moved
    assert all(c.v_cms == 0 for c in p.cmds)
    tank = SimTank(*p.at[-1])
    end = tank.step(p.cmds[-1], LIM.dt_s)
    assert abs(front_gap(end, person)[1]) <= FACE_PAN_DEG  # the camera's pan reaches them now


def test_face_on_a_side_edge_sighting_close_only_pans() -> None:  # R34.14: no turn nearer than 15 cm
    p = play(FaceSkill(LIM), at_bearing(0.12, 70.0), edge_clip=True)
    assert p.result == Result.DONE and not p.moved


def test_face_gives_up_turning_after_three_looks() -> None:
    p = play(FaceSkill(LIM), at_bearing(1.0, 60.0), pan=-35.0, always_edge=True, limit_s=60.0)
    assert p.result == Result.DONE
    starts = sum(1 for a, b in zip(p.cmds, p.cmds[1:], strict=False) if a.w_dps == 0 and b.w_dps != 0)
    assert starts <= 3


@pytest.mark.parametrize("side", [1.0, -1.0])
def test_face_looks_toward_the_last_side_seen(side: float) -> None:  # design-notes §237
    person = at_bearing(1.0, 70.0 * side)  # out of view at pan 0, last seen there
    p = play(FaceSkill(LIM), person, known_bearing=70.0 * side)
    assert p.cams and math.copysign(1.0, -p.cams[0][0]) == side  # the camera that way first (pan + = right)
    assert p.result == Result.DONE and p.moved
    tank = SimTank(*p.at[-1])
    end = tank.step(p.cmds[-1], LIM.dt_s)
    assert abs(front_gap(end, person)[1]) <= FACE_PAN_DEG


def test_face_with_the_camera_aside_looks_straight_ahead_and_finds_them() -> None:  # design-notes §242
    p = play(FaceSkill(LIM), at_bearing(1.0, 0.0), pan=-50.0, limit_s=6.0)  # the camera 50 deg aside
    assert p.result == Result.DONE and not p.moved
    assert p.cams and p.cams[0][0] == pytest.approx(0.0, abs=1e-9)  # looked straight ahead first


def test_face_last_seen_near_sweeps_and_never_turns() -> None:  # §248: maybe right at the tank
    p = play(FaceSkill(LIM), None, known_bearing=70.0, known_d=0.29, limit_s=6.0)
    assert p.result == Result.LOST and not p.moved
    assert len(p.cams) == 3


@pytest.mark.parametrize("side", [1.0, -1.0])
def test_face_last_seen_far_steps_round_and_finds_them_behind(side: float) -> None:  # §248
    person = at_bearing(1.0, 160.0 * side)
    p = play(FaceSkill(LIM), person, known_bearing=100.0 * side, known_d=0.30, limit_s=30.0)
    assert p.result == Result.DONE and p.moved
    assert all(c.v_cms == 0 for c in p.cmds)  # on the spot only
    spins = [c.w_dps for c in p.cmds if c.w_dps != 0]
    assert all(math.copysign(1.0, w) == side for w in spins)  # toward the side last seen


def test_face_last_seen_near_in_one_picture_steps_round() -> None:  # design-notes §273: a lone false box
    p = play(FaceSkill(LIM), None, known_bearing=0.0, known_d=0.15, known_pics=1, limit_s=40.0)
    assert p.result == Result.LOST and p.moved
    assert all(c.v_cms == 0 for c in p.cmds)  # on the spot only
    turned = sum(abs(c.w_dps) * LIM.dt_s for c in p.cmds)
    assert 330.0 <= turned <= 420.0  # a full circle, then lost


def test_face_last_seen_near_in_two_pictures_never_turns() -> None:  # §273: confirmed close still blocks
    p = play(FaceSkill(LIM), None, known_bearing=0.0, known_d=0.15, known_pics=2, limit_s=6.0)
    assert p.result == Result.LOST and not p.moved


def test_face_last_seen_far_and_nobody_turns_a_full_circle_then_is_lost() -> None:
    p = play(FaceSkill(LIM), None, known_bearing=70.0, known_d=1.0, limit_s=40.0)
    assert p.result == Result.LOST and p.moved
    turned = sum(abs(c.w_dps) * LIM.dt_s for c in p.cmds)
    assert 330.0 <= turned <= 420.0


# ---- ESCAPE (AI engine LLD §28.24, design-notes §254: back off, turn and run, search back)
def first(p: Play, state: str) -> int:
    return p.states.index(state)


def test_escape_backs_off_at_once_over_unknown_floor() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0)
    assert p.cmds[0].v_cms == -LIM.v_min_cms and p.cmds[0].w_dps == 0  # the very first tick, no floor check
    i = first(p, "run")
    assert -BACK_OFF_M - 0.04 <= p.at[i][0] <= -BACK_OFF_M + 0.01  # backed 30 cm by the odometry


def test_escape_near_still_backs_off() -> None:  # owner §254: S11 relaxed for ESCAPE
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.20, 0.0), limit_s=40.0)
    assert p.cmds[0].v_cms < 0 and "run" in p.states


def test_escape_wall_ends_the_back_off() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0, wall_behind_x=-0.10)
    i = first(p, "run")
    backing = [c for c in p.cmds[:i] if c.v_cms < 0]
    assert len(backing) <= 12  # the wall at ~0.55 s, then 0.5 s of no progress - not until a stall (~2-3 s)
    assert p.at[i][0] == pytest.approx(-0.10, abs=0.01)


def test_escape_spin_is_not_a_wall() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0)
    assert max(abs(heading_deg(a)) for a in p.at) > 150.0  # turned its back
    assert any(c.v_cms > 0 for c in p.cmds)  # and ran


def test_escape_runs_straight_away_when_open() -> None:
    person = at_bearing(0.6, 0.0)
    p = play(EscapeSkill(LIM, 0.80), person, limit_s=40.0)
    j = first(p, "search")
    end = p.at[j]
    assert end[0] < -0.30 - 0.55  # back-off plus most of the 80 cm, away
    assert abs(end[1]) < 0.25  # straight away, not aside
    assert math.dist(end[:2], person) > 1.3
    i = first(p, "run")
    assert min(p.gaps[i:j]) >= p.gaps[i] - 0.05  # never towards them on the run
    assert_forward_only_behind(p, person)


def test_escape_run_takes_the_next_open_direction() -> None:
    wall = [(-0.9, y / 100) for y in range(-200, 201, 4)]  # a known wall behind
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0, seen_marks=wall)
    esc_spot = p.at[first(p, "search")]
    assert esc_spot[0] > -0.9  # never through it


def test_escape_runs_sideways_when_behind_is_blocked(monkeypatch: pytest.MonkeyPatch) -> None:  # owner §261
    class NoWayBack:
        """Routes everywhere but straight back (beyond x -0.7: behind the tank backed off from 0)."""

        def __init__(self, lim: Limits) -> None:
            pass

        def route(
            self, cost: object, start: tuple[float, float], goal: tuple[float, float]
        ) -> list[XY] | None:
            return None if goal[0] < -0.7 and abs(goal[1]) < 0.5 else [start, goal]

    monkeypatch.setattr(game_skills, "RoutePlanner", NoWayBack)
    skill = EscapeSkill(LIM, 0.80)
    play(skill, at_bearing(0.6, 0.0), limit_s=8.0)
    first_try = next(iter(skill._tried))  # pyright: ignore[reportPrivateUsage]
    assert first_try == (0.80, 80.0)  # 80 cm sideways (left first) before any shorter run straight back


def test_escape_no_stand_between_back_and_run() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0)
    i = first(p, "turn")
    moving = [c.v_cms != 0 or c.w_dps != 0 for c in p.cmds[i : i + 3]]
    assert any(moving) and p.cmds[i - 1].v_cms < 0  # backing straight into the turn, no look, no stand
    # the turn ends within 10 deg and stops there one tick (the spin's end), then the run
    stands = [
        k for k in range(i + 1, first(p, "search") - 1) if p.cmds[k].v_cms == 0 and p.cmds[k].w_dps == 0
    ]
    assert len(stands) <= 2, stands


def test_escape_camera_looks_ahead_on_the_run() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0)
    run = [pan for pan, st in zip(p.pans, p.states, strict=True) if st == "run"]
    assert run and all(pan == 0.0 for pan in run[1:])


def test_escape_run_max_counts_forward_only() -> None:
    p = play(EscapeSkill(LIM, 1.00), at_bearing(0.6, 0.0), limit_s=40.0)
    i, j = first(p, "turn"), first(p, "search")
    fwd0 = next(k for k in range(i, j) if p.cmds[k].v_cms > 0)
    assert any(p.cmds[k].w_dps != 0 and p.cmds[k].v_cms == 0 for k in range(i, fwd0))  # spun first
    assert (j - fwd0) * LIM.dt_s == pytest.approx(RUN_MAX_S, abs=0.25)  # 100 cm needs ~4 s: cut at 2.8 s


def test_escape_search_done_when_seen() -> None:
    person = at_bearing(0.6, 0.0)
    p = play(EscapeSkill(LIM, 0.80), person, limit_s=40.0)
    assert p.result == Result.DONE, p.result
    assert abs(front_gap(p.at[-1], person)[1]) <= 41.0  # facing them again (in view)


def test_escape_search_lost() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=90.0, hide_from_s=T0_S + 1.0)
    assert p.result == Result.LOST and "search" in p.states


def test_escape_held_search_turn_ends_lost() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=60.0, hold_spins_after_run=True)
    assert p.result == Result.LOST
    j = first(p, "search")
    assert (len(p.cmds) - j) * LIM.dt_s < 3.0  # gave up, did not wait for ever


def test_escape_no_open_way_is_no_way() -> None:
    ring = [  # known things behind and both sides: the only way round goes towards them (S4)
        (-0.3 + 0.40 * math.cos(math.radians(a)), 0.40 * math.sin(math.radians(a))) for a in range(70, 291, 2)
    ]
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0, seen_marks=ring)
    assert p.result == Result.NO_WAY
    assert not any(c.v_cms > 0 for c in p.cmds)  # never ran


def test_escape_unseen_never_starts() -> None:  # it must know where they are to run away
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 150.0))
    assert p.result == Result.NO_WAY and not p.moved
    q = play(EscapeSkill(LIM, 0.80), None)
    assert q.result == Result.NO_WAY and not q.moved


# ---- FOLLOW
def test_follow_from_2_m_stops_by_the_follow_distance() -> None:
    person = (2.0 + FRONT_M, 0.0)
    p = play(FollowSkill(LIM, 20.0, 1.0), person, limit_s=25.0)
    assert p.result == Result.DONE
    assert min(p.gaps) >= FOLLOW_MIN_M
    assert p.gaps[-1] <= 1.0 + POINT_DONE_M  # stopped near the follow distance (setxy's tolerance)
    assert p.goals and min(p.goals) >= 1.0 - 1e-6  # the goal is the follow distance short of them
    assert max(c.v_cms for c in p.cmds) <= GAME_V_CAP_CMS + 1e-9
    assert p.cmds[-1].v_cms == 0


def test_follow_never_nearer_than_50_cm_whatever_the_setting() -> None:
    person = (1.5 + FRONT_M, 0.3)
    p = play(FollowSkill(LIM, 20.0, 0.3), person, limit_s=25.0)
    assert p.result == Result.DONE
    assert min(p.gaps) >= FOLLOW_MIN_M - 0.02
    assert p.goals and min(p.goals) >= FOLLOW_MIN_M - 1e-6  # never a goal inside 50 cm
    assert max(c.v_cms for c in p.cmds) <= GAME_V_CAP_CMS + 1e-9


def test_follow_keeps_driving_after_a_crawler_moving_away() -> None:
    """§247: a new route each 15 cm the person moves must not stand 1 s first (the floor run's stop-go)."""
    p = play(FollowSkill(LIM, 8.0, 0.5), (1.5 + FRONT_M, 0.0), limit_s=9.0, walk=(0.12, 0.0))
    first = next(i for i, c in enumerate(p.cmds) if c.v_cms > 0)
    cmds = enumerate(p.cmds[first:], first)
    stood = [i for i, c in cmds if c.v_cms == 0 and c.w_dps == 0 and p.gaps[i] > 0.9]
    assert first * LIM.dt_s <= 0.3  # starts at once: the map is already running
    assert stood == []


def test_follow_up_close_and_aside_holds_with_the_camera_on_them() -> None:  # design-notes §250 (owner "1")
    """The floor run stopped and spun whenever FOLLOW's spot was close and a little aside (inside the tightest
    circle); now the tank holds and the camera turns."""
    person = (0.75 + FRONT_M, 0.30)  # ~20 deg left: the spot soon inside the tightest circle
    skill = FollowSkill(LIM, 3.0, 0.3)
    p = play(skill, person, limit_s=4.0)
    assert not any(c.v_cms == 0 and c.w_dps != 0 for c in p.cmds)  # never a turn on the spot
    assert p.cmds[-1] == Command(0.0, 0.0) and p.cams and p.cams[-1][0] < -15.0  # holds, the camera on them


def test_follow_turns_on_the_spot_only_beyond_the_cameras_reach() -> None:
    """A crawler going aside: the tank holds while the camera reaches them, then curves after them; a turn on
    the spot only beyond 60 deg."""
    start, walk = (0.9 + FRONT_M, 0.0), (0.0, 0.15)
    p = play(FollowSkill(LIM, 9.0, 0.3), start, limit_s=10.0, walk=walk)
    for i, (c, at) in enumerate(zip(p.cmds, p.at, strict=True)):
        if c.v_cms == 0 and abs(c.w_dps) >= LIM.spin_dps:
            px, py = start[0] + walk[0] * LIM.dt_s * i, start[1] + walk[1] * LIM.dt_s * i
            b = math.degrees(math.remainder(math.atan2(py - at[1], px - at[0]) - at[2], math.tau))
            assert abs(b) > 50.0, (i, b)
    assert max(p.gaps) < 1.0  # it went after them (the floor run's watch-only bug kept 1.1 m and growing)


@pytest.mark.parametrize("side", [1.0, -1.0])
def test_follow_aside_and_a_little_beyond_curves_in_without_spinning(
    side: float,
) -> None:  # design-notes §252
    """1.5 m away and 35 deg aside: the spot is ~0.45 m off, inside the route's slow last stretch, where the
    slow speed cannot curve; FOLLOW must not take it (the floor run stood 37 s with the camera on them)."""
    p = play(FollowSkill(LIM, 6.0, 1.0), at_bearing(1.5, side * 35.0), limit_s=6.0)
    assert not any(c.v_cms == 0 and c.w_dps != 0 for c in p.cmds)  # never a spin (§250)
    assert p.gaps[-1] < 1.25  # it came to about the follow distance


def test_follow_unseen_is_lost() -> None:
    p = play(FollowSkill(LIM, 20.0, 1.0), (2.0, 0.0), hide_from_s=T0_S + 1.0, limit_s=10.0)
    assert p.result == Result.LOST


def test_follow_seconds_end_done() -> None:
    p = play(FollowSkill(LIM, 2.0, 1.0), (0.9 + FRONT_M, 0.0), limit_s=5.0)  # already near: waits facing
    assert p.result == Result.DONE and not p.moved
    assert len(p.cmds) == pytest.approx(21, abs=1)


def test_escape_never_starts_on_an_old_estimate() -> None:  # final review M1: a frozen camera
    skill = EscapeSkill(LIM, 0.80)
    room = RoomMap()
    pose = Pose(2_000_000, 0.0, 0.0, 0.0, 0.0, 0.0)
    old = PersonEst(True, 0.6, 0.0, 0, 0.9, 1_000_000)  # 1 s old, still "seen"
    inp = make_input(
        at=(0.0, 0.0, 0.0), snap=room.snapshot(2_000_000, pose, False, True), map_ok=True, person=old
    )
    out = skill.tick(T0_S, inp)
    assert out.result is None and out.cmd == STOP  # §267 (owner): no move while it waits for a sighting
    ticks = 0
    while out.result is None and ticks < 40:
        ticks += 1
        out = skill.tick(T0_S + ticks * LIM.dt_s, inp)
        assert out.cmd == STOP
    assert out.result == Result.NO_WAY and ticks * LIM.dt_s >= START_WAIT_S - 1e-9


def test_escape_waits_for_a_flickering_sighting() -> None:  # design-notes §266-§267: one missed picture
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.25, 0.0), limit_s=5.0, hide_until_s=T0_S + 0.3)
    waited = round(0.3 / LIM.dt_s)
    assert all(c == STOP for c in p.cmds[:waited])
    assert p.result != Result.NO_WAY and "back" in p.states


def test_escape_search_looks_round_for_someone_who_moved() -> None:  # final review I1
    """Not at the last spot after the run: the search's FACE sweeps the camera (and steps) before lost - the
    run's unseen time must not make it lost on arrival."""
    # hidden during the back-off, so the last sighting is straight ahead (§263: the back-off is quicker now -
    # hidden at 2 s fell in the turn, and FACE rightly looks to that side first, not round)
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=90.0, hide_from_s=T0_S + 1.0)
    assert p.result == Result.LOST
    j = first(p, "search")
    assert any(abs(pan) >= FACE_LOOK_PAN_DEG - 1.0 for pan in p.pans[j:])  # the camera looked round


def test_escape_run_turns_on_the_spot_for_a_spot_well_aside() -> None:  # final review M2
    """A run spot 75 deg off (away +-90 after facing them): a turn on the spot, never a forward curve whose
    first metres head towards them (S4)."""
    from conqueror_ai.domain.drive.game_skills import RUN_SPIN_FROM_DEG
    from conqueror_ai.domain.drive.planner import Planner

    planner = Planner(LIM, spin_from_deg=RUN_SPIN_FROM_DEG, blind_spin=True)
    target = (0.8 * math.cos(math.radians(75)), 0.8 * math.sin(math.radians(75)))
    assert all(c.v_cms == 0 for c in planner.fan((0.0, 0.0, 0.0), target))


def test_the_wall_rule_waits_for_a_slow_start() -> None:  # final review M1: the real tank starts late
    w = Progress()
    t, x = 0.0, 0.0
    while t < 0.45:  # commanded, not moving yet (the bridge, the Uno's start, the pose's delay)
        w.note(t, (x, 0.0, 0.0), True)
        t += 0.1
    while t < 0.95:
        x -= 0.018
        w.note(t, (x, 0.0, 0.0), True)
        assert not w.stuck(t), t
        t += 0.1
    while t < 2.0:  # against a wall: stuck after 0.5 s
        w.note(t, (x, 0.0, 0.0), True)
        t += 0.1
    assert w.stuck(t - 0.1)


# ---- LLD §28.25 (owner, design-notes §257): watch until near, runs that must move, shorter, seen floor first


def test_escape_watches_until_near() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(1.5, 0.0), limit_s=12.0, walk=(-0.25, 0.0))
    i = next(k for k, c in enumerate(p.cmds) if c.v_cms < 0)
    assert "watch" in p.states[:i]
    assert all(c.v_cms == 0 for c in p.cmds[:i])  # no back-off while they are far
    assert ESCAPE_FROM_M - 0.10 <= p.gaps[i] <= ESCAPE_FROM_M + 0.01  # it starts as they come within 80 cm


def test_escape_watch_turns_to_face() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(1.5, 30.0), limit_s=6.0, edge_clip=True, walk=(0.0, 0.1))
    assert p.result is None and set(p.states) <= {"watch"}
    assert not any(c.v_cms != 0 for c in p.cmds)  # it only turns
    assert any(c.w_dps != 0 for c in p.cmds)


def test_escape_watch_lost_is_lost() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(1.5, 0.0), limit_s=30.0, hide_from_s=T0_S + 0.5)
    assert p.result == Result.LOST
    assert not any(c.v_cms != 0 for c in p.cmds)


def test_escape_tries_a_shorter_run() -> None:
    ring = [  # known things 85 cm round the back-off spot, behind and both sides: no 80 cm run has a route
        (-0.3 + 0.85 * math.cos(math.radians(a)), 0.85 * math.sin(math.radians(a))) for a in range(60, 301, 2)
    ]
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0, seen_marks=ring)
    assert p.result != Result.NO_WAY, p.result
    i, j = first(p, "run"), first(p, "search")
    assert any(c.v_cms > 0 for c in p.cmds[i:j])  # ran
    assert max(math.dist(a[:2], p.at[i][:2]) for a in p.at[i:j]) < 0.65  # a shorter run


class _Still:
    """A run's route skill that never drives (the floor run's round 5); `moves` it sends first."""

    def __init__(self, state: str, moves: list[Command] | None = None) -> None:
        self.phase = state
        self.moves = list(moves or [])

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        return SkillOut(self.moves.pop(0) if self.moves else STOP, None)


class _RanThenRecovers:
    """A run's route skill that drives away, then goes to its stuck recovery and backs (final review C1)."""

    def __init__(self, fwd_ticks: int) -> None:
        self.phase, self.fwd_ticks = "drive", fwd_ticks

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if self.fwd_ticks > 0:
            self.fwd_ticks -= 1
            return SkillOut(Command(20.0, 0.0), None)
        self.phase = "recover"
        return SkillOut(Command(-18.0, 0.0), None)


def _roams(
    monkeypatch: pytest.MonkeyPatch, still: int, state: str = "drive", moves: list[Command] | None = None
) -> list[tuple[str, object]]:
    """The first `still` run tries stand still (after `moves`); later ones are real. Returns every try."""
    made: list[tuple[str, object]] = []

    def make(*a: object, **k: object) -> object:
        real = len(made) >= still
        r: object = RouteFollower(*a, **k) if real else _Still(state, moves)  # type: ignore[arg-type]
        made.append(("still" if isinstance(r, _Still) else "real", r))
        return r

    monkeypatch.setattr(game_skills, "RouteFollower", make)
    return made


def test_escape_drops_a_run_that_never_drives(monkeypatch: pytest.MonkeyPatch) -> None:
    made = _roams(monkeypatch, still=1)
    skill = EscapeSkill(LIM, 0.80)
    p = play(skill, at_bearing(0.6, 0.0), limit_s=40.0)
    assert [m for m, _ in made][:2] == ["still", "real"]
    i = first(p, "run")
    fwd = next(k for k in range(i, len(p.cmds)) if p.cmds[k].v_cms > 0)
    assert fwd > i and (fwd - i) * LIM.dt_s >= RUN_START_S - 0.05  # waited ~1 s, then the next try drove
    assert p.result == Result.DONE


def test_escape_drops_a_run_in_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    made = _roams(monkeypatch, still=1, state="recover")
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0)
    assert [m for m, _ in made][:2] == ["still", "real"]
    i = first(p, "run")
    assert any(c.w_dps != 0 or c.v_cms != 0 for c in p.cmds[i : i + 3])  # the next try at once, no 1 s wait
    assert p.result == Result.DONE


def test_escape_three_tries_then_no_way(monkeypatch: pytest.MonkeyPatch) -> None:
    made = _roams(monkeypatch, still=99)
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0)
    assert len(made) == RUN_TRIES
    assert p.result == Result.NO_WAY
    assert not any(c.v_cms > 0 for c in p.cmds)


def test_escape_near_but_aside_watches_first() -> None:  # final review I1: never back towards them (S4)
    skill = EscapeSkill(LIM, 0.80)
    room = RoomMap()
    pose = Pose(2_000_000, 0.0, 0.0, 0.0, 0.0, 0.0)
    snap = room.snapshot(2_000_000, pose, False, True)
    far = PersonEst(True, 1.5, 0.0, 0, 0.9, 2_000_000)
    skill.tick(T0_S, make_input(at=(0.0, 0.0, 0.0), snap=snap, map_ok=True, person=far))
    assert skill.state == "watch"
    aside = PersonEst(True, 0.6, 95.0, 0, 0.9, 2_000_000)  # found by the sweep, beside-behind
    out = skill.tick(T0_S + 0.1, make_input(at=(0.0, 0.0, 0.0), snap=snap, map_ok=True, person=aside))
    assert skill.state == "watch" and out.cmd.v_cms == 0


def test_escape_old_near_sighting_does_not_start_the_back_off() -> None:
    skill = EscapeSkill(LIM, 0.80)
    room = RoomMap()
    pose = Pose(2_000_000, 0.0, 0.0, 0.0, 0.0, 0.0)
    far = PersonEst(True, 1.5, 0.0, 0, 0.9, 2_000_000)
    snap = room.snapshot(2_000_000, pose, False, True)
    skill.tick(T0_S, make_input(at=(0.0, 0.0, 0.0), snap=snap, map_ok=True, person=far))
    old_near = PersonEst(True, 0.5, 0.0, 0, 0.9, 2_050_000)
    late = room.snapshot(2_500_000, pose, False, True)  # 0.45 s after that picture
    out = skill.tick(T0_S + 0.1, make_input(at=(0.0, 0.0, 0.0), snap=late, map_ok=True, person=old_near))
    assert skill.state == "watch" and out.cmd.v_cms == 0


def test_escape_watch_turn_held_ends_lost() -> None:  # final review m3: the wall rule while watching
    p = play(EscapeSkill(LIM, 0.80), at_bearing(1.5, 38.0), limit_s=20.0, hold_spins=True)
    assert p.result == Result.LOST and set(p.states) <= {"watch", "failed"}
    assert len(p.cmds) * LIM.dt_s < 3.0  # gave up, did not spin against the hold for ever


def test_escape_drops_a_run_that_only_spins(monkeypatch: pytest.MonkeyPatch) -> None:  # final review m4
    spin = [Command(0.0, LIM.spin_dps)] * 200
    made = _roams(monkeypatch, still=1, moves=spin)
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=60.0)
    assert [m for m, _ in made][:2] == ["still", "real"]
    i = first(p, "run")
    second = next(k for k in range(i, len(p.cmds)) if p.cmds[k].v_cms > 0)
    assert (second - i) * LIM.dt_s <= RUN_TURN_MAX_S + 4.0  # dropped at RUN_TURN_MAX_S, then the real try


def test_escape_run_max_counts_over_tries(monkeypatch: pytest.MonkeyPatch) -> None:  # §259: forward time
    nudge = [Command(LIM.v_min_cms, 0.0)] * 2  # a forward nudge, then it stands: dropped 1 s later
    made = _roams(monkeypatch, still=1, moves=nudge)
    p = play(EscapeSkill(LIM, 1.00), at_bearing(0.6, 0.0), limit_s=40.0)
    assert [m for m, _ in made][:2] == ["still", "real"]
    i, j = first(p, "run"), first(p, "search")
    fwd0 = next(k for k in range(i, j) if p.cmds[k].v_cms > 0)
    fwd1 = next(k for k in range(fwd0 + len(nudge), j) if p.cmds[k].v_cms > 0)  # the second try's
    nudged = len(nudge) * LIM.dt_s
    assert (j - fwd1) * LIM.dt_s == pytest.approx(RUN_MAX_S - nudged, abs=0.25)  # forward time summed (§259)


# ---- owner §261: ESCAPE turns its back itself; forward only with the person behind


def off_heading_deg(at: XYTh, person: tuple[float, float]) -> float:
    """The person's place off the tank's heading, from its centre (deg, 0-180)."""
    b = math.degrees(math.atan2(person[1] - at[1], person[0] - at[0]) - at[2])
    return abs((b + 180.0) % 360.0 - 180.0)


def assert_forward_only_behind(p: Play, person: tuple[float, float]) -> None:
    for at, c, st in zip(p.at, p.cmds, p.states, strict=True):
        if st == "run" and c.v_cms > 0:
            assert off_heading_deg(at, person) >= 90.0 - 1e-6, (at, c)


def test_escape_turns_its_back_itself() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0)
    i, k = first(p, "turn"), first(p, "run")
    assert i < k and all(c.v_cms == 0 for c in p.cmds[i:k])  # spins only
    assert abs(heading_deg(p.at[k])) >= 180.0 - 12.0  # the run starts facing straight away


def test_escape_never_drives_forward_with_the_person_ahead(monkeypatch: pytest.MonkeyPatch) -> None:
    back = [Command(0.0, LIM.spin_dps)] * 30 + [Command(20.0, 0.0)] * 30  # turns to face them, then drives
    made = _roams(monkeypatch, still=1, moves=back)
    person = at_bearing(0.6, 0.0)
    p = play(EscapeSkill(LIM, 0.80), person, limit_s=40.0)
    assert len(made) >= 2  # that try was dropped
    assert_forward_only_behind(p, person)


# ---- a quicker game (design-notes §263, LLD §28.26)
def test_game_limits_are_quicker() -> None:
    g = game_limits(Limits())
    assert (g.v_cap_cms, g.v_cruise_cms, g.dv_cms_per_s, g.back_cms) == (30.0, 30.0, 25.0, 30.0)
    assert (GAME_V_CAP_CMS, GAME_RAMP_CMS2) == (30.0, 25.0)
    careful = game_limits(replace(Limits(), v_cap_cms=20.0, v_cruise_cms=20.0, dv_cms_per_s=8.0))
    assert (careful.v_cap_cms, careful.v_cruise_cms, careful.dv_cms_per_s, careful.back_cms) == (
        20.0,
        20.0,
        8.0,
        20.0,
    )


def test_game_limits_keep_a_careful_files_backing() -> None:  # G4 final review m3: the file only more careful
    g = game_limits(replace(Limits(), back_cms=15.0))
    assert g.back_cms == 15.0


def test_escape_backs_off_at_the_cap() -> None:
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0)
    backs = [c.v_cms for c in p.cmds[: first(p, "run")] if c.v_cms < 0]
    assert backs[0] == -LIM.v_min_cms and min(backs) == pytest.approx(-GAME_V_CAP_CMS)


def test_follow_brakes_only_in_the_last_30_cm() -> None:
    planner = getattr(FollowSkill(LIM, 20.0, 1.0), "_planner")  # noqa: B009
    assert planner.lim.top_speed(0.35) == GAME_V_CAP_CMS  # full speed until 30 cm before the spot (was 0.80)
    assert planner.lim.top_speed(0.25) == LIM.v_min_cms
    p = play(FollowSkill(LIM, 20.0, 1.0), (2.0 + FRONT_M, 0.0), limit_s=25.0)
    assert max(c.v_cms for c in p.cmds) == pytest.approx(GAME_V_CAP_CMS)  # and the sim reaches the cap


def test_escape_runs_at_the_cap_over_unknown_floor_and_untrusted_seeing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made: list[dict[str, object]] = []

    class Seen(RouteFollower):
        def __init__(self, *a: object, **k: object) -> None:
            made.append(dict(k))
            super().__init__(*a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(game_skills, "RouteFollower", Seen)
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0)
    assert max(c.v_cms for c, s in zip(p.cmds, p.states, strict=True) if s == "run") == pytest.approx(
        GAME_V_CAP_CMS
    )
    assert made and all(k.get("slow_untrusted") is False for k in made)


def test_escape_run_never_backs_in_its_route_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Final review C1: once the run has counted, its route skill's recovery would back towards the unseen
    person (S4) - the run ends to the search instead, and never passes a backward move."""
    tries: list[_RanThenRecovers] = []

    def make(*a: object, **k: object) -> _RanThenRecovers:
        tries.append(_RanThenRecovers(fwd_ticks=round(1.0 / LIM.dt_s)))
        return tries[-1]

    monkeypatch.setattr(game_skills, "RouteFollower", make)
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=20.0)
    run = [k for k, st in enumerate(p.states) if st == "run"]
    assert run and any(p.cmds[k].v_cms > 0 for k in run)  # it ran
    assert all(p.cmds[k].v_cms >= 0 for k in run)  # never backed in the run
    assert "search" in p.states[run[-1] :]


# ---- the 2026-12-14 review (docs/reviews/2026-12-14-solid-efficiency-review.md B1-B3)
def test_follow_replan_keeps_its_speed() -> None:
    """B1: a replan (the person walked on) does not start the route from STOP - no drop beyond the ramp."""
    person = (1.6 + FRONT_M, 0.0)
    p = play(FollowSkill(LIM, 12.0, 1.0), person, limit_s=14.0, walk=(0.25, 0.0))
    step = game_skills.GAME_RAMP_CMS2 * LIM.dt_s
    drops = [
        a.v_cms - b.v_cms
        for (a, b, sa, sb) in zip(p.cmds, p.cmds[1:], p.states, p.states[1:], strict=False)
        if sa == sb == "follow" and a.v_cms > 0 and b.v_cms > 0
    ]
    assert drops and max(drops) <= step + 1e-6


def test_game_ramp_uses_the_time_between_ticks() -> None:
    """B2: ticks 50 ms apart ramp half as much per tick as 100 ms apart (25 cm/s per s, owner §263)."""
    b = game_skills._Base(LIM)  # pyright: ignore[reportPrivateUsage]
    want = Command(30.0, 0.0)
    for i, t in enumerate((0.0, 0.05, 0.10)):
        b._clock(t, make_input(at=None, snap=None, map_ok=True))  # pyright: ignore[reportPrivateUsage]
        v0 = b.cmd.v_cms
        b._out(want)  # pyright: ignore[reportPrivateUsage]
        if i > 0:
            assert b.cmd.v_cms - v0 <= game_skills.GAME_RAMP_CMS2 * 0.05 + 1e-6


def test_follow_route_keeps_the_play_area() -> None:
    """B3: FOLLOW's route drives on the run's cost map with its play area (LLD §28.3)."""
    area = (0.0, 0.0, 1.5)
    f = FollowSkill(LIM, 10.0, 0.5)
    seen = PersonEst(True, 1.2, 0.0, 0, 0.5, 0)
    from tests.test_drive_roam import open_snap

    for k in range(3):
        inp = make_input(at=(0.0, 0.0, 0.0), snap=open_snap(), map_ok=True, area=area, person=seen)
        f.tick(T0_S + 0.1 * k, inp)
    route = f._route  # pyright: ignore[reportPrivateUsage]
    assert route is not None and route.area == area


# ---- ESCAPE's pass round the person (Plan G5, AI engine LLD §33)


def costs_with(box_pts: list[tuple[float, float]] | None = None, at: XYTh = (0.0, 0.0, 0.0)) -> CostMaps:
    """A cost map seen from `at`: open floor round the tank, and high marks where given."""
    room = RoomMap()
    t_us = round(T0_S * 1e6)
    floor = [(x / 10, y / 10) for x in range(-15, 16) for y in range(-15, 16)]
    room.update_picture(marks(floor=floor, high=box_pts or []), t_us, at[:2])
    snap = room.snapshot(t_us, Pose(t_us, at[0], at[1], at[2], 0.0, 0.0), False, True)
    return CostMaps(snap, None, None)


def phi_of(plan: PassPlan, at: XYTh) -> float:
    return math.atan2(at[1] - plan.centre[1], at[0] - plan.centre[0])


def open_beyond(deg: float, centre: XY) -> Callable[[XYTh], bool]:
    """A run opens from any exit at least `deg` round the circle (either side) from the start at angle pi."""

    def run_open(pose: XYTh) -> bool:
        phi = math.degrees(math.atan2(pose[1] - centre[1], pose[0] - centre[0]))
        return abs(_wrap(phi - 180.0)) >= deg - 1e-6

    return run_open


def box_pts(cx: float, cy: float, half: float = 0.08) -> list[tuple[float, float]]:
    return [
        (cx + dx / 100, cy + dy / 100)
        for dx in range(-8, 9, 2)
        for dy in range(-8, 9, 2)
        if abs(dx) <= half * 100
    ]


def test_pass_plan_radius_keeps_50_cm_from_the_spot() -> None:
    p = pass_plan(LIM, (0.0, 0.0, 0.0), (0.6, 0.0), None, costs_with(), open_beyond(45, (0.6, 0.0)))
    assert p is not None
    assert p.r - LIM.body_half_w_m >= PASS_M - 1e-9
    assert p.r == pytest.approx(max(0.6, PASS_M + LIM.body_half_w_m))


def test_pass_plan_radius_grows_with_speed() -> None:
    p = pass_plan(LIM, (0.0, 0.0, 0.0), (0.6, 0.0), (0.0, 0.1), costs_with(), open_beyond(45, (0.6, 0.0)))
    assert p is not None and p.r == pytest.approx(PASS_M + LIM.body_half_w_m + 0.1 * REACT_S)


def test_pass_plan_too_fast_is_none() -> None:
    c = (0.7, 0.0)
    assert pass_plan(LIM, (0.0, 0.0, 0.0), c, (0.0, 0.25), costs_with(), open_beyond(45, c)) is None


def test_pass_plan_too_wide_is_none() -> None:
    c = (1.6, 0.0)
    assert pass_plan(LIM, (0.0, 0.0, 0.0), c, None, costs_with(), open_beyond(45, c)) is None


def test_pass_plan_counter_clockwise_first() -> None:
    c = (0.7, 0.0)
    p = pass_plan(LIM, (0.0, 0.0, 0.0), c, None, costs_with(), open_beyond(45, c))
    assert p is not None and p.side == 1 and p.arc_deg == pytest.approx(60.0)  # the first open, plus a step
    assert (
        p.exit[1] < 0.0
    )  # counter-clockwise round the person from their west: the tank goes south (its right)
    assert phi_of(p, p.exit) == pytest.approx(math.radians(-120.0), abs=1e-6)
    away = math.atan2(p.exit[1] - c[1], p.exit[0] - c[0])
    assert _wrap(math.degrees(p.exit[2] - away)) == pytest.approx(0.0, abs=1e-6)  # the exit faces away


def test_pass_plan_goes_the_other_way_when_one_side_is_blocked() -> None:
    c = (0.7, 0.0)
    blocked = box_pts(0.7 - 0.7 * math.cos(math.radians(25)), -0.7 * math.sin(math.radians(25)))
    p = pass_plan(LIM, (0.0, 0.0, 0.0), c, None, costs_with(blocked), open_beyond(45, c))
    assert p is not None and p.side == -1 and p.exit[1] > 0.0


def test_pass_plan_never_crosses_a_known_box() -> None:
    c = (0.7, 0.0)
    both = box_pts(0.7 - 0.7 * math.cos(math.radians(25)), -0.7 * math.sin(math.radians(25))) + box_pts(
        0.7 - 0.7 * math.cos(math.radians(25)), 0.7 * math.sin(math.radians(25))
    )
    assert pass_plan(LIM, (0.0, 0.0, 0.0), c, None, costs_with(both), open_beyond(45, c)) is None


def test_pass_plan_exit_is_the_first_open_point() -> None:
    c = (0.7, 0.0)
    p = pass_plan(LIM, (0.0, 0.0, 0.0), c, None, costs_with(), open_beyond(90, c))
    assert p is not None and p.arc_deg == pytest.approx(105.0)


def test_pass_plan_no_exit_is_none() -> None:
    c = (0.7, 0.0)
    assert pass_plan(LIM, (0.0, 0.0, 0.0), c, None, costs_with(), lambda pose: False) is None


CORNER = [(-0.6, y / 100) for y in range(-30, 31, 2)]  # a wall behind once it has backed off
AHEAD_06 = at_bearing(0.6, 0.0)


def straight_away_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs straight away only: with the wall behind no run opens from the start, so the pass is what moves
    it (the pass itself does not depend on how many run directions there are)."""
    monkeypatch.setattr(game_skills, "RUN_TURNS_DEG", (0.0,))


def groups(states: list[str]) -> list[str]:
    return [k for k, _ in itertools.groupby(states)]


def test_escape_cornered_goes_round_them(monkeypatch: pytest.MonkeyPatch) -> None:
    straight_away_only(monkeypatch)
    p = play(EscapeSkill(LIM, 0.80), AHEAD_06, limit_s=40.0, seen_marks=CORNER)
    passing = [k for k, st in enumerate(p.states) if st == "pass"]
    assert passing, groups(p.states)
    assert min(p.gaps[k] for k in passing) >= PASS_M - 0.05
    assert p.result == Result.DONE


def test_escape_pass_keeps_them_abeam(monkeypatch: pytest.MonkeyPatch) -> None:
    straight_away_only(monkeypatch)
    p = play(EscapeSkill(LIM, 0.80), AHEAD_06, limit_s=40.0, seen_marks=CORNER)
    fwd = [k for k, st in enumerate(p.states) if st == "pass" and p.cmds[k].v_cms > 0]
    assert fwd
    assert all(60.0 <= abs(front_gap(p.at[k], AHEAD_06)[1]) <= 120.0 for k in fwd)


def test_escape_pass_then_runs_and_searches(monkeypatch: pytest.MonkeyPatch) -> None:
    straight_away_only(monkeypatch)
    g = groups(play(EscapeSkill(LIM, 0.80), AHEAD_06, limit_s=40.0, seen_marks=CORNER).states)
    assert g.index("pass") < g.index("run") < g.index("search")


def test_escape_no_room_to_pass_is_no_way() -> None:
    ring = [
        (-0.3 + 0.40 * math.cos(math.radians(a)), 0.40 * math.sin(math.radians(a))) for a in range(70, 291, 2)
    ]
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0, seen_marks=ring)
    assert p.result == Result.NO_WAY and "pass" not in p.states
    assert not any(c.v_cms > 0 for c in p.cmds)


def test_escape_too_near_to_pass_is_no_way(monkeypatch: pytest.MonkeyPatch) -> None:
    straight_away_only(monkeypatch)
    wall = [(-0.2, y / 100) for y in range(-30, 31, 2)]  # it cannot back off: the person stays 45 cm away
    p = play(
        EscapeSkill(LIM, 0.80), at_bearing(0.45, 0.0), limit_s=20.0, seen_marks=wall, wall_behind_x=-0.02
    )
    assert p.result == Result.NO_WAY and "pass" not in p.states


def test_escape_fast_crawler_no_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    straight_away_only(monkeypatch)
    p = play(EscapeSkill(LIM, 0.80), AHEAD_06, limit_s=20.0, seen_marks=CORNER, walk=(0.0, 0.03 * 10))
    assert "pass" not in p.states


def test_escape_pass_happens_once(monkeypatch: pytest.MonkeyPatch) -> None:
    straight_away_only(monkeypatch)
    still = play(EscapeSkill(LIM, 0.80), AHEAD_06, limit_s=40.0, seen_marks=CORNER)
    start = next(k for k, st in enumerate(still.states) if st == "pass") * LIM.dt_s
    p = play(
        EscapeSkill(LIM, 0.80), AHEAD_06, limit_s=40.0, seen_marks=CORNER, hide_from_s=T0_S + start + 1.5
    )
    assert groups(p.states).count("pass") == 1


def test_escape_pass_lost_stops_driving(monkeypatch: pytest.MonkeyPatch) -> None:
    straight_away_only(monkeypatch)
    still = play(EscapeSkill(LIM, 0.80), AHEAD_06, limit_s=40.0, seen_marks=CORNER)
    start = next(k for k, st in enumerate(still.states) if st == "pass") * LIM.dt_s
    hide = T0_S + start + 1.0
    p = play(EscapeSkill(LIM, 0.80), AHEAD_06, limit_s=40.0, seen_marks=CORNER, hide_from_s=hide)
    assert p.result in (Result.LOST, Result.NO_WAY)
    late = [k for k in range(len(p.cmds)) if T0_S + k * LIM.dt_s >= hide + LOST_S + 0.3]
    assert not any(p.cmds[k].v_cms > 0 for k in late)


# OrbitSkill's aborts, one at a time (LLD §33.2 step 7)

PLAN = PassPlan((1.0, 0.0), 0.8, 1, 90.0, (1.0, -0.8, -math.pi / 2))
ON_ARC: XYTh = (0.2, 0.0, -math.pi / 2)  # west of the person, heading south: them on the left, abeam


def orbit_tick(
    est: PersonEst, vel: XY | None = None, at: XYTh = ON_ARC, now_s: float = 1.0, ticks: int = 1
) -> SkillOut:
    """`ticks` ticks from the same pose with the same estimate (each a new picture): the aborts that need
    PASS_CONFIRM ticks in a row."""
    o = OrbitSkill(LIM, PLAN, 90.0, None)
    room = RoomMap()
    out = SkillOut(STOP)
    for k in range(ticks):
        t_us = est.t_us + k * 100_000
        snap = room.snapshot(t_us, Pose(t_us, at[0], at[1], at[2], 0.0, 0.0), False, True)
        e = replace(est, t_us=t_us)
        out = o.tick(now_s + 0.1 * k, make_input(at=at, snap=snap, map_ok=True, person=e, person_vel=vel))
        if out.result is not None:
            break
    return out


def gap_est(d: float, b: float) -> PersonEst:
    return PersonEst(True, d, b, 0, 0.9, 1_000_000)


def test_orbit_drives_forward_with_them_abeam() -> None:
    d, b = front_gap(ON_ARC, (1.0, 0.0))
    out = orbit_tick(gap_est(d, b))
    assert out.result is None and out.cmd.v_cms > 0


def test_orbit_aborts_when_they_move_ahead() -> None:
    out = orbit_tick(gap_est(0.7, 30.0))
    assert out.result == Result.NO_WAY and out.detail == "the person moved ahead"


def test_orbit_aborts_when_they_are_too_near() -> None:
    assert orbit_tick(gap_est(PASS_M - PASS_NEAR_SPARE_M - 0.01, 85.0), ticks=2).result is None  # one blip
    out = orbit_tick(gap_est(PASS_M - PASS_NEAR_SPARE_M - 0.01, 85.0), ticks=PASS_CONFIRM)
    assert out.result == Result.NO_WAY


def test_orbit_aborts_when_they_close_in() -> None:
    d, b = front_gap(ON_ARC, (1.0, 0.0))
    out = orbit_tick(gap_est(d, b), vel=(-0.4, 0.0), ticks=PASS_CONFIRM)  # coming at the tank, 40 cm a second
    assert out.result == Result.NO_WAY and out.detail == "the person is closing in"


def test_orbit_done_once_round() -> None:
    o = OrbitSkill(LIM, replace(PLAN, arc_deg=15.0), 90.0, None)
    room = RoomMap()
    c, r = PLAN.centre, PLAN.r
    out = None
    for k, deg in enumerate((180.0, 190.0, 200.0)):
        phi = math.radians(deg)
        at = (c[0] + r * math.cos(phi), c[1] + r * math.sin(phi), phi + math.pi / 2)
        d, b = front_gap(at, c)
        t_us = 1_000_000 + k * 100_000
        snap = room.snapshot(t_us, Pose(t_us, at[0], at[1], at[2], 0.0, 0.0), False, True)
        out = o.tick(
            1.0 + 0.1 * k,
            make_input(at=at, snap=snap, map_ok=True, person=PersonEst(True, d, b, 0, 0.9, t_us)),
        )
    assert out is not None and out.result == Result.DONE


# ---- the orbit driven round a still person (final review C1 / I1 / I2 / I3 / I4, LLD §33.8)


@dataclass
class Orbit:
    result: Result | None = None
    detail: str = ""
    radii: list[float] = field(default_factory=lambda: list[float]())  # the centre's distance to the person
    gaps: list[float] = field(default_factory=lambda: list[float]())  # the body's side to the person
    swept: float = 0.0
    cmds: list[Command] = field(default_factory=lambda: list[Command]())


def drive_orbit(
    plan: PassPlan,
    person: XY,
    limit_s: float = 40.0,
    range_noise_m: float = 0.0,
    vel_noise: float = 0.0,
    seed: int = 0,
    high: list[tuple[float, float]] | None = None,
    walk: XY = (0.0, 0.0),
    walk_after_s: float = 0.0,
    stale: tuple[int, int] | None = None,
) -> Orbit:
    """OrbitSkill on the sim tank, starting on the circle facing along it, the person still at `person`; the
    estimates carry seeded range noise, the velocity seeded noise; `high`: marks on the map."""
    rng = np.random.default_rng(seed)
    phi0 = math.pi  # the tank starts west of the person
    c = plan.centre
    tank = SimTank(
        c[0] + plan.r * math.cos(phi0), c[1] + plan.r * math.sin(phi0), phi0 + plan.side * math.pi / 2
    )
    room = RoomMap()
    t0_us = round(T0_S * 1e6)
    floor = [(x / 10, y / 10) for x in range(-25, 26) for y in range(-25, 26)]
    room.update_picture(marks(floor=floor, high=high or []), t0_us, tank.at[:2])
    o = OrbitSkill(LIM, plan, 90.0, t0_us - 1)
    out = Orbit()
    t = T0_S
    while t < T0_S + limit_s:
        at = tank.at
        t_us = round(t * 1e6)
        walking = t >= T0_S + walk_after_s - 1e-9
        if walking:
            person = (person[0] + walk[0] * LIM.dt_s, person[1] + walk[1] * LIM.dt_s)
        d, b = front_gap(at, person)
        est = PersonEst(True, max(0.0, d + float(rng.normal(0.0, range_noise_m))), b, 0, 0.9, t_us)
        moving = walk if walking else (0.0, 0.0)
        vel = (moving[0] + float(rng.normal(0.0, vel_noise)), moving[1] + float(rng.normal(0.0, vel_noise)))
        snap = room.snapshot(t_us, Pose(t_us, at[0], at[1], at[2], 0.0, 0.0), False, True)
        ok = stale is None or not stale[0] <= len(out.cmds) < stale[1]
        inp = make_input(at=at, snap=snap, map_ok=ok, person=est, person_vel=vel)
        r = o.tick(t, inp)
        out.cmds.append(r.cmd)
        out.radii.append(math.dist(at[:2], person))
        out.gaps.append(math.dist(at[:2], person) - LIM.body_half_w_m)
        if r.result is not None:
            out.result, out.detail = r.result, r.detail
            break
        tank.step(r.cmd, LIM.dt_s)
        t += LIM.dt_s
    out.swept = o._swept  # pyright: ignore[reportPrivateUsage]
    return out


def test_orbit_drives_90_deg_at_the_minimum_radius() -> None:
    r = PASS_M + LIM.body_half_w_m
    o = drive_orbit(PassPlan((1.0, 0.0), r, 1, 90.0, (1.0, -r, -math.pi / 2)), (1.0, 0.0))
    assert o.result == Result.DONE, o.detail
    assert min(o.gaps) >= PASS_M - 0.02
    assert max(abs(x - r) for x in o.radii[5:]) <= 0.03


def test_orbit_drives_150_deg_at_0_9_m() -> None:
    o = drive_orbit(PassPlan((1.0, 0.0), 0.9, -1, 150.0, (0.0, 0.0, 0.0)), (1.0, 0.0))
    assert o.result == Result.DONE, o.detail
    assert max(abs(x - 0.9) for x in o.radii[5:]) <= 0.03


@pytest.mark.parametrize("seed", range(6))
def test_orbit_completes_with_noisy_range_and_velocity(seed: int) -> None:
    r = PASS_M + LIM.body_half_w_m + 0.05
    o = drive_orbit(
        PassPlan((1.0, 0.0), r, 1, 90.0, (1.0, -r, 0.0)),
        (1.0, 0.0),
        range_noise_m=0.03,
        vel_noise=0.05,
        seed=seed,
    )
    assert o.result == Result.DONE, o.detail


def test_orbit_aborts_on_a_box_in_its_way() -> None:
    c, r = (1.0, 0.0), 0.9
    a = math.radians(180.0 + 60.0)  # counter-clockwise from the west: 60 deg round, south-west of the person
    box = box_pts(c[0] + r * math.cos(a), c[1] + r * math.sin(a))
    o = drive_orbit(PassPlan(c, r, 1, 120.0, (0.0, 0.0, 0.0)), c, high=box)
    assert o.result == Result.NO_WAY and o.detail == "no room on the arc"


def test_orbit_waits_for_a_sighting_newer_than_the_turn() -> None:
    o = OrbitSkill(LIM, PLAN, 90.0, 2_000_000)
    room = RoomMap()
    d, b = front_gap(ON_ARC, (1.0, 0.0))
    snap = room.snapshot(2_000_000, Pose(2_000_000, *ON_ARC, 0.0, 0.0), False, True)
    old = PersonEst(True, d, b, 0, 0.9, 2_000_000)  # the sighting from before the turn ended
    out = o.tick(2.0, make_input(at=ON_ARC, snap=snap, map_ok=True, person=old))
    assert out.result is None and out.cmd.v_cms == 0
    new = PersonEst(True, d, b, 0, 0.9, 2_100_000)
    snap2 = room.snapshot(2_100_000, Pose(2_100_000, *ON_ARC, 0.0, 0.0), False, True)
    out = o.tick(2.1, make_input(at=ON_ARC, snap=snap2, map_ok=True, person=new))
    assert out.result is None and out.cmd.v_cms > 0


def test_pass_plan_allows_a_back_off_from_80_cm() -> None:
    c = (1.25, 0.0)  # ~1.25 m from the centre: the 80 cm trigger plus the 30 cm back-off
    assert pass_plan(LIM, (0.0, 0.0, 0.0), c, None, costs_with(), open_beyond(45, c)) is not None


def test_escape_passes_a_long_way_round(monkeypatch: pytest.MonkeyPatch) -> None:
    straight_away_only(monkeypatch)
    long_wall = [(-0.6, y / 100) for y in range(-100, 101, 2)]  # straight away opens only well round them
    p = play(EscapeSkill(LIM, 0.80), AHEAD_06, limit_s=60.0, seen_marks=long_wall)
    passing = [k for k, st in enumerate(p.states) if st == "pass"]
    assert passing
    start, end = p.at[passing[0]], p.at[passing[-1]]
    a0 = math.atan2(start[1] - AHEAD_06[1], start[0] - AHEAD_06[0])
    a1 = math.atan2(end[1] - AHEAD_06[1], end[0] - AHEAD_06[0])
    assert abs(_wrap(math.degrees(a1 - a0))) >= 55.0  # well past the old straight line's ~45
    assert min(p.gaps[k] for k in passing) >= PASS_M - 0.05


def test_pass_plan_exit_without_room_for_the_margin_step_stays() -> None:
    c = (0.7, 0.0)

    def only_45(pose: XYTh) -> bool:
        return abs(_wrap(math.degrees(math.atan2(pose[1], pose[0] - 0.7)) - 180.0)) == pytest.approx(45.0)

    p = pass_plan(LIM, (0.0, 0.0, 0.0), c, None, costs_with(), only_45)
    assert p is not None and p.arc_deg == pytest.approx(45.0)


def test_orbit_aborts_when_they_step_into_the_arc() -> None:
    """The person walks into the tank's way 1 s into a 120 deg pass at 0.9 m: it aborts, never under 40 cm."""
    c, r = (1.0, 0.0), 0.9
    o = drive_orbit(PassPlan(c, r, 1, 120.0, (0.0, 0.0, 0.0)), c, walk=(-0.15, -0.20), walk_after_s=1.0)
    assert o.result == Result.NO_WAY and o.detail in ("the person is closing in", "the person is too near")
    assert min(o.gaps) >= PASS_M - PASS_NEAR_SPARE_M


# ---- a stale map (review 2026-12-25 P1.3, LLD §30.1): stop at once, STALE after 2 s, on again when fresh

STALE_TICKS = round(STALE_GIVE_UP_S / LIM.dt_s)


def _game_run(name: str, stale: tuple[int, int] | None = None) -> tuple[Result | None, list[Command]]:
    """Each game skill in a run that is moving a few ticks in (the same run up to the stale ticks)."""
    if name == "orbit":
        r = PASS_M + LIM.body_half_w_m
        o = drive_orbit(PassPlan((1.0, 0.0), r, 1, 90.0, (1.0, -r, -math.pi / 2)), (1.0, 0.0), stale=stale)
        return o.result, o.cmds
    if name == "face":
        p = play(FaceSkill(LIM), at_bearing(1.0, 60.0), pan=-35.0, stale=stale)
    elif name == "escape":
        p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0, stale=stale)
    else:
        p = play(FollowSkill(LIM, 20.0, 1.0), (2.0 + FRONT_M, 0.0), limit_s=25.0, stale=stale)
    return p.result, p.cmds


def _moving_tick(cmds: list[Command]) -> int:
    """A tick that moves after a tick that moved: a stale map from here must stop a moving tank."""
    return next(k for k in range(1, len(cmds)) if cmds[k] != STOP and cmds[k - 1] != STOP)


@pytest.mark.parametrize("name", ["face", "orbit", "escape", "follow"])
def test_a_game_skill_stops_at_once_on_a_stale_map_and_ends_stale_after_2_s(name: str) -> None:
    _, fresh = _game_run(name)
    k = _moving_tick(fresh)
    result, cmds = _game_run(name, stale=(k, 10_000))
    assert cmds[k] == STOP  # the first stale tick
    assert all(c == STOP for c in cmds[k:])
    assert result == Result.STALE
    assert abs((len(cmds) - 1 - k) - STALE_TICKS) <= 1


@pytest.mark.parametrize("name", ["face", "orbit", "escape", "follow"])
def test_a_game_skill_goes_on_when_the_map_is_fresh_again_within_2_s(name: str) -> None:
    _, fresh = _game_run(name)
    k = _moving_tick(fresh)
    back = k + STALE_TICKS // 2
    result, cmds = _game_run(name, stale=(k, back))
    assert all(c == STOP for c in cmds[k:back])
    assert result != Result.STALE
    assert any(c != STOP for c in cmds[back:])


def _fast_tick(cmds: list[Command], states: list[str], state: str) -> int:
    """The tick at the top forward speed in `state` (after a tick that moved too)."""
    ks = [k for k in range(1, len(cmds)) if states[k] == state and cmds[k - 1] != STOP]
    return max(ks, key=lambda k: cmds[k].v_cms)


@pytest.mark.parametrize("name", ["follow", "escape"])
def test_after_a_stale_map_the_run_starts_again_from_standing(name: str) -> None:
    """The route a game skill drives is stopped too while the map is stale: no jump back to its old speed."""

    def run(stale: tuple[int, int] | None = None) -> Play:
        if name == "follow":
            return play(FollowSkill(LIM, 20.0, 1.0), (2.5 + FRONT_M, 0.0), limit_s=25.0, stale=stale)
        return play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=40.0, stale=stale)

    fresh = run()
    k = _fast_tick(fresh.cmds, fresh.states, "follow" if name == "follow" else "run")
    g = game_limits(LIM)
    step = g.v_min_cms + g.dv_cms_per_s * LIM.dt_s + 1e-6  # from standing: v_min, then one ramp step
    assert fresh.cmds[k].v_cms > step  # the precondition: it was going faster than that
    back = k + 10  # a second stale
    p = run((k, back))
    assert all(c == STOP for c in p.cmds[k:back])
    assert len(p.cmds) > back and abs(p.cmds[back].v_cms) <= step


def test_a_stale_map_while_watching_is_not_unseen_time() -> None:
    """ESCAPE watching (its FACE inside): 1.5 s of stale map, then a fresh tick with no new sighting yet -
    not lost (the person is unseen only while the tank could see)."""
    person = at_bearing(1.5, 0.0)
    fresh = play(EscapeSkill(LIM, 0.80), person, limit_s=3.0)
    k = next(i for i in range(5, len(fresh.states)) if fresh.states[i] == "watch")
    back = k + 15
    p = play(EscapeSkill(LIM, 0.80), person, limit_s=6.0, stale=(k, back), hide_from_s=T0_S + k * LIM.dt_s)
    assert len(p.cmds) > back + 1 or p.result != Result.LOST, (len(p.cmds), back, p.result)


# ---- ESCAPE's pass on walled-in spots (review 2026-12-25 P2.2): ~100 routes with no way, one tick

PEN_C = (0.8, 0.0)


def _walled_in_ring() -> CostMaps:
    """The person in a round space with a tunnel out on the far side, ringed by a pen of open floor: every
    run spot off the arc lands in the pen - open, but walled off from the tank."""
    pts: list[tuple[float, float]] = []
    for a in np.arange(0.0, 360.0, 1.0).tolist():
        t = math.radians(a)
        for rr in (1.1, 1.7):
            x, y = PEN_C[0] + rr * math.cos(t), PEN_C[1] + rr * math.sin(t)
            if not (x > PEN_C[0] and abs(y) < 0.25):  # the tunnel's gaps
                pts.append((x, y))
    for x in np.arange(PEN_C[0] + 1.05, PEN_C[0] + 1.75, 0.02).tolist():
        pts += [(x, 0.25), (x, -0.25)]
    room = RoomMap()
    t_us = round(T0_S * 1e6)
    floor = [(x / 10, y / 10) for x in range(-25, 35) for y in range(-25, 26)]
    room.update_picture(marks(floor=floor, high=pts), t_us, (0.0, 0.0))
    return CostMaps(room.snapshot(t_us, Pose(t_us, 0.0, 0.0, 0.0, 0.0, 0.0), False, True), None, None)


def test_pass_plan_on_walled_in_spots_is_quick() -> None:
    """Measured ~0.7 s (96 routes, most with no way): now well under a second, the same pass."""
    import time

    costs = _walled_in_ring()
    esc = EscapeSkill(LIM, 0.80)
    esc.sight.xy = PEN_C
    inp = make_input(at=(0.0, 0.0, 0.0), snap=costs.snap, map_ok=True)
    costs = inp.costs
    assert costs is not None
    t = time.perf_counter()
    p = pass_plan(LIM, (0.0, 0.0, 0.0), PEN_C, None, costs, lambda q: esc._opens(q, inp))  # pyright: ignore[reportPrivateUsage]
    took = time.perf_counter() - t
    assert p is not None and p.side == 1 and p.arc_deg == 165.0  # through the tunnel, as before the check
    assert took < 0.1, f"{took * 1e3:.0f} ms"


# ---- the timers count only fresh time (LLD §36, design-notes §316 minor): a camera gap is not waiting
GAP_TICKS = 12  # ~1.2 s stale: over LOST_S / START_WAIT_S / RUN_START_S, under STALE_GIVE_UP_S


def _fresh_input(person: PersonEst | None, t_s: float, ok: bool = True) -> SkillInput:
    t_us = round(t_s * 1e6)
    snap = RoomMap().snapshot(t_us, Pose(t_us, 0.0, 0.0, 0.0, 0.0, 0.0), False, True)
    return make_input(at=(0.0, 0.0, 0.0), snap=snap, map_ok=ok, person=person)


def test_escape_start_wait_counts_only_fresh_time() -> None:
    skill = EscapeSkill(LIM, 0.80)
    t = T0_S
    assert skill.tick(t, _fresh_input(None, t)).cmd == STOP  # the start: nobody yet, it waits
    for _ in range(GAP_TICKS):  # a camera gap
        t += LIM.dt_s
        assert skill.tick(t, _fresh_input(None, t, ok=False)).result is None
    t += LIM.dt_s
    out = skill.tick(t, _fresh_input(None, t))  # fresh again, the person's picture not in yet
    assert out.result is None and out.cmd == STOP, out.result
    t += LIM.dt_s
    near = PersonEst(True, 0.4, 0.0, 0, 0.9, round(t * 1e6))
    out = skill.tick(t, _fresh_input(near, t))
    assert out.result is None and skill.state == "back"


class _TurnsAndResumes:
    """A run's route skill that turns; after a stale map it starts again from standing (one STOP), as the
    real route skills do."""

    def __init__(self) -> None:
        self.phase, self.paused = "drive", False

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if not inp.map_ok:
            self.paused = True
            return SkillOut(STOP, None)
        if self.paused:
            self.paused = False
            return SkillOut(STOP, None)
        return SkillOut(Command(0.0, LIM.spin_dps), None)


def test_escape_run_try_interrupted_by_a_stale_gap_is_not_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[_TurnsAndResumes] = []

    def make(*a: object, **k: object) -> _TurnsAndResumes:
        made.append(_TurnsAndResumes())
        return made[-1]

    monkeypatch.setattr(game_skills, "RouteFollower", make)
    i = first(play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=10.0), "run")
    made.clear()
    gap = (i + 3, i + 3 + GAP_TICKS)
    p = play(EscapeSkill(LIM, 0.80), at_bearing(0.6, 0.0), limit_s=(gap[1] + 4) * LIM.dt_s, stale=gap)
    assert first(p, "run") == i and p.result is None
    # the same try after the gap (it stood ~0.1 s of fresh time, not 1.3 s): never the next option's turn
    assert set(p.states[i:]) == {"run"} and len(made) == 1


def test_follow_seconds_count_only_fresh_time() -> None:
    p = play(FollowSkill(LIM, 2.0, 1.0), (0.9 + FRONT_M, 0.0), limit_s=6.0, stale=(5, 5 + GAP_TICKS))
    assert p.result == Result.DONE
    assert len(p.cmds) == pytest.approx(21 + GAP_TICKS, abs=2)  # 2 s of fresh time, the gap on top


def test_face_watch_counts_only_fresh_time() -> None:
    skill = FaceSkill(LIM)
    t = T0_S
    seen = PersonEst(True, 1.0, 0.0, 0, 0.9, round(t * 1e6))
    assert skill.tick(t, _fresh_input(seen, t)).result is None  # facing them: watch FACE_MIN_S
    for _ in range(GAP_TICKS):
        t += LIM.dt_s
        skill.tick(t, _fresh_input(seen, t, ok=False))
    t += LIM.dt_s
    seen = replace(seen, t_us=round(t * 1e6))
    assert skill.tick(t, _fresh_input(seen, t)).result is None  # 0.1 s of fresh watching, not 1.3 s


def test_orbit_waits_lost_s_of_fresh_time_for_its_sighting() -> None:
    r = PASS_M + LIM.body_half_w_m
    t = T0_S
    after = round(10 * T0_S * 1e6)  # every sighting here is from before the turn: not new enough
    o = OrbitSkill(LIM, PassPlan((1.0, 0.0), r, 1, 90.0, (1.0, -r, -math.pi / 2)), 90.0, after)
    old = PersonEst(True, 1.0, 0.0, 0, 0.9, round(T0_S * 1e6))
    assert o.tick(t, _fresh_input(old, t)).result is None
    for _ in range(GAP_TICKS):
        t += LIM.dt_s
        o.tick(t, _fresh_input(old, t, ok=False))
    t += LIM.dt_s
    assert o.tick(t, _fresh_input(old, t)).result is None


def test_a_sweep_look_counts_only_fresh_time() -> None:
    """Deep review 2026-12-25: the sweep's still time (SWEEP_STILL_S) was on real time, so the first fresh
    tick after a stale gap could count a look as done after one picture."""
    skill = FaceSkill(LIM)
    t = T0_S
    skill.clock.tick(t)
    skill.clock.seeing(t, True)
    skill._sweep_look(t, 0.0)  # pyright: ignore[reportPrivateUsage]
    assert not skill._looked(t, True)  # pyright: ignore[reportPrivateUsage]  # still from now
    for _ in range(GAP_TICKS):  # a stale gap longer than SWEEP_STILL_S
        t += LIM.dt_s
        skill.clock.tick(t)
        skill.clock.seeing(t, False)
    t += LIM.dt_s
    skill.clock.tick(t)
    skill.clock.seeing(t, True)
    assert not skill._looked(t, True)  # pyright: ignore[reportPrivateUsage]  # one fresh tick, not the gap


def test_the_game_state_words_are_todays_strings() -> None:
    """Plan K3 Task 2: the logs, decisions.jsonl, the replay and these tests read the state words - typed now,
    the same strings."""
    from conqueror_ai.domain.drive.phases import EscapePhase, FaceState, FollowState, OrbitState

    assert [p.value for p in EscapePhase] == [
        "start", "watch", "back", "turn", "run", "pass", "search", "done", "failed"
    ]  # fmt: skip
    assert [p.value for p in FaceState] == ["start", "look", "watch", "turn", "done", "failed"]
    assert [p.value for p in OrbitState] == ["start", "pass", "done", "failed"]
    assert [p.value for p in FollowState] == ["start", "near", "watch", "follow", "done", "failed"]
