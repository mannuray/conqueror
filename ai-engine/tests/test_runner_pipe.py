"""The laptop Logo runner in step mode and RunnerPipe (Plan K6 Task 3, bridge LLD R37.6, AI engine LLD §42.3):
the engine owns the time - the runner moves only when asked, stops early at its first frame to the engine, and
takes each engine frame at its current time. Skipped without the built runner (tools/sim/build_runner.sh)."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from conqueror_ai.adapters.runner_pipe import RUNNER, RunnerError, RunnerPipe

HELLO = {"t": "hello", "client": "ai-skills", "proto": 1, "people": False}
THINGS = {"t": "skill_things", "part": 1, "of": 1, "things": [{"word": "ball", "names": ["ball"]}]}
built = pytest.mark.skipif(not RUNNER.exists(), reason="cq-logo-run not built (tools/sim/build_runner.sh)")


@pytest.fixture
def find_pipe(tmp_path: Path) -> Iterator[RunnerPipe]:
    prog = tmp_path / "find.logo"
    prog.write_text('FIND "ball\n')
    pipe = RunnerPipe.for_program(prog)
    pipe.start()
    try:
        yield pipe
    finally:
        pipe.close()


def _engine_in(pipe: RunnerPipe) -> list[dict[str, object]]:
    pipe.open()
    pipe.send(json.dumps(HELLO))
    pipe.send(json.dumps(THINGS))
    got: list[dict[str, object]] = []
    for _ in range(200):  # the body's hello and telemetry, then the program starts: its skill_start
        got += [json.loads(t) for t in pipe.step_to(pipe.now_ms + 10)]
        if any(m.get("t") == "skill_start" for m in got):
            break
    return got


def test_a_stale_runner_is_refused() -> None:
    """A runner built before step mode answers no greeting: refused, never run in real time by mistake."""
    pipe = RunnerPipe([sys.executable, "-c", 'print(\'{"fd":0,"end":{"code":-1}}\')'])
    with pytest.raises(RunnerError, match="step"):
        pipe.start()
    pipe.close()


@built
def test_step_stops_at_the_first_frame(find_pipe: RunnerPipe) -> None:
    t0 = find_pipe.now_ms
    find_pipe.open()
    find_pipe.send(json.dumps(HELLO))
    got = find_pipe.step_to(t0 + 1000)
    assert got, "the bridge answers the engine's hello"
    assert find_pipe.now_ms < t0 + 1000  # stopped early at that frame
    at = find_pipe.now_ms
    find_pipe.step_to(at)  # a step to now does not move the time
    assert find_pipe.now_ms == at


@built
def test_a_frame_during_a_step_is_taken_at_that_time(find_pipe: RunnerPipe) -> None:
    """The engine sends between steps only (the pipe is one conversation): a frame lands at the runner's time
    then - the bridge's pong carries it."""
    _engine_in(find_pipe)
    at = find_pipe.now_ms
    find_pipe.send(json.dumps({"t": "ping", "t0": 5}))
    pongs = [json.loads(t) for t in find_pipe.step_to(at + 50)]
    pong = next(m for m in pongs if m.get("t") == "pong")
    assert pong.get("t0") == 5
    assert find_pipe.now_ms <= at + 2  # answered on the first 2 ms step after the frame


@built
def test_the_deadman_ends_7052_at_300_virtual_ms(find_pipe: RunnerPipe) -> None:
    got = _engine_in(find_pipe)
    start = next(m for m in got if m.get("t") == "skill_start")
    find_pipe.send(json.dumps({"t": "skill_drive", "id": start["id"], "v": 20, "yaw_rate": 0}))
    drive_at = find_pipe.now_ms
    texts: list[str] = []
    while find_pipe.ended is None and find_pipe.now_ms < drive_at + 2000:
        texts += find_pipe.step_to(find_pipe.now_ms + 10)
    assert find_pipe.ended is not None and find_pipe.ended["code"] == 7052, find_pipe.ended
    ends = [json.loads(t) for t in texts if '"skill_end"' in t]
    assert [e.get("why") for e in ends] == ["deadman"]  # the engine hears why, before the run's end line
    assert abs(find_pipe.now_ms - drive_at - 300) <= 20, find_pipe.now_ms - drive_at


@built
def test_the_runner_is_gone_after_close(find_pipe: RunnerPipe) -> None:
    find_pipe.close()
    assert not find_pipe.alive()
