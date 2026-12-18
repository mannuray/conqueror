"""The sim comparison (AI engine LLD §31.6, Plan S1): a set of cases run through the laptop Logo runner.

    python tools/sim/compare.py SET.yaml --library off --out DIR [--only CASE]

Each case: a free port, host_link.py (the runner), `cq-drive serve --sim ROOM`, a wall limit of the
word's limit + 120 s (then `timeout`). Writes DIR/results.jsonl (one line per case and version) and
DIR/table.md. Real time: run it on a quiet laptop (README.md) - a 7052 while the laptop starved a canary
process (a wake > 100 ms late) is marked `stalled`, not a result.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
TOP = HERE.parents[1]
ENGINE_DIR = TOP / "ai-engine"
ROOMS = ENGINE_DIR / "sim" / "rooms"
EDGE_M = 0.25  # a thing this near the area's edge may be located either side (play tolerance)
PAUSE_WINDOW_S = 1.5  # a late canary wake this long before a 7052 marks it stalled
RESULT = re.compile(r"sim: word \S+ \S+ result (\S+) touches (\d+) visited (\d+) edges_left (\d+)")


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


def _engine_cmd(case: Case, port: int, seed: int) -> list[str]:
    cmd = [sys.executable, "-u", "-c", "from conqueror_ai.app.drive import main; main()", "serve", "--sim"]
    cmd += [case.room, "--sim-start", str(case.start), "--sim-thing", str(case.thing)]
    return [*cmd, "--host", f"127.0.0.1:{port}", "--seed", str(seed)]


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


def _read_engine(log: Path, row: dict[str, Any]) -> None:
    for m in RESULT.finditer(log.read_text() if log.exists() else ""):
        row["touches"], row["visited"], row["edges_left"] = int(m[2]), int(m[3]), int(m[4])


def run_case(
    case: Case,
    version: str,
    out: Path,
    wall_s: float | None = None,
    engine_cmd: list[str] | None = None,
    seed: int = 0,
) -> dict[str, Any]:
    folder = out / case.name / version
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
            engine_cmd or _engine_cmd(case, port, seed),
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
    _read_engine(log, row)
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
    rec = folder / "run.jsonl"
    end_mono = _end_mono(rec) if rec.exists() else None
    if row["code"] == 7052 and end_mono is not None and laptop_late(folder / "canary.log", end_mono):
        row["why"] = "stalled"
    elif row["code"] not in case.expect:
        row["why"] = f"expected {' / '.join(map(str, case.expect))}"
    return row


def _cell(r: dict[str, Any] | None) -> str:
    if r is None:
        return ""
    code = "—" if r["code"] is None else str(r["code"])
    parts = [f"{code} · {r['seconds']} s"]
    parts += [f"{k} {r[k]}" for k in ("touches", "visited", "edges_left") if r.get(k) is not None]
    if r.get("why"):
        parts.append(f"**{r['why']}**")
    return ", ".join(parts)


def table(rows: list[dict[str, Any]]) -> str:
    versions = list(dict.fromkeys(r["version"] for r in rows))
    by: dict[tuple[str, str], dict[str, Any]] = {(r["case"], r["version"]): r for r in rows}
    lines = ["| case | " + " | ".join(versions) + " |", "|---|" + "---|" * len(versions)]
    for case in dict.fromkeys(r["case"] for r in rows):
        lines.append(f"| {case} | " + " | ".join(_cell(by.get((case, v))) for v in versions) + " |")
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("set", type=Path)
    p.add_argument("--library", default="off", choices=["off", "on", "both"])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--only", default=None, help="one case by name")
    args = p.parse_args()
    if args.library != "off":
        sys.exit("no library yet (Plan 2): --library off")
    s = load_set(args.set)
    todo = [c for c in cases(s) if args.only in (None, c.name)]
    if not todo:
        sys.exit(f"no case {args.only}")
    args.out.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    with (args.out / "results.jsonl").open("a") as f:
        for c in todo:
            row = run_case(c, "off", args.out, seed=int(s.get("seed", 0)))
            rows.append(row)
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(json.dumps(row), flush=True)
    (args.out / "table.md").write_text(table(rows))


if __name__ == "__main__":
    main()
