"""The one drive-frame pacer (AI engine LLD §36, review P2.5): a changed command at once when the gap has
passed, frames never faster than the bridge admits, the deadman always fed while a command is fresh."""

from __future__ import annotations

import asyncio
import itertools
import math
import time
from collections.abc import AsyncIterator

import pytest

from conqueror_ai.adapters.frame_pacer import (
    FRESH_FOR_S,
    MIN_GAP_S,
    STREAM_PER_S,
    FramePacer,
    PaceRule,
)
from conqueror_ai.adapters.lease_driver import KEEP_S, LeaseDriver
from conqueror_ai.domain.drive.curves import STOP, Command
from tests.fake_bridge import FakeBridge
from tests.test_lease_driver import connected

LEASE = PaceRule(keep_s=KEEP_S, hold=True)  # LeaseDriver: frames for as long as the lease lives
LINK = PaceRule(keep_s=0.2, hold=False)  # DriveLink: a moving command refreshed, then silence
DEADMAN_S = 0.3  # the bridge's (motion service / skill lease)
GO = Command(20.0, 0.0)


@pytest.fixture
async def bridge() -> AsyncIterator[FakeBridge]:
    b = FakeBridge()
    await b.start()
    yield b
    await b.stop()


def run_clock(pacer: FramePacer, sets: dict[float, Command], until_s: float) -> list[tuple[float, Command]]:
    """A fake clock in 1 ms steps: the commands given at their times; the frames the pacer lets out."""
    sent: list[tuple[float, Command]] = []
    for k in range(round(until_s * 1000) + 1):
        now = k / 1000
        if now in sets:
            pacer.set(sets[now], now)
        frame = pacer.due(now)
        if frame is not None:
            pacer.sent(frame, now)
            sent.append((now, frame))
    return sent


def test_the_bridge_limit_with_room() -> None:
    assert MIN_GAP_S >= 1.0 / STREAM_PER_S + 0.005  # 25 a second admitted (ws_clients.h); WiFi bunching room


def test_a_changed_command_goes_out_at_once_when_the_gap_has_passed() -> None:
    p = FramePacer(LEASE, 0.0)
    assert p.due(0.0) == STOP  # the lease's first frame at once
    p.sent(STOP, 0.0)
    p.set(GO, MIN_GAP_S)
    assert p.due(MIN_GAP_S) == GO  # no poll, no 80 ms wait


def test_a_command_inside_the_gap_waits_exactly_to_its_end() -> None:
    p = FramePacer(LEASE, 0.0)
    p.sent(STOP, 0.0)
    p.set(GO, 0.010)
    assert p.due(0.010) is None
    assert p.wait_s(0.010) == pytest.approx(MIN_GAP_S - 0.010)
    assert p.due(MIN_GAP_S) == GO


def test_the_gap_rule_holds_whatever_the_engine_sends() -> None:
    """drive() every 10 ms, the command changing each time, moves and stops mixed: never two frames within
    MIN_GAP_S, never more than STREAM_PER_S in any second, and the newest command always gets out."""
    sets = {k / 100: (GO if k % 3 else STOP) if k % 2 else Command(20.0, float(k)) for k in range(300)}
    for rule in (LEASE, LINK):
        sent = run_clock(FramePacer(rule, 0.0), sets, 3.2)
        times = [t for t, _ in sent]
        assert min(b - a for a, b in itertools.pairwise(times)) >= MIN_GAP_S - 1e-9
        assert max(sum(1 for t in times if s <= t < s + 1.0) for s in times) <= STREAM_PER_S - 5
        assert sent[-1][1] == sets[2.99]


def test_a_fresh_command_feeds_the_deadman() -> None:
    for rule in (LEASE, LINK):
        sent = run_clock(FramePacer(rule, 0.0), {0.0: GO}, FRESH_FOR_S)
        times = [t for t, _ in sent]
        assert times[0] == 0.0 and all(c == GO for _, c in sent)
        assert max(b - a for a, b in itertools.pairwise(times)) <= rule.keep_s + 1e-9 < DEADMAN_S


def test_a_stale_command_becomes_stop_frames_on_the_lease_and_silence_on_the_link() -> None:
    lease = run_clock(FramePacer(LEASE, 0.0), {0.0: GO}, 2.0)
    assert all(c == STOP for t, c in lease if t > FRESH_FOR_S + KEEP_S)
    assert max(b - a for a, b in itertools.pairwise([t for t, _ in lease])) <= KEEP_S + 1e-9
    link = run_clock(FramePacer(LINK, 0.0), {0.0: GO}, 2.0)
    assert max(t for t, _ in link) <= FRESH_FOR_S and all(c == GO for _, c in link)


def test_the_link_sends_one_stop_after_motion_and_none_before() -> None:
    p = FramePacer(LINK, 0.0)
    p.set(STOP, 0.0)
    assert p.due(0.0) is None and math.isinf(p.wait_s(0.0))  # never drove: nothing to stop
    sent = run_clock(FramePacer(LINK, 0.0), {0.0: GO, 0.1: STOP}, 1.0)
    assert [c for _, c in sent][-1] == STOP and [c for _, c in sent].count(STOP) == 1


def test_nothing_to_repeat_waits_for_the_next_command() -> None:
    p = FramePacer(LINK, 0.0)
    p.set(GO, 0.0)
    p.sent(GO, 0.0)
    assert p.wait_s(0.0) == pytest.approx(LINK.keep_s)
    p.set(STOP, 0.1)
    p.sent(STOP, 0.15)
    assert math.isinf(p.wait_s(0.15))  # a held stop on the link: silence until a new command


async def test_a_waiting_command_leaves_at_the_gaps_end_not_a_poll_later(bridge: FakeBridge) -> None:
    """On the real loop: a command given 10 ms after a frame goes out MIN_GAP_S after that frame (was 80 ms +
    up to a 20 ms poll)."""
    link = await connected(bridge)
    stop = asyncio.Event()
    d = LeaseDriver(link, 3)
    sent: list[tuple[float, Command]] = []
    real = link.drive

    async def timed(id: int, cmd: Command) -> None:
        sent.append((time.monotonic(), cmd))
        await real(id, cmd)

    link.drive = timed  # type: ignore[method-assign]
    task = asyncio.create_task(d.run(stop))
    try:
        lags: list[float] = []
        for k in range(5):
            await asyncio.sleep(0.15)
            await d.drive(Command(20.0, float(k)))  # out at once (the gap has passed)
            t_first = sent[-1][0]
            await asyncio.sleep(0.010)
            await d.drive(Command(21.0, float(k)))  # inside the gap: waits for it
            async with asyncio.timeout(1.0):
                while sent[-1][1] != Command(21.0, float(k)):
                    await asyncio.sleep(0.001)
            lags.append(sent[-1][0] - t_first)
        assert min(lags) >= MIN_GAP_S - 0.002
        assert sorted(lags)[2] <= MIN_GAP_S + 0.012, lags  # the median: no poll delay
    finally:
        stop.set()
        await task
        await link.close()
