"""What /ai says for each word (AI engine LLD §40.3, Plan K4): one table, a neutral default, the faces."""

from __future__ import annotations

import re
from pathlib import Path

from conqueror_ai.app.words import WORDS
from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.drive.phases import EscapePhase, FaceState, FollowState
from conqueror_ai.domain.thinking import (
    BUSY,
    FIND_SAY,
    UNSTUCK,
    WORD_TALK,
    Thinking,
    _thought,  # pyright: ignore[reportPrivateUsage]
    why_lines,
)
from conqueror_ai.generated.logo_wire import REASON_TEXT

PAGE = Path(__file__).resolve().parents[2] / "firmware" / "esp32" / "web" / "ai.html"
GAMES = {"escape": EscapePhase, "face": FaceState, "follow": FollowState}
MOVES = {w for w, spec in WORDS.items() if spec.move}


def faces() -> set[str]:
    m = re.search(r"var MOUTH = \{(.*?)\};", PAGE.read_text(encoding="utf-8"), re.S)
    assert m is not None
    return set(re.findall(r"(\w+):", m.group(1)))


def test_every_word_has_a_row() -> None:
    assert set(WORDS) <= set(WORD_TALK)


def test_the_moves_keep_their_sentence_when_done() -> None:
    assert {w for w, talk in WORD_TALK.items() if talk.keep_when_done} == MOVES


def test_every_game_state_has_a_sentence_and_a_reason() -> None:
    for word, states in GAMES.items():
        talk = WORD_TALK[word]
        for s in states:
            if s in ("done", "failed"):
                continue
            assert talk.say(s) != talk.run or s in talk.phases, (word, s)
            assert talk.reason(s) is not None, (word, s)


def test_moods_are_the_pages_faces() -> None:
    moods = {BUSY.run.mood, UNSTUCK[1], *(m for _, m, _ in FIND_SAY.values())}
    for talk in WORD_TALK.values():
        moods |= {talk.run.mood, *(p.mood for p in talk.phases.values())}
    moods |= {"happy", "sad", "thinking"}  # ready / done, failed, learning
    assert moods <= faces()


def test_no_new_sentence_names_a_thing() -> None:
    for word, talk in WORD_TALK.items():
        if word == "find":
            continue
        for say in (talk.run, *talk.phases.values()):
            assert "{thing}" not in say.text, word


def test_escape_says_one_sentence_while_running() -> None:
    said = {_thought("escape", s, None, None).say for s in ("back", "turn", "run")}
    assert said == {"I'm running away!"}


def test_a_finished_move_keeps_its_sentence() -> None:
    assert _thought("spin", "done", "done", None).say == "I'm turning round."


def test_a_failed_move_says_why() -> None:
    assert _thought("spin", "spin", "blocked", None).say == REASON_TEXT["blocked"].format(thing="thing")


def test_a_finished_game_is_done() -> None:
    assert _thought("escape", "done", "done", None).say == "Done!"


def test_an_unknown_word_is_busy() -> None:
    th = _thought("dance", "start", None, None)
    assert (th.state, th.mood, th.say) == ("busy", "busy", "I'm busy.")
    assert why_lines("dance", None, "start", SkillNotes(), None, 3.0)[0] == "I'm doing what you asked."


def test_the_games_and_moves_no_longer_explore() -> None:
    for word in (*GAMES, *MOVES, "wander"):
        states = (
            [str(s) for s in GAMES[word]] if word in GAMES else ["start", "drive", "spin", "look", "check"]
        )
        for s in states:
            assert "explor" not in _thought(word, s, None, None).say, (word, s)
            for line in why_lines(word, None, s, SkillNotes(), (0.0, 0.0), 5.0):
                assert "explor" not in line, (word, s, line)


def test_the_page_speaks_once_while_escape_runs() -> None:
    """Thinking's sentence stays the same over back -> turn -> run, so the page (which says each new sentence)
    speaks once."""
    t = Thinking()
    said = [
        t.update("escape", s, None, None, battery_low=False, learning=None)[0].say
        for s in ("back", "turn", "run")
    ]
    assert len(set(said)) == 1


def test_escape_why_lines() -> None:
    assert why_lines("escape", None, "pass", SkillNotes(), None, 8.0) == [
        "I want to stay away from you.",
        "There's no room behind me, so I'm going round you.",
        "I've been playing for 8 s.",
    ]


def test_a_game_that_ends_never_says_the_thing() -> None:
    """Plan K4 final review I2: the games end LOST / NO_WAY / STALE / CANCELLED (game_skills, escape) - none
    of their sentences may say "the thing" (a person is not a word)."""
    from conqueror_ai.adapters.lease_driver import wire_reason
    from conqueror_ai.domain.drive.skill import Result

    for word in GAMES:
        for r in (Result.LOST, Result.NO_WAY, Result.STALE, Result.CANCELLED):
            reason = wire_reason(r)
            if reason is not None:
                assert "thing" not in _thought(word, "watch", reason, None).say, (word, reason)
    assert _thought("follow", "watch", "lost", None).say == "I lost sight of you."
