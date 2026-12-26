"""Test helpers that look inside a TickGate (Plan K2): whether it is held, and taking it as a blocking lock -
what a test checks or stands in for, never what engine code may do (the gate's lock is private to it)."""

from __future__ import annotations

from conqueror_ai.app.tick_gate import TickGate


def held(gate: TickGate) -> bool:
    return gate._lock.locked()  # pyright: ignore[reportPrivateUsage]


def take(gate: TickGate, timeout_s: float = -1) -> bool:
    return gate._lock.acquire(timeout=timeout_s)  # pyright: ignore[reportPrivateUsage]


def let_go(gate: TickGate) -> None:
    gate._lock.release()  # pyright: ignore[reportPrivateUsage]
