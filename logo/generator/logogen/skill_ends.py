"""How an engine word ends on the tank (SkillEnd, Tank Logo LLD §24.2 / §34): one row per ending, in the enum's
order, with the skill_failed reason the engine sends for it and the Logo code it ends the program with. The bridge,
the runner tests and the engine all read this one table (review 2026-12-25 P3)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

PLACEHOLDER = re.compile(r"\{(\w+)\}")
LINE = " on line {line}"  # the engine's /ai page has no line: the sentence is said without it


@dataclass(frozen=True)
class SkillEndRow:
    end: str  # the SkillEnd's name: not_found -> kNotFound
    reason: str  # skill_failed's reason ("" = a tank-side ending, nothing on the wire)
    code: int  # the Logo error it ends the program with (0 = the program goes on)

    @property
    def cpp(self) -> str:
        return "k" + "".join(p.capitalize() for p in self.end.split("_"))


def reason_text(text: str) -> str:
    """The error's sentence as the engine says it: without its line; only {thing} may be left to fill in."""
    said = text.replace(LINE, "")
    left = set(PLACEHOLDER.findall(said)) - {"thing"}
    if left:
        raise ValueError(
            f"skill_ends: {text!r} has a placeholder the engine cannot fill: {sorted(left)}"
        )
    return said


def _row(raw: dict[str, Any], errors: dict[int, str]) -> SkillEndRow:
    if set(raw) - {"end", "reason", "code"}:
        raise ValueError(
            f"skill_ends: {raw} has unknown fields {sorted(set(raw) - {'end', 'reason', 'code'})}"
        )
    row = SkillEndRow(end=str(raw["end"]), reason=str(raw.get("reason", "")), code=int(raw["code"]))
    if row.reason and not row.code:
        raise ValueError(f"skill_ends: {row.end} sends {row.reason} but ends with no error")
    if row.code and row.code not in errors:
        raise ValueError(f"skill_ends: {row.end} ends with no error {row.code}")
    if row.reason:
        reason_text(errors[row.code])
    return row


def load_skill_ends(raw: list[dict[str, Any]], errors: dict[int, str]) -> list[SkillEndRow]:
    rows = [_row(r, errors) for r in raw]
    for what, names in (
        ("end", [r.end for r in rows]),
        ("reason", [r.reason for r in rows if r.reason]),
    ):
        twice = sorted({n for n in names if names.count(n) > 1})
        if twice:
            raise ValueError(f"skill_ends: {what} {twice} twice")
    return rows
