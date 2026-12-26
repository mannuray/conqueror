"""The run book's writer between words (Plan K2 Task 6, AI engine LLD §38.2): a picture's maybes and glimpses
of the thing sought, a sighting outside the play area, where the tank is once a second, and the floor a still
picture looked at."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from conqueror_ai.app.book_writer import VISIT_EVERY_S, RunBookWriter
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.domain.drive.goal import Goal
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.objects import Glimpse, Located
from conqueror_ai.domain.types import ObjectEstimate
from tests.test_world_sim import sim, world


class Pipeline:
    """The pipeline's sightings of one picture, as the writer reads them."""

    def __init__(self, maybes: Sequence[Located] = (), glimpses: Sequence[Glimpse] = ()) -> None:
        self._maybes, self._glimpses = list(maybes), list(glimpses)

    def fresh(self) -> bool:
        return bool(self._maybes)

    def maybes(self) -> list[Located]:
        return self._maybes

    def glimpses(self) -> list[Glimpse]:
        return self._glimpses

    def objects(self) -> list[ObjectEstimate]:
        return []


BALL = Goal(lambda c: c == "ball")


def writer() -> RunBookWriter:
    book = RunBook()
    book.start(1)
    return RunBookWriter(book, Limits())


def ball_at(x: float, y: float) -> Located:
    return Located("ball", x, y, 0.05, (0.0, 0.0, 1.0, 1.0))


def test_a_maybe_inside_the_area_goes_into_the_book() -> None:
    w = writer()
    w.book.area = (0.0, 0.0, 1.0)
    w.into_book("ball", BALL, Pipeline([ball_at(0.5, 0.0)], [Glimpse("ball", (0.0, 0.0), 0.0, 0.1, 0)]), 2.0)
    assert [(c.x_m, c.y_m) for c in w.book.maybes_of("ball").all()] == [(0.5, 0.0)]
    assert len(w.book.glimpses_of("ball").glimpses) == 1
    assert "ball" not in w.book.outside


def test_a_maybe_outside_the_area_is_kept_as_outside() -> None:
    w = writer()
    w.book.area = (0.0, 0.0, 1.0)
    w.into_book("ball", BALL, Pipeline([ball_at(1.5, 0.0)]), 3.0)
    assert w.book.maybes_of("ball").all() == []
    assert w.book.outside == {"ball": 3.0}


def test_a_visit_once_a_second_and_none_without_a_clock() -> None:
    w = writer()
    w.visit((0.0, 0.0), None)  # no skills' clock yet
    assert w.book.visited.visits == {}
    w.visit((0.0, 0.0), 1.0)
    w.visit((0.0, 0.0), 1.0 + VISIT_EVERY_S / 2)  # too soon
    w.visit((0.0, 0.0), 1.0 + VISIT_EVERY_S)
    assert sorted(w.book.visited.visits.values()) == [pytest.approx(1.0 + VISIT_EVERY_S)]
    w.visit(None, 5.0)  # no pose yet
    assert sorted(w.book.visited.visits.values()) == [pytest.approx(1.0 + VISIT_EVERY_S)]


def test_a_looked_cell_for_a_still_picture() -> None:
    w = writer()
    w.looked((0.0, 0.0, 0.0), None)
    assert w.book.looked.cells


def test_the_writer_follows_a_clock_set_later() -> None:
    """Review Focus 5: the serve sets the skills' clock after the World is built - the writer reads it per
    picture, never a copy taken at construction."""
    from conqueror_ai.app.sim_serve import sim_picture_in

    wd, s = world(), sim()
    wd.book.start(1)
    sim_picture_in(wd, s.step(0.1))
    assert wd.book.visited.visits == {}  # no clock yet: no visit
    wd.skill_clock = lambda: 7.0
    sim_picture_in(wd, s.step(0.2))
    assert sorted(wd.book.visited.visits.values()) == [pytest.approx(7.0)]
