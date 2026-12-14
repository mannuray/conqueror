"""RouteFollower: the drive to a map point taken out of RoamSkill (review S-E1)."""

from __future__ import annotations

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
    r = RoamSkill(Planner(LIM), "point", point=(1.0, 0.0))
    snap = open_snap()
    r.tick(0.0, make_input(at=(0.0, 0.0, 0.0), snap=snap, map_ok=True))
    assert r.state == "start" and r.follower is not None and r.follower.phase == Phase.START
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
