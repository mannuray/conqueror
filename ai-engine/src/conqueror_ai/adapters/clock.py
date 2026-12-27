"""The engine's clock (Plan K6, AI engine LLD §42.2): the running event loop's time. On the normal loop that
is time.monotonic() - nothing changes on the tank; the sim's virtual-time loop moves it, and with it every
timer and deadline on the sim's path. Wall dates (the memory's, Talk's records) stay time.time()."""

from __future__ import annotations

import asyncio
import time


def now_s() -> float:
    try:
        return asyncio.get_running_loop().time()
    except RuntimeError:  # no loop running (start-up, a plain test): the same clock the normal loop reads
        return time.monotonic()
