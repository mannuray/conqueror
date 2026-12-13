"""One run's frame and memory (AI engine LLD §29.2-§29.3)."""

from __future__ import annotations

import math

import pytest

from conqueror_ai.app.run_book import RunBook
from conqueror_ai.domain.drive.places import RunFrame
from conqueror_ai.domain.memory import ThingMemory
from conqueror_ai.domain.objects import Glimpse
from conqueror_ai.domain.types import Pose
from tests.test_world import world

TURNED_LEFT = Pose(0, 1.0, 2.0, math.pi / 2, 0.0, 0.0)  # at (1, 2), facing +y


def test_run_frame_to_map_turned_90() -> None:
    f = RunFrame(TURNED_LEFT)
    assert f.to_map((0.0, 100.0)) == pytest.approx((1.0, 3.0))  # 1 m ahead of the origin
    assert f.to_map((100.0, 0.0)) == pytest.approx((2.0, 2.0))  # 1 m to its right
    assert f.to_map((0.0, 0.0)) == pytest.approx((1.0, 2.0))


def test_run_frame_round_trip() -> None:
    f = RunFrame(Pose(0, -0.3, 0.7, math.radians(-131.0), 0.0, 0.0))
    for s in ((0.0, 0.0), (35.0, -120.0), (-250.0, 80.0)):
        x, y = f.to_map(s)
        assert f.to_run(Pose(1, x, y, 0.4, 0.0, 0.0)) == pytest.approx(s)


def test_the_origin_is_the_first_pose_of_the_run() -> None:
    b = RunBook()
    b.on_pose(TURNED_LEFT)  # no run yet: no frame
    assert b.frame is None and not b.ready(None)
    b.start(7)
    assert b.frame is None and not b.ready(7)  # a request now: no_frame
    b.on_pose(TURNED_LEFT)
    b.on_pose(Pose(1, 5.0, 5.0, 0.0, 0.0, 0.0))  # later poses leave the origin
    assert b.frame is not None and b.frame.origin == TURNED_LEFT
    assert b.ready(7) and not b.ready(6) and not b.ready(None)


def test_run_book_start_clears_all_but_memory() -> None:
    w = world()
    memory = w.memory = ThingMemory()
    b = w.book
    b.start(1)
    b.on_pose(TURNED_LEFT)
    b.set_area(2.0, TURNED_LEFT)
    b.look_for = "toy"
    b.looked.cells.add((1, 1))
    b.edges_reached.add((2, 2))
    b.maybes_of("toy").add((1.0, 1.0))
    b.glimpses_of("toy").glimpses.append(Glimpse("toy", (1.0, 1.0), -0.2, 0.2, 1))
    b.visited.visits[(0, 0)] = 1.0
    b.start(2)
    assert (b.run, b.frame, b.area, b.look_for) == (2, None, None, None)
    assert not b.looked.cells and not b.edges_reached and not b.maybes and not b.glimpses
    assert not b.visited.visits
    assert w.memory is memory  # the home's remembered things are not the run's


def test_area_round_the_pose_and_zero_clears() -> None:
    b = RunBook()
    b.set_area(2.0, TURNED_LEFT)
    assert b.area == (1.0, 2.0, 2.0)
    b.set_area(0.0, TURNED_LEFT)
    assert b.area is None


def test_goal_follows_look_for() -> None:
    w = world()
    assert w.goal is None
    w.book.look_for = "toy"
    g = w.goal
    assert g is not None and g.kind("toy") and not g.kind("box")
    assert w.goal is g  # one goal while the thing stays (its fix keeps its state)
    w.book.look_for = None
    assert w.goal is None


def test_the_world_area_is_the_books() -> None:
    w = world()
    w.book.set_area(1.5, TURNED_LEFT)
    assert w.area == (1.0, 2.0, 1.5)
    w.area = None
    assert w.book.area is None


def test_ruleout_and_missed_act_on_every_things_maybes_within_30_cm() -> None:
    b = RunBook()
    b.start(1)
    toy, ball = b.maybes_of("toy"), b.maybes_of("ball")
    toy.add((1.0, 0.0))
    ball.add((1.2, 0.0))
    ball.add((3.0, 0.0))
    b.missed((1.1, 0.0))
    assert [c.tries for c in toy.pending()] == [1]
    assert sorted(c.tries for c in ball.pending()) == [0, 1]
    b.ruleout((1.1, 0.0))
    assert toy.pending() == [] and [c.spot for c in ball.pending()] == [(3.0, 0.0)]


def test_a_things_search_book_shares_the_runs_memory() -> None:
    b = RunBook()
    b.start(1)
    sb = b.search_book("toy")
    assert sb.looked is b.looked and sb.edges_reached is b.edges_reached and sb.visited is b.visited
    assert sb.candidates is b.maybes_of("toy") and sb.glimpses is b.glimpses_of("toy")
    assert b.search_book(None).candidates is not b.search_book(None).candidates  # no thing: its own


def test_an_area_before_any_pose_waits_for_the_next() -> None:
    """Final review M4: AREA with no pose yet is centred on the next pose, not dropped."""
    b = RunBook()
    b.start(1)
    b.ask_area(2.0, None)
    assert b.area is None
    b.on_pose(Pose(1, 0.5, -0.2, 0.0, 0.0, 0.0))
    assert b.area == (0.5, -0.2, 2.0)
    b.on_pose(Pose(2, 1.5, 1.0, 0.0, 0.0, 0.0))
    assert b.area == (0.5, -0.2, 2.0)  # once
    b.ask_area(0.0, None)
    assert b.area is None
    b.ask_area(1.0, Pose(3, 1.0, 1.0, 0.0, 0.0, 0.0))
    assert b.area == (1.0, 1.0, 1.0)


def test_missed_three_times_rules_the_maybe_out() -> None:
    """Design-notes §277.4: MISSED keeps Z9's rule - the third try that could not get near rules it out
    (a remembered thing is not marked gone: MISSED never touches memory)."""
    b = RunBook()
    b.start(1)
    b.maybes_of("ball").add((1.0, 0.0))
    for _ in range(2):
        b.missed((1.0, 0.0))
    assert [c.spot for c in b.maybes_of("ball").pending()] == [(1.0, 0.0)]
    b.missed((1.05, 0.0))
    assert b.maybes_of("ball").pending() == [] and b.maybes_of("ball").ruled_out() == [(1.0, 0.0)]
