"""The sim feeds the real World below the detector (AI engine LLD §31.4, Plan S1 Task 2): the map, the pose,
FIND's fix and the run book's maybes come from SimPictures as from real ones."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from conqueror_ai.app.sim_serve import sim_picture_in
from conqueror_ai.app.world import World
from conqueror_ai.domain.drive.curves import Command
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.sim import Box
from conqueror_ai.domain.sim_world import RoomSpec, SimWorld, Start, Thing
from tests.test_map_app import CFG, FloorDepth
from tests.test_objects import CAL


def world() -> World:
    return World(CAL, CFG, FloorDepth(), frozenset(), {}, Limits(), None)  # type: ignore[arg-type]


def sim(boxes: list[Box] | None = None, ball: tuple[float, float] = (1.2, 0.0)) -> SimWorld:
    spec = RoomSpec(
        "t", boxes or [], (-2.5, -2.5, 2.5, 2.5), [Thing("ball", *ball)], [Start(0.0, 0.0, 0.0)], None
    )
    return SimWorld(spec, 0, 0, seed=0)


def test_on_sim_marks_the_map() -> None:
    w, s = world(), sim(boxes=[Box(0.8, -0.3, 1.0, 0.3, 0.0, 0.08)], ball=(-2.0, 2.0))
    pic = s.step(0.1)
    sim_picture_in(w, pic)
    room = w.map_run.room
    i, j = (int((v + room.half_m) / room.cell_m) for v in (0.8, 0.0))  # the box's face ahead
    assert room.low[i - 1 : i + 2, j - 1 : j + 2].max() > 0
    assert w.pose_at() == (pic.at[0], pic.at[1], pic.at[2])


def test_on_sim_gives_find_its_fix() -> None:
    w, s = world(), sim()
    w.book.look_for = "ball"
    for k in range(3):
        sim_picture_in(w, s.step(0.1 * (k + 1)))
    inp = w.input(0.3, 0.3, True)
    assert inp.fix is not None
    assert math.dist((inp.fix.x_m, inp.fix.y_m), (1.2, 0.0)) <= 0.1


def test_on_sim_between_words_fills_the_book() -> None:
    w, s = world(), sim()
    w.book.start(1)
    w.book.look_for = "ball"
    sim_picture_in(w, s.step(0.1))
    spots = [(c.x_m, c.y_m) for c in w.book.maybes_of("ball").all()]
    assert any(math.dist(p, (1.2, 0.0)) <= 0.1 for p in spots)


def test_between_words_a_visit_is_recorded_once_a_second() -> None:
    """Plan S2 Task 1: between a run's words the World records where the tank is (VISIT_EVERY_S), on the
    skills' clock, for WANDERSPOT."""
    w, s = world(), sim()
    now = [0.0]
    w.skill_clock = lambda: now[0]
    w.book.start(1)
    for k in range(25):
        now[0] = 0.1 * k
        sim_picture_in(w, s.step(0.1 * (k + 1)))
    assert sorted(w.book.visited.visits.values()) == [pytest.approx(2.0)]  # one cell, the newest visit
    w.word_running = True
    now[0] = 5.0
    sim_picture_in(w, s.step(5.0))
    assert sorted(w.book.visited.visits.values()) == [pytest.approx(2.0)]  # a word records its own


def test_between_words_a_sighting_outside_the_area_is_kept() -> None:
    """The World sees the ball 1.6 m away with AREA 1: OUTSIDE? "ball is TRUE (Plan S2 Task 3)."""
    w, s = world(), sim(ball=(1.6, 0.0))
    w.book.start(1)
    w.book.look_for = "ball"
    sim_picture_in(w, s.step(0.1))
    w.book.area = (0.0, 0.0, 1.0)
    assert "ball" not in w.book.outside
    for k in range(3):
        sim_picture_in(w, s.step(0.1 * (k + 2)))
    assert "ball" in w.book.outside


def test_a_turning_sim_picture_leaves_the_person_alone() -> None:
    """Plan K2 Task 5 (final review: end each phase on skipped pictures, or a used one hides a wrong
    update): the sim updates the person only on a used picture (with no boxes); turning and camera-moving
    pictures leave the estimate as the last used picture made it."""
    w, s = world(), sim()
    t = 0.0
    last_used: int | None = None

    def steps(n: int) -> list[str]:
        nonlocal t, last_used
        kinds: list[str] = []
        for _ in range(n):
            t += 0.1
            pic = s.step(t)
            sim_picture_in(w, pic)
            kinds.append(pic.kind)
            if pic.kind == "used":
                last_used = pic.t_us
        return kinds

    assert "used" in steps(3)
    s.set_cmd(Command(0.0, 60.0), t)  # a turn: these pictures are skipped
    assert steps(3) == ["turning"] * 3
    assert last_used is not None and w._person_us == last_used  # pyright: ignore[reportPrivateUsage]
    s.set_cmd(Command(0.0, 0.0), t)
    steps(5)  # still again: used pictures
    s.set_cam(30.0, 0.0, t)  # a camera sweep: these are skipped
    assert steps(2) == ["camera moving"] * 2
    assert w._person_us == last_used  # pyright: ignore[reportPrivateUsage]


def test_world_does_not_import_the_sim() -> None:
    """Plan K2 Task 5: the sim's map writes live in the sim adapter; the World has one gated-picture entry."""
    import conqueror_ai.app.world as world_mod

    assert "sim_world" not in Path(world_mod.__file__).read_text()
