"""The tick gate (AI engine LLD §36, review P2.6): code on the event loop that must run between a skill's
ticks (`TickGate`, held by SkillRunner while the skill ticks in its worker thread) waits for it by
polling on the loop, never by blocking it - a slow or hung tick cannot freeze the drive frames, the feed or
Ctrl-C. The gate is only ever held by a thread that lets go by itself, or by loop code that does not await."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import AsyncGenerator, Generator

GUARD_POLL_S = 0.002  # waiting for a ticking skill: look again this often


class TickGate:
    """The one lock between a skill's ticks and the pictures / questions / home saves (Plan K2, LLD §38.2). It
    lives only in here: the worker thread ticks inside `ticking()`; code on the loop waits in `between()`,
    which polls and never blocks the loop."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    @contextlib.asynccontextmanager
    async def between(self) -> AsyncGenerator[None]:
        """Holds the gate for a block on the loop that does not await."""
        while not self._lock.acquire(blocking=False):
            await asyncio.sleep(GUARD_POLL_S)
        try:
            yield
        finally:
            self._lock.release()

    @contextlib.contextmanager
    def ticking(self) -> Generator[None]:
        """Holds the gate while a skill ticks - in SkillRunner's worker thread, never on the loop."""
        with self._lock:
            yield
