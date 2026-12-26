"""The run book's writer between words (Plan K2, AI engine LLD §38.2): what the World writes into the run's
memory while no word runs (a word's skill writes its own - one writer, LLD §29.6). It holds the book (never
replaced: `RunBook.start` resets it) and the limits; the pipeline, the goal, the time and the pose come with
each call, as the World may swap them after it was built (`World.around`, `skill_clock`)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Protocol

from conqueror_ai.app.run_book import RunBook
from conqueror_ai.domain.drive.curves import XYTh
from conqueror_ai.domain.drive.goal import Goal
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.objects import Glimpse, Located
from conqueror_ai.domain.types import ObjectEstimate

VISIT_EVERY_S = 1.0  # between words, where the tank is recorded this often (WANDERSPOT, Plan S2)


def maybes_of(maybes: Sequence[Located], kind: Callable[[str], bool]) -> list[tuple[float, float]]:
    """The newest picture's sightings of the thing sought, sure or not: find's candidates (§179, §189)."""
    return [(m.x, m.y) for m in maybes if kind(m.cls)]


class Sightings(Protocol):
    """The object pipeline as the writer reads it: this picture's sightings and the tracker's things."""

    def fresh(self) -> bool: ...

    def maybes(self) -> Sequence[Located]: ...

    def glimpses(self) -> Sequence[Glimpse]: ...

    def objects(self) -> Sequence[ObjectEstimate]: ...


class RunBookWriter:
    def __init__(self, book: RunBook, lim: Limits) -> None:
        self.book, self.lim = book, lim
        self._visit_s = -math.inf

    def into_book(self, word: str, goal: Goal, p: Sightings, now: float) -> None:
        """This picture's glimpses of the thing sought, its maybes inside the play area (as a find's own
        sightings, RoamSkill._sighting), and a sighting outside it (OUTSIDE?, AI engine LLD §31.2)."""
        book = self.book
        book.glimpses_of(word).add([g for g in p.glimpses() if goal.kind(g.cls)])
        a = book.area
        if p.fresh():
            for spot in maybes_of(p.maybes(), goal.kind):
                if a is None or math.dist(spot, a[:2]) <= a[2]:
                    book.maybes_of(word).add(spot)
                else:
                    book.saw_outside(word, now)
        if self._tracked_outside(goal, p):
            book.saw_outside(word, now)

    def _tracked_outside(self, goal: Goal, p: Sightings) -> bool:
        """The tracker sees the thing outside the play area (OUTSIDE?)."""
        a = self.book.area
        return a is not None and any(
            o.state == "seen" and goal.kind(o.cls) and math.dist((o.x_m, o.y_m), a[:2]) > a[2]
            for o in p.objects()
        )

    def visit(self, at: tuple[float, float] | None, now: float | None) -> None:
        """Where the tank is, once every VISIT_EVERY_S on the skills' clock; nothing without a pose or a
        clock (a word's move records its own, AI engine LLD §31.2)."""
        if at is None or now is None:
            return
        if now - self._visit_s >= VISIT_EVERY_S - 1e-9:
            self._visit_s = now
            self.book.visited.visit(at, now)

    def looked(self, taken: XYTh, pan_left_deg: float | None) -> None:
        """A still, used picture: the floor it looked at (LLD §29.6)."""
        self.book.looked.mark(taken, 0.0 if pan_left_deg is None else -pan_left_deg, self.lim.cam_x_m)
