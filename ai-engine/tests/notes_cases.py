"""Each word's skill played a few ticks on an open, seen room (Plan K4's notes pin, AI engine LLD §40.6)."""

from __future__ import annotations

from conqueror_ai.app.words import WORDS, SkillCall, word_skill
from conqueror_ai.domain.drive.goal import TargetFix
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.skill import Skill
from tests.test_drive_sim import tk

CALLS: dict[str, SkillCall] = {
    w: SkillCall(
        skill=w,
        word="ball" if WORDS[w].thing == "own" else None,
        seconds=5.0,
        point=(1.0, 0.5),
        area_m=None,
        centre=None,
        back_m=0.5 if WORDS[w].game else None,
        near_m=0.4,
        deg=90.0,
        pan=20.0,
        ms=500,
    )
    for w in WORDS
}
TICKS = 15
BALL = TargetFix(oid=1, x_m=1.2, y_m=0.3, seen_age_s=0.0)


def played(word: str) -> Skill:
    """The word's skill after TICKS ticks of 0.1 s at the origin, a ball in view (no person in it)."""
    s = word_skill(CALLS[word], Limits(), None, None, 0)
    for k in range(TICKS):
        tk(s, k * 0.1, (0.0, 0.0, 0.0), BALL, None, True)
    return s
