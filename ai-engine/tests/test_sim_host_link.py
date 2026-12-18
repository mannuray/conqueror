"""tools/sim/host_link.py (bridge LLD R37.2, Plan S1): the laptop Logo runner's bridge socket for the engine.

Runs the real pieces: cq-logo-run (built by tools/sim/build_runner.sh) and `cq-drive serve --sim`.
Skipped when the runner is not built. The FIND run is real time against the 300 ms lease deadman, so a
laptop that starves the engine of CPU ends it 7052 (measured: sim steps of 2.6 ms took up to 296 ms at
load 8.7); it runs only with CQ_SIM_E2E=1."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOST_LINK = ROOT / "tools" / "sim" / "host_link.py"
RUNNER = ROOT / "tools" / "sim" / "bin" / "cq-logo-run"

pytestmark = pytest.mark.skipif(
    not RUNNER.exists(), reason="cq-logo-run not built (tools/sim/build_runner.sh)"
)


def _host_link(program: Path, port: int, record: Path | None = None) -> subprocess.Popen[str]:
    cmd = [sys.executable, str(HOST_LINK), "--program", str(program), "--port", str(port)]
    if record is not None:
        cmd += ["--record", str(record)]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _engine(port: int, out: Path) -> subprocess.Popen[str]:
    cmd = [sys.executable, "-u", "-c", "from conqueror_ai.app.drive import main; main()"]
    cmd += ["serve", "--sim", "open"]
    cmd += ["--sim-start", "0", "--sim-thing", "0", "--host", f"127.0.0.1:{port}", "--seed", "0"]
    f = out.open("w")
    return subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, text=True, cwd=ROOT / "ai-engine")


def _stop(p: subprocess.Popen[str]) -> None:
    if p.poll() is None:
        p.send_signal(signal.SIGINT)
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def _end(stdout: str) -> dict[str, object]:
    last = [ln for ln in stdout.splitlines() if ln.strip()][-1]
    end = json.loads(last)["end"]
    assert isinstance(end, dict)
    return end  # pyright: ignore[reportUnknownVariableType]


@pytest.mark.skipif(
    not os.environ.get("CQ_SIM_E2E"),
    reason="real time: set CQ_SIM_E2E=1 on a quiet laptop (a starved CPU ends it 7052)",
)
def test_find_runs_end_to_end(tmp_path: Path) -> None:
    prog = tmp_path / "find.logo"
    prog.write_text('AREA 2\nFIND "ball\n')
    link = _host_link(prog, 18765, tmp_path / "rec")
    time.sleep(0.5)
    engine = _engine(18765, tmp_path / "engine.log")
    try:
        out, err = link.communicate(timeout=90)
    finally:
        _stop(engine)
        _stop(link)
    assert link.returncode == 0, err
    assert _end(out)["code"] == 0, out[-2000:]
    rec = [json.loads(ln) for ln in (tmp_path / "rec" / "run.jsonl").read_text().splitlines()]
    assert any('"skill_drive"' in str(r.get("text", "")) for r in rec)
    assert all("mono" in r for r in rec)


def test_a_dead_runner_closes_the_socket(tmp_path: Path) -> None:
    """Review Focus 1: the runner dies mid-word - the link says runner_failed (exit 3) and the engine's socket
    closes (it logs the link lost and tries again)."""
    prog = tmp_path / "wander.logo"
    prog.write_text("AREA 2\nWANDER 60\n")
    rec = tmp_path / "rec"
    link = _host_link(prog, 18766, rec)
    time.sleep(0.5)
    log = tmp_path / "engine.log"
    engine = _engine(18766, log)
    try:
        deadline = time.monotonic() + 30
        while not (rec / "run.jsonl").exists() or "skill_drive" not in (rec / "run.jsonl").read_text():
            assert time.monotonic() < deadline and link.poll() is None, log.read_text()[-2000:]
            time.sleep(0.1)
        os.kill(_runner_pid(link.pid), signal.SIGKILL)
        out, _ = link.communicate(timeout=5)
        assert link.returncode == 3
        assert '"runner_failed"' in out
        deadline = time.monotonic() + 5
        while "skill link lost" not in log.read_text():
            assert time.monotonic() < deadline, log.read_text()[-2000:]
            time.sleep(0.2)
    finally:
        _stop(engine)
        _stop(link)


def _runner_pid(parent: int) -> int:
    out = subprocess.run(["ps", "-Ao", "pid=,ppid=,command="], capture_output=True, text=True, check=True)
    for ln in out.stdout.splitlines():
        pid, ppid, cmd = [*ln.split(None, 2), "", "", ""][:3]
        if ppid == str(parent) and "cq-logo-run" in cmd:
            return int(pid)
    raise AssertionError("no cq-logo-run under the link")
