"""ESCAPE's phases (Plan K3 Task 4, AI engine LLD §39): a stale map still reaches the skill each phase drives
through, a cancel in any phase stops, and no phase field needs an "unset" guard."""

from __future__ import annotations

import itertools
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conqueror_ai.domain.drive import escape
from conqueror_ai.domain.drive.curves import STOP
from conqueror_ai.domain.drive.escape import EscapeSkill
from conqueror_ai.domain.drive.game_skills import FaceSkill, OrbitSkill
from conqueror_ai.domain.drive.route_follower import RouteFollower
from conqueror_ai.domain.drive.skill import Result, make_input
from tests.test_game_skills import AHEAD_06, CORNER, LIM, T0_S, at_bearing, play, straight_away_only

Setup = Callable[[pytest.MonkeyPatch], tuple[tuple[float, float] | None, dict[str, Any]]]


def _watching(_: pytest.MonkeyPatch) -> tuple[tuple[float, float] | None, dict[str, Any]]:
    return at_bearing(1.5, 30.0), {"edge_clip": True, "walk": (0.0, 0.1)}


def _open(_: pytest.MonkeyPatch) -> tuple[tuple[float, float] | None, dict[str, Any]]:
    return AHEAD_06, {}


def _cornered(mp: pytest.MonkeyPatch) -> tuple[tuple[float, float] | None, dict[str, Any]]:
    straight_away_only(mp)
    return AHEAD_06, {"seen_marks": CORNER}


def _unseen(_: pytest.MonkeyPatch) -> tuple[tuple[float, float] | None, dict[str, Any]]:
    return None, {}


def stopped_in(
    phase: str, setup: Setup, mp: pytest.MonkeyPatch, pick: str = "first"
) -> tuple[EscapeSkill, float]:
    """An ESCAPE played up to a tick in `phase` (the first, a few in, or near its end), and the next tick's
    time."""
    person, kw = setup(mp)
    full = play(EscapeSkill(LIM, 0.80), person, limit_s=40.0, **kw)
    ticks = [k for k, s in enumerate(full.states) if s == phase]
    assert ticks, (phase, full.states)
    k = {"first": ticks[0], "in": ticks[min(3, len(ticks) - 1)], "late": ticks[max(0, len(ticks) - 3)]}[pick]
    skill = EscapeSkill(LIM, 0.80)
    p = play(skill, person, limit_s=(k + 0.5) * LIM.dt_s, **kw)
    assert len(p.states) == k + 1 and skill.state == phase, (k, p.states[-3:], skill.state)
    return skill, T0_S + (k + 1) * LIM.dt_s


@pytest.mark.parametrize(
    ("phase", "setup", "pick", "inner"),
    [
        ("watch", _watching, "in", FaceSkill),
        ("run", _open, "in", RouteFollower),
        ("pass", _cornered, "late", OrbitSkill),
        ("search", _open, "late", FaceSkill),
    ],
)
def test_a_stale_map_reaches_the_inner_skill_in_each_phase(
    phase: str, setup: Setup, pick: str, inner: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Focus 1: the skill the phase drives through still gets the stale tick (it stops and keeps time)."""
    skill, t = stopped_in(phase, setup, monkeypatch, pick)
    calls: list[bool] = []
    real: Callable[..., Any] = inner.tick

    def counting(self: Any, now_s: float, inp: Any) -> Any:
        calls.append(inp.map_ok)
        return real(self, now_s, inp)

    monkeypatch.setattr(inner, "tick", counting)
    out = skill.tick(t, make_input(at=None, snap=None, map_ok=False))
    assert out.cmd == STOP and out.result is None
    assert calls and not any(calls), (phase, calls)


@pytest.mark.parametrize(
    ("phase", "setup"),
    [
        ("start", _unseen),
        ("watch", _watching),
        ("back", _open),
        ("turn", _open),
        ("run", _open),
        ("pass", _cornered),
        ("search", _open),
    ],
)
def test_cancel_in_each_phase_stops(phase: str, setup: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    """Focus 4: a cancel anywhere ends with STOP and "failed"."""
    skill, _ = stopped_in(phase, setup, monkeypatch)
    out = skill.cancel()
    assert out.cmd == STOP and out.result == Result.CANCELLED and skill.state == "failed"


def test_no_unset_field_guards() -> None:
    """Each phase's fields exist from its start: no `raise Broken("self._... unset")` is left (LLD §39.2)."""
    src = Path(escape.__file__).read_text()
    assert not re.findall(r'raise Broken\("self\._', src)


def test_a_finished_pass_is_never_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """Focus 3 (final review): the pass round the person is once per ESCAPE (LLD §33) - after a pass that ends
    round them with still no run open, the search, never a second pass."""
    person, kw = _cornered(monkeypatch)

    def no_run(*_: object) -> None:  # no run ever opens
        return None

    monkeypatch.setattr(EscapeSkill, "_run_spot", no_run)
    p = play(EscapeSkill(LIM, 0.80), person, limit_s=60.0, **kw)
    groups = [k for k, _ in itertools.groupby(p.states)]
    assert groups.count("pass") == 1 and "search" in groups, groups
    assert p.result == Result.NO_WAY
