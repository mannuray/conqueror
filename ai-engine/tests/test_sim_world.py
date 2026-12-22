"""The sim's room files and world (AI engine LLD §31.4, Plan S1 Task 1): rooms load and odd ones are
refused, the same seed gives the same maybes, the camera settles, turning pictures skip the map, the brake,
the deadman, a touch counted once, a dim thing sure only near and still."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from conqueror_ai.domain.drive.curves import Command
from conqueror_ai.domain.drive.sim import Box
from conqueror_ai.domain.sim_world import (
    ROOMS,
    SETTLE_S,
    RoomError,
    RoomSpec,
    SimWorld,
    Start,
    Thing,
    load_room,
)

STOP = Command(0.0, 0.0)
BOX = "boxes: [[0.5, -0.5, 1.5, 0.5]]\n"


def spec(
    boxes: list[Box] | None = None,
    things: list[Thing] | None = None,
    starts: list[Start] | None = None,
    rate: float = 0.0,
) -> RoomSpec:
    return RoomSpec(
        name="t",
        boxes=boxes or [],
        walls=(-2.5, -2.5, 2.5, 2.5),
        things=things or [Thing("ball", 1.5, 0.0)],
        starts=starts or [Start(0.0, 0.0, 0.0)],
        area_m=None,
        false_maybe_rate=rate,
    )


def test_room_file_loads() -> None:
    for name in ("open", "boxes", "room2"):
        r = load_room(ROOMS / f"{name}.yaml")
        assert len(r.starts) >= 4 and len(r.things) >= 2 and r.stop_cm == 10
        assert r.outside is not None and r.walled_in is not None


@pytest.mark.parametrize(
    ("body", "match"),
    [
        (BOX + "starts: [[1.0, 0.0, 0]]\nthings: [{cls: ball, x: -1, y: 0}]\n", "start 0"),
        (BOX + "starts: [[-1.0, 0.0, 0]]\nthings: [{cls: ball, x: 1, y: 0}]\n", "thing 0"),
        ("starts: [[0, 0, 0]]\nthings: [{cls: ball, x: 1, y: 0}]\narea_m: 0.1\n", "area_m"),
        # final review I2: beyond the walls (a typo, 25 for 2.5), and a field missing, named by its line
        ("starts: [[6, 6, 0]]\nthings: [{cls: ball, x: 1, y: 0}]\n", "start 0 is outside the walls"),
        ("starts: [[0, 0, 0]]\nthings: [{cls: ball, x: 7, y: 7}]\n", "thing 0 is outside the walls"),
        (
            "starts: [[0, 0, 0]]\nthings: [{cls: ball, x: 1, y: 0}]\noutside: {cls: ball, x: 9, y: 0}\n",
            "outside is outside",
        ),
        ("starts: [[0, 0, 0]]\nthings: [{cls: ball, x: 1, y: 0}]\nwalled_in: [0, 25, 0]\n", "walled_in"),
        ("starts: [[0, 0, 0]]\nthings: [{x: 1, y: 0}]\n", "thing 0.*cls"),
    ],
)
def test_bad_rooms_are_refused(tmp_path: Path, body: str, match: str) -> None:
    f = tmp_path / "bad.yaml"
    f.write_text("name: bad\nwalls: [-2, -2, 2, 2]\n" + body)
    with pytest.raises(RoomError, match=match) as e:
        load_room(f)
    assert "bad.yaml" in str(e.value)


def test_walls_the_wrong_way_round_are_refused(tmp_path: Path) -> None:
    f = tmp_path / "bad.yaml"
    f.write_text("name: bad\nwalls: [2, -2, -2, 2]\nstarts: [[0, 0, 0]]\nthings: [{cls: ball, x: 1, y: 0}]\n")
    with pytest.raises(RoomError, match=r"bad\.yaml: walls"):
        load_room(f)


def _unsure_run(seed: int) -> list[list[tuple[float, float]]]:
    w = SimWorld(spec(rate=0.3), 0, 0, seed=seed)
    out: list[list[tuple[float, float]]] = []
    for k in range(50):
        t = 0.1 * (k + 1)
        w.set_cmd(Command(0.0, 10.0), t - 0.05)
        out.append([(round(u.x, 6), round(u.y, 6)) for u in w.step(t).unsure])
    return out


def test_same_seed_same_maybes() -> None:
    a = _unsure_run(3)
    assert a == _unsure_run(3)
    assert any(a)
    assert a != _unsure_run(4)


def test_settle_time_after_a_camera_move() -> None:
    w = SimWorld(spec(things=[Thing("ball", 1.5, -0.6)]), 0, 0, seed=0)  # ~22 deg right
    w.step(0.1)
    w.set_cam(30.0, 0.0, 0.1)
    p = w.step(0.2)
    assert p.kind == "camera moving" and p.glimpses and not p.sure
    p = w.step(0.1 + SETTLE_S + 0.1)
    assert p.kind == "used" and [s.cls for s in p.sure] == ["ball"]
    assert p.pan_left_deg == -30.0


def test_turning_pictures_skip_the_map() -> None:
    w = SimWorld(spec(), 0, 0, seed=0)
    w.set_cmd(Command(0.0, 60.0), 0.0)
    p = w.step(0.1)
    assert p.kind == "turning" and p.marks is None


def test_brake_at_the_stop_distance() -> None:
    w = SimWorld(spec(starts=[Start(1.9, 0.0, 0.0)]), 0, None, seed=0)  # the wall 0.6 m ahead of the centre
    t, p = 0.0, w.step(0.0)
    while t < 5.0:
        w.set_cmd(Command(30.0, 0.0), t)
        t += 0.1
        p = w.step(t)
    assert p.sonar_m is not None and p.sonar_m >= 0.10
    assert w.touches == 0


def test_deadman() -> None:
    w = SimWorld(spec(), 0, None, seed=0)
    w.set_cmd(Command(20.0, 0.0), 0.0)
    w.step(0.1)
    w.step(0.2)
    x = w.step(0.35).at[0]
    assert w.step(0.45).at[0] == x  # no command for 0.3 s: stopped


def test_a_touch_is_counted_once() -> None:
    box = Box(-1.0, 0.118, 1.0, 0.5)  # the body's side (half-width 11.5 cm) 3 mm from the box
    w = SimWorld(spec(boxes=[box], things=[Thing("ball", -2.0, -2.0)]), 0, None, seed=0)
    t = 0.0
    while t < 2.0:
        w.set_cmd(Command(10.0, 0.0), t)
        t += 0.1
        w.step(t)
    assert w.touches == 1


def test_a_dim_thing_is_sure_only_near_and_still() -> None:
    far = SimWorld(spec(things=[Thing("ball", 1.5, 0.0, dim=True)]), 0, 0, seed=0)
    p = far.step(0.1)
    assert not p.sure and [u.cls for u in p.unsure] == ["ball"]
    near = SimWorld(spec(things=[Thing("ball", 0.4, 0.0, dim=True)]), 0, 0, seed=0)
    p = near.step(0.1)
    assert [s.cls for s in p.sure] == ["ball"]


def test_poses_are_in_the_start_frame() -> None:
    w = SimWorld(spec(starts=[Start(1.0, -1.0, 90.0)]), 0, None, seed=0)
    assert w.step(0.1).at == pytest.approx((0.0, 0.0, 0.0))
    p = w.step(0.1)
    for k in range(10):  # a drive every 0.1 s, as the engine sends them
        w.set_cmd(Command(20.0, 0.0), 0.1 * (k + 1))
        p = w.step(0.1 * (k + 2))
    assert p.at[0] == pytest.approx(0.2, abs=0.01) and abs(p.at[1]) < 1e-6
    assert w.tank.at[1] == pytest.approx(-0.8, abs=0.01)  # the room frame: driven along +y
    assert w.telem()["x_mm"] == pytest.approx(200, abs=10) and w.telem()["yaw_cdeg"] == 0
    assert math.isclose(w.tank.at[2], math.radians(90.0))


def test_the_sims_run_totals_line() -> None:
    """Plan S2 Task 10: compare.py reads the run's totals (a word the bridge ends prints no word line)."""
    from conqueror_ai.app.sim_serve import totals_line
    from conqueror_ai.domain.sim_world import RoomSpec, SimWorld, Start, Thing

    w = SimWorld(
        RoomSpec("t", [], (-2.0, -2.0, 2.0, 2.0), [Thing("ball", 1.0, 0.0)], [Start(0.0, 0.0, 0.0)], None),
        0,
        0,
        0,
    )
    w.touches = 2
    assert totals_line(w) == f"sim: total touches 2 visited {len(w.visited)}"
