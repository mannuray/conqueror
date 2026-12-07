"""ask_time.py's pure parts (Plan N11 Task 10)."""

from __future__ import annotations

import json
from pathlib import Path

from ask_time import QUESTIONS, ask_program, drive_gaps, stats


def test_stats_median_p90_max() -> None:
    assert stats([0.1 * i for i in range(1, 11)]) == (0.55, 0.91, 1.0)
    assert stats([]) is None


def test_ask_program_says_each_answer() -> None:
    assert ask_program("EDGES", 3) == 'AREA 2\nLOOKFOR "ball\nREPEAT 3 [SAY EDGES]\n'
    assert all(q for q in QUESTIONS) and "UNSEEN" in QUESTIONS


def test_drive_gaps_from_a_words_log(tmp_path: Path) -> None:
    log = tmp_path / "decisions.jsonl"
    lines: list[dict[str, object]] = [
        {"mission": {}},
        *({"now_s": t} for t in (0.0, 0.1, 0.35, 0.4)),
    ]
    log.write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    gaps = drive_gaps(log)
    assert [round(g, 2) for g in gaps] == [0.1, 0.25, 0.05]
