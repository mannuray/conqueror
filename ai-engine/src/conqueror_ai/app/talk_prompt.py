"""The program writer's fixed prompt (AI engine LLD §34.2, Plan T1): what the tank is, the safety rules in
plain words, the Tank Logo grammar and words from logo/spec/, worked examples, then the things the tank knows
by name. Byte-identical for the same inputs (the prompt cache); the taught words last, as they change when a
word is taught."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

ROOT = Path(__file__).resolve().parents[4]
SPEC_DIR = ROOT / "logo" / "spec"
EXAMPLES = ROOT / "ai-engine" / "talk" / "examples.yaml"

INTRO = """\
You write programs in Tank Logo for a small tracked robot tank that drives on the floor of a home.
Children and grown-ups type what they want the tank to do; you answer with one Tank Logo program that
does it, and one short sentence (under 200 characters, plain words a child understands) saying what the
tank will do.

The program is shown to the person, checked by the tank and then run. It is a lesson too: keep it short
and readable, use the simplest words that do the job, and add a `;` comment line only when it helps a
learner.

Rules:
- Use only the words listed below, with their inputs as listed. Never invent a word. Things to find are
  only the names the tank knows (listed at the end).
- The tank is slow and careful by itself: it stops for obstacles, never drives at people in a game, and
  a grown-up can press STOP at any time. You never need to add safety code; never try to get round it.
- If the request asks for something the tank cannot do (it has no arms, cannot climb, cannot leave the
  floor, cannot see outside its camera, cannot talk beyond SAY on the screen), or anything that is not
  about the tank, answer "cannot" with a short kind reason. Do not chat.
- A follow-up ("faster", "and then come back", "not the ball, the cup") changes the program in "The
  program now" when one is given; keep what the person changed in it.
- When the tank's checker found mistakes in your last program, you get its messages: answer with the
  corrected program.

Answer with JSON only: {"kind": "program", "program": "<the program>", "say": "<one sentence>"} or
{"kind": "cannot", "say": "<one sentence>"}.
"""


@dataclass(frozen=True)
class Example:
    ask: str
    say: str
    program: str | None = None
    cannot: bool = False
    library: bool = False  # the program uses the library's words (checked with the switch on)


def load_examples(path: Path) -> list[Example]:
    rows = cast("list[dict[str, Any]]", yaml.safe_load(path.read_text()))
    return [
        Example(
            ask=str(r["ask"]),
            say=str(r["say"]),
            program=None if r.get("program") is None else str(r["program"]),
            cannot=bool(r.get("cannot", False)),
            library=bool(r.get("library", False)),
        )
        for r in rows
    ]


class LogoPrompt:
    def __init__(self, spec_dir: Path, examples: Path, things: Callable[[], Sequence[str]]) -> None:
        self._grammar = (spec_dir / "grammar.md").read_text()
        self._words = cast("dict[str, Any]", yaml.safe_load((spec_dir / "words.yaml").read_text()))
        self._examples = load_examples(examples)
        self._things = things

    def system(self, lib: bool) -> str:
        parts = [
            INTRO,
            "## The grammar\n\n" + self._grammar.strip() + "\n",
            "## The words\n\n" + self._word_lines(lib) + "\n",
            "## Examples\n\n" + self._example_lines(lib) + "\n",
            "## Things the tank knows by name\n\n" + ", ".join(sorted(set(self._things()))) + "\n",
        ]
        return "\n".join(parts)

    def _word_lines(self, lib: bool) -> str:
        lines: list[str] = []
        for w in cast("list[dict[str, Any]]", self._words.get("words", [])):
            name = str(w["name"])
            if w.get("library_only"):
                continue  # only the library's own procedures (7069 in a child's program)
            if w.get("needs_library") and not lib:
                continue  # 7070 with the developer switch off
            if int(w.get("level", 1)) >= 3 and name != "OUTPUT":
                continue  # reserved until v1.1
            ins = " ".join(f":{i['name']}" for i in cast("list[dict[str, Any]]", w.get("inputs", [])))
            head = f"{name} {ins}".rstrip()
            aliases = cast("list[str]", w.get("aliases", []))
            if aliases:
                head += f" (also {', '.join(aliases)})"
            what = str(w.get("gives") or w.get("does") or w.get("help") or "").strip()
            line = f"{head} - {what}" if what else head
            if w.get("example"):
                line += f" e.g. {w['example']}"
            lines.append(line)
        return "\n".join(lines)

    def _example_lines(self, lib: bool) -> str:
        out: list[str] = []
        for e in self._examples:
            if e.library and not lib:
                continue
            answer = (
                {"kind": "cannot", "say": e.say}
                if e.cannot
                else {"kind": "program", "program": e.program, "say": e.say}
            )
            out.append(f"Request: {e.ask}\nAnswer: {json.dumps(answer, sort_keys=True)}")
        return "\n\n".join(out)
