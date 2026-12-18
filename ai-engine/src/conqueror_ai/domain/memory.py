"""What the tank confirmed, and where (design-notes §189, AI engine LLD §18.13.23): every floor thing the
tracker lists as seen, any word but a person, kept for the run - the tracker forgets one 20 s out of view.
Find starts with the remembered spots of its word; one looked at and not there is marked gone."""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass

from conqueror_ai.domain.reach import SAME_SPOT_M
from conqueror_ai.domain.types import ObjectEstimate

NEVER = frozenset({"person"})  # never remembered as a thing to go to (find never targets a person)


@dataclass
class Remembered:
    word: str
    x_m: float
    y_m: float
    seen_wall_s: float  # the wall clock when last seen (the bridge's capture clock restarts each power-on)
    run_id: str  # the run it was last seen in
    gone: bool = False  # looked at from near and not there


class ThingMemory:
    def __init__(self, things: Sequence[Remembered] = ()) -> None:
        """things: remembered before (a replay restores the run's start, Plan Z8 a saved memory)."""
        self._things: list[Remembered] = list(things)

    def update(self, objects: Sequence[ObjectEstimate], wall_s: float, run_id: str) -> None:
        """The tracker's list now: things seen in the newest pictures update their remembered spot, stamped
        with the wall clock and the run (LLD §19.7, review F7.2)."""
        for o in objects:
            if o.state == "seen":
                self.remember(o.cls, (o.x_m, o.y_m), wall_s, run_id)

    def remember(self, word: str, p: tuple[float, float], wall_s: float, run_id: str) -> None:
        """A thing confirmed at p (the tracker's, or a CHECK's close look, AI engine LLD §29.5): the nearest
        remembered one of the word within SAME_SPOT_M moves there, seen again; else a new one."""
        if word in NEVER:
            return
        same = [r for r in self._things if r.word == word and math.dist((r.x_m, r.y_m), p) <= SAME_SPOT_M]
        if same:
            r = min(same, key=lambda r: math.dist((r.x_m, r.y_m), p))
            r.x_m, r.y_m, r.seen_wall_s, r.run_id, r.gone = p[0], p[1], wall_s, run_id, False
        else:
            self._things.append(Remembered(word, p[0], p[1], wall_s, run_id))

    def of_kind(self, kind: Callable[[str], bool]) -> list[Remembered]:
        """Remembered things of the kind not marked gone, the most recently seen first."""
        return sorted((r for r in self._things if kind(r.word) and not r.gone), key=lambda r: -r.seen_wall_s)

    def things(self) -> list[Remembered]:
        """Every remembered thing, gone ones too (for the log and, Plan Z8, saving)."""
        return list(self._things)

    def mark_gone(self, r: Remembered) -> None:
        r.gone = True

    def kept(self, runs: Collection[str] | None, per_word: int) -> list[Remembered]:
        """What a home keeps (LLD §20): not gone, seen in one of `runs` (None: any), at most `per_word` of a
        word - the most recently seen first."""
        kept = sorted(
            (t for t in self._things if not t.gone and (runs is None or t.run_id in runs)),
            key=lambda t: -t.seen_wall_s,
        )
        out: list[Remembered] = []
        for t in kept:
            if sum(1 for k in out if k.word == t.word) < per_word:
                out.append(t)
        return out

    def keep_only(self, kept: Sequence[Remembered]) -> None:
        """Forget all but these (the same objects, in the order they were remembered): a long session's
        memory stays as small as a saved home's (review 2026-12-14 E-E9)."""
        ids = {id(t) for t in kept}
        self._things = [t for t in self._things if id(t) in ids]
