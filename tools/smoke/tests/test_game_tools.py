"""Plan G1 Task 6: the pure parts of fake_person.py and game_cap.py."""

from __future__ import annotations

import pytest

from fake_person import Script, distance_at, person_message
from game_cap import STEPS, TARGET_CMS, mean_of_pair, parse_args, pick_cap, roll_cm, speed_cms


def test_the_script_approaches_then_steps_back() -> None:
    s = Script(80.0, 25.0, 3.0, back_cm=60.0, back_after_s=5.0)
    assert distance_at(s, 0.0) == 80.0
    assert distance_at(s, 1.5) == pytest.approx(52.5)
    assert distance_at(s, 4.0) == 25.0
    assert distance_at(s, 5.0) == 60.0


def test_a_person_message_says_coming_or_going() -> None:
    s = Script(80.0, 25.0, 3.0)
    first = person_message(s, 0.0, None)
    assert first == {
        "t": "person",
        "seen": True,
        "d_cm": 80,
        "bearing": 0,
        "coming": 0,
        "sure": 0.9,
        "age_ms": 0,
    }
    assert person_message(s, 1.0, 80.0)["coming"] == 1
    assert person_message(Script(25.0, 80.0, 3.0), 1.0, 25.0)["coming"] == -1
    assert person_message(Script(unseen=True), 0.0, None)["seen"] is False


def test_speed_from_the_encoders() -> None:
    assert speed_cms(1503, 1.0, 7514) == pytest.approx(20.0, abs=0.01)
    with pytest.raises(ValueError):
        speed_cms(100, 0.0, 7514)


def test_the_cap_is_the_largest_step_not_over_30() -> None:  # owner, design-notes §263
    table = [(50, 25.4), (55, 27.0), (60, 29.6), (65, 31.0), (70, 33.0)]
    assert pick_cap(table) == 60
    assert pick_cap([(50, 31.0)]) is None


def test_the_roll_after_the_stop_from_the_encoders() -> (
    None
):  # R34.18: compared with the learned roll
    assert roll_cm(751, 7514) == pytest.approx(10.0, abs=0.01)
    assert roll_cm(-5, 7514) == 0.0  # a jitter backwards is no roll


# ---- the floor run 2026-11-10 (design-notes §233): speeds zig-zagged - never saved
def test_a_table_whose_speed_falls_with_more_power_is_refused() -> None:
    zigzag = [(50, 26.8), (55, 27.2), (60, 16.9), (65, 31.2), (70, 18.7), (90, 23.4)]
    assert pick_cap(zigzag) is None


def test_two_runs_that_disagree_are_refused() -> None:
    assert mean_of_pair(18.0, 18.6) == pytest.approx(18.3)
    assert mean_of_pair(18.0, 26.0) is None  # more than 2 cm/s apart: something cut a step short


def test_the_steps_cover_where_30_cms_lies() -> (
    None
):  # §233: 60 % did 29.1 cm/s, a full battery is quicker
    assert STEPS[0] <= 50 and STEPS[-1] >= 70 and TARGET_CMS == 30.0


def test_save_takes_a_measured_cap_without_driving_again() -> None:
    # 2026-11-23: the bridge drops a client silent for 3 s (§142), so the save after a long
    # "save?" prompt went to a closed socket; --save saves on a fresh connection, no drive
    assert parse_args(["--save", "70"]).save == 70
    assert parse_args([]).save is None
    for bad in (
        "0",
        "49",
        "71",
        "100",
    ):  # final review m2: only the measured range (R34.18 assumes 30 cm/s)
        with pytest.raises(SystemExit):
            parse_args(["--save", bad])
