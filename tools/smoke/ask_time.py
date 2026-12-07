"""How long the map questions take through the bridge, and whether a GOTO's drive frames keep
coming while they are asked (Plan N11 Task 10, design-notes §274.3; the bridge waits kMapAskMs
1000 ms for an answer and stops a lease after 300 ms without a drive frame).

    uv run python ask_time.py asks [--n 50] [--host H]         # the tank stands still
    uv run python ask_time.py drive --record DIR [--host H]    # MOVES THE TANK: stand first

`asks` runs `REPEAT n [SAY <question>]` for each question and times the SAYs on the laptop: the
gap between two SAYs is one question through the bridge and the engine (plus a little of the
runner). `drive` runs a GOTO.FOR with EDGES asked alongside (LAUNCH), then reads the word's
decisions log in the helper's --record folder: one drive frame per tick, so the longest gap
between ticks is the longest gap between frames the engine sent. Needs the skill server
(`cq-drive serve ... --record DIR`) running."""

from __future__ import annotations

import argparse
import itertools
import json
import statistics
import time
from pathlib import Path
from typing import Any

from bridge_echo import WsClient
from logo import _check, run_program  # pyright: ignore[reportPrivateUsage]

QUESTIONS = (
    "POS",
    "UNSEEN",
    "EDGES",
    "WANDERSPOT",
    'MAYBES "ball',
    'GLIMPSES "ball',
    'WHERE "ball',
    'REMEMBER "ball',
    "FREE? [0 50]",
    "INAREA? [0 50]",
)
DRIVE = "AREA 2\nLAUNCH [REPEAT 20 [SAY EDGES]]\nGOTO.FOR [0 100] 10\nSAY ENDED\n"


def stats(xs: list[float]) -> tuple[float, float, float] | None:
    """Median, p90 (nearest rank, interpolated) and max, or None for none."""
    if not xs:
        return None
    s = sorted(xs)
    k = 0.9 * (len(s) - 1)
    lo = int(k)
    p90 = s[lo] + (s[min(lo + 1, len(s) - 1)] - s[lo]) * (k - lo)
    return round(statistics.median(s), 3), round(p90, 3), round(s[-1], 3)


def ask_program(q: str, n: int) -> str:
    return f'AREA 2\nLOOKFOR "ball\nREPEAT {n} [SAY {q}]\n'


def drive_gaps(log: Path) -> list[float]:
    """The gaps between a word's ticks (its first line is the head)."""
    ts = [
        float(d["now_s"]) for d in map(json.loads, log.read_text().splitlines()[1:]) if "now_s" in d
    ]
    return [b - a for a, b in itertools.pairwise(ts)]


def _run(host: str, text: str) -> tuple[list[float], str]:
    """Runs a program; the laptop's times of its SAYs and how it ended."""
    reply = _check(host, text)
    if not reply.get("ok"):
        raise SystemExit(f"check failed: {reply.get('diags')}")
    says: list[float] = []

    def show(line: str) -> None:
        if line.startswith("SAY:"):
            says.append(time.monotonic())

    ws = WsClient(host)
    try:
        ended: dict[str, Any] | None = run_program(ws, int(reply["prog"]), False, show)
    finally:
        ws.close()
    return says, "none" if ended is None else str(ended.get("reason"))


def _asks(host: str, n: int) -> int:
    worst = 0.0
    for q in QUESTIONS:
        says, ended = _run(host, ask_program(q, n))
        st = stats([b - a for a, b in itertools.pairwise(says)])
        if st is None:
            print(f"{q:16s} no answers ({ended})")
            continue
        worst = max(worst, st[1])
        ms = [round(x * 1000) for x in st]
        print(f"{q:16s} median {ms[0]:5d} ms  p90 {ms[1]:5d} ms  max {ms[2]:5d} ms")
    print(f"worst p90 {worst * 1000:.0f} ms (kMapAskMs 1000)")
    return 0 if worst < 1.0 else 1


def _drive(host: str, record: Path) -> int:
    before = set(record.glob("word-*"))
    print("MOVES THE TANK: GOTO.FOR [0 100] 10 with EDGES asked alongside")
    says, ended = _run(host, DRIVE)
    print(f"ended {ended}, {len(says)} SAYs")
    new = sorted(set(record.glob("word-*")) - before, key=lambda p: p.stat().st_mtime)
    if not new:
        print("no word log in the record folder (is the helper running with --record?)")
        return 1
    st = stats(drive_gaps(new[-1] / "decisions.jsonl"))
    if st is None:
        print("the word has no ticks")
        return 1
    ms = [round(x * 1000) for x in st]
    print(f"drive frame gaps: median {ms[0]} ms  p90 {ms[1]} ms  max {ms[2]} ms")
    return 0 if st[2] < 0.3 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="map question times through the bridge (Plan N11)")
    ap.add_argument("cmd", choices=["asks", "drive"])
    ap.add_argument("--host", default="conqueror-bridge.local")
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--record", type=Path, help="drive: the helper's --record folder")
    a = ap.parse_args(argv)
    if a.cmd == "asks":
        return _asks(a.host, a.n)
    if a.record is None:
        ap.error("drive needs --record")
    return _drive(a.host, a.record)


if __name__ == "__main__":
    raise SystemExit(main())
