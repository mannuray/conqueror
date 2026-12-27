"""Ticks one skill on a run (AI engine LLD §19.5, review F1 / F9): the World's input each picture or TICK_S,
the skill off the event loop, the command through a Driver, a line to the decisions log and a status. Always
ends with the driver's finish (a stop sent, control handed back)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Protocol

from conqueror_ai.adapters.clock import now_s
from conqueror_ai.app.tick_gate import TickGate
from conqueror_ai.domain.drive.curves import Command
from conqueror_ai.domain.drive.skill import Result, Skill, SkillInput, SkillOut, TickSink
from conqueror_ai.domain.ports import Driver

CAM_REFRESH_S = 0.5  # an unchanged camera angle is sent again after this long (a cam_set may be lost)

TICK_S = 0.2  # tick at least this often, with or without a new picture


TickLog = TickSink  # the decisions log
TickView = TickSink  # draws a tick (the viewer, Plan Z8): called after the command is sent, never before it


class Pictures(Protocol):
    @property
    def t0(self) -> float: ...

    def begin(self) -> None: ...

    async def next_picture(self, timeout_s: float) -> object: ...

    def state(self, now: float) -> str | None: ...

    def failure(self) -> str | None: ...


class Clock(Protocol):
    """Perception's clocks (the questions, the person stream): where Spec 14 item 6's virtual clock will
    plug in."""

    @property
    def t0(self) -> float: ...

    def bridge_now_s(self) -> float | None: ...


class Inputs(Protocol):
    def input(self, now_s: float, wall_s: float, map_ok: bool) -> SkillInput: ...


class SkillRunner:
    def __init__(
        self,
        world: Inputs,
        perception: Pictures,
        driver: Driver,
        log: TickLog | None = None,
        on_status: Callable[[str, Command], None] | None = None,
        tick_s: float = TICK_S,
        view: TickView | None = None,
        gate: TickGate | None = None,
    ) -> None:
        """gate: held while the skill ticks (in a worker thread) - the questions copy the run's memory
        the skill writes only between ticks (AI engine LLD §29.4, N11 final review I1)."""
        self.world, self.perception, self.driver = world, perception, driver
        self.log, self.on_status, self.tick_s = log, on_status, tick_s
        self.finish_error: Exception | None = None  # the stop message failed (the deadman stops the tank)
        self.view = view
        self.gate = gate if gate is not None else TickGate()  # none given: no one else waits on it
        self.view_errors = 0  # a broken viewer never ends a run (counted, said by the CLI)
        self._cam_sent: tuple[float, float] | None = None
        self._cam_at = 0.0
        self.last: SkillOut | None = None  # the skill's last out (a move's end word and value, LLD §29.5)

    def _cam_due(self, cam: tuple[float, float], now: float) -> bool:
        """A camera angle goes only when it changed, or CAM_REFRESH_S after the last (one may be lost): the
        lease's socket shares the bridge's 60 messages / s with the drive frames and the person stream (deep
        review 2026-12-25: the games asked for the same angle on every picture)."""
        rounded = (round(cam[0], 1), round(cam[1], 1))
        if rounded == self._cam_sent and now - self._cam_at < CAM_REFRESH_S:
            return False
        self._cam_sent, self._cam_at = rounded, now
        return True

    def _tick(self, skill: Skill, now_s: float, inp: SkillInput) -> SkillOut:
        with self.gate.ticking():
            return skill.tick(now_s, inp)

    async def run(self, skill: Skill) -> tuple[Result, str]:
        """Until the skill ends, the tank refuses, or a link fails: the result and its detail (the refusal,
        the failure, why the map went stale)."""
        t0 = self.perception.t0
        self.perception.begin()
        try:
            while True:
                if self.driver.refused is not None:
                    return Result.REFUSED, self.driver.refused
                if (failed := self.perception.failure()) is not None:
                    return Result.FAILED, failed
                await self.perception.next_picture(self.tick_s)
                now = now_s()
                state = self.perception.state(now)
                if state == "waiting":
                    continue
                inp = self.world.input(now - t0, time.time(), state is None)
                # planning off the event loop (6-21 ms: fan, routes; Z6 review 11) - the snapshot is a copy
                out = await asyncio.to_thread(self._tick, skill, now - t0, inp)
                self.last = out
                try:
                    await self.driver.drive(out.cmd)
                    if out.cam is not None and self._cam_due(out.cam, now):
                        await self.driver.cam(*out.cam)
                except Exception as e:  # the link went down between checks (Z7 final review minor 2)
                    return Result.FAILED, f"{type(e).__name__}: {e}"
                notes = (
                    skill.notes() if self.log is not None or self.view is not None else None
                )  # once a tick
                if self.log is not None and notes is not None:
                    self.log.tick(now - t0, inp, out, skill.state, notes)
                if self.view is not None and notes is not None:
                    try:
                        self.view.tick(now - t0, inp, out, skill.state, notes)
                    except Exception:
                        self.view_errors += 1
                if self.on_status is not None:
                    self.on_status(skill.state, out.cmd)
                if out.result is not None:
                    detail = out.detail or (state or "no pose" if out.result == Result.STALE else "")
                    return out.result, detail
        finally:
            try:
                await self.driver.finish()
            except Exception as e:  # the clean-up goes on: the bridge stops the tank when the link drops
                self.finish_error = e
