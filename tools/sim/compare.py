"""The sim comparison (AI engine LLD §31.6, Plan S1): a set of cases run through the laptop Logo runner.

    python tools/sim/compare.py SET.yaml --library off|on|both --out DIR [--only CASE] [--runs N]

Each case: a free port, host_link.py (the runner), `cq-drive serve --sim ROOM`, a wall limit of the
word's limit + 120 s (then `timeout`). Writes DIR/results.jsonl (one line per case and version) and
DIR/table.md; `both` runs each case off then on (the same seed) and the table gains a pass column (Tank Logo
LLD §31.9). --runs N (default 3, design-notes §307): each case and version N times, in DIR/CASE/VERSION/rK,
judged on a summary of each side (`summary`). Real time: run it on a quiet laptop (README.md) - a 7052 while
the laptop starved a canary process (a wake > 100 ms late) is marked `stalled`, not a result.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import signal
import socket
import statistics
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

HERE = Path(__file__).resolve().parent
TOP = HERE.parents[1]
ENGINE_DIR = TOP / "ai-engine"
ROOMS = ENGINE_DIR / "sim" / "rooms"
EDGE_M = 0.25  # a thing this near the area's edge may be located either side (play tolerance)
PAUSE_WINDOW_S = 1.5  # a late canary wake this long before a 7052 marks it stalled
SLOWER_MAX = 1.2  # the library may take this much longer than today's word (Tank Logo LLD §31.9)


@dataclass(frozen=True)
class Case:
    name: str
    room: str
    word: str  # find / outside / walled / wander / explore
    start: int  # -1: the room's walled-in start
    thing: int  # -1: the room's thing outside the area
    program: str
    limit_s: float
    expect: list[int]  # the codes a pass ends with


def load_set(path: Path) -> dict[str, Any]:
    s = yaml.safe_load(path.read_text())
    if not isinstance(s, dict):
        raise ValueError(f"{path}: not a set")
    return s  # pyright: ignore[reportUnknownVariableType]


def _room(name: str) -> dict[str, Any]:
    r = yaml.safe_load((ROOMS / f"{name}.yaml").read_text())
    assert isinstance(r, dict)
    return r  # pyright: ignore[reportUnknownVariableType]


def _area(room: dict[str, Any]) -> str:
    return f"{float(room['area_m']) / 2:g}"


def cases(s: dict[str, Any]) -> list[Case]:
    out: list[Case] = []
    lim: dict[str, float] = s["limit_s"]
    for name in s["rooms"]:
        room = _room(name)
        area = f"AREA {_area(room)}\n"
        things: list[dict[str, Any]] = room["things"]
        for k in range(len(room["starts"])):
            for j, t in enumerate(things):
                prog = f'{area}FIND "{t["cls"]}\n'
                d = math.dist(room["starts"][k][:2], (t["x"], t["y"])) - float(room["area_m"]) / 2
                # beyond AREA's radius: outside (or never seen); near the edge the located spot decides
                expect = [0] if d <= -EDGE_M else [7054, 7050] if d > EDGE_M else [0, 7054, 7050]
                out.append(Case(f"{name}-find-s{k}-t{j}", name, "find", k, j, prog, lim["find"], expect))
        find0 = f'{area}FIND "{things[0]["cls"]}\n'
        out.append(Case(f"{name}-outside", name, "outside", 0, -1, find0, lim["outside"], [7054]))
        out.append(Case(f"{name}-walled", name, "walled", -1, 0, find0, lim["walled"], [7024, 7050]))
        for k in s["roam_starts"]:
            wander = f"{area}WANDER {s['wander_s']}\n"
            out.append(Case(f"{name}-wander-s{k}", name, "wander", k, 0, wander, lim["wander"], [0]))
            out.append(
                Case(f"{name}-explore-s{k}", name, "explore", k, 0, f"{area}EXPLORE\n", lim["explore"], [0])
            )
    return out


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _engine_cmd(case: Case, port: int, seed: int, folder: Path) -> list[str]:
    cmd = [sys.executable, "-u", "-c", "from conqueror_ai.app.drive import main; main()", "serve", "--sim"]
    cmd += [case.room, "--sim-start", str(case.start), "--sim-thing", str(case.thing)]
    return [*cmd, "--host", f"127.0.0.1:{port}", "--seed", str(seed), "--record", str(folder)]


def _stop(p: subprocess.Popen[Any]) -> None:
    """The process and everything it started (its own process group)."""
    if p.poll() is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        os.killpg(p.pid, signal.SIGTERM)
    try:
        p.wait(5)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()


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


def _row(case: Case, version: str, seconds: float) -> dict[str, Any]:
    return {
        "case": case.name,
        "version": version,
        "code": None,
        "seconds": round(seconds, 1),
        "touches": None,
        "visited": None,
        "edges_left": None,
        "why": "",
    }


def _read_result(folder: Path, row: dict[str, Any]) -> bool:
    """The run's touches and cells visited from the engine's result.json (Plan K6, review S2: data, not log
    lines; the totals count a word the bridge ended too), the last word's edges left. False - no result."""
    f = folder / "result.json"
    try:
        got: dict[str, Any] = json.loads(f.read_text()) if f.exists() else {}
    except json.JSONDecodeError:
        got = {}
    totals = cast("dict[str, Any]", got.get("totals") or {})
    if "touches" not in totals or "visited" not in totals:
        return False
    row["touches"], row["visited"] = int(totals["touches"]), int(totals["visited"])
    words = cast("list[dict[str, Any]]", got.get("words") or [])
    if words:
        row["edges_left"] = words[-1].get("edges_left")
    return True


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
        _stop(link)
        _stop(engine)
        _stop(canary)
    row = _row(case, version, time.monotonic() - t0)
    if run is not None:
        row["run"] = run
    got_result = _read_result(folder, row)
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
    out["runs"] = len(rows)
    return out


def _cell(r: dict[str, Any] | None) -> str:
    if r is None:
        return ""
    code = "—" if r["code"] is None else str(r["code"])
    parts = [f"{code} · {r['seconds']} s"]
    parts += [f"{k} {r[k]}" for k in ("touches", "visited", "edges_left") if r.get(k) is not None]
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
    p.add_argument("--runs", type=int, default=3, help="runs per case and version, judged on medians")
    args = p.parse_args()
    s = load_set(args.set)
    todo = [c for c in cases(s) if args.only in (None, c.name)]
    if not todo:
        sys.exit(f"no case {args.only}")
    args.out.mkdir(parents=True, exist_ok=True)
    versions = ["off", "on"] if args.library == "both" else [args.library]
    rows: list[dict[str, Any]] = []
    with (args.out / "results.jsonl").open("a") as f:
        for c in todo:
            for k in range(1, args.runs + 1):
                for v in versions:
                    run = None if args.runs == 1 else k
                    row = run_case(c, v, args.out, seed=int(s.get("seed", 0)), run=run)
                    rows.append(row)
                    f.write(json.dumps(row) + "\n")
                    f.flush()
                    print(json.dumps(row), flush=True)
    (args.out / "table.md").write_text(table(rows, {c.name: c for c in todo}))


if __name__ == "__main__":
    main()
