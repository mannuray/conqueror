"""The sim's case set and what every round shares (AI engine LLD §31.6 / §42.5): the cases from a set file
and the rooms, a case's folder, its row, reading its result.json, stopping a process group (compare.py)."""

from __future__ import annotations

import contextlib
import json
import math
import os
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

HERE = Path(__file__).resolve().parent
TOP = HERE.parents[1]
ENGINE_DIR = TOP / "ai-engine"
ROOMS = ENGINE_DIR / "sim" / "rooms"
EDGE_M = 0.25  # a thing this near the area's edge may be located either side (play tolerance)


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


def stop(p: subprocess.Popen[Any]) -> None:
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


def new_row(case: Case, version: str, seconds: float) -> dict[str, Any]:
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


def read_result(folder: Path, row: dict[str, Any]) -> bool:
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


def case_folder(out: Path, case: Case, version: str, run: int | None) -> Path:
    folder = out / case.name / version
    if run is not None:
        folder = folder / f"r{run}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder
