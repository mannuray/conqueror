"""A sim run in virtual time (Plan K6 Task 4, AI engine LLD §42): `cq-drive serve --sim ROOM --clock virtual
--sim-program FILE` starts the laptop runner itself and steps it; the same case gives the same run whatever
else the laptop is doing. Skipped without the built runner (tools/sim/build_runner.sh)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import types
from pathlib import Path
from typing import Any, cast

import pytest

from conqueror_ai.adapters.runner_pipe import RUNNER

ENGINE_DIR = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(
    not RUNNER.exists(), reason="cq-logo-run not built (tools/sim/build_runner.sh)"
)
WALL_KEYS = {"wall", "slow_ticks", "started", "seen_wall_s"}


def _cmd(program: Path, record: Path, room: str = "open") -> list[str]:
    cmd = [
        sys.executable,
        "-u",
        "-c",
        "from conqueror_ai.app.drive import main; main()",
        "serve",
        "--sim",
        room,
    ]
    cmd += ["--sim-start", "0", "--sim-thing", "0", "--seed", "0", "--clock", "virtual"]
    return [*cmd, "--sim-program", str(program), "--record", str(record)]


def _run(program: Path, record: Path, hash_seed: str) -> dict[str, object]:
    env = {**os.environ, "PYTHONHASHSEED": hash_seed}
    out = subprocess.run(
        _cmd(program, record), cwd=ENGINE_DIR, env=env, capture_output=True, text=True, timeout=600
    )
    assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-2000:]
    return json.loads((record / "result.json").read_text())


def _no_wall(x: object) -> object:
    if isinstance(x, dict):
        d = cast("dict[str, object]", x)
        return {k: _no_wall(v) for k, v in d.items() if k not in WALL_KEYS}
    if isinstance(x, list):
        return [_no_wall(v) for v in cast("list[object]", x)]
    return x


def _decisions(record: Path) -> list[object]:
    rows: list[object] = []
    for f in sorted(record.glob("word-*/decisions.jsonl")):
        rows += [_no_wall(json.loads(ln)) for ln in f.read_text().splitlines() if ln.strip()]
    return rows


def test_a_find_runs_in_virtual_time(tmp_path: Path) -> None:
    prog = tmp_path / "find.logo"
    prog.write_text('AREA 2\nFIND "ball\n')
    got = cast("dict[str, Any]", _run(prog, tmp_path / "rec", "0"))
    assert got["end"]["code"] == 0, got
    assert [w["result"] for w in got["words"]] == ["done"], got["words"]
    assert got["totals"]["touches"] == 0 and got["totals"]["visited"] > 0


def test_the_same_case_twice_is_the_same(tmp_path: Path) -> None:
    """Two processes, two hash seeds, the second beside a busy CPU: the same result and the same decisions."""
    prog = tmp_path / "find.logo"
    prog.write_text('AREA 2\nFIND "ball\n')
    a = _run(prog, tmp_path / "a", "1")
    hog = subprocess.Popen([sys.executable, "-c", "while True: pass"])
    try:
        b = _run(prog, tmp_path / "b", "2")
    finally:
        hog.kill()
        hog.wait()
    assert _no_wall(a) == _no_wall(b)
    assert _decisions(tmp_path / "a") == _decisions(tmp_path / "b")
    assert _decisions(tmp_path / "a"), "the run recorded its decisions"


def test_no_real_clock_in_a_virtual_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every engine module's time.monotonic raises: a virtual run still ends well (nothing read the real
    clock to decide anything)."""
    from conqueror_ai.app import sim_serve

    def no_clock() -> float:
        raise AssertionError("the real clock was read in a virtual run")

    for name, mod in list(sys.modules.items()):
        if name.startswith("conqueror_ai") and getattr(mod, "time", None) is time:
            fake = types.SimpleNamespace(**{k: getattr(time, k) for k in dir(time) if not k.startswith("__")})
            fake.monotonic = no_clock
            monkeypatch.setattr(mod, "time", fake)
    prog = tmp_path / "find.logo"
    prog.write_text('AREA 2\nFIND "ball\n')
    sim_serve.run_sim_virtual(sim_serve.VirtualCase("open", 0, 0, 0, tmp_path / "rec", prog))
    got = json.loads((tmp_path / "rec" / "result.json").read_text())
    assert got["end"]["code"] == 0, got


def test_the_runner_is_gone_after_the_engine_is_stopped(tmp_path: Path) -> None:
    """compare.py stops a case's engine with SIGTERM: its runner (its own session) ends at its stdin's end."""
    prog = tmp_path / "wander.logo"
    prog.write_text("WANDER 600\n")
    rec = tmp_path / "rec"
    engine = subprocess.Popen(_cmd(prog, rec), cwd=ENGINE_DIR, stdout=subprocess.PIPE, text=True)
    assert engine.stdout is not None
    pid = 0
    for line in engine.stdout:
        if line.startswith("sim: runner pid "):
            pid = int(line.split()[-1])
            break
    assert pid > 0
    time.sleep(1.0)
    engine.send_signal(signal.SIGTERM)
    engine.wait(10)
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    pytest.fail(f"the runner {pid} is still running")
