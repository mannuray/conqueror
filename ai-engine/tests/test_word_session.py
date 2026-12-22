"""The camera a word starts with (Plan S2 Task 2): LOOKSTILL and CHECK send their own pan first."""

from __future__ import annotations

import pytest

from conqueror_ai.app.word_session import first_pan
from conqueror_ai.app.words import SkillCall
from conqueror_ai.domain.drive.planner import bearing_deg
from conqueror_ai.domain.drive.shared import PAN_LIMIT_DEG


def call(skill: str, **kw: object) -> SkillCall:
    return SkillCall(skill, kw.pop("word", None), None, kw.pop("point", None), None, None, **kw)  # type: ignore[arg-type]


def test_lookstill_and_check_send_their_own_pan_first() -> None:
    at = (0.0, 0.0, 0.0)
    assert first_pan(call("lookstill", pan=45.0, ms=800), at, None) == 45.0
    assert first_pan(call("lookstill", pan=120.0, ms=800), at, None) == 90.0
    spot = (0.5, -0.5)  # ahead and to the right
    want = max(-PAN_LIMIT_DEG, min(PAN_LIMIT_DEG, -bearing_deg(at, spot)))
    assert first_pan(call("check", word="ball", point=spot), at, None) == pytest.approx(want)
    assert want > 0
    assert first_pan(call("goto", point=(1.0, 0.0)), at, None) == 0.0
    assert first_pan(call("face"), at, 30.0) == -30.0  # a game word: where the camera points (left 30)
    assert first_pan(call("check", word="ball", point=spot), None, None) == 0.0  # no pose yet
