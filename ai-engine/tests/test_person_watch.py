"""PersonWatch (AI engine LLD §28.2, Plan G2): where the person is, from the front edge, pessimistic."""

from __future__ import annotations

import itertools
import math

import pytest

from conqueror_ai.domain.camera import CameraModel
from conqueror_ai.domain.person import PersonWatch, moving_range, person_range
from tests.test_person_test import box_at, cam_down

S = 1_000_000  # µs per second


def watch_at(d: float, bearing: float = 0.0, t_us: int = 0, sonar: float | None = None) -> PersonWatch:
    w = PersonWatch()
    cam = cam_down()
    w.update([box_at(cam, d, bearing)], cam, sonar, t_us)
    return w


def test_one_metre_ahead_reads_one_metre_less_two_sigma() -> None:
    e = watch_at(1.0).latest(0)
    assert e is not None and e.seen
    assert e.d_m == pytest.approx(0.80, abs=0.02)  # sigma 0.10 m up to 1 m
    assert e.bearing_deg == pytest.approx(0.0, abs=1.0)


def test_beyond_one_metre_the_margin_grows() -> None:
    e = watch_at(1.5).latest(0)
    assert e is not None and e.d_m == pytest.approx(1.5 - 0.3, abs=0.03)  # sigma 0.10 x 1.5


def test_farther_never_reads_nearer() -> None:
    """One margin rule, no jump at 1 m (the floor runs: 1.05 m read 0.6, nearer than 1.0 m's 0.8)."""
    reads = [watch_at(d / 100).latest(0) for d in range(80, 160, 5)]
    ds = [e.d_m for e in reads if e is not None and e.d_m is not None]
    assert len(ds) == len(reads)
    assert all(b >= a - 0.01 for a, b in itertools.pairwise(ds))


def test_the_sonar_wins_near_and_ahead() -> None:
    e = watch_at(0.9, 0.0, sonar=0.6).latest(0)
    assert e is not None and e.d_m == pytest.approx(0.6 - 0.2, abs=0.02)
    aside = watch_at(0.9, 30.0, sonar=0.6).latest(0)  # outside ±12°: not the person's echo
    assert aside is not None and aside.d_m == pytest.approx(0.9 - 0.2, abs=0.03)


def test_an_echo_far_nearer_than_the_camera_is_not_the_person() -> None:
    """A table leg 35 cm ahead, the person seen at 1.24 m (§246): the leg is not the person."""
    e = watch_at(1.24, 0.0, sonar=0.36).latest(0)
    assert e is not None and e.d_m == pytest.approx(1.24 * 0.8, abs=0.03)
    near = watch_at(0.9, 0.0, sonar=0.45).latest(0)  # 45 cm nearer: still the person's arms
    assert near is not None and near.d_m == pytest.approx(0.45 - 0.2, abs=0.02)


def test_a_box_cut_by_the_pictures_bottom_reads_close() -> None:
    w = PersonWatch()
    cam = cam_down()
    w.update([(100.0, 100.0, 200.0, 239.0)], cam, None, 0)  # the test camera is 320 x 240
    e = w.latest(0)
    assert e is not None and e.seen and e.d_m is not None and e.d_m <= 0.35


def test_of_two_people_the_nearer_counts() -> None:
    w = PersonWatch()
    cam = cam_down()
    w.update([box_at(cam, 1.6, 0.0), box_at(cam, 0.9, 20.0)], cam, None, 0)
    e = w.latest(0)
    assert e is not None and e.bearing_deg == pytest.approx(20.0, abs=1.5)


def test_coming_and_going() -> None:
    cam = cam_down()
    w = PersonWatch()
    for i in range(7):  # 1.0 -> 0.7 m over 0.6 s
        w.update([box_at(cam, 1.0 - 0.05 * i, 0.0)], cam, None, i * 100_000)
    e = w.latest(600_000)
    assert e is not None and e.coming == 1
    w2 = PersonWatch()
    for i in range(7):
        w2.update([box_at(cam, 0.7 + 0.05 * i, 0.0)], cam, None, i * 100_000)
    e2 = w2.latest(600_000)
    assert e2 is not None and e2.coming == -1
    w3 = PersonWatch()
    for i in range(7):
        w3.update([box_at(cam, 1.0 + 0.005 * i, 0.0)], cam, None, i * 100_000)
    e3 = w3.latest(600_000)
    assert e3 is not None and e3.coming == 0


def test_out_of_view_carries_the_last_seen_distance() -> None:
    """§248: no countdown to caught - only sightings and touches catch (the bridge, R34.14)."""
    cam = cam_down()
    w = PersonWatch()
    for i in range(6):  # 0.70 -> 0.60 m, coming
        w.update([box_at(cam, 0.70 - 0.02 * i, 0.0)], cam, None, i * 100_000)
    last = w.latest(500_000)
    assert last is not None and last.d_m is not None
    for t in (600_000, 900_000, 1_200_000, 1_500_000):
        w.update([], cam, None, t)
        e = w.latest(t)
        assert e is not None and not e.seen and e.d_m == pytest.approx(last.d_m)


def test_last_seen_far_does_not_count_down() -> None:
    cam = cam_down()
    w = PersonWatch()
    w.update([box_at(cam, 1.6, 0.0)], cam, None, 0)
    w.update([], cam, None, 2 * S)
    e = w.latest(2 * S)
    assert e is not None and not e.seen and e.d_m is not None and e.d_m > 0.5


def test_the_wire_message_ages_with_the_picture() -> None:
    w = watch_at(0.9, 10.0, t_us=1 * S)  # not on the 1 m boundary (10 cm / 20 % margins)
    e = w.latest(1 * S)
    assert e is not None
    m = e.wire(1 * S + 250_000)  # the newest picture is 250 ms old (a frozen camera's grows)
    assert m["t"] == "person" and m["seen"] is True
    assert m["d_cm"] == 70 and m["bearing"] == 10 and m["age_ms"] == 250
    assert m["coming"] in (-1, 0, 1) and 0.0 <= m["sure"] <= 1.0
    assert PersonWatch().latest(0) is None


# ---- final review fixes
def test_a_cut_box_beats_a_far_ranged_one() -> None:  # C1: the baby under the picture, the parent at 2 m
    w = PersonWatch()
    cam = cam_down()
    w.update([box_at(cam, 2.0, 0.0), (200.0, 150.0, 300.0, 239.0)], cam, None, 0)
    e = w.latest(0)
    assert e is not None and e.seen and e.d_m is not None and e.d_m <= 0.35


def test_a_sky_box_does_not_hide_a_cut_one() -> None:  # C1
    w = PersonWatch()
    cam = cam_down()
    w.update([(100.0, 0.0, 140.0, 5.0), (200.0, 150.0, 300.0, 239.0)], cam, None, 0)
    e = w.latest(0)
    assert e is not None and e.seen and e.d_m is not None and e.d_m <= 0.35


def test_a_flickering_near_person_is_not_hidden_by_a_far_one() -> None:  # I1: unsure = nearer
    cam = cam_down()
    w = PersonWatch()
    for i, d in enumerate([0.6, 2.0, 2.0, 0.6, 2.0]):
        w.update([box_at(cam, d, 0.0)], cam, None, i * 60_000)
    e = w.latest(4 * 60_000)
    assert e is not None and e.d_m is not None and e.d_m <= 0.6


def test_the_estimate_carries_the_side_edge() -> None:  # LLD §28.12
    w = PersonWatch()
    cam = cam_down()
    _, top, _, bottom = box_at(cam, 0.8, 0.0)
    e = w.update([(0.0, top, 50.0, bottom)], cam, None, 0)
    assert e is not None and e.edge == 1
    assert watch_at(1.0).latest(0).edge == 0  # type: ignore[union-attr]


def test_a_tank_restart_starts_the_watch_afresh() -> None:  # design-notes §238: the clock went back
    cam = cam_down()
    w = PersonWatch()
    w.update([box_at(cam, 0.3, 0.0)], cam, None, 600 * S)  # handled close before the restart
    e = w.update([box_at(cam, 1.0, -35.0)], cam, None, 5 * S)  # the new clock: sitting 1 m aside
    assert e is not None and e.d_m == pytest.approx(0.80, abs=0.03)
    assert e.coming == 0  # no change of distance across two clocks
    later = w.update([box_at(cam, 1.0, -35.0)], cam, None, 5 * S + 400_000)
    assert later is not None and later.d_m == pytest.approx(0.80, abs=0.03)


def sky_box(cam: CameraModel, bearing_deg: float) -> tuple[float, ...]:
    """A seated person's upper-body box: its bottom above the horizon (no distance), at the bearing."""
    x1, _, x2, _ = box_at(cam, 50.0, bearing_deg)
    box = (x1, 0.0, x2, 60.0)
    assert person_range(cam, box).reason == "sky"
    return box


def test_a_sky_box_has_a_bearing() -> None:  # design-notes §239
    cam = cam_down()
    r = person_range(cam, sky_box(cam, -30.0))
    assert r.dist_m is None and r.bearing_deg == pytest.approx(-30.0, abs=3.0)


def test_a_sky_box_is_seen_at_the_last_measured_distance() -> None:  # §239: owner "A"
    cam = cam_down()
    w = PersonWatch()
    w.update([box_at(cam, 0.9, -30.0)], cam, None, 0)
    e = w.update([sky_box(cam, -30.0)], cam, None, 600_000)
    assert e is not None and e.seen and e.sure == pytest.approx(0.6)
    assert e.d_m == pytest.approx(0.70, abs=0.03) and e.bearing_deg == pytest.approx(-30.0, abs=3.0)


def test_a_sky_box_without_a_recent_distance_reads_close() -> None:  # §239: older than 1 s, or none
    cam = cam_down()
    w = PersonWatch()
    w.update([box_at(cam, 1.0, -30.0)], cam, None, 0)
    e = w.update([sky_box(cam, -30.0)], cam, None, 1_500_000)
    assert e is not None and e.seen and e.d_m == pytest.approx(0.15, abs=0.01)  # 35 cm less 2 sigma
    fresh = PersonWatch().update([sky_box(cam, 10.0)], cam, None, 0)
    assert fresh is not None and fresh.seen and fresh.d_m == pytest.approx(0.15, abs=0.01)


def test_a_sky_box_beside_a_measured_one_takes_its_distance() -> None:  # §239: two boxes, one person
    cam = cam_down()
    e = PersonWatch().update([sky_box(cam, -30.0), box_at(cam, 0.9, -30.0)], cam, None, 0)
    assert e is not None and e.seen and e.d_m == pytest.approx(0.70, abs=0.03)  # not caught


# ---- design-notes §249 (AI engine LLD §28.20): pictures taken while the camera pans still feed the watch
def panned(pan_deg: float) -> CameraModel:
    c = cam_down()
    return c.for_frame(c.pose, pan_deg, c.tilt_deg)


def test_a_box_seen_while_the_camera_pans_reads_the_nearer_distance_nearest_ahead() -> None:
    start, now = panned(0.0), panned(-30.0)  # the sweep swinging right
    box = box_at(now, 1.0, -40.0)
    a, b = person_range(start, box), person_range(now, box)
    assert (
        a.bearing_deg is not None
        and b.bearing_deg is not None
        and a.dist_m is not None
        and b.dist_m is not None
    )
    r = moving_range((start, now), box)
    assert r.bearing_deg == pytest.approx(min(a.bearing_deg, b.bearing_deg, key=abs))
    assert r.dist_m == pytest.approx(min(a.dist_m, b.dist_m))
    w = PersonWatch()
    e = w.update([box], (start, now), None, 0)
    assert e is not None and e.seen and e.d_m is not None
    assert e.d_m <= min(a.dist_m, b.dist_m) - 0.19  # minus 2 sigma, as a still picture


def test_ends_either_side_of_ahead_read_straight_ahead() -> None:
    start, now = panned(20.0), panned(-20.0)
    box = box_at(panned(0.0), 1.0, 0.0)
    r = moving_range((start, now), box)
    assert r.bearing_deg == 0.0


def test_a_cut_box_while_panning_stays_cut() -> None:
    start, now = panned(0.0), panned(-30.0)
    h = float(now.cal.size[1])
    r = moving_range((start, now), (100.0, h - 60.0, 160.0, h))
    assert r.reason == "cut" and r.dist_m is None


def test_a_panning_picture_with_nobody_is_fresh_news() -> None:
    w = watch_at(1.0, t_us=0)
    e = w.update([], (panned(0.0), panned(-30.0)), None, S // 2)
    assert e is not None and not e.seen and e.t_us == S // 2


def _unseen_after(w: PersonWatch, t_us: int) -> None:
    w.update([], cam_down(), None, t_us)


def test_out_of_view_bearing_follows_the_turn() -> None:
    """AI engine LLD §28.24: out of view, the estimate is from the pose now to the last spot (the bridge's
    run-away rule, R34.15, reads 'behind' after the tank turned its back)."""
    cam = cam_down()
    w = PersonWatch(front_m=0.13)
    w.update([box_at(cam, 1.0, 0.0)], cam, None, 0, at=(0.0, 0.0, 0.0))
    seen = w.latest(0, at=(0.0, 0.0, 0.0))
    assert seen is not None and seen.seen and seen.d_m is not None
    _unseen_after(w, S)
    e = w.latest(S, at=(0.0, 0.0, math.pi))
    assert e is not None and not e.seen and e.d_m is not None
    assert abs(e.bearing_deg) > 170
    # the spot is seen.d_m beyond the front edge (0.13 m ahead); turned round, the front edge is 0.13 m behind
    assert e.d_m == pytest.approx(seen.d_m + 2 * 0.13, abs=0.01)


def test_out_of_view_without_a_pose_keeps_the_sighting() -> None:
    cam = cam_down()
    w = PersonWatch(front_m=0.13)
    w.update([box_at(cam, 1.0, 20.0)], cam, None, 0, at=(0.0, 0.0, 0.0))
    seen = w.latest(0)
    _unseen_after(w, S)
    e = w.latest(S)
    assert seen is not None and e is not None and not e.seen
    assert e.d_m == seen.d_m and e.bearing_deg == seen.bearing_deg
    w2 = PersonWatch()
    w2.update([box_at(cam, 1.0, 20.0)], cam, None, 0)  # the sighting had no pose
    _unseen_after(w2, S)
    e2 = w2.latest(S, at=(0.0, 0.0, math.pi))
    assert e2 is not None and e2.bearing_deg == pytest.approx(20.0, abs=1.0)


def test_the_person_message_carries_the_bearing_from_the_pose_now() -> None:
    from conqueror_ai.app.game_serve import person_message

    cam = cam_down()
    w = PersonWatch(front_m=0.13)
    w.update([box_at(cam, 1.0, 0.0)], cam, None, 0, at=(0.0, 0.0, 0.0))
    _unseen_after(w, S)
    msg = person_message(w, S, (0.0, 0.0, math.pi))
    assert msg["seen"] is False and abs(msg["bearing"]) >= 170


def test_a_picture_with_nobody_answers_from_the_pose_too() -> None:  # final review M4
    cam = cam_down()
    w = PersonWatch(front_m=0.13)
    w.update([box_at(cam, 1.0, 0.0)], cam, None, 0, at=(0.0, 0.0, 0.0))
    e = w.update([], cam, None, S, at=(0.0, 0.0, math.pi))
    assert e is not None and not e.seen and abs(e.bearing_deg) > 170


# ---- a lone close sighting (design-notes §273, LLD §28.29)
def test_a_sighting_counts_the_pictures_with_the_person_in_the_last_second() -> None:
    cam = cam_down()
    w = PersonWatch()
    e1 = w.update([box_at(cam, 1.0, 0.0)], cam, None, 0)
    assert e1 is not None and e1.pics == 1
    w.update([], cam, None, S // 10)  # a picture without them: not "in a row", still counted
    e2 = w.update([box_at(cam, 1.0, 0.0)], cam, None, S // 5)
    assert e2 is not None and e2.pics == 2
    e3 = w.update([box_at(cam, 1.0, 0.0)], cam, None, 2 * S)  # the others over 1 s old
    assert e3 is not None and e3.pics == 1


def test_an_out_of_view_estimate_keeps_the_last_sightings_pics() -> None:
    cam = cam_down()
    w = PersonWatch()
    w.update([box_at(cam, 1.0, 0.0)], cam, None, 0)
    w.update([box_at(cam, 1.0, 0.0)], cam, None, S // 10)
    _unseen_after(w, S)
    e = w.latest(S)
    assert e is not None and not e.seen and e.pics == 2


def test_the_wire_carries_pics_capped_at_nine() -> None:
    cam = cam_down()
    w = PersonWatch()
    e = None
    for i in range(12):
        e = w.update([box_at(cam, 1.0, 0.0)], cam, None, i * S // 20)
    assert e is not None and e.pics == 12
    assert e.wire(e.t_us)["pics"] == 9


def test_a_cut_box_says_why() -> None:
    w = PersonWatch()
    e = w.update([(200.0, 150.0, 300.0, 239.0)], cam_down(), None, 0)
    assert e is not None and e.reason == "cut" and e.pics == 1


# ---- the person's velocity (Plan G5, AI engine LLD §33.2)

AT0 = (0.0, 0.0, 0.0)


def walk_watch(ds: list[float], dt_us: int = 100_000, t0: int = 0) -> tuple[PersonWatch, int]:
    """Pictures every dt_us with the person straight ahead at each distance in turn, the tank still at AT0."""
    w, cam = PersonWatch(), cam_down()
    t = t0
    for d in ds:
        w.update([box_at(cam, d, 0.0)], cam, None, t, AT0)
        t += dt_us
    return w, t - dt_us


def test_velocity_of_a_spot_moving_along_x() -> None:
    w, last = walk_watch([0.95 - 0.02 * k for k in range(7)])  # 0.2 m/s towards the tank over 0.6 s
    v = w.velocity(last)
    assert v is not None
    assert v[0] == pytest.approx(-0.2, abs=0.05) and v[1] == pytest.approx(0.0, abs=0.05)


def test_velocity_needs_three_spots_over_0_3_s() -> None:
    w, last = walk_watch([0.9, 0.88])
    assert w.velocity(last) is None
    w, last = walk_watch([0.9, 0.89, 0.88], dt_us=50_000)  # three, but only 0.1 s apart in all
    assert w.velocity(last) is None


def test_velocity_of_a_still_person_is_small() -> None:
    w, last = walk_watch([1.00 if k % 2 == 0 else 1.02 for k in range(7)])
    v = w.velocity(last)
    assert v is not None and math.hypot(*v) < 0.05


def test_velocity_forgets_spots_older_than_0_6_s() -> None:
    w, last = walk_watch([0.95 - 0.02 * k for k in range(4)] + [0.89] * 7)  # moved, then still 0.6 s
    v = w.velocity(last)
    assert v is not None and math.hypot(*v) < 0.05


def test_velocity_without_a_pose_is_none() -> None:
    w, cam = PersonWatch(), cam_down()
    for k in range(5):
        w.update([box_at(cam, 0.9, 0.0)], cam, None, k * 100_000)
    assert w.velocity(400_000) is None
