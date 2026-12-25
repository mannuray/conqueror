"""A skill's own invariant (review 2): checked with `if ...: raise Broken(...)`, which `python -O` keeps.

A `Broken` is a bug in the engine, never something in the room. It leaves `SkillRunner.run`, whose `finally`
ends the drive (`Driver.finish`), so the tank stops; the CLI or the skill server says the error."""

from __future__ import annotations


class Broken(RuntimeError):
    """An engine invariant failed."""
