"""The bridge's limits the engine works inside come from one generated module (protocol/defs/limits.yaml;
protocol generator LLD: Bridge limits; review 2026-12-25 F4): each value is pinned; the engine's copies
are the generated ones."""

from __future__ import annotations

import inspect
from types import ModuleType

from conqueror_ai.adapters import drive_link, lease_driver, skill_link
from conqueror_ai.domain import names, person, sim_world
from conqueror_ai.domain.drive import game_skills
from conqueror_ai.generated import bridge_limits as lim


def test_the_values() -> None:  # none changed from the hand copies
    assert lim.RATE_DEADMAN_MS == 300
    assert lim.STREAM_PER_S == 25
    assert lim.WS_MESSAGE_BYTES == 200
    assert lim.SKILL_THING_BYTES == 24
    assert lim.SKILL_THINGS_PARTS == 48
    assert lim.GAME_BLIND_TURN_CM == 30
    assert lim.GAME_TURN_CM == 15
    assert lim.GAME_RUN_AWAY_MS == 3000
    assert lim.GAME_CONFIRM_PICS == 2
    assert (lim.THING_WORDS_ITEMS, lim.THING_NAMES_ITEMS, lim.THING_NAME_BYTES) == (48, 8, 24)


def _reads_the_generated(module: ModuleType) -> bool:
    return "bridge_limits" in inspect.getsource(module)


def test_the_engine_reads_the_generated_limits() -> None:
    for module in (sim_world, person, skill_link):
        assert _reads_the_generated(module), module.__name__
    assert sim_world.DEADMAN_S == lim.RATE_DEADMAN_MS / 1000
    assert person.CONFIRM_PICS == lim.GAME_CONFIRM_PICS
    assert skill_link.THING_MAX_BYTES == lim.SKILL_THING_BYTES
    assert skill_link.PARTS_MAX == lim.SKILL_THINGS_PARTS
    # a 10-byte margin under the bridge's buffer (it takes len < 200): kept as it was
    assert skill_link.FRAME_MAX == lim.WS_MESSAGE_BYTES - 10 == 190
    assert _reads_the_generated(names)  # the loose names' bounds (review nit 2026-12-25: a hand copy of 48)
    assert (names.MAX_WORDS, names.MAX_NAMES, names.MAX_NAME_BYTES) == (
        lim.THING_WORDS_ITEMS,
        lim.THING_NAMES_ITEMS,
        lim.THING_NAME_BYTES,
    )


def test_the_copies_still_by_comment_match() -> None:
    """The values game_skills.py and the pacer now read from the generated module, and the margins that stay
    hand-picked inside the bridge's limits (2026-12-25)."""
    assert game_skills.BLIND_TURN_M == lim.GAME_BLIND_TURN_CM / 100
    assert game_skills.TURN_FROM_M == lim.GAME_TURN_CM / 100
    assert game_skills.RUN_GAP_S == lim.RATE_DEADMAN_MS / 1000  # the bridge's kRunGapMs is the deadman
    assert game_skills.RUN_MAX_S < lim.GAME_RUN_AWAY_MS / 1000  # inside the bridge's 3 s, a margin
    assert game_skills.CONFIRM_PICS == lim.GAME_CONFIRM_PICS
    assert lease_driver.STREAM_PER_S == lim.STREAM_PER_S
    assert lease_driver.KEEP_S < lim.RATE_DEADMAN_MS / 1000
    assert lease_driver.SEND_GAP_NOTE_S < lim.RATE_DEADMAN_MS / 1000
    for gap in (lease_driver.MIN_GAP_S, drive_link.MIN_GAP_S):
        assert 1 / gap <= lim.STREAM_PER_S
