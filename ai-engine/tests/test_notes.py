"""SkillNotes (AI engine LLD §40.2): the notes typed for their readers; the log keeps today's names."""

from __future__ import annotations

import pytest

from conqueror_ai.domain.drive.notes import SkillNotes
from tests.notes_cases import CALLS, played
from tests.notes_pins import PIN_LOG


def test_log_leaves_out_looked_and_empty() -> None:
    n = SkillNotes(dest=(1.0, 2.0), looked=[(0.0, 0.0)], pending=[], check=None)
    assert n.log() == {"dest": (1.0, 2.0)}


def test_log_keeps_extra_names() -> None:
    n = SkillNotes(route=[(0.0, 0.0)], extra={"state": "drive", "ran": False, "ended": None})
    assert n.log() == {"route": [(0.0, 0.0)], "state": "drive", "ran": False}


@pytest.mark.parametrize("word", sorted(CALLS))
def test_each_word_logs_todays_notes(word: str) -> None:
    assert played(word).notes().log() == PIN_LOG[word]
