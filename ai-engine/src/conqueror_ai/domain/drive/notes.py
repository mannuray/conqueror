"""What a skill tells its readers each tick (AI engine LLD §40.2, review 2026-12-25 A3): the fields the /ai
page, the ROOM tab and the viewer read, typed, so a renamed field is a pyright error instead of a blank layer;
the keys only the decisions log reads in `extra`, under the names the logs have always used."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

XY = tuple[float, float]


def _empty(v: object) -> bool:
    return v is None or (isinstance(v, list | tuple) and len(v) == 0)  # pyright: ignore[reportUnknownArgumentType]


@dataclass(frozen=True, slots=True)
class SkillNotes:
    dest: XY | None = None  # where the route goes
    route: Sequence[XY] | None = None
    pending: Sequence[XY] = ()  # find: the maybes still to check
    ruled_out: Sequence[XY] = ()
    check: XY | None = None  # the spot being checked
    looked: Sequence[XY] = ()  # find: floor looked at (big: never logged)
    target: XY | None = None  # the thing approached last
    extra: Mapping[str, object] = field(default_factory=dict[str, object])

    def log(self) -> dict[str, object]:
        """The decisions log's `debug`: no `looked`, `None` and empty left out (no `asdict`: it copies)."""
        typed: dict[str, object] = {
            "dest": self.dest,
            "route": self.route,
            "pending": self.pending,
            "ruled_out": self.ruled_out,
            "check": self.check,
            "target": self.target,
        }
        return {k: v for k, v in (typed | dict(self.extra)).items() if not _empty(v)}
