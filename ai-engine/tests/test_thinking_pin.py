"""Plan K4's pin (AI engine LLD §40.6): FIND, EXPLORE, SETXY and RECOVER say on /ai exactly what they said
before the word table. The cases are recorded in `thinking_pins.py`."""

from __future__ import annotations

from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.thinking import _thought, why_lines  # pyright: ignore[reportPrivateUsage]
from tests.thinking_pins import PIN_SAY, PIN_WHY

NOTES: dict[str, dict[str, object]] = {
    "check": {"check": (1.0, 0.0), "pending": [(1.0, 0.0)] * 3, "ruled_out": [(0.0, 0.0)]},
    "dest": {"dest": (2.0, 1.0), "pending": [(1.0, 1.0)] * 2, "ruled_out": []},
    "none": {},
}


def why(word: str, state: str, notes: dict[str, object]) -> list[str]:
    """The recorded notes as SkillNotes (Plan K4 Task 2: why_lines takes the state and typed notes)."""
    return why_lines(word, "ball", state, SkillNotes(**notes), (0.0, 0.0), 12.0)  # pyright: ignore[reportArgumentType]


def test_today_sentences_are_kept() -> None:
    for (word, phase, result, thing), want in PIN_SAY.items():
        th = _thought(word, phase, result, thing)
        assert (th.state, th.mood, th.say) == want, (word, phase, result, thing)


def test_today_why_lines_are_kept() -> None:
    for (word, state, kind), want in PIN_WHY.items():
        assert why(word, state, NOTES[kind]) == want, (word, state, kind)
