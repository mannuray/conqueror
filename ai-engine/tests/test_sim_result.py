"""The sim's results as data (Plan K6 Task 1, AI engine LLD §42.2): result.json, not log lines."""

from __future__ import annotations

import json
from pathlib import Path

from conqueror_ai.app.sim_result import SimResult, read_result


def test_result_json_has_the_totals(tmp_path: Path) -> None:
    r = SimResult()
    r.word({"word": 1, "skill": "find", "result": "done", "touches": 0, "visited": 3, "edges_left": 2})
    r.set_totals(1, 7)
    r.write(tmp_path)
    got = json.loads((tmp_path / "result.json").read_text())
    assert got["totals"] == {"touches": 1, "visited": 7}
    assert got["words"][0]["skill"] == "find"
    back = read_result(tmp_path)
    assert back is not None and back.totals == {"touches": 1, "visited": 7} and back.words == r.words


def test_no_result_file_is_none(tmp_path: Path) -> None:
    assert read_result(tmp_path) is None
    (tmp_path / "result.json").write_text('{"words": []}')  # no totals: not a result
    assert read_result(tmp_path) is None
