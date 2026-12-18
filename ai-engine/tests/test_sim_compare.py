"""tools/sim/compare.py (AI engine LLD §31.6, Plan S1): today's comparison set, its table, a case that
never ends.

No real runs here (the real ones need a quiet laptop - tools/sim/README.md)."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "sim"))

import compare  # noqa: E402

SET = ROOT / "tools" / "sim" / "sets" / "today.yaml"


def test_case_list_counts() -> None:
    cases = compare.cases(compare.load_set(SET))
    words = [c.word for c in cases]
    assert len(cases) == 42
    assert words.count("find") == 24
    assert words.count("outside") == 3
    assert words.count("walled") == 3
    assert words.count("wander") == 6
    assert words.count("explore") == 6
    assert len({c.name for c in cases}) == 42
    first = next(c for c in cases if c.name == "open-find-s0-t0")
    assert first.program == 'AREA 2\nFIND "ball\n'
    assert (first.start, first.thing) == (0, 0)
    outside = next(c for c in cases if c.name == "open-outside")
    assert (outside.start, outside.thing, outside.expect) == (0, -1, [7054])
    walled = next(c for c in cases if c.name == "open-walled")
    assert (walled.start, walled.expect) == (-1, [7024, 7050])
    wander = next(c for c in cases if c.word == "wander")
    assert "WANDER 60" in wander.program and wander.limit_s == 60


def test_table_from_results(tmp_path: Path) -> None:
    rows = [
        {
            "case": "open-find-s0-t0",
            "version": "off",
            "code": 0,
            "seconds": 7.1,
            "touches": 0,
            "visited": 12,
            "edges_left": 3,
            "why": "",
        },
        {
            "case": "open-find-s0-t0",
            "version": "on",
            "code": 7050,
            "seconds": 40.2,
            "touches": 1,
            "visited": 30,
            "edges_left": 0,
            "why": "",
        },
    ]
    table = compare.table(rows)
    lines = table.splitlines()
    assert "off" in lines[0] and "on" in lines[0]
    row = next(ln for ln in lines if ln.startswith("| open-find-s0-t0"))
    assert row.index("0 · 7.1 s") < row.index("7050 · 40.2 s")
    assert "touches 1" in row


def test_an_engine_that_never_connects_times_out(tmp_path: Path) -> None:
    case = compare.cases(compare.load_set(SET))[0]
    t0 = time.monotonic()
    row = compare.run_case(case, "off", tmp_path, wall_s=5.0, engine_cmd=["sleep", "999"])
    assert time.monotonic() - t0 < 15
    assert row["code"] is None and row["why"] == "timeout"
    left = subprocess.run(["pgrep", "-f", str(tmp_path)], capture_output=True, text=True).stdout.split()
    assert left == []  # the link, the runner and the engine are all gone


def test_a_7052_after_the_engine_paused_is_stalled(tmp_path: Path) -> None:
    rec = tmp_path / "run.jsonl"
    frames: list[dict[str, object]] = [
        {"mono": 100.0 + 0.1 * i, "dir": "to_runner", "fd": 1, "text": '{"t":"sim_telem"}'} for i in range(20)
    ]
    for i in range(3):  # 0.4 s without a frame, then the engine again
        frames.append({"mono": 102.3 + 0.1 * i, "dir": "to_runner", "fd": 1, "text": '{"t":"sim_telem"}'})
    frames.append({"mono": 102.7, "dir": "from_runner", "fd": 0, "end": {"code": 7052}})
    rec.write_text("\n".join(json.dumps(f) for f in frames) + "\n")
    assert compare.engine_paused(rec)
    # its telemetry kept coming to the end, only its drives stopped: a real 7052
    steady: list[dict[str, object]] = [
        {"mono": 100.0 + 0.1 * i, "dir": "to_runner", "fd": 1, "text": '{"t":"sim_telem"}'} for i in range(27)
    ]
    steady.append({"mono": 102.7, "dir": "from_runner", "fd": 0, "end": {"code": 7052}})
    rec.write_text("\n".join(json.dumps(f) for f in steady) + "\n")
    assert not compare.engine_paused(rec)


@pytest.mark.parametrize("library", ["on", "both"])
def test_the_library_is_refused_until_plan_2(library: str, tmp_path: Path) -> None:
    out = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "sim" / "compare.py"),
            str(SET),
            "--library",
            library,
            "--out",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
    )
    assert out.returncode != 0 and "no library yet" in out.stderr
