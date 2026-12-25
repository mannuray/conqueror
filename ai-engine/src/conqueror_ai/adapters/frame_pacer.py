"""The one drive-frame pacer (AI engine LLD §36, review P2.5), for DriveLink and LeaseDriver.

A new command goes out at once when MIN_GAP_S has passed since the last frame, else exactly when it has (no
poll). While the engine's newest command is fresh (FRESH_FOR_S) it is repeated every `keep_s`, so the
bridge's 300 ms deadman is fed; after that the lease sends STOP frames (`hold`: its frames must never stop,
7052) and the drive link goes silent (the deadman stops the tank). Every drive() makes a frame due, changed
or not. The bridge admits 25 drive frames a second per client (ws_clients.h kStreamLimitPerS, a fixed 1 s
window) and 60 messages of any kind (the person stream and camera moves share the lease's socket): frames
at most every MIN_GAP_S keep 5 a second spare for WiFi bunching and leave the total its room."""

from __future__ import annotations

import asyncio
import contextlib
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from conqueror_ai.domain.drive.curves import STOP, Command
from conqueror_ai.generated import bridge_limits as lim

STREAM_PER_S = lim.STREAM_PER_S  # drive frames a second the bridge admits, v 0 too (ws_clients.cpp admit)
MIN_GAP_S = 0.05  # at most 20 frames a second: 5 under the bridge's limit (was 80 ms + a 20-50 ms poll)
FRESH_FOR_S = 0.5  # a command is repeated only this long: a stuck engine is left to the deadman / STOP frames
MAX_WAIT_S = 1.0  # the loop looks again at least this often with nothing due


@dataclass(frozen=True)
class PaceRule:
    keep_s: float  # a frame at least this often while there is one to repeat (under the 0.3 s deadman)
    hold: bool  # frames never stop: a held stop is repeated, a stale command becomes STOP frames (the lease)


class FramePacer:
    """Pure: which frame is due at `now`, and how long until one may be. Times are the caller's clock."""

    def __init__(self, rule: PaceRule, now_s: float) -> None:
        self.rule = rule
        self.cmd = STOP
        self._set_s = now_s  # the lease start counts as a command: its first v 0 frame is repeated
        self._sent_s: float | None = None
        self._pending = rule.hold  # a newer command waits for its frame (the lease's first frame at once)

    def set(self, cmd: Command, now_s: float) -> None:
        """The engine's newest command. On the drive link a stop is due only after motion (a stop from a run
        that never drove would hold a phone driver's tank, bridge R9.6)."""
        if self.rule.hold or cmd != STOP or self.cmd != STOP:
            self._pending = True
        self.cmd, self._set_s = cmd, now_s

    def drop(self) -> None:
        """STOP, and nothing waiting: the caller stops the tank another way (a `stop`, the lease's last
        frame)."""
        self.cmd, self._pending = STOP, False

    def gap_left(self, now_s: float) -> float:
        return 0.0 if self._sent_s is None else max(0.0, self._sent_s + MIN_GAP_S - now_s)

    def due(self, now_s: float) -> Command | None:
        if self.gap_left(now_s) > 1e-9:
            return None
        if self._pending:
            return self.cmd
        if self._sent_s is None or now_s - self._sent_s < self.rule.keep_s - 1e-9:
            return None
        return self._repeat(now_s)

    def sent(self, cmd: Command, now_s: float) -> None:
        """A frame went (stamped before the send's await: a drive() during it waits its gap)."""
        self._sent_s, self._pending = now_s, False

    def wait_s(self, now_s: float) -> float:
        """Until a frame may be due: the gap's end for a waiting command, the next keep-alive, or inf when
        nothing will be repeated before the next command."""
        if self._pending:
            return self.gap_left(now_s)
        if self._sent_s is None:
            return math.inf
        at = self._sent_s + self.rule.keep_s
        if self._repeat(at) is None:
            return math.inf
        return max(0.0, at - now_s)

    def _repeat(self, now_s: float) -> Command | None:
        if now_s - self._set_s > FRESH_FOR_S:
            return STOP if self.rule.hold else None
        return self.cmd if self.rule.hold or self.cmd != STOP else None


class PacedFrames:
    """The pacer on the event loop: drive() sends at once when due; run() sends a waiting command at its
    gap's end and the keep-alives, woken by drive() / poke() instead of polling."""

    def __init__(self, rule: PaceRule, send: Callable[[Command], Awaitable[None]]) -> None:
        self.pacer = FramePacer(rule, time.monotonic())
        self._send = send
        self._wake = asyncio.Event()

    async def drive(self, cmd: Command) -> None:
        self.pacer.set(cmd, time.monotonic())
        await self.flush()
        self._wake.set()

    def poke(self) -> None:
        self._wake.set()

    async def flush(self) -> None:
        now = time.monotonic()
        frame = self.pacer.due(now)
        if frame is not None:
            self.pacer.sent(frame, now)
            await self._send(frame)

    async def run(self, stop: asyncio.Event, go_on: Callable[[], bool]) -> None:
        while not stop.is_set() and go_on():
            self._wake.clear()
            await self.flush()
            wait = min(self.pacer.wait_s(time.monotonic()), MAX_WAIT_S)
            await _first(self._wake, stop, wait)


async def _first(a: asyncio.Event, b: asyncio.Event, timeout_s: float) -> None:
    """Until either event is set or timeout_s has passed."""
    if a.is_set() or b.is_set():
        return
    waits = [asyncio.ensure_future(a.wait()), asyncio.ensure_future(b.wait())]
    try:
        await asyncio.wait(waits, timeout=timeout_s, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for w in waits:
            w.cancel()
        for w in waits:
            with contextlib.suppress(asyncio.CancelledError):
                await w
