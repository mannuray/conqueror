"""A pin of ESCAPE's every tick (Plan K3 Task 1, AI engine LLD §39.5): the existing ESCAPE tests run with
`play()` recording each play - every tick's state, command and camera pan, and the result. Plan K3 moves
ESCAPE's code into phase objects and must leave every tick as it is. `play()` is a pure sim, so the traces are
the same on any laptop."""

from __future__ import annotations

import hashlib
import inspect
import itertools
from typing import Any

import pytest

from tests import test_game_skills as tg

SCENARIOS = (
    "backs_off_at_once_over_unknown_floor",
    "near_still_backs_off",
    "wall_ends_the_back_off",
    "runs_straight_away_when_open",
    "runs_sideways_when_behind_is_blocked",
    "search_lost",
    "no_open_way_is_no_way",
    "unseen_never_starts",
    "watches_until_near",
    "tries_a_shorter_run",
    "drops_a_run_that_never_drives",
    "run_max_counts_over_tries",
    "never_drives_forward_with_the_person_ahead",
    "run_never_backs_in_its_route_recovery",
    "cornered_goes_round_them",
    "pass_lost_stops_driving",
    "passes_a_long_way_round",
    "run_try_interrupted_by_a_stale_gap_is_not_dropped",
    "watch_lost_is_lost",
)


def digest(plays: list[tg.Play]) -> list[tuple[Any, ...]]:
    out: list[tuple[Any, ...]] = []
    for p in plays:
        ticks = [
            (s, round(c.v_cms, 4), round(c.w_dps, 4), round(pan, 4))
            for s, c, pan in zip(p.states, p.cmds, p.pans, strict=True)
        ]
        sha = hashlib.sha256(
            repr((ticks, [tuple(round(v, 4) for v in c) for c in p.cams])).encode()
        ).hexdigest()
        out.append((str(p.result), [k for k, _ in itertools.groupby(p.states)], len(ticks), sha[:16]))
    return out


def traces(name: str, monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    plays: list[tg.Play] = []
    real = tg.play

    def recording(*a: Any, **k: Any) -> tg.Play:
        p = real(*a, **k)
        plays.append(p)
        return p

    monkeypatch.setattr(tg, "play", recording)
    fn = getattr(tg, f"test_escape_{name}")
    fn(monkeypatch) if "monkeypatch" in inspect.signature(fn).parameters else fn()
    return digest(plays)


# from the base commit (Plan K3 Task 1): result, the state groups, ticks, the trace's digest - per play
PINS: dict[str, list[tuple[Any, ...]]] = {
    "backs_off_at_once_over_unknown_floor": [
        ("done", ["back", "turn", "run", "search", "done"], 100, "f4133c133899c6c1")
    ],
    "cornered_goes_round_them": [
        ("done", ["back", "pass", "turn", "run", "search", "done"], 128, "21f412cf54355cf0")
    ],
    "drops_a_run_that_never_drives": [
        ("done", ["back", "turn", "run", "turn", "run", "search", "done"], 114, "c4d6f5492f90d81f")
    ],
    "near_still_backs_off": [("done", ["back", "turn", "run", "search", "done"], 100, "5b805f3869e4f857")],
    "never_drives_forward_with_the_person_ahead": [
        ("done", ["back", "turn", "run", "turn", "run", "search", "done"], 140, "130e3ce8592b3c7a")
    ],
    "no_open_way_is_no_way": [("no_way", ["back", "search", "failed"], 19, "7e668f5746b67429")],
    "pass_lost_stops_driving": [
        ("done", ["back", "pass", "turn", "run", "search", "done"], 128, "21f412cf54355cf0"),
        ("lost", ["back", "pass", "search", "failed"], 254, "08bec045ed3e4970"),
    ],
    "passes_a_long_way_round": [
        ("done", ["back", "pass", "turn", "run", "search", "done"], 156, "9b7538793aab1539")
    ],
    "run_max_counts_over_tries": [
        ("done", ["back", "turn", "run", "turn", "run", "search", "done"], 113, "a036c1753bbd0145")
    ],
    "run_never_backs_in_its_route_recovery": [
        ("done", ["back", "turn", "run", "search", "done"], 83, "5615e2c47106934c")
    ],
    "run_try_interrupted_by_a_stale_gap_is_not_dropped": [
        ("None", ["back", "turn", "run", "turn", "run"], 101, "516f90b7a2249cd8"),
        ("None", ["back", "turn", "run"], 60, "19611b74248b0ded"),
    ],
    "runs_sideways_when_behind_is_blocked": [
        ("done", ["back", "turn", "run", "search", "done"], 80, "ff1bd1e57266f62d")
    ],
    "runs_straight_away_when_open": [
        ("done", ["back", "turn", "run", "search", "done"], 100, "f4133c133899c6c1")
    ],
    "search_lost": [("lost", ["back", "turn", "run", "search", "failed"], 304, "0aa0d1a55ce6415d")],
    "tries_a_shorter_run": [("done", ["back", "turn", "run", "search", "done"], 91, "d42cd6a519276f9d")],
    "unseen_never_starts": [
        ("no_way", ["start", "failed"], 11, "7ea1773af483ce64"),
        ("no_way", ["start", "failed"], 11, "7ea1773af483ce64"),
    ],
    "wall_ends_the_back_off": [
        ("done", ["back", "turn", "run", "turn", "run", "search", "done"], 104, "5c5b0517253ce041")
    ],
    "watch_lost_is_lost": [("lost", ["watch", "failed"], 216, "2a573ee32277b0c5")],
    "watches_until_near": [("None", ["watch", "back", "turn", "run", "search"], 121, "df7f97d16776d9e0")],
}


@pytest.mark.parametrize("name", SCENARIOS)
def test_the_escape_trace_is_pinned(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    got = traces(name, monkeypatch)
    assert got, "the scenario played nothing"
    assert got == PINS[name]
