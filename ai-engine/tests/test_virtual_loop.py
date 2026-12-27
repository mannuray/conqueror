"""The virtual clock loop (Plan K6 Task 4, AI engine LLD §42.2 / §42.4): asyncio's clock moves only when the
loop would wait, by stepping a stepper (the laptop runner, or a free clock); worker-thread jobs run inline,
so the time cannot move while the engine thinks."""

from __future__ import annotations

import asyncio
import time

import pytest

from conqueror_ai.adapters.clock import now_s
from conqueror_ai.adapters.runner_pipe import RunnerError
from conqueror_ai.app import virtual_loop
from conqueror_ai.app.virtual_loop import FreeStepper, StepSelector, run_virtual


class FakeRunner:
    """A runner that sends the engine one frame at `frame_at_ms` and ends at `end_at_ms`."""

    def __init__(self, frame_at_ms: int = 10**9, end_at_ms: int = 10**9, stuck: bool = False) -> None:
        self.now_ms, self.ended = 1000, None
        self.frame_at_ms, self.end_at_ms, self.stuck = frame_at_ms, end_at_ms, stuck
        self.asked: list[int] = []

    def step_to(self, ms: int) -> list[str]:
        self.asked.append(ms)
        if self.stuck:
            raise RunnerError("runner_stuck: no answer in 10 s")
        out: list[str] = []
        while self.now_ms < ms:
            self.now_ms += 2
            if self.now_ms >= self.end_at_ms:
                self.ended = {"code": 0, "s": 1.0, "line": 0}
                return out
            if self.now_ms >= self.frame_at_ms and self.frame_at_ms > 0:
                self.frame_at_ms = -1
                out.append('{"t":"hi"}')
                return out
        return out


def test_sleep_takes_no_real_time() -> None:
    async def main(_sel: StepSelector) -> float:
        t0 = now_s()
        await asyncio.sleep(60)
        return now_s() - t0

    w0 = time.monotonic()
    moved = run_virtual(main, FreeStepper())
    assert time.monotonic() - w0 < 1.0
    assert moved == pytest.approx(60.0, abs=0.002)


def test_the_loops_clock_is_the_runners() -> None:
    runner = FakeRunner()

    async def main(_sel: StepSelector) -> tuple[float, float]:
        await asyncio.sleep(0.05)
        return now_s(), asyncio.get_running_loop().time()

    got, loop_t = run_virtual(main, runner)
    assert got == loop_t == runner.now_ms / 1000
    steps = zip([1000, *runner.asked], runner.asked, strict=False)
    assert all(b - a <= 10 for a, b in steps)  # 10 ms at most


def test_time_does_not_move_during_a_tick() -> None:
    """A worker-thread job runs inline (get_running_loop works only on the loop's thread): the clock read
    before and after a 50 ms job is the same."""
    seen: list[tuple[float, float]] = []

    def think() -> None:
        a = asyncio.get_running_loop().time()
        time.sleep(0.05)
        seen.append((a, asyncio.get_running_loop().time()))

    async def main(_sel: StepSelector) -> None:
        await asyncio.sleep(0.01)
        await asyncio.to_thread(think)

    jobs: list[tuple[float, float]] = []
    run_virtual(main, FreeStepper(), on_job=lambda wall, cpu: jobs.append((wall, cpu)))
    assert seen and seen[0][0] == seen[0][1]
    assert jobs and jobs[0][0] >= 0.04  # its wall time is measured (the slow ticks)


def test_a_frame_wakes_the_engine_at_its_time() -> None:
    runner = FakeRunner(frame_at_ms=1234)

    async def main(sel: StepSelector) -> float:
        got: asyncio.Queue[str] = asyncio.Queue()

        def deliver(texts: list[str]) -> None:
            for t in texts:
                got.put_nowait(t)

        sel.on_frames = deliver
        await got.get()
        return now_s()

    assert run_virtual(main, runner) == pytest.approx(1.234, abs=0.002)


def test_the_end_stops_the_steps_and_time_goes_on() -> None:
    """After the runner's end the loop keeps a free clock: timers fire, the runner is not asked again."""
    runner = FakeRunner(end_at_ms=1100)

    async def main(sel: StepSelector) -> float:
        ended = asyncio.Event()
        sel.on_end = ended.set
        await ended.wait()
        asked = len(runner.asked)
        await asyncio.sleep(5)
        assert len(runner.asked) == asked
        return now_s()

    assert run_virtual(main, runner) == pytest.approx(1.1 + 5.0, abs=0.01)


def test_the_watchdog_ends_runner_stuck() -> None:
    async def main(sel: StepSelector) -> None:
        ended = asyncio.Event()
        sel.on_end = ended.set
        await ended.wait()

    with pytest.raises(RunnerError, match="runner_stuck"):
        run_virtual(main, FakeRunner(stuck=True))


def test_a_busy_wait_on_the_clock_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    async def main(_sel: StepSelector) -> None:
        while True:
            await asyncio.sleep(0)

    with pytest.raises(RuntimeError, match="busy"):
        monkeypatch.setattr(virtual_loop, "ZERO_LIMIT", 10_000)
        run_virtual(main, FreeStepper())
