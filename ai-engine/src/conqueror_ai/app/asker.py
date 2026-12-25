"""The skill server's questions and run settings (AI engine LLD §21.3, §28.1, §29.2-§29.4; review 2026-12-14
S-E3: out of ServeApp): `skill_run` / `skill_look` / `skill_area`, SEE? / HOWFAR / the game's person and
back_ok, the map questions, and the notes a replay needs (record/messages.jsonl)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol, TextIO

from conqueror_ai.adapters.skill_link import AnswerValue, Area, Ask, Look, Run, SkillLink
from conqueror_ai.app import word_questions as wq
from conqueror_ai.app.game_serve import back_ok, is_person, person_answer
from conqueror_ai.app.questions import Questions
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.app.tick_gate import tick_gate
from conqueror_ai.app.world import World
from conqueror_ai.domain.names import Names


async def quietly(msg: Awaitable[None]) -> None:
    """An answer to the bridge; a link that went down meanwhile is the events' Lost to handle."""
    with contextlib.suppress(ConnectionError):
        await msg


FRAME_WAIT_S = (
    0.5  # a question of the run just started waits this long for its first pose (the bridge waits 1 s)
)
FRAME_POLL_S = 0.02


class Clock(Protocol):
    """Perception's clocks as the questions use them."""

    t0: float

    def bridge_now_s(self) -> float | None: ...


def _ask_note(ev: Ask) -> dict[str, Any]:
    return {"t": "skill_ask", "id": ev.id, "run": ev.run, "q": ev.q, "thing": ev.thing, "at": ev.at}


class Notes:
    """Messages a replay needs that no word's log has (LLD §29.5), in record/messages.jsonl - open for the
    session (final review M6)."""

    def __init__(self, record: Path | None) -> None:
        self.record = record
        self._f: TextIO | None = None

    def note(self, msg: dict[str, Any]) -> None:
        if self.record is None:
            return
        if self._f is None:
            self.record.mkdir(parents=True, exist_ok=True)
            self._f = (self.record / "messages.jsonl").open("a")
        self._f.write(json.dumps({"wall": round(time.time(), 3), **msg}) + "\n")
        self._f.flush()

    def close(self) -> None:
        if self._f is not None:
            self._f.close()
            self._f = None


class Asker:
    def __init__(
        self,
        link: SkillLink,
        world: World,
        names: Callable[[], Names],
        clock: Clock,
        tick_lock: threading.Lock,
        notes: Notes,
        on_run_end: Callable[[], None],
    ) -> None:
        """names: the names now (a taught word changes them). tick_lock: held while a word's skill ticks -
        RULEOUT / MISSED and the questions' copy of the run's memory go between ticks (final review I1).
        on_run_end: a new `skill_run` while one was on - the home keeps what the run learned (§29.3)."""
        self.link, self.world, self.names, self.clock = link, world, names, clock
        self.tick_lock, self.notes, self.on_run_end = tick_lock, notes, on_run_end
        self.questions = Questions()

    @property
    def book(self) -> RunBook:
        return self.world.book

    # ---- the run's settings
    def on_setting(self, ev: Run | Look | Area) -> None:
        """`skill_run` / `skill_look` / `skill_area` (LLD §29.2-§29.3): no answer. A setting of another run
        than the book's is left (an engine that missed the run's start: its frame words end no_frame)."""
        pose = self.world.pose()
        if isinstance(ev, Run):
            self.notes.note({"t": "skill_run", "run": ev.run})
        elif isinstance(ev, Look):
            self.notes.note({"t": "skill_look", "run": ev.run, "thing": ev.thing})
        else:
            self.notes.note({"t": "skill_area", "run": ev.run, "r_m": ev.r_m})
        if isinstance(ev, Run):
            if self.book.run is not None:
                self.on_run_end()  # a run's end: what it learned is kept (not after every move, §29.3)
            self.book.start(ev.run)
            if pose is not None:  # the pose at the run's start is its origin; else the next one
                self.book.on_pose(pose)
            return
        if ev.run != self.book.run:
            return
        if isinstance(ev, Look):
            self.book.look_for = self.names().resolve(ev.thing) if ev.thing else None
        else:  # no pose yet: round the next one (final review M4)
            self.book.ask_area(ev.r_m, pose)

    # ---- the questions
    async def run(self, asks: asyncio.Queue[Ask]) -> None:
        """The questions, one at a time, beside the event reader (a slow one never holds up a skill_start,
        M1). A question that breaks answers `stale` and the session goes on (final review I1b)."""
        while True:
            ev = await asks.get()
            try:
                await self.on_ask(ev)
            except Exception as e:
                print(f"question {ev.id} {ev.q}: {type(e).__name__}: {e}")
                with contextlib.suppress(Exception):
                    await self._failed(ev, "stale")

    async def _answer(self, ev: Ask, value: AnswerValue) -> None:
        self.notes.note({**_ask_note(ev), "answer": value})
        await quietly(self.link.answer(ev.id, value))

    async def _failed(self, ev: Ask, reason: str) -> None:
        self.notes.note({**_ask_note(ev), "failed": reason})
        await quietly(self.link.failed(ev.id, reason, ev.thing if reason == "unknown_thing" else ""))

    async def _run_ready(self, run: int) -> bool:
        """The run's frame is known - for the run just started, after waiting up to FRAME_WAIT_S for its first
        pose (Plan S2, found by the sim: the library asks ~10 ms after `skill_run`). Another run: at once."""
        t_end = time.monotonic() + FRAME_WAIT_S
        while not self.book.ready(run) and run == self.book.run and time.monotonic() < t_end:
            await asyncio.sleep(FRAME_POLL_S)
        return self.book.ready(run)

    async def on_ask(self, ev: Ask) -> None:
        if ev.run is not None:  # a map question (LLD §29.4): in the run's frame
            if not await self._run_ready(ev.run):
                await self._failed(ev, "no_frame")
                return
            await self._map_answer(ev)
            return
        word, now = self.names().resolve(ev.thing), self.clock.bridge_now_s()
        value: bool | int
        if ev.q == "back_ok":  # a game's backward move (bridge LLD R34.2)
            value = not ev.arc and now is not None and back_ok(self.world, ev.cm, round(now * 1e6))
        elif ev.game and is_person(ev.thing):  # the game's person, from PersonWatch (LLD §28.1)
            value = (
                (-1 if ev.q == "howfar" else False)
                if now is None
                else person_answer(self.world, ev.q, round(now * 1e6))
            )
        elif ev.q == "howfar":
            value = -1 if word is None or now is None else self.questions.howfar(self.world, word, now)
        else:
            value = word is not None and now is not None and self.questions.see(self.world, word, now)
        await self._answer(ev, value)

    def _map_arg(self, ev: Ask) -> tuple[wq.Arg, str | None]:
        """A map question's argument, or why it can't be answered."""
        if self.book.frame is None or ev.q not in wq.QUESTIONS:
            return None, "stale"
        if ev.q in wq.SPOT_QUESTIONS:
            return (None, "stale") if ev.at is None else (ev.at, None)
        if ev.q in wq.THING_QUESTIONS:
            arg = wq.resolve_thing(self.names(), ev.thing)
            return (None, "unknown_thing") if arg is None else (arg, None)
        return None, None

    async def _map_answer(self, ev: Ask) -> None:
        """A map question (LLD §29.4): RULEOUT / MISSED change the run's memory here, on the loop; the rest
        are answered in a worker thread from a snapshot, so a planner pass never holds up a word's drive
        frames (the bridge's 300 ms deadman)."""
        arg, why = self._map_arg(ev)
        frame = self.book.frame
        if why is not None or frame is None:
            await self._failed(ev, why or "stale")
            return
        if ev.q in ("ruleout", "missed"):
            spot = frame.to_map(ev.at or (0.0, 0.0))
            async with tick_gate(self.tick_lock):  # between the skill's ticks (final review I1; LLD §36)
                same_run = self.book.ready(ev.run)  # a new run may have started meanwhile (deep review)
                if same_run and ev.q == "ruleout":
                    wq.rule_out(self.book, self.world.memory, spot)
                elif same_run:
                    wq.missed(self.book, spot)
            await (self._answer(ev, True) if same_run else self._failed(ev, "stale"))
            return
        now = self.clock.bridge_now_s()
        snap = wq.snapshot_of(self.world, now, time.monotonic() - self.clock.t0)
        book = await wq.copy_book(self.book, self.tick_lock)
        value = await asyncio.to_thread(wq.answer, ev.q, arg, snap, book)
        await self._answer(ev, value)
