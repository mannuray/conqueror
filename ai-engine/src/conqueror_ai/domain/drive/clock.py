"""The skills' tick clock (review S-E2): the time since the last tick for the speed ramp (clamped, so a stall
causes no jump), the stale rule (a map that can't see stops the tank at once; STALE_GIVE_UP_S of it ends
the run, design-notes §157.2) and the ramp itself - one copy for roam, the chase, the moves and the games."""

from __future__ import annotations

from enum import StrEnum

from conqueror_ai.domain.drive.curves import Command, ramp
from conqueror_ai.domain.drive.limits import Limits

MAX_TICK_S = 0.3  # a longer gap between ticks counts as this (no jump in the ramps after a stall)
STALE_GIVE_UP_S = 2.0  # a stale map stops the tank at once; this long ends the run (design-notes §157.2)


class Seeing(StrEnum):
    """What the stale rule says this tick."""

    OK = "ok"  # it can see: drive on
    STOP = "stop"  # it can't: stop at once, on when it sees again
    GIVE_UP = "give_up"  # it hasn't for STALE_GIVE_UP_S: the skill ends stale


class SkillClock:
    def __init__(self, lim: Limits) -> None:
        self.lim = lim
        self.dt = lim.dt_s  # the time since the last tick, clamped at MAX_TICK_S (the ramp's)
        self.gap_s = lim.dt_s  # ... the same, not clamped (the games' unseen time counts it all)
        self.fresh_s = 0.0  # the time of the ticks that could see, summed: the games' timers (LLD §36)
        self._last_s: float | None = None
        self._stale_t0: float | None = None

    def tick(self, now_s: float) -> float:
        """A tick at now_s: the clamped time since the last one (lim.dt_s at the first)."""
        if self._last_s is not None:
            self.gap_s = max(now_s - self._last_s, 0.0)
            self.dt = min(self.gap_s, MAX_TICK_S)
        self._last_s = now_s
        return self.dt

    def restart(self) -> None:
        """As new: the next tick ramps by lim.dt_s again (a fresh route skill's first tick)."""
        self.dt = self.gap_s = self.lim.dt_s
        self._last_s, self._stale_t0 = None, None

    def seeing(self, now_s: float, ok: bool) -> Seeing:
        """The stale rule: ok - the map, the pose and a snapshot are there."""
        if ok:
            self._stale_t0 = None
            self.fresh_s += self.gap_s  # a stale gap adds only the one tick that ends it
            return Seeing.OK
        if self._stale_t0 is None:
            self._stale_t0 = now_s
        return Seeing.GIVE_UP if now_s - self._stale_t0 >= STALE_GIVE_UP_S - 1e-9 else Seeing.STOP

    def ramp(self, cmd: Command, want: Command) -> Command:
        """One ramp step from cmd toward want over this tick's dt."""
        return ramp(cmd, want, self.dt, self.lim)
