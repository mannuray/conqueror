"""The skills' tick clock and the slow planner (review S-E2)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from conqueror_ai.domain.drive.clock import MAX_TICK_S, STALE_GIVE_UP_S, Seeing, SkillClock
from conqueror_ai.domain.drive.curves import STOP, Command, ramp
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.planner import Planner, Weights


def test_dt_is_the_time_between_ticks_clamped_the_gap_is_not() -> None:
    lim = Limits()
    c = SkillClock(lim)
    assert c.tick(10.0) == lim.dt_s and c.gap_s == lim.dt_s  # the first tick: the nominal step
    assert c.tick(10.07) == pytest.approx(0.07)
    assert c.tick(11.07) == MAX_TICK_S and c.gap_s == pytest.approx(1.0)  # a stall: no jump in the ramp
    assert c.tick(11.0) == 0.0  # a clock going back counts as no time
    c.restart()
    assert c.tick(20.0) == lim.dt_s


def test_the_stale_rule() -> None:
    c = SkillClock(Limits())
    assert c.seeing(0.0, True) == Seeing.OK
    assert c.seeing(1.0, False) == Seeing.STOP
    assert c.seeing(1.0 + STALE_GIVE_UP_S - 0.01, False) == Seeing.STOP
    assert c.seeing(1.0 + STALE_GIVE_UP_S, False) == Seeing.GIVE_UP
    assert c.seeing(5.0, True) == Seeing.OK
    assert c.seeing(5.5, False) == Seeing.STOP  # counts again from the new stale start


def test_the_ramp_uses_the_measured_dt() -> None:
    lim = Limits()
    c = SkillClock(lim)
    c.tick(0.0)
    c.tick(0.05)
    want = Command(lim.v_cap_cms, 10.0)
    assert c.ramp(STOP, want) == ramp(STOP, want, c.dt, lim)
    assert c.dt == pytest.approx(0.05)


def test_slowed_keeps_every_setting() -> None:
    p = Planner(Limits(), Weights(progress=2.0), spin_from_deg=90.0, blind_spin=True, unknown_slows=False)
    s = p.slowed()
    assert s.lim == replace(p.lim, v_cap_cms=min(p.lim.v_cap_cms, p.lim.slow_cms))
    assert (s.w, s.spin_from_deg, s.blind_spin, s.unknown_slows) == (p.w, 90.0, True, False)
    n = p.with_lim(replace(p.lim, stop_range_m=0.6))
    assert n.lim.stop_range_m == 0.6 and (n.w, n.spin_from_deg, n.blind_spin, n.unknown_slows) == (
        p.w,
        90.0,
        True,
        False,
    )
