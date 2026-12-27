"""The sim's virtual clock (Plan K6, AI engine LLD §42.2 / §42.4): an asyncio loop whose clock moves only when
it would wait - its selector then steps the laptop runner (at most STEP_MS ahead, stopping at the runner's
first frame to the engine) or, without one, a free clock. Worker-thread jobs run inline, so the time never
moves while the engine thinks; each job's wall and CPU time is measured (the slow ticks).

Built by hand, not with asyncio.run: its executor shutdown joins a real thread on a 300 s timeout that
virtual time would reach at once."""

from __future__ import annotations

import asyncio
import concurrent.futures
import math
import selectors
import time
from collections.abc import Callable, Coroutine, Mapping
from typing import Any, Protocol

from conqueror_ai.adapters.runner_pipe import WATCHDOG_S, RunnerError

STEP_MS = 10  # the most the runner moves in one step: the bridge's frames reach the engine within this
ZERO_LIMIT = 1_000_000  # waits of 0 in a row with the time standing still: a busy wait on the clock


class Stepper(Protocol):
    @property
    def now_ms(self) -> int: ...

    @property
    def ended(self) -> dict[str, Any] | None: ...

    def step_to(self, ms: int) -> list[str]: ...


class FreeStepper:
    """The clock with no runner (or after its end): a step just moves the time."""

    def __init__(self, now_ms: int = 1000) -> None:
        self.now_ms = now_ms
        self.ended: dict[str, Any] | None = None

    def step_to(self, ms: int) -> list[str]:
        self.now_ms = max(self.now_ms, ms)
        return []


class StepSelector(selectors.BaseSelector):
    """The loop's selector: real file objects through a real selector, polled without waiting; when the loop
    would wait, the stepper moves the time instead."""

    def __init__(
        self, stepper: Stepper, watchdog_s: float = WATCHDOG_S, zero_limit: int | None = None
    ) -> None:
        self._real = selectors.DefaultSelector()
        self.stepper = stepper
        self.watchdog_s = watchdog_s
        self.zero_limit = ZERO_LIMIT if zero_limit is None else zero_limit
        self.on_frames: Callable[[list[str]], None] = lambda _texts: None
        self.on_end: Callable[[], None] = lambda: None
        self.error: BaseException | None = None  # a runner that broke (runner_stuck); raised by run_virtual
        self._zeros = 0

    def now_s(self) -> float:
        return self.stepper.now_ms / 1000

    def free(self) -> bool:
        return isinstance(self.stepper, FreeStepper)

    def stepping(self) -> bool:
        """A runner still moves the time (not ended, not broken)."""
        return not self.free()

    def register(self, fileobj: Any, events: int, data: Any = None) -> selectors.SelectorKey:
        return self._real.register(fileobj, events, data)

    def unregister(self, fileobj: Any) -> selectors.SelectorKey:
        return self._real.unregister(fileobj)

    def modify(self, fileobj: Any, events: int, data: Any = None) -> selectors.SelectorKey:
        return self._real.modify(fileobj, events, data)

    def get_map(self) -> Mapping[Any, selectors.SelectorKey]:
        return self._real.get_map()

    def close(self) -> None:
        self._real.close()

    def select(self, timeout: float | None = None) -> list[tuple[selectors.SelectorKey, int]]:
        events = self._real.select(0)
        if events or (timeout is not None and timeout <= 0):
            self._count_zero(bool(events))
            return events
        self._zeros = 0
        if self.free() and timeout is None:  # nothing will move the time: a real wait (a thread's wake-up)
            events = self._real.select(self.watchdog_s)
            if not events:
                raise RuntimeError(f"the virtual loop has nothing to wait for ({self.watchdog_s:.0f} s)")
            return events
        self._step(self._target(timeout))
        return []

    def _target(self, timeout: float | None) -> int:
        now = self.stepper.now_ms
        if timeout is None:
            return now + STEP_MS
        return min(now + STEP_MS, max(now + 1, math.ceil(now + timeout * 1000)))

    def _step(self, to_ms: int) -> None:
        try:
            texts = self.stepper.step_to(to_ms)
        except RunnerError as e:
            self.error = e
            self._free_and_end()
            return
        except BaseException:  # Ctrl-C mid-step: the clean-up never touches the runner again
            self.stepper = FreeStepper(self.stepper.now_ms)
            raise
        if texts:
            self.on_frames(texts)
        if self.stepper.ended is not None:
            self._free_and_end()

    def _free_and_end(self) -> None:
        self.stepper = FreeStepper(self.stepper.now_ms)
        self.on_end()

    def _count_zero(self, had_events: bool) -> None:
        self._zeros = 0 if had_events else self._zeros + 1
        if self._zeros > self.zero_limit:
            self._zeros = 0
            raise RuntimeError(f"a busy wait on the clock: {self.zero_limit} waits of 0 with the time still")


class VirtualClockLoop(asyncio.SelectorEventLoop):
    def __init__(self, selector: StepSelector) -> None:
        super().__init__(selector)
        self._steps = selector

    def time(self) -> float:
        return self._steps.now_s()


class InlineExecutor(concurrent.futures.ThreadPoolExecutor):
    """asyncio.to_thread's jobs run on the loop's own thread, at once: the virtual time cannot move during
    one. Each job's wall and CPU seconds go to `on_job` (a slow tick on a busy laptop shows in wall time
    only; CPU time says the engine itself was slow)."""

    def __init__(self, on_job: Callable[[float, float], None]) -> None:
        super().__init__(max_workers=1)
        self.on_job = on_job

    def submit[**P, R](
        self, fn: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs
    ) -> concurrent.futures.Future[R]:
        fut: concurrent.futures.Future[R] = concurrent.futures.Future()
        w0, c0 = time.perf_counter(), time.thread_time()
        try:
            fut.set_result(fn(*args, **kwargs))
        except Exception as e:  # the job's error reaches its awaiter; Ctrl-C goes on up
            fut.set_exception(e)
        finally:
            self.on_job(time.perf_counter() - w0, time.thread_time() - c0)
        return fut


def run_virtual[T](
    main: Callable[[StepSelector], Coroutine[Any, Any, T]],
    stepper: Stepper,
    on_job: Callable[[float, float], None] | None = None,
) -> T:
    """`main(selector)` on a virtual clock loop; a runner that broke is raised after main has ended."""
    sel = StepSelector(stepper)
    loop = VirtualClockLoop(sel)
    loop.set_default_executor(InlineExecutor(on_job or (lambda _w, _c: None)))
    asyncio.set_event_loop(loop)
    try:
        result = loop.run_until_complete(main(sel))
        if sel.error is not None:
            raise sel.error
        return result
    finally:
        try:
            _cancel_all(loop)
            loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            asyncio.set_event_loop(None)
            loop.close()


def _cancel_all(loop: asyncio.AbstractEventLoop) -> None:
    tasks = [t for t in asyncio.all_tasks(loop) if not t.done()]
    for t in tasks:
        t.cancel()
    if tasks:
        loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
