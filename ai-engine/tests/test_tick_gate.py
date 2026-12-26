"""Nothing on the event loop waits for a skill's tick by blocking (AI engine LLD §36, review P2.6): with the
tick holding `tick_lock`, the loop still serves another coroutine within a few ms."""

from __future__ import annotations

import asyncio
import inspect
import itertools
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from conqueror_ai.adapters.skill_link import Ask
from conqueror_ai.app import tick_gate as tick_gate_mod
from conqueror_ai.app import word_questions as wq
from conqueror_ai.app.asker import Asker
from conqueror_ai.app.home import HomeKeeper
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.app.tick_gate import TickGate
from conqueror_ai.domain.memory import ThingMemory
from conqueror_ai.domain.types import Pose

HOLD_S = 0.2  # the tick holds the gate this long (a slow planner pass; a hung one never lets go)
SERVED_S = 0.03  # the loop serves another coroutine within this (a few ms, room for a loaded laptop)


@contextmanager
def ticking(gate: TickGate, hold_s: float = HOLD_S) -> Generator[threading.Event]:
    """A worker thread ticks, as SkillRunner's does; the event lets it go early."""
    got, done = threading.Event(), threading.Event()

    def tick() -> None:
        with gate.ticking():
            got.set()
            done.wait(hold_s)

    t = threading.Thread(target=tick)
    t.start()
    got.wait()
    try:
        yield done
    finally:
        done.set()
        t.join()


async def worst_gap(job: Any) -> tuple[float, Any]:
    """The loop's longest gap between heartbeats while `job` (sync or a coroutine) runs, and its result."""
    beats: list[float] = []
    stop = asyncio.Event()

    async def heart() -> None:
        while not stop.is_set():
            beats.append(time.monotonic())
            await asyncio.sleep(0.001)

    h = asyncio.create_task(heart())
    await asyncio.sleep(0.005)
    out = job()
    if inspect.isawaitable(out):
        out = await out
    await asyncio.sleep(0.005)
    stop.set()
    await h
    return max(b - a for a, b in itertools.pairwise(beats)), out


def a_book() -> RunBook:
    book = RunBook()
    book.start(1)
    book.on_pose(Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0))
    for i in range(2000):
        book.visited.visit((i * 0.01, 0.0), float(i))
    return book


async def test_the_gate_waits_without_blocking_the_loop() -> None:
    gate = TickGate()

    async def gated() -> str:
        async with gate.between():
            return "in"

    with ticking(gate):
        gap, out = await worst_gap(gated)
    assert out == "in" and gap < SERVED_S, gap


async def test_a_questions_copy_of_the_book_waits_for_the_tick_off_the_loop() -> None:
    gate = TickGate()
    book = a_book()
    with ticking(gate):
        gap, copy = await worst_gap(lambda: wq.copy_book(book, gate))
    assert isinstance(copy, RunBook) and copy is not book and copy.visited.visits == book.visited.visits
    assert gap < SERVED_S, gap


class _Link:
    def __init__(self) -> None:
        self.answers: list[tuple[int, object]] = []

    async def answer(self, id: int, value: object) -> None:
        self.answers.append((id, value))

    async def failed(self, id: int, reason: str, thing: str) -> None:
        self.answers.append((id, reason))


async def test_ruleout_waits_for_the_tick_off_the_loop() -> None:
    gate = TickGate()
    link = _Link()
    world = SimpleNamespace(book=a_book(), memory=ThingMemory([]))
    notes = SimpleNamespace(note=lambda m: None)  # pyright: ignore[reportUnknownLambdaType]
    asker = Asker(
        cast(Any, link),
        cast(Any, world),
        cast(Any, None),
        cast(Any, None),
        gate,
        cast(Any, notes),
        lambda: None,
    )
    for q in ("ruleout", "missed"):
        ev = Ask(1, q, "", run=1, at=(0.5, 0.0))
        with ticking(gate):
            gap, _ = await worst_gap(lambda ev=ev: asker._map_answer(ev))  # pyright: ignore[reportPrivateUsage]
        assert gap < SERVED_S, (q, gap)
    assert link.answers == [(1, True), (1, True)]
    assert world.book.given_up  # RULEOUT and MISSED wrote the run's memory


class _Memory:
    def __init__(self) -> None:
        self.pruned = 0

    def kept(self, runs: object, n: int) -> list[object]:
        return []

    def keep_only(self, keep: object) -> None:
        self.pruned += 1


async def test_the_homes_prune_waits_for_the_tick_off_the_loop() -> None:
    gate = TickGate()
    memory = _Memory()
    keeper = HomeKeeper(None, None, cast(Any, SimpleNamespace(memory=memory)), gate, lambda: True)
    with ticking(gate) as release:
        gap, _ = await worst_gap(keeper.save_soon)
        assert memory.pruned == 0  # not while the skill ticks
        release.set()
        async with asyncio.timeout(1.0):
            while memory.pruned == 0:
                await asyncio.sleep(0.005)
    assert gap < SERVED_S, gap


async def test_the_last_save_does_not_wait_for_a_hung_tick() -> None:
    gate = TickGate()
    keeper = HomeKeeper(None, None, cast(Any, SimpleNamespace(memory=_Memory())), gate, lambda: True)
    with ticking(gate, hold_s=3.0):  # a tick that does not let go (a planner bug)
        t0 = time.monotonic()
        keeper.save_soon()
        await asyncio.sleep(0.01)
        async with asyncio.timeout(1.0):
            await keeper.finish()
        assert time.monotonic() - t0 < 0.5


def test_the_questions_copy_of_a_big_book_is_quick() -> None:
    """The copy stays on the loop (code there writes the book without the gate): 6400 looked cells and 1600
    visits took ~32 ms; their cells and times are plain values, copied as containers."""
    import copy

    book = RunBook()
    book.start(1)
    for i in range(1600):
        book.visited.visit((i % 40 * 0.1, i // 40 * 0.1), float(i))
    book.looked.cells.update((i, j) for i in range(80) for j in range(80))
    t = time.perf_counter()
    copies = [copy.deepcopy(book) for _ in range(5)]
    took = (time.perf_counter() - t) / 5
    c = copies[-1]
    assert c.looked.cells == book.looked.cells and c.looked.cells is not book.looked.cells
    assert c.visited.visits == book.visited.visits and c.visited.visits is not book.visited.visits
    assert took < 0.008, f"{took * 1e3:.1f} ms"


async def test_a_ruleout_for_a_run_that_ended_while_it_waited_changes_nothing() -> None:
    """Deep review 2026-12-25: RULEOUT waits at the gate; if a new run starts meanwhile (a STOP and a new word
    inside one tick), the old run's spot must not land in the new run's memory."""
    gate = TickGate()
    link = _Link()
    world = SimpleNamespace(book=a_book(), memory=ThingMemory([]))
    notes = SimpleNamespace(note=lambda m: None)  # pyright: ignore[reportUnknownLambdaType]
    asker = Asker(
        cast(Any, link),
        cast(Any, world),
        cast(Any, None),
        cast(Any, None),
        gate,
        cast(Any, notes),
        lambda: None,
    )
    with ticking(gate) as release:
        task = asyncio.ensure_future(asker._map_answer(Ask(1, "ruleout", "", run=1, at=(0.5, 0.0))))  # pyright: ignore[reportPrivateUsage]
        await asyncio.sleep(0.02)  # waiting at the gate
        world.book.start(2)  # a new run begins
        world.book.on_pose(Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0))
        release.set()
        await task
    assert not world.book.given_up and not world.book.ruled


async def test_ticking_in_a_thread_holds_between_off_without_blocking_the_loop() -> None:
    """Plan K2 Task 2: the worker thread's `ticking()` keeps `between()` waiting; the loop is served
    meanwhile."""
    gate = TickGate()
    entered: list[float] = []

    async def wait_between() -> None:
        async with gate.between():
            entered.append(time.monotonic())

    with ticking(gate):
        t0 = time.monotonic()
        gap, _ = await worst_gap(wait_between)
    assert entered and entered[0] - t0 >= HOLD_S * 0.9  # it waited for the tick
    assert gap < SERVED_S


def test_no_app_file_but_tick_gate_makes_a_lock() -> None:
    """Plan K2 Task 2: the tick's lock lives only inside TickGate - a raw lock cannot be passed round or taken
    with a plain `with` on the loop again."""
    app = Path(tick_gate_mod.__file__).parent
    makers = [f.name for f in sorted(app.glob("*.py")) if "threading.Lock(" in f.read_text()]
    assert makers == ["tick_gate.py"]
