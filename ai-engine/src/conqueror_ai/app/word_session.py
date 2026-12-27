"""One action word at a time under the bridge's lease (AI engine LLD §21.6, §29.5; review 2026-12-14 S-E3:
out of ServeApp): the checks before any frame, the lease's keep-alive, the skill on a SkillRunner with a
LeaseDriver, its decisions log, the reply (`skill_done` / `skill_failed`), and the drop when the bridge ends
it or the link goes. It never drives outside a lease and sends nothing once the lease has ended."""

from __future__ import annotations

import asyncio
import contextlib
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from conqueror_ai.adapters.decisions import DecisionLog
from conqueror_ai.adapters.lease_driver import LeaseDriver, wire_reason
from conqueror_ai.adapters.skill_link import End, SkillLink, Start
from conqueror_ai.app.asker import quietly
from conqueror_ai.app.feed import FeedPublisher, TickFan
from conqueror_ai.app.home import HomeKeeper
from conqueror_ai.app.runner import Pictures, SkillRunner, TickView
from conqueror_ai.app.tick_gate import TickGate
from conqueror_ai.app.words import (
    WORDS,
    PlaceSpot,
    SkillCall,
    SkillMaker,
    book_for,
    remember_found,
    skill_call,
    sought,
    word_log,
)
from conqueror_ai.app.world import World
from conqueror_ai.domain.drive.curves import XYTh
from conqueror_ai.domain.drive.moves import CAM_PAN_MAX_DEG
from conqueror_ai.domain.drive.planner import bearing_deg
from conqueror_ai.domain.drive.shared import PAN_LIMIT_DEG
from conqueror_ai.domain.drive.skill import Result
from conqueror_ai.domain.names import Names


@dataclass
class _Word:
    id: int
    driver: LeaseDriver
    keep: asyncio.Event  # set: the lease's keep-alive stops
    keep_task: asyncio.Task[None]
    task: asyncio.Task[None] | None = None
    silent: bool = False  # the bridge ended it, the link was lost, or Ctrl-C: nothing is sent back
    why: str = ""  # the bridge's reason when it ended the word (skill_end), "lost", "stop"


@dataclass(frozen=True)
class Gates:
    """What a start checks besides the word itself, each read when the start comes."""

    learning: Callable[[], bool]  # a word is being taught (7056)
    game_on: Callable[[], bool]  # the bridge's game mode (the game words only inside it)
    closing: Callable[[], bool]  # Ctrl-C / stop: the home is saved once at the end instead


class WordSession:
    def __init__(
        self,
        link: SkillLink,
        world: World,
        names: Callable[[], Names],
        pictures: Pictures,
        homes: HomeKeeper,
        gates: Gates,
        *,
        skills: SkillMaker,
        places: PlaceSpot,
        gate: TickGate,
        publisher: FeedPublisher | None = None,
        view: TickView | None = None,
        record: Path | None = None,
    ) -> None:
        """pictures: Perception (its loop puts each picture into the World; the runner waits for each).
        skills: builds a word's skill (tests script one). places: a name on the map -> its GO THERE spot.
        gate: held while the skill ticks. record: each word's decisions in
        record/word-<seq>-<id>/decisions.jsonl."""
        self.link, self.world, self.names, self.pictures = link, world, names, pictures
        self.homes, self.gates, self.skills, self.places = homes, gates, skills, places
        self.gate, self.publisher, self.view, self.record = gate, publisher, view, record
        self.last_result: Result | None = None  # the last word's ending (CAUGHT when the bridge caught it)
        self._word: _Word | None = None
        self._seq = 0  # words in this session (the decisions folders)

    @property
    def busy(self) -> bool:
        return self._word is not None

    # ---- the bridge's messages
    async def start(self, ev: Start) -> None:
        if self.gates.learning():  # checked before the teach (7056)
            await self._refuse(ev, "learning")
            return
        if self._word is not None:  # one word at a time: not on the feed, it would hide the running word
            await quietly(self.link.failed(ev.id, "stale", ev.thing or ""))
            return
        call = self._call(ev)
        if isinstance(call, str):  # before any frame: the lease's first v 0 would be one
            await self._refuse(ev, call)
            return
        driver = LeaseDriver(self.link, ev.id)
        keep = asyncio.Event()
        w = _Word(ev.id, driver, keep, asyncio.create_task(driver.run(keep)))  # the first frame at once
        w.task = asyncio.create_task(self._run(w, call, ev.thing or ""))
        if self.publisher is not None:
            self.publisher.word(call.skill, call.word, ev.id)
            a, c = call.area_m, call.centre
            self.publisher.set_area((c[0], c[1], a) if a is not None and c is not None else None)
        self._word = w

    async def _refuse(self, ev: Start, reason: str) -> None:
        """A word refused before it starts: the tank hears why, and so does /ai (review 2026-12-25: it said
        nothing while /logo showed the code)."""
        await quietly(self.link.failed(ev.id, reason, ev.thing or ""))
        if self.publisher is not None:
            self.publisher.word(ev.skill, ev.thing, ev.id)
            self.publisher.ended(reason)

    def _call(self, ev: Start) -> SkillCall | str:
        call = skill_call(ev, self.world.book, self.names(), self.places)
        if isinstance(call, str):
            return call
        spec = WORDS[call.skill]
        if spec.game and not self.gates.game_on():
            return "stale"  # a game word only inside the bridge's game mode (G3 final review M6)
        if spec.needs_depth and not self.world.map_run.has_depth:  # as cq-drive's refusal (§188)
            print(
                f"word {ev.id} {call.skill} refused: it needs the depth model (the map has only the sensor)"
            )
            return "stale"
        return call

    async def end(self, ev: End) -> None:
        if self._word is not None and self._word.id == ev.id:  # an old id is not this word's
            await self.drop(ev.why)

    async def drop(self, why: str) -> None:
        """The word ends without an answer: the lease ended (`why`: the bridge's reason, "lost", "stop" for
        Ctrl-C) - nothing more goes out, not a frame, not the finish's stop; the bridge stops the tank."""
        w = self._word
        if w is None:
            return
        w.silent, w.why = True, why
        w.driver.end(why)
        if w.task is not None:
            w.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await w.task
        if self.publisher is not None:  # the cancelled _run never reaches its own reset (Plan K4 review I1)
            self.publisher.word(None, None, None)

    # ---- one word
    async def _run(self, w: _Word, call: SkillCall, thing: str) -> None:
        ended: str | None = None
        value: bool | None = None
        try:
            result, ended, value = await self._drive(w, call)
        except Exception as e:  # a skill that breaks answers stale (7064) instead of going quiet
            print(f"word {w.id} {call.skill} failed: {type(e).__name__}: {e}")
            result = Result.FAILED
        finally:
            if w.why == "caught":  # the bridge caught the person: not an error, the program goes on
                self.last_result = Result.CAUGHT
            if self._word is w:
                self._word = None
            if w.silent and not self.gates.closing():  # ended or lost: the home keeps what it learned
                self.homes.after_word(WORDS[call.skill].move)
        if w.why != "caught":
            self.last_result = result
        reason = wire_reason(result)
        if self.publisher is not None and w.silent:  # ended by the bridge or lost: back to ready
            self.publisher.word(None, None, None)
        elif self.publisher is not None:
            self.publisher.ended(reason or "done")
        if w.silent:
            return
        if reason is None:
            await quietly(self.link.done(w.id, ended, value))
        else:
            await quietly(self.link.failed(w.id, reason, thing))
        self.homes.after_word(WORDS[call.skill].move)

    def _first_pan(self, call: SkillCall) -> float:
        left = self.world.map_run.camera_pan_left_deg() if WORDS[call.skill].game else None
        return first_pan(call, self.world.pose_at(), left)

    async def _drive(self, w: _Word, call: SkillCall) -> tuple[Result, str | None, bool | None]:
        """The word's result, and a move's end word and value (LLD §29.5)."""
        seed = random.randrange(1 << 31)
        log = self._log(w.id, call, seed)
        try:
            # the skill writes the run's memory now (one writer); an old find seeks its own thing, then the
            # run's again (LLD §29.3)
            self.world.start_word(sought(call))
            skill = self.skills(call, self.world, seed)
            await w.driver.cam(self._first_pan(call), self.world.lim.drive_tilt_deg)
            views = [v for v in (self.view, self.publisher) if v is not None]
            runner = SkillRunner(
                self.world,
                self.pictures,
                w.driver,
                log,
                view=TickFan(views) if views else None,
                gate=self.gate,
            )
            result, detail = await runner.run(skill)
            if detail:
                print(f"word {w.id} {call.skill}: {result} - {detail}")
            found = None if runner.last is None else runner.last.found
            if found is not None and call.word is not None:  # a CHECK's thing: remembered (LLD §29.5)
                remember_found(self.world.memory, call.word, found, time.time(), self.world.run_id)
            last = runner.last if result == Result.DONE else None
            return result, None if last is None else last.ended, None if last is None else last.value
        finally:
            self.world.end_word()
            w.keep.set()
            with contextlib.suppress(asyncio.CancelledError):
                await w.keep_task
            if log is not None:
                log.close()

    def _log(self, id: int, call: SkillCall, seed: int) -> DecisionLog | None:
        if self.record is None:
            return None
        self._seq += 1  # the session's own number first: a restarted bridge reuses skill ids
        w = self.world
        folder = self.record / f"word-{self._seq}-{id}"
        return word_log(folder, call, seed, w.lim, w.cfg.cost, w.memory, book_for(call, w))


def first_pan(call: SkillCall, at: XYTh | None, game_left_deg: float | None) -> float:
    """The camera a word starts with (cam_set's pan: + = right). A game word keeps it where it points (FACE
    may have panned it to the person, design-notes §236); LOOKSTILL its own pan and CHECK toward its spot
    (no turn of the camera after the word starts, AI engine LLD §31.2); the other words straight ahead."""
    if WORDS[call.skill].game:
        return 0.0 if game_left_deg is None else -game_left_deg
    if call.skill == "lookstill":
        return max(-CAM_PAN_MAX_DEG, min(CAM_PAN_MAX_DEG, call.pan or 0.0))
    if call.skill == "check" and call.point is not None and at is not None:
        return max(-PAN_LIMIT_DEG, min(PAN_LIMIT_DEG, -bearing_deg(at, call.point)))
    return 0.0
