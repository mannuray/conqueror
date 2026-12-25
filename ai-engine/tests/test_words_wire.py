"""The engine's WORDS agree with words.yaml's wire: blocks (Tank Logo LLD §29.10, review S-B4): the
same skills, and the same idea of which carry a thing, a person, a spot (to / at) and a place name - so
the two sides cannot drift."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from conqueror_ai.adapters.lease_driver import wire_reason
from conqueror_ai.app import word_questions as wq
from conqueror_ai.app.words import WORDS
from conqueror_ai.domain.drive.skill import Result
from conqueror_ai.domain.thinking import FAILED_SAY
from conqueror_ai.generated import logo_wire as gen

SPEC = Path(__file__).resolve().parents[2] / "logo" / "spec" / "words.yaml"


def _skills() -> dict[str, dict[str, Any]]:
    """The skills' wire blocks by wire name, each with its word's input types."""
    words: list[dict[str, Any]] = yaml.safe_load(SPEC.read_text(encoding="utf-8"))["words"]
    out: dict[str, dict[str, Any]] = {}
    for w in words:
        wire: dict[str, Any] | None = w.get("wire")
        if wire is not None and "skill" in wire:
            types = [str(i["type"]) for i in w.get("inputs", [])]
            out[str(wire["skill"])] = {**wire, "types": types}
    return out


def test_the_same_skills() -> None:
    assert set(_skills()) == set(WORDS)


def test_a_thing_and_a_person() -> None:
    for name, wire in _skills().items():
        spec = WORDS[name]
        person = "person" in wire["types"]
        assert spec.game == person, name
        sends_thing = "thing" in wire.get("send", [])
        assert sends_thing == (spec.thing in ("own", "person")), name


def test_spots_and_places() -> None:
    for name, wire in _skills().items():
        spec = WORDS[name]
        send = wire.get("send", [])
        spot = "to" if "to" in send else ("at" if "at" in send else None)
        assert spec.spot == spot, name
        if "place" in wire["types"]:  # the bridge may send a place name: the engine must take one
            assert spec.place, name


def test_moves_carry_look_for() -> None:
    for name, wire in _skills().items():
        assert WORDS[name].move == bool(wire.get("look_for", False)), name


# Tank Logo LLD §34 (review 2026-12-25 P3, system F2-F3): the asks, the end words and skill_failed's reasons
# come from one generated module (logogen, from words.yaml) - the engine imports it, these tests pin the rest.
SRC = Path(__file__).resolve().parents[1] / "src" / "conqueror_ai"


def test_the_generated_skills_are_the_engines() -> None:
    assert set(gen.SKILLS) == set(WORDS)


def test_the_run_asks_are_the_engines_questions() -> None:
    assert set(gen.RUN_ASKS) == set(wq.QUESTIONS)
    # the others are answered from what the camera sees now (asker.py, game_serve.py)
    assert set(gen.ASKS) - set(gen.RUN_ASKS) == {"see?", "howfar"}
    assert set(gen.ASKS_GAME) == {"see?", "howfar"}


def test_every_end_word_the_moves_send_is_the_tanks() -> None:
    src = (SRC / "domain" / "drive" / "moves.py").read_text(encoding="utf-8")
    said = set(re.findall(r'_end\(\s*"(\w+)"', src))
    assert said and said <= set(gen.END_WORDS), said - set(gen.END_WORDS)


def test_every_reason_the_engine_sends_is_the_tanks() -> None:
    sent = {wire_reason(r) for r in Result} - {None}
    for path in ("app/word_session.py", "app/words.py", "app/asker.py"):  # the literal reasons
        text = (SRC / path).read_text(encoding="utf-8")
        sent |= set(re.findall(r'(?:failed|_refuse)\([^,]+,\s*"(\w+)"', text))  # _refuse sends link.failed
        sent |= set(re.findall(r'return "(no_\w+)"', text))
    assert {"stale", "learning", "no_place", "no_frame"} <= sent
    assert sent <= set(gen.REASONS), sent - set(gen.REASONS)


def test_ai_says_the_same_as_logo_for_every_reason() -> None:
    """One failure, one sentence on /logo and /ai (review F3: "stale" showed 7064 on /logo, 7052's on /ai)."""
    assert FAILED_SAY == gen.REASON_TEXT
    assert gen.REASONS["stale"] == 7064
    assert FAILED_SAY["stale"] == "The AI helper couldn't do that just then."
    assert FAILED_SAY["no_place"] == "I don't know a place called {thing}."
    assert FAILED_SAY["blocked"] == "Something is in the way."  # 7024 without its line
