"""The tick gate (AI engine LLD §36, review P2.6): code on the event loop that must run between a skill's
ticks (`tick_lock`, held by SkillRunner while the skill ticks in its worker thread) waits for the lock by
polling on the loop, never by blocking it - a slow or hung tick cannot freeze the drive frames, the feed or
Ctrl-C. Never take the lock with a plain `with` on the loop, and never in a thread that waits for the loop:
the lock is only ever held by a thread that lets go by itself, or by loop code that does not await."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import AsyncGenerator

GUARD_POLL_S = 0.002  # waiting for a ticking skill: look again this often


@contextlib.asynccontextmanager
async def tick_gate(lock: threading.Lock | None) -> AsyncGenerator[None]:
    """Holds `lock` for a block that does not await (None: no lock, as cq-map / cq-objects)."""
    if lock is None:
        yield
        return
    while not lock.acquire(blocking=False):
        await asyncio.sleep(GUARD_POLL_S)
    try:
        yield
    finally:
        lock.release()
