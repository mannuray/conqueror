"""tools/sim/compare.py (AI engine LLD §31.6, Plan S1): today's comparison set, its table, a case that
never ends.

No real runs here (the real ones need a quiet laptop - tools/sim/README.md)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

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


def test_a_find_expects_what_the_area_allows() -> None:
    """AREA is a radius round the start: a thing beyond it is outside (7054, or 7050 if never seen)."""
    by = {c.name: c for c in compare.cases(compare.load_set(SET))}
    assert by["open-find-s3-t1"].expect == [0]  # 1.20 m, AREA 2
    assert by["open-find-s1-t0"].expect == [7054, 7050]  # 3.86 m
    assert by["room2-find-s1-t0"].expect == [0]  # 1.87 m, AREA 2.5
    assert by["room2-find-s3-t1"].expect == [7054, 7050]  # 4.37 m
    assert by["room2-find-s0-t0"].expect == [0, 7054, 7050]  # 2.69 m: within EDGE_M of AREA 2.5, either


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


def test_a_7052_is_stalled_only_when_the_canary_woke_late(tmp_path: Path) -> None:
    """The engine's own frames cannot tell a starved laptop from a busy engine (a thread holding the GIL
    stops them too): an independent canary process that woke > 100 ms late near the end can."""
    log = tmp_path / "canary.log"
    log.write_text("100.000 late 150\n101.900 late 180\n")
    assert compare.laptop_late(log, end_mono=102.5)  # 0.6 s before the end
    assert not compare.laptop_late(log, end_mono=104.0)  # 2.1 s before: not this end
    log.write_text("")
    assert not compare.laptop_late(log, end_mono=102.5)


def test_the_canary_logs_a_late_wake(tmp_path: Path) -> None:
    log = tmp_path / "canary.log"
    p = compare.start_canary(log)
    try:
        time.sleep(0.3)
        os.kill(p.pid, signal.SIGSTOP)  # the laptop takes it away for 0.4 s
        time.sleep(0.4)
        os.kill(p.pid, signal.SIGCONT)
        time.sleep(0.3)
    finally:
        p.kill()
        p.wait()
    assert compare.laptop_late(log, end_mono=time.monotonic())


# ---- Plan S2: both ways, by Tank Logo LLD §31.9's pass rule
def _r(
    code: int | None,
    s: float,
    touches: int | None = 0,
    visited: int | None = 0,
    edges: int | None = 0,
    why: str = "",
) -> dict[str, object]:
    return {
        "code": code,
        "seconds": s,
        "touches": touches,
        "visited": visited,
        "edges_left": edges,
        "why": why,
    }


def _case(word: str) -> compare.Case:
    return compare.Case(f"open-{word}", "open", word, 0, 0, "", 60.0, [0])


def test_both_ways_compares_by_the_pass_rule() -> None:
    off = _r(0, 10.0)
    assert compare.verdict(_case("find"), off, _r(0, 11.0)) == "pass"  # 1.1x
    assert compare.verdict(_case("find"), off, _r(0, 13.0)).startswith("fail")  # 1.3x
    assert compare.verdict(_case("find"), off, _r(0, 9.0, touches=1)).startswith("fail")  # a touch
    assert compare.verdict(_case("find"), off, _r(7050, 9.0)).startswith("fail")  # another result
    assert compare.verdict(_case("find"), off, _r(7052, 9.0, why="stalled")) == "again"
    assert compare.verdict(_case("find"), _r(7052, 9.0, why="stalled"), _r(0, 9.0)) == "again"
    assert compare.verdict(_case("outside"), _r(7054, 20.0), _r(7054, 22.0)) == "pass"


def test_wander_needs_as_many_cells_and_explore_no_edges_left() -> None:
    assert compare.verdict(_case("wander"), _r(0, 60.0, visited=50), _r(0, 60.0, visited=52)) == "pass"
    assert compare.verdict(_case("wander"), _r(0, 60.0, visited=50), _r(0, 60.0, visited=49)).startswith(
        "fail"
    )
    assert compare.verdict(_case("explore"), _r(0, 30.0, edges=0), _r(0, 30.0, edges=0)) == "pass"
    assert compare.verdict(_case("explore"), _r(0, 30.0, edges=0), _r(0, 30.0, edges=2)).startswith("fail")
    assert compare.verdict(_case("explore"), _r(0, 30.0, edges=3), _r(0, 30.0, edges=2)) == "pass"


def test_the_table_has_a_pass_column() -> None:
    rows = [
        {"case": "open-find", "version": "off", **_r(0, 10.0)},
        {"case": "open-find", "version": "on", **_r(0, 11.0)},
    ]
    t = compare.table(rows, {"open-find": _case("find")})
    assert t.splitlines()[0] == "| case | off | on | pass |"
    assert t.splitlines()[2].endswith("| pass |")


def _result(folder: Path, words: list[dict[str, object]], touches: int, visited: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    body = {"words": words, "totals": {"touches": touches, "visited": visited}, "end": None, "slow_ticks": {}}
    (folder / "result.json").write_text(json.dumps(body))


def test_edges_left_minus_one_is_read(tmp_path: Path) -> None:
    _result(tmp_path, [{"word": 3, "skill": "explore", "result": "done", "edges_left": -1}], 0, 4)
    row = compare.new_row(_case("explore"), "on", 1.0)  # pyright: ignore[reportPrivateUsage]
    assert compare.read_result(tmp_path, row)  # pyright: ignore[reportPrivateUsage]
    assert row["edges_left"] == -1


def test_a_run_of_many_words_takes_the_runs_totals(tmp_path: Path) -> None:
    words: list[dict[str, object]] = [
        {"word": 1, "skill": "goto", "result": "done", "edges_left": 5},
        {"word": 2, "skill": "goto", "result": "done", "edges_left": 2},
        {"word": 3, "skill": "goto", "result": "ended:deadman", "edges_left": 2},  # the bridge ended it
    ]
    _result(tmp_path, words, 3, 9)
    row = compare.new_row(_case("find"), "on", 1.0)  # pyright: ignore[reportPrivateUsage]
    assert compare.read_result(tmp_path, row)  # pyright: ignore[reportPrivateUsage]
    assert (row["touches"], row["visited"], row["edges_left"]) == (3, 9, 2)


def test_a_missing_result_is_an_error(tmp_path: Path) -> None:
    """Plan K6 (review S2): no result.json, or one without totals, is an error - never a pass or a skip."""
    row = compare.new_row(_case("find"), "on", 1.0)  # pyright: ignore[reportPrivateUsage]
    assert not compare.read_result(tmp_path, row)  # pyright: ignore[reportPrivateUsage]
    (tmp_path / "result.json").write_text('{"words": []}')
    assert not compare.read_result(tmp_path, row)  # pyright: ignore[reportPrivateUsage]
    assert row["touches"] is None
    case = compare.cases(compare.load_set(SET))[0]
    got = compare.run_case(case, "off", tmp_path, wall_s=1.0, engine_cmd=["sleep", "999"])
    assert got["why"] != ""


def test_summary_takes_medians_the_common_code_and_the_most_touches() -> None:
    """design-notes §307: one run is too noisy to judge - three, judged on a summary of each side."""
    s = compare.summary(
        [
            _r(0, 50.0, touches=0, visited=30, edges=0),
            _r(0, 168.0, touches=1, visited=80, edges=2),
            _r(7050, 55.0, touches=0, visited=33, edges=0),
        ]
    )
    assert (s["code"], s["seconds"], s["touches"], s["visited"], s["edges_left"]) == (0, 55.0, 1, 33, 0)
    assert s["runs"] == 3


def test_summary_leaves_out_stalled_runs_and_is_again_when_all_are() -> None:
    s = compare.summary([_r(7052, 9.0, why="stalled"), _r(0, 20.0), _r(0, 30.0)])
    assert (s["code"], s["seconds"], s["why"]) == (0, 25.0, "")
    s = compare.summary([_r(7052, 9.0, why="stalled"), _r(7052, 8.0, why="stalled")])
    assert s["why"] == "stalled"
    assert compare.verdict(_case("find"), _r(0, 10.0), s) == "again"


def test_the_table_judges_the_summaries() -> None:
    rows = [{"case": "open-find", "version": "off", **_r(0, 10.0)} for _ in range(3)]
    rows += [{"case": "open-find", "version": "on", **_r(0, s)} for s in (11.0, 40.0, 11.5)]
    line = compare.table(rows, {"open-find": _case("find")}).splitlines()[2]
    assert "11.5 s" in line and "3 runs" in line
    assert line.endswith("| pass |")


def test_runs_go_in_their_own_folders(tmp_path: Path) -> None:
    case = compare.cases(compare.load_set(SET))[0]
    row = compare.run_case(case, "off", tmp_path, wall_s=1.0, engine_cmd=["sleep", "999"], run=2)
    assert (tmp_path / case.name / "off" / "r2" / "program.logo").exists()
    assert row["run"] == 2


# ---- Plan K6 Task 5: the round in virtual time (AI engine LLD §42.5)
RUNNER = ROOT / "tools" / "sim" / "bin" / "cq-logo-run"


def test_parallel_cases_keep_their_own_folders(tmp_path: Path) -> None:
    """Two cases at once (-j 2): each its own folder, program and record - never one shared."""
    todo = compare.cases(compare.load_set(SET))[:2]
    rnd = compare.Round(tmp_path, jobs=2, engine=["sleep", "0.2"])
    rows = compare.run_round(todo, ["off"], 1, rnd)
    assert sorted(r["case"] for r in rows) == sorted(c.name for c in todo)
    for c in todo:
        assert (tmp_path / c.name / "off" / "program.logo").read_text() == c.program
    cmds = [compare.virtual_cmd(c, "off", 0, tmp_path / c.name / "off") for c in todo]
    records = [cmd[cmd.index("--record") + 1] for cmd in cmds]
    assert len(set(records)) == 2
    assert all(r["why"] == "no result" for r in rows)  # a stand-in engine wrote none: an error, never a pass


def test_virtual_is_one_run_per_case_without_a_canary(tmp_path: Path) -> None:
    assert compare.runs_for("virtual", None) == 1
    case = compare.cases(compare.load_set(SET))[0]
    cmd = compare.virtual_cmd(case, "on", 7, tmp_path)
    assert cmd[cmd.index("--clock") + 1] == "virtual" and cmd[cmd.index("--sim-library") + 1] == "on"
    assert cmd[cmd.index("--seed") + 1] == "7" and "--host" not in cmd
    compare.run_round([case], ["off"], 1, compare.Round(tmp_path, engine=["true"]))
    assert not list(tmp_path.rglob("canary.log")) and not list(tmp_path.rglob("r1"))


def test_real_clock_keeps_three_runs_and_the_canary() -> None:
    assert compare.runs_for("real", None) == 3
    assert compare.runs_for("real", 1) == compare.runs_for("virtual", 1) == 1


def test_a_virtual_case_runs(tmp_path: Path) -> None:
    if not RUNNER.exists():
        import pytest

        pytest.skip("cq-logo-run not built (tools/sim/build_runner.sh)")
    case = next(c for c in compare.cases(compare.load_set(SET)) if c.name == "open-find-s0-t0")
    row = compare.run_virtual_case(case, "off", compare.Round(tmp_path))
    assert row["code"] == 0 and row["why"] == "", row
    assert row["slow"] is not None and row["touches"] == 0


def test_a_relative_out_folder_reaches_the_engine_whole(tmp_path: Path) -> None:
    """compare.py runs from the repo top, the engine in ai-engine/: the paths it gets are absolute."""
    here = Path.cwd()
    os.chdir(tmp_path)
    try:
        case = compare.cases(compare.load_set(SET))[0]
        cmd = compare.virtual_cmd(case, "off", 0, Path("out") / case.name)
    finally:
        os.chdir(here)
    assert Path(cmd[cmd.index("--sim-program") + 1]).is_absolute()
    assert Path(cmd[cmd.index("--record") + 1]).is_absolute()


def test_a_relative_out_folder_reaches_the_real_engine_whole(tmp_path: Path) -> None:
    """The real-clock engine runs in ai-engine/ too: its --record folder is a whole path (review K6 I1)."""
    here = Path.cwd()
    os.chdir(tmp_path)
    try:
        case = compare.cases(compare.load_set(SET))[0]
        cmd = compare._engine_cmd(case, 8765, 0, Path("out") / case.name)  # pyright: ignore[reportPrivateUsage]
    finally:
        os.chdir(here)
    assert Path(cmd[cmd.index("--record") + 1]).is_absolute()


def test_each_row_is_kept_as_its_case_ends(tmp_path: Path) -> None:
    """A round stopped part way keeps its finished rows: run_round writes each as it ends (review K6 I2)."""
    todo = compare.cases(compare.load_set(SET))[:3]
    rnd = compare.Round(tmp_path, jobs=2, engine=["sleep", "0.1"])
    rows = compare.run_round(todo, ["off"], 1, rnd)
    kept = [json.loads(line) for line in (tmp_path / "results.jsonl").read_text().splitlines()]
    assert sorted(r["case"] for r in kept) == sorted(r["case"] for r in rows) == sorted(c.name for c in todo)
