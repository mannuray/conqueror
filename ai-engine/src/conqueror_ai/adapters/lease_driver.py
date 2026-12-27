"""The Driver port under the bridge's lease (AI engine LLD §21.5, bridge LLD R26).

Every frame is a `skill_drive` carrying the skill's id, the same speed table as `DriveLink`. The lease ends
from the tank's side (`skill_end`): `end(why)` then sets `refused` and nothing more is sent. The bridge ends
a word whose frames stop (300 ms, 7052), so `run` sends the first frame (v 0) at once and repeats the
engine's newest command every KEEP_S while it is fresh; a command that went stale is replaced by STOP frames
(always safe) while the lease lives; a hung loop sends nothing and the bridge's deadman stops the tank. The
pacing (one frame per MIN_GAP_S at most, a new command at once when the gap allows) is `frame_pacer`'s,
shared with DriveLink (LLD §36)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from conqueror_ai.adapters.clock import now_s
from conqueror_ai.adapters.frame_pacer import FRESH_FOR_S as FRESH_FOR_S
from conqueror_ai.adapters.frame_pacer import MIN_GAP_S as MIN_GAP_S
from conqueror_ai.adapters.frame_pacer import STREAM_PER_S as STREAM_PER_S
from conqueror_ai.adapters.frame_pacer import PacedFrames, PaceRule
from conqueror_ai.adapters.skill_link import SkillLink
from conqueror_ai.domain.drive.curves import STOP, Command
from conqueror_ai.domain.drive.skill import Result
from conqueror_ai.generated.logo_wire import Reason

KEEP_S = 0.1  # a frame at least this often (the bridge's deadman is 0.3 s), a held stop too
SEND_GAP_NOTE_S = 0.25  # a gap between frames over this is printed (the bridge's deadman is 0.3 s, LLD §25.6)


class LeaseDriver:
    def __init__(self, link: SkillLink, id: int, note: Callable[[str], None] = print) -> None:
        self.link, self.id, self._note = link, id, note
        self._refused: str | None = None
        self._frames = PacedFrames(PaceRule(KEEP_S, hold=True), self._frame)
        self._last_s = 0.0  # the last frame's send (the gap note)
        self._finished = False

    @property
    def connected(self) -> bool:
        return self.link.connected

    @property
    def refused(self) -> str | None:
        return self._refused

    @property
    def cmd(self) -> Command:
        return self._frames.pacer.cmd

    def end(self, why: str) -> None:
        """The bridge ended the lease (stop, deadman, page, owner, ended): nothing more goes out."""
        self._refused = self._refused or why
        self._frames.poke()

    async def run(self, stop: asyncio.Event) -> None:
        """The lease's keep-alive: the first frame at once, then the newest command while it is fresh, then
        STOP frames for as long as the lease lives (the engine's own stale rule ends the word)."""
        await self._frames.run(stop, lambda: self._refused is None and not self._finished)

    async def drive(self, cmd: Command) -> None:
        if self._refused is not None or self._finished:
            return
        await self._frames.drive(cmd)

    async def cam(self, pan_deg: float, tilt_deg: float) -> None:
        if self._refused is None and not self._finished:
            try:
                await self.link.cam(pan_deg, tilt_deg)
            except ConnectionError:  # as drive: the link went down, the lease with it
                self._refused = self._refused or "lost"

    async def finish(self) -> None:
        """One `v 0` frame, once, sent at once; the stop itself is the bridge's (`endSkill`). None after the
        lease ended."""
        if self._finished:
            return
        self._finished = True
        self._frames.pacer.drop()  # the frame below, after the gap
        self._frames.poke()
        if self._refused is None:
            # at once and shielded (deep review 2026-12-25): this runs in the runner's `finally`, where a
            # wait is a cancel point that could lose the frame; one frame inside the gap is within 25 / s
            self._frames.pacer.sent(STOP, now_s())
            await asyncio.shield(self._frame(STOP, force=True))

    async def _frame(self, cmd: Command, force: bool = False) -> None:
        if self._refused is not None or (self._finished and not force):
            return
        now = now_s()
        if self._last_s and now - self._last_s > SEND_GAP_NOTE_S:  # where a 7052 came from (LLD §25.6)
            self._note(f"skill link: {(now - self._last_s) * 1000:.0f} ms between drive frames")
        self._last_s = now
        try:
            await self.link.drive(self.id, cmd)
        except ConnectionError:
            self._refused = self._refused or "lost"


def wire_reason(r: Result, ended: bool = False) -> str | None:
    """The `skill_failed` reason for a result, None when nothing is sent: DONE (`skill_done` goes instead)
    CAUGHT and a CANCELLED word the bridge itself ended (`ended`: the tank already knows). Every other way a
    skill can stop without an answer (REFUSED, FAILED, STALE, a CANCELLED by the engine) is `stale` (7064,
    bridge LLD R35.2)."""
    if r in (Result.DONE, Result.CAUGHT) or (r == Result.CANCELLED and ended):
        return None  # caught: the bridge ended the lease itself (LLD §28.3)
    return _WIRE.get(r, "stale")


_WIRE: dict[Result, Reason] = {
    Result.NOT_FOUND: "not_found",
    Result.LOST: "lost",
    Result.BLOCKED: "blocked",
    Result.OUTSIDE_AREA: "outside_area",
    Result.NO_WAY: "no_way",
    Result.UNKNOWN_THING: "unknown_thing",
}
