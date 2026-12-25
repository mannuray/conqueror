"""RouteFollower: the drive to a map point taken out of RoamSkill (review S-E1)."""

from __future__ import annotations

import random

import pytest

from conqueror_ai.domain.drive.costmap import CostMap, CostSettings
from conqueror_ai.domain.drive.costmaps import CostMaps
from conqueror_ai.domain.drive.curves import STOP, Command
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.planner import Planner
from conqueror_ai.domain.drive.roam import RoamSkill
from conqueror_ai.domain.drive.route_follower import Phase, RouteFollower
from conqueror_ai.domain.drive.skill import Result, make_input
from tests.test_drive_roam import open_snap

LIM = Limits()


def test_it_drives_to_the_point_and_ends_done() -> None:
    f = RouteFollower(Planner(LIM), (1.0, 0.0), stand_s=0.0)
    snap = open_snap()
    out = f.tick(0.0, make_input(at=(0.0, 0.0, 0.0), snap=snap, map_ok=True))
    assert f.phase == Phase.DRIVE and out.cmd.v_cms > 0 and f.route is not None
    out = f.tick(0.1, make_input(at=(0.9, 0.0, 0.0), snap=snap, map_ok=True))
    assert out.result == Result.DONE and f.phase == Phase.DONE and f.done


def test_setxy_is_a_route_follower_with_a_stand() -> None:
    """RoamSkill "point" (SETXY) drives through its RouteFollower: the same state words."""
    p = Planner(LIM)
    r = RoamSkill(p, "point", follower=RouteFollower(p, (1.0, 0.0)))
    snap = open_snap()
    r.tick(0.0, make_input(at=(0.0, 0.0, 0.0), snap=snap, map_ok=True))
    assert r.state == "start" and r.follower.phase == Phase.START
    r.tick(1.1, make_input(at=(0.0, 0.0, 0.0), snap=snap, map_ok=True))
    assert r.state == "drive" and r.debug()["route"] is not None


def test_retarget_keeps_the_speed_and_the_ways_out() -> None:
    """FOLLOW's replan (review B1): a new point, the speed it had and the same progress watch / recovery."""
    f = RouteFollower(Planner(LIM), (2.0, 0.0), stand_s=0.0, cmd=Command(20.0, 0.0))
    snap = open_snap()
    f.tick(0.0, make_input(at=(0.0, 0.0, 0.0), snap=snap, map_ok=True))
    watch, recovery, moving = f.progress, f.recovery, f.cmd
    assert moving != STOP
    f.retarget((2.0, 0.5), moving)
    assert f.point == (2.0, 0.5) and f.cmd == moving and f.route is None and f.phase == Phase.START
    assert f.progress is watch and f.recovery is recovery
    out = f.tick(0.1, make_input(at=(0.02, 0.0, 0.0), snap=snap, map_ok=True))
    assert out.cmd.v_cms >= moving.v_cms - LIM.dv_cms_per_s * LIM.dt_s - 1e-6  # no drop to STOP


def test_phase_words_are_the_state_strings() -> None:
    assert [str(p) for p in Phase] == ["start", "drive", "recover", "done", "failed"]


# ---- waypoint mode: RoamSkill's legs (review S-E1's rest)
def _legs() -> tuple[RouteFollower, CostMap]:
    f = RouteFollower.waypoints(Planner(LIM), stand_s=0.0)
    return f, CostMaps(open_snap(), CostSettings(), None).base()


def test_a_waypoint_follower_has_no_point_and_no_tick_of_its_own() -> None:
    f, _ = _legs()
    assert f.point is None
    with pytest.raises(RuntimeError, match="waypoint"):
        f.tick(0.0, make_input(at=(0.0, 0.0, 0.0), snap=open_snap(), map_ok=True))


def test_a_new_waypoint_keeps_the_pan_the_clock_and_the_progress_watch() -> None:
    """Unlike retarget(): the camera is not sent again while the aim stays put, the ramp's clock goes on, and
    a waypoint reached is not the end."""
    f, cost = _legs()
    snap = open_snap()
    at = (0.0, 0.0, 0.0)
    assert f.see(0.0, True) is None and f.stand(0.0) is None and f.phase == Phase.DRIVE
    route = f.routes.route(cost, at[:2], (1.0, 0.0))
    assert route is not None
    out = f.drive_along(0.0, at, cost, f.pick(snap), None, (1.0, 0.0), route)
    assert out.cam is not None and f.pan is not None and f.dest == (1.0, 0.0) and f.route == route
    watch, pan = f.progress, f.pan
    assert f.see(0.1, True) is None
    route2 = f.routes.route(cost, at[:2], (1.5, 0.0))
    assert route2 is not None
    out = f.drive_along(0.1, at, cost, f.pick(snap), None, (1.5, 0.0), route2)
    assert out.cam is None and f.pan == pan  # the same aim: the camera stays
    assert f.progress is watch and f.clock.dt == pytest.approx(0.1) and f.dest == (1.5, 0.0)
    at_dest = (1.5, 0.0, 0.0)
    assert f.see(0.2, True) is None
    route3 = f.routes.route(cost, at_dest[:2], (1.5, 0.5))
    assert route3 is not None
    out = f.drive_along(0.2, at_dest, cost, f.pick(snap), None, (1.5, 0.5), route3)
    assert out.result is None and not f.done


def test_stuck_starts_the_ways_out_and_tells_the_caller() -> None:
    told: list[int] = []
    f = RouteFollower.waypoints(Planner(LIM), stand_s=0.0, on_stuck=lambda: told.append(1))
    out = f.stuck(0.0, (0.0, 0.0, 0.0))
    assert f.phase == Phase.RECOVER and out.cmd == STOP and told == [1]


def test_roam_drives_through_its_waypoint_follower() -> None:
    """One drive state: RoamSkill's cmd, state, route and dest are its follower's."""
    r = RoamSkill(Planner(LIM), "wander", rng=random.Random(1), stand_s=0.0)
    assert r.follower.point is None
    snap = open_snap()
    for k in range(5):
        r.tick(k * 0.1, make_input(at=(0.0, 0.0, 0.0), snap=snap, map_ok=True))
    f = r.follower
    assert r.cmd == f.cmd and r.state == f.phase == "drive" and r.route is f.route and r.dest == f.dest
    assert r.route is not None


def test_a_broken_invariant_is_a_real_error_not_an_assert() -> None:
    """Review 2: a skill's own invariant is checked by `if ... raise Broken`, which `python -O` keeps
    (an assert vanishes there and the run would go on with None)."""
    from conqueror_ai.domain.broken import Broken

    f = RouteFollower(Planner(LIM), None)
    with pytest.raises(Broken, match="point"):
        f.at_point((0.0, 0.0, 0.0))


def test_wander_without_a_given_rng_still_replays() -> None:
    """Review 2: no rng given is a fixed seed, never the clock's - two such runs choose alike (LLD §19.6)."""
    a = RoamSkill(Planner(LIM), "wander", stand_s=0.0)
    b = RoamSkill(Planner(LIM), "wander", stand_s=0.0)
    assert [a.wander.rng.random() for _ in range(3)] == [b.wander.rng.random() for _ in range(3)]
