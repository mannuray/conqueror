"""World: the run's pure state, handed out as a SkillInput (AI engine LLD §19.5, review F1)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from conqueror_ai.adapters.session import replay
from conqueror_ai.app import map as app_map
from conqueror_ai.app.objects import decode
from conqueror_ai.app.world import World
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.memory import ThingMemory
from conqueror_ai.domain.room_map import RoomMap
from conqueror_ai.domain.types import Frame
from tests.test_map_app import CFG, FloorDepth, session
from tests.test_objects import CAL
from tests.test_objects_app import GREY_JPEG


def world(**kw: object) -> World:
    return World(CAL, CFG, FloorDepth(), frozenset(), {}, Limits(), None, **kw)  # type: ignore[arg-type]


def feed(w: World, folder: Path) -> None:
    for e in replay(folder):
        if e.text is not None:
            w.on_text(e.text)
        elif e.frame is not None:
            rgb = decode(e.frame)
            if rgb is not None:
                w.on_picture(e.frame, rgb, [], with_depth=True)


def test_world_gives_the_maps_answers(tmp_path: Path) -> None:
    """The same recording through World and through cq-map's replay: the same map."""
    session(tmp_path / "s", dist_mm=400)
    old = app_map.run_replay(tmp_path / "s", CAL, CFG, FloorDepth())
    w = world()
    feed(w, tmp_path / "s")
    assert np.array_equal(w.map_run.room.seen, old.room.seen)
    assert np.array_equal(w.map_run.room.low, old.room.low)


def test_used_is_true_once_per_used_picture(tmp_path: Path) -> None:
    """Plan Z7 Review Focus 3 (§190 I2): only a picture used since the last input counts as looked at."""
    session(tmp_path / "s")
    w = world()
    events = list(replay(tmp_path / "s"))
    frames = [e.frame for e in events if e.frame is not None]
    for e in events:
        if e.text is not None:
            w.on_text(e.text)
    rgb = decode(frames[-1])
    assert rgb is not None
    assert not isinstance(w.on_picture(frames[-1], rgb, []), str)
    assert w.input(1.0, 1.0, True).used
    assert not w.input(1.1, 1.1, True).used  # no new picture
    small = np.zeros((10, 10, 3), np.uint8)
    f = Frame(seq=999, cap_us=frames[-1].cap_us + 1, recv_s=9.0, jpeg=GREY_JPEG)
    assert isinstance(w.on_picture(f, small, []), str)  # skipped (its size)
    assert not w.input(1.2, 1.2, True).used


def test_a_handed_in_room_and_memory_are_used() -> None:
    room, memory = RoomMap(CFG.map), ThingMemory()
    w = world(room=room, memory=memory)
    assert w.map_run.room is room and w.memory is memory


def test_the_area_starts_at_the_first_pose(tmp_path: Path) -> None:
    session(tmp_path / "s")
    w = world(area_m=1.0)
    assert w.input(0.0, 0.0, True).costs is None  # no pose yet: no map handed out
    for e in replay(tmp_path / "s"):
        if e.text is not None:
            w.on_text(e.text)
    inp = w.input(1.0, 1.0, True)
    assert inp.costs is not None and inp.costs.area == (0.0, 0.0, 1.0)


def test_camera_pan_for_the_room_tab_uses_the_calibration() -> None:
    """Final review M5: the camera view on the ROOM map is the real pan (pan_map), left +, as the heading."""
    from dataclasses import replace

    from conqueror_ai.app.world import MapRun

    run = MapRun(replace(CAL, pan_map=(0.94, 0.0)), CFG, FloorDepth())
    assert run.camera_pan_left_deg() is None  # no telemetry yet
    run.pan_servo_deg = 60.0  # 30 to the right by command
    assert run.camera_pan_left_deg() == pytest.approx(-28.2)


def test_fresh_after_a_turning_picture_but_not_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan Z10 (LLD §25 A1): a picture skipped for turning gives find maybes - `fresh`, not `used`."""
    session(tmp_path / "s")
    w = world()
    events = list(replay(tmp_path / "s"))
    frames = [e.frame for e in events if e.frame is not None]
    for e in events:
        if e.text is not None:
            w.on_text(e.text)
    small = np.zeros((10, 10, 3), np.uint8)
    f = Frame(seq=999, cap_us=frames[-1].cap_us + 1, recv_s=9.0, jpeg=GREY_JPEG)
    monkeypatch.setattr(w.map_run.p, "fresh", lambda: True)  # as the pipeline says after a turning picture
    assert isinstance(w.on_picture(f, small, []), str)
    inp = w.input(1.0, 1.0, True)
    assert inp.fresh and not inp.used
    assert not w.input(1.1, 1.1, True).fresh  # once per picture


def test_glimpses_of_the_goal_kind_since_the_last_input(monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan Z10 (LLD §25 A2): every picture's glimpses of the thing sought, collected until the next input."""
    from conqueror_ai.domain.objects import Glimpse

    w = World(CAL, CFG, FloorDepth(), frozenset(), {}, Limits(), lambda c: c == "toy")
    shown = [Glimpse("toy", (0.0, 0.0), 0.1, 0.2, 1), Glimpse("chair", (0.0, 0.0), 0.3, 0.4, 1)]
    monkeypatch.setattr(w.map_run.p, "glimpses", lambda: shown)
    small = np.zeros((10, 10, 3), np.uint8)
    for k in range(2):
        w.on_picture(Frame(seq=k, cap_us=1_000_000 + k, recv_s=1.0, jpeg=GREY_JPEG), small, [])
    assert [g.cls for g in w.input(1.0, 1.0, True).glimpses] == ["toy", "toy"]
    assert w.input(1.1, 1.1, True).glimpses == ()


def test_recent_sightings_keep_half_a_second(monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan Z10c (LLD §25.9): every fresh picture's sightings, kept for SEE? / HOWFAR for 0.5 s."""
    from conqueror_ai.domain.objects import Located

    w = World(CAL, CFG, FloorDepth(), frozenset(), {}, Limits(), None)
    toy = Located("toy", 1.0, 0.0, 0.05, (0.0, 0.0, 1.0, 1.0))
    monkeypatch.setattr(w.map_run.p, "fresh", lambda: True)
    monkeypatch.setattr(w.map_run.p, "maybes", lambda: [toy])
    small = np.zeros((10, 10, 3), np.uint8)
    w.on_picture(Frame(seq=1, cap_us=1_000_000, recv_s=1.0, jpeg=GREY_JPEG), small, [])
    assert w.recent_sightings(1_400_000) == [toy]
    assert w.recent_sightings(1_600_000) == []


def test_sightings_stay_bounded_and_a_restart_clears_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review minors 1-2 (Plan Z10c): trimmed to 0.5 s; a picture with no new sightings adds nothing; the
    bridge's clock going back (a restart) starts the list again."""
    from conqueror_ai.domain.objects import Located

    w = World(CAL, CFG, FloorDepth(), frozenset(), {}, Limits(), None)
    toy = Located("toy", 1.0, 0.0, 0.05, (0.0, 0.0, 1.0, 1.0))
    fresh = [True]
    monkeypatch.setattr(w.map_run.p, "fresh", lambda: fresh[0])
    monkeypatch.setattr(w.map_run.p, "maybes", lambda: [toy])
    small = np.zeros((10, 10, 3), np.uint8)
    for k in range(40):  # 4 s of pictures, 10 a second
        w.on_picture(Frame(seq=k, cap_us=1_000_000 + k * 100_000, recv_s=1.0, jpeg=GREY_JPEG), small, [])
    assert len(w._sightings) <= 6  # pyright: ignore[reportPrivateUsage]
    fresh[0] = False
    newest = w._sightings[-1]  # pyright: ignore[reportPrivateUsage]
    w.on_picture(Frame(seq=99, cap_us=5_100_000, recv_s=1.0, jpeg=GREY_JPEG), small, [])
    assert w._sightings[-1] is newest  # nothing added (the old ones trimmed)  # pyright: ignore[reportPrivateUsage]
    fresh[0] = True
    w.on_picture(Frame(seq=100, cap_us=200_000, recv_s=1.0, jpeg=GREY_JPEG), small, [])  # restarted
    assert len(w._sightings) == 1  # pyright: ignore[reportPrivateUsage]


# ---- the run's memory between words (AI engine LLD §29.3, §29.6)
def _still_picture(w: World, folder: Path) -> None:
    """The recording's telemetry, then its last picture (a still one, used by the map)."""
    events = list(replay(folder))
    for e in events:
        if e.text is not None:
            w.on_text(e.text)
    frame = [e.frame for e in events if e.frame is not None][-1]
    rgb = decode(frame)
    assert rgb is not None
    assert not isinstance(w.on_picture(frame, rgb, []), str)


def test_looked_floor_marked_by_any_still_picture(tmp_path: Path) -> None:
    """No word running, a run live: a still picture marks the floor the camera looked at (LLD §29.6)."""
    session(tmp_path / "s")
    w = world()
    _still_picture(w, tmp_path / "s")
    assert not w.book.looked.cells  # no run: nothing is kept
    w = world()
    w.book.start(1)
    w.word_running = True  # a word's skill marks its own looks (one writer: the replay sees them)
    _still_picture(w, tmp_path / "s")
    assert not w.book.looked.cells
    w = world()
    w.book.start(1)
    _still_picture(w, tmp_path / "s")
    pose = w.map_run.p.pose()
    assert pose is not None and w.book.looked.has((pose.x_m + 0.6, pose.y_m))  # ahead of the lens


def test_glimpses_between_words_not_handed_to_the_next_word(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review (2026-12-13): between a run's words the glimpses go to the book only; the next word starts with
    none (they no longer pile up while the engine idles)."""
    from conqueror_ai.domain.objects import Glimpse

    w = world()
    w.book.start(1)
    w.book.look_for = "toy"
    monkeypatch.setattr(w.map_run.p, "glimpses", lambda: [Glimpse("toy", (0.0, 0.0), 0.1, 0.2, 1)])
    small = np.zeros((10, 10, 3), np.uint8)
    for k in range(3):
        w.on_picture(Frame(seq=k, cap_us=1_000_000 + k, recv_s=1.0, jpeg=GREY_JPEG), small, [])
    w.start_word()
    assert w.word_running and w.input(1.0, 1.0, True).glimpses == ()
    w.on_picture(Frame(seq=9, cap_us=1_000_009, recv_s=1.0, jpeg=GREY_JPEG), small, [])
    assert len(w.input(1.1, 1.1, True).glimpses) == 1  # while the word runs: gathered as before


def test_glimpses_gathered_between_words(monkeypatch: pytest.MonkeyPatch) -> None:
    """After LOOKFOR, a turning picture's glimpse of the thing lands in the run's book, a maybe of it too
    (inside the play area only); another thing's not."""
    from conqueror_ai.domain.objects import Glimpse, Located

    w = world()
    w.book.start(1)
    w.book.look_for = "toy"
    shown = [Glimpse("toy", (0.0, 0.0), 0.1, 0.2, 1), Glimpse("chair", (0.0, 0.0), 0.3, 0.4, 1)]
    box = (0.0, 0.0, 1.0, 1.0)
    seen = [
        Located("toy", 1.0, 0.5, 0.1, box),
        Located("toy", 9.0, 0.0, 0.1, box),
        Located("chair", 1.0, 0.0, 0.1, box),
    ]
    monkeypatch.setattr(w.map_run.p, "glimpses", lambda: shown)
    monkeypatch.setattr(w.map_run.p, "maybes", lambda: seen)
    monkeypatch.setattr(w.map_run.p, "fresh", lambda: True)
    w.book.area = (0.0, 0.0, 3.0)
    small = np.zeros((10, 10, 3), np.uint8)
    w.on_picture(Frame(seq=1, cap_us=1_000_000, recv_s=1.0, jpeg=GREY_JPEG), small, [])
    assert w.book.glimpses_of("toy").glimpses == [shown[0]]
    assert [c.spot for c in w.book.maybes_of("toy").pending()] == [(1.0, 0.5)]
    assert "chair" not in w.book.glimpses and "chair" not in w.book.maybes


def test_the_world_and_the_skill_server_import_no_tool() -> None:
    """Review 2026-12-14 S-E5: the pure World does not pull in the cq-objects tool or any adapter, and
    cq-drive serve does not import cq-drive (the hidden drive <-> serve cycle)."""
    import subprocess
    import sys

    code = (
        "import sys; import conqueror_ai.app.world; "
        "bad = [m for m in sys.modules if m == 'conqueror_ai.app.objects' or '.adapters.' in m]; "
        "import conqueror_ai.app.serve; "
        "bad += ['conqueror_ai.app.drive'] if 'conqueror_ai.app.drive' in sys.modules else []; print(bad)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_a_word_sets_its_thing_and_end_word_puts_the_runs_lookfor_back() -> None:
    """Review 2026-12-14 S-E7: the World starts and ends a word (was done from the serve)."""
    from conqueror_ai.domain.memory import ThingMemory
    from conqueror_ai.domain.room_map import RoomMap

    w = world()
    w.book.look_for = "ball"
    w.start_word("toy")
    assert w.word_running and w.book.look_for == "toy"
    w.end_word()
    assert not w.word_running and w.book.look_for == "ball"
    w.start_word(None)  # a word with no thing of its own keeps the run's
    assert w.book.look_for == "ball"
    w.book.look_for = "cup"  # LOOKFOR changed during it: kept
    w.end_word()
    assert w.book.look_for == "cup"
    room, mem = RoomMap(), ThingMemory()
    w.load_home(room, mem)
    assert w.map_run.room is room and w.memory is mem
    w.load_home(None, None)
    assert w.map_run.room is room and w.memory is mem


def test_the_skill_link_does_not_import_the_feed_server_and_seen_s_is_one() -> None:
    """Review 2026-12-14 S-E9: the page protocol is its own constant; SEE?'s window is one number."""
    import subprocess
    import sys

    from conqueror_ai.app import game_serve, questions

    assert game_serve.SEEN_S is questions.SEEN_S
    code = (
        "import sys; import conqueror_ai.adapters.skill_link; "
        "print('conqueror_ai.adapters.feed_server' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_depth_elsewhere_is_due_like_a_depth_model() -> None:
    there = World(CAL, CFG, FloorDepth(), frozenset(), {}, Limits(), None)
    elsewhere = World(CAL, CFG, None, frozenset(), {}, Limits(), None, depth_elsewhere=True)
    none = World(CAL, CFG, None, frozenset(), {}, Limits(), None)
    for used in range(6):
        for w in (there, elsewhere, none):
            w.map_run.used = used
        assert elsewhere.map_run.depth_due_next() == there.map_run.depth_due_next()
        assert elsewhere.map_run.depth_due() == there.map_run.depth_due()
        assert not none.map_run.depth_due_next()
