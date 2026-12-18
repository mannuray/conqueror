"""The engine's WORDS agree with words.yaml's wire: blocks (Tank Logo LLD §29.10, review S-B4): the
same skills, and the same idea of which carry a thing, a person, a spot (to / at) and a place name - so
the two sides cannot drift."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from conqueror_ai.app.words import WORDS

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
