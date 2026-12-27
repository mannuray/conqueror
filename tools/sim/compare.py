"""The sim comparison (AI engine LLD §31.6 / §42.5, Plans S1 and K6): a set of cases run through the laptop
Logo runner.

    python tools/sim/compare.py SET.yaml --library off|on|both --out DIR [--only CASE] [--runs N]
                                [--clock virtual|real] [-j N]

--clock virtual (the default, Plan K6): each case is `cq-drive serve --sim ROOM --clock virtual
--sim-program FILE` - the engine starts the runner itself and owns the time, so a run is the same whatever
else the laptop does: one run per case, cases in parallel with -j N, no canary. The table's `slow` is the
count of engine ticks of 100 ms CPU or more (virtual time cannot show them as a 7052).
--clock real (the soak run): a free port, host_link.py (the runner), `cq-drive serve --sim ROOM`, a wall
limit of the word's limit + 120 s (then `timeout`); --runs N (default 3, design-notes §307); run it on a quiet
laptop (README.md) - a 7052 while the laptop starved a canary process (a wake > 100 ms late) is `stalled`.
Writes DIR/results.jsonl (one line per case and version) and DIR/table.md; `both` runs each case off then on
(the same seed) and the table gains a pass column (Tank Logo LLD §31.9); with several runs each is in
DIR/CASE/VERSION/rK, judged on a summary of each side (`summary`).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import socket
import statistics
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from sim_cases import (
    ENGINE_DIR,
    HERE,
    Case,
    case_folder,
    cases,
    load_set,
    new_row,
    read_result,
    stop,
)

PAUSE_WINDOW_S = 1.5  # a late canary wake this long before a 7052 marks it stalled
SLOWER_MAX = 1.2  # the library may take this much longer than today's word (Tank Logo LLD §31.9)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _engine_cmd(case: Case, port: int, seed: int, folder: Path) -> list[str]:
    cmd = [sys.executable, "-u", "-c", "from conqueror_ai.app.drive import main; main()", "serve", "--sim"]
    cmd += [case.room, "--sim-start", str(case.start), "--sim-thing", str(case.thing)]
    record = str(folder.resolve())  # the engine runs in ai-engine/: a whole path
    return [*cmd, "--host", f"127.0.0.1:{port}", "--seed", str(seed), "--record", record]


def start_canary(log: Path) -> subprocess.Popen[bytes]:
    """canary.py beside the case: it logs the laptop's late wakes (> 100 ms)."""
    return subprocess.Popen([sys.executable, str(HERE / "canary.py"), str(log)], start_new_session=True)


def laptop_late(log: Path, end_mono: float) -> bool:
    """The canary woke late in the PAUSE_WINDOW_S before the end: the laptop starved everyone, so a 7052
    then says nothing about the words. The engine's own frames cannot tell this apart (a thread holding the
    GIL stops them too)."""
    if not log.exists():
        return False
    for ln in log.read_text().splitlines():
        t = float(ln.split()[0])
        if end_mono - PAUSE_WINDOW_S <= t <= end_mono:
            return True
    return False


def _end_mono(record: Path) -> float | None:
    for ln in record.read_text().splitlines():
        r = json.loads(ln)
        if "end" in r:
            return float(r["mono"])
    return None


@dataclass(frozen=True)
class Round:
    """How a round runs: where, the dice, the clock, how many cases at once; engine - a stand-in command."""

    out: Path
    seed: int = 0
    clock: str = "virtual"
    jobs: int = 1
    engine: list[str] | None = None


def runs_for(clock: str, runs: int | None) -> int:
    """Runs per case: one in virtual time (the same seed, the same run), three in real time (§307)."""
    return runs if runs is not None else 1 if clock == "virtual" else 3


def virtual_cmd(case: Case, version: str, seed: int, folder: Path) -> list[str]:
    folder = folder.resolve()  # the engine runs in ai-engine/: whole paths
    cmd = [sys.executable, "-u", "-c", "from conqueror_ai.app.drive import main; main()", "serve", "--sim"]
    cmd += [case.room, "--sim-start", str(case.start), "--sim-thing", str(case.thing), "--seed", str(seed)]
    cmd += ["--clock", "virtual", "--sim-program", str(folder / "program.logo"), "--sim-library", version]
    return [*cmd, "--record", str(folder)]


def run_virtual_case(case: Case, version: str, rnd: Round, run: int | None = None) -> dict[str, Any]:
    """One case in virtual time: the engine with its own runner; the result from its result.json."""
    folder = case_folder(rnd.out, case, version, run)
    (folder / "program.logo").write_text(case.program)
    t0 = time.monotonic()
    timed_out = False
    with (folder / "engine.log").open("w") as f:
        engine = subprocess.Popen(
            rnd.engine or virtual_cmd(case, version, rnd.seed, folder),
            stdout=f,
            stderr=subprocess.STDOUT,
            cwd=ENGINE_DIR,
            start_new_session=True,
        )
        try:
            engine.wait(case.limit_s * 2 + 120)  # real seconds: a runaway, never a result
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            stop(engine)
    row = new_row(case, version, time.monotonic() - t0)
    row["wall_s"] = row["seconds"]
    if run is not None:
        row["run"] = run
    if not read_result(folder, row):
        row["why"] = "timeout" if timed_out else "no result"  # a missing value is an error (review S2)
        return row
    return _judge_virtual(case, row, json.loads((folder / "result.json").read_text()))


def _judge_virtual(case: Case, row: dict[str, Any], got: dict[str, Any]) -> dict[str, Any]:
    end: dict[str, Any] = got.get("end") or {}
    row["slow"] = cast("dict[str, Any]", got.get("slow_ticks") or {}).get("count")
    if "code" not in end:
        row["why"] = str(end.get("error", "no end line"))
        return row
    row["code"], row["seconds"] = end["code"], end.get("s", row["seconds"])
    if row["code"] not in case.expect:
        row["why"] = f"expected {' / '.join(map(str, case.expect))}"
    return row


def run_round(todo: list[Case], versions: list[str], runs: int, rnd: Round) -> list[dict[str, Any]]:
    """Every case, run and version: in virtual time rnd.jobs at once, in real time one by one. Each row goes
    to rnd.out/results.jsonl (and is printed) as its case ends, so a round stopped part way keeps them."""
    work: list[tuple[Case, str, int | None]] = [
        (c, v, None if runs == 1 else k) for c in todo for k in range(1, runs + 1) for v in versions
    ]
    rows: list[dict[str, Any]] = []
    rnd.out.mkdir(parents=True, exist_ok=True)
    with (rnd.out / "results.jsonl").open("a") as f:

        def keep(row: dict[str, Any]) -> None:
            rows.append(row)
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(json.dumps(row), flush=True)

        if rnd.clock == "real":
            for c, v, k in work:
                keep(run_case(c, v, rnd.out, seed=rnd.seed, run=k))
            return rows
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, rnd.jobs)) as pool:
            jobs = [pool.submit(run_virtual_case, c, v, rnd, k) for c, v, k in work]
            for done in concurrent.futures.as_completed(jobs):
                keep(done.result())
    return rows


def run_case(
    case: Case,
    version: str,
    out: Path,
    wall_s: float | None = None,
    engine_cmd: list[str] | None = None,
    seed: int = 0,
    run: int | None = None,
) -> dict[str, Any]:
    """run: the repeat's number (DIR/CASE/VERSION/rK); None - a single run, DIR/CASE/VERSION."""
    folder = out / case.name / version
    if run is not None:
        folder = folder / f"r{run}"
    folder.mkdir(parents=True, exist_ok=True)
    prog = folder / "program.logo"
    prog.write_text(case.program)
    port = _free_port()
    link_cmd = [sys.executable, str(HERE / "host_link.py"), "--program", str(prog), "--port", str(port)]
    link_cmd += ["--library", version, "--record", str(folder)]
    log = folder / "engine.log"
    t0 = time.monotonic()
    canary = start_canary(folder / "canary.log")
    link = subprocess.Popen(
        link_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True
    )
    time.sleep(0.3)
    with log.open("w") as f:
        engine = subprocess.Popen(
            engine_cmd or _engine_cmd(case, port, seed, folder),
            stdout=f,
            stderr=subprocess.STDOUT,
            cwd=ENGINE_DIR,
            start_new_session=True,
        )
    try:
        text, _ = link.communicate(timeout=wall_s if wall_s is not None else case.limit_s + 120)
    except subprocess.TimeoutExpired:
        text = None
    finally:
        stop(link)
        stop(engine)
        stop(canary)
    row = new_row(case, version, time.monotonic() - t0)
    if run is not None:
        row["run"] = run
    got_result = read_result(folder, row)
    if text is None:
        row["why"] = "timeout"
        return row
    last = [ln for ln in text.splitlines() if ln.startswith("{")]
    end: dict[str, Any] = json.loads(last[-1]) if last else {"error": "no end line"}
    got: dict[str, Any] | None = end.get("end")
    if got is None:
        row["why"] = str(end.get("error", "no end line"))
        return row
    row["code"] = got["code"]
    row["seconds"] = got.get("s", row["seconds"])
    if not got_result:
        row["why"] = "no result"  # a missing value is an error, never a pass (review S2)
        return row
    rec = folder / "run.jsonl"
    end_mono = _end_mono(rec) if rec.exists() else None
    if row["code"] == 7052 and end_mono is not None and laptop_late(folder / "canary.log", end_mono):
        row["why"] = "stalled"
    elif row["code"] not in case.expect:
        row["why"] = f"expected {' / '.join(map(str, case.expect))}"
    return row


def _median(values: list[Any]) -> Any:
    got = [v for v in values if v is not None]
    return (
        None
        if not got
        else statistics.median_low(got)
        if all(isinstance(v, int) for v in got)
        else (round(statistics.median(got), 1))
    )


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """One side of a case over its runs (design-notes §307): the most common code, the median seconds, visited
    and edges left, the most touches (one touch in any run counts). Runs the laptop stalled are left out; all
    stalled - `stalled` (the verdict says again)."""
    ok = [r for r in rows if r.get("why") != "stalled"] or rows
    code = Counter(r["code"] for r in ok).most_common(1)[0][0]
    out = dict(next(r for r in ok if r["code"] == code))
    out.pop("run", None)
    out["seconds"] = _median([r["seconds"] for r in ok])
    out["visited"] = _median([r.get("visited") for r in ok])
    out["edges_left"] = _median([r.get("edges_left") for r in ok])
    touches = [r["touches"] for r in ok if r.get("touches") is not None]
    out["touches"] = max(touches) if touches else None
    slow = [r["slow"] for r in ok if r.get("slow") is not None]
    out["slow"] = max(slow) if slow else None
    out["runs"] = len(rows)
    return out


def _cell(r: dict[str, Any] | None) -> str:
    if r is None:
        return ""
    code = "—" if r["code"] is None else str(r["code"])
    parts = [f"{code} · {r['seconds']} s"]
    parts += [f"{k} {r[k]}" for k in ("touches", "visited", "edges_left", "slow") if r.get(k) is not None]
    if r.get("runs", 1) > 1:
        parts.append(f"{r['runs']} runs")
    if r.get("why"):
        parts.append(f"**{r['why']}**")
    return ", ".join(parts)


def verdict(case: Case, off: dict[str, Any], on: dict[str, Any]) -> str:
    """Tank Logo LLD §31.9: the library's run against today's - the same result, at most SLOWER_MAX x the
    time, no touch; WANDER visits at least as many cells; EXPLORE leaves no edge where today's left none. A
    laptop stall (7052 `stalled`) on either side says nothing: run it again."""
    if "stalled" in (off.get("why"), on.get("why")):
        return "again"
    fails: list[str] = []
    if on["code"] != off["code"]:
        fails.append(f"ended {on['code']}, today {off['code']}")
    if on["seconds"] > SLOWER_MAX * off["seconds"] + 1e-9:
        fails.append(f"{on['seconds'] / max(off['seconds'], 1e-9):.2f}x the time")
    if (on.get("touches") or 0) > 0:
        fails.append(f"touches {on['touches']}")
    if case.word == "wander" and (on.get("visited") or 0) < (off.get("visited") or 0):
        fails.append(f"visited {on.get('visited')} < {off.get('visited')}")
    if case.word == "explore" and off.get("edges_left") == 0 and on.get("edges_left") != 0:
        fails.append(f"edges left {on.get('edges_left')}")
    return "pass" if not fails else "fail: " + "; ".join(fails)


def table(rows: list[dict[str, Any]], by_name: dict[str, Case] | None = None) -> str:
    """One row per case, one column per version; with both versions and the cases, a pass column."""
    versions = list(dict.fromkeys(r["version"] for r in rows))
    runs: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        runs.setdefault((r["case"], r["version"]), []).append(r)
    by = {k: summary(v) for k, v in runs.items()}
    both = by_name is not None and versions == ["off", "on"]
    head = versions + (["pass"] if both else [])
    lines = ["| case | " + " | ".join(head) + " |", "|---|" + "---|" * len(head)]
    for case in dict.fromkeys(r["case"] for r in rows):
        cells = [_cell(by.get((case, v))) for v in versions]
        if both and by_name is not None:
            off, on = by.get((case, "off")), by.get((case, "on"))
            cells.append("" if off is None or on is None else verdict(by_name[case], off, on))
        lines.append(f"| {case} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("set", type=Path)
    p.add_argument("--library", default="off", choices=["off", "on", "both"])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--only", default=None, help="one case by name")
    p.add_argument("--runs", type=int, default=None, help="runs per case and version (virtual 1, real 3)")
    p.add_argument(
        "--clock", default="virtual", choices=["virtual", "real"], help="virtual: the engine's time"
    )
    p.add_argument("-j", "--jobs", type=int, default=1, help="cases at once (virtual time only)")
    args = p.parse_args()
    s = load_set(args.set)
    todo = [c for c in cases(s) if args.only in (None, c.name)]
    if not todo:
        sys.exit(f"no case {args.only}")
    args.out.mkdir(parents=True, exist_ok=True)
    versions = ["off", "on"] if args.library == "both" else [args.library]
    rnd = Round(args.out, int(s.get("seed", 0)), args.clock, args.jobs)
    rows = run_round(todo, versions, runs_for(args.clock, args.runs), rnd)
    (args.out / "table.md").write_text(table(rows, {c.name: c for c in todo}))


if __name__ == "__main__":
    main()
