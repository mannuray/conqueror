"""`cq-drive serve` plays (AI engine LLD §28, bridge LLD R34.3, Plan G2 Task 4): the hello's `people`, the
person stream only between `game on` and `game off`, back_ok from the trusted floor, the game words and the
game's person questions, a word ended `caught` quietly."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from conqueror_ai.adapters.skill_link import SkillLink
from conqueror_ai.app import serve, words
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.app.seeing_pass import SeeingPass, write_pass
from conqueror_ai.app.serve import ServeApp
from conqueror_ai.app.words import SkillCall, skill_call
from conqueror_ai.app.world import World
from conqueror_ai.domain.drive.escape import EscapeSkill
from conqueror_ai.domain.drive.game_skills import FaceSkill, FollowSkill
from conqueror_ai.domain.drive.skill import Result
from tests.fake_bridge import FakeBridge
from tests.test_person_test import box_at, cam_down
from tests.test_room_map import marks
from tests.test_serve import (
    BRIDGE_NOW_S,
    FACING_X,
    NAMES,
    FakeModels,
    FakePerception,
    Maker,
    Scripted,
    Serving,
    msgs,
    start,
    until,
)
from tests.test_world import world

BOOK = RunBook()  # no run: the game words need no frame

DET, CAL = "yoloworld-s-640.mlpackage", "2026-10-23"
S = 1_000_000


@pytest.fixture
async def bridge() -> AsyncIterator[FakeBridge]:
    b = FakeBridge()
    await b.start()
    yield b
    await b.stop()


async def serving(
    b: FakeBridge, w: World | None = None, maker: Maker | None = None, seeing: SeeingPass | None = None
) -> Serving:
    p = FakePerception()
    link = SkillLink(f"ws://127.0.0.1:{b.ws_port}/ws", NAMES.wire())
    app = ServeApp(
        link, p, w or world(), NAMES, None, None, skills=maker or Maker(), seeing=seeing, models=FakeModels()
    )
    stop = asyncio.Event()
    task = asyncio.create_task(app.run(stop))
    await until(lambda: app.state == "idle")
    return Serving(app, task, stop, p)


def hellos(b: FakeBridge) -> list[dict[str, Any]]:
    return [m for m in b.received if m.get("t") == "hello" and m.get("client") == "ai-skills"]


def seen_person(w: World, d_m: float, t_s: float) -> None:
    """The World's person watch saw someone d_m ahead of the front edge in a picture at bridge time t_s."""
    cam = cam_down()
    w.person.update([box_at(cam, d_m, 0.0)], cam, None, round(t_s * S))


# ---- the hello
async def test_hello_people_false_without_a_pass(bridge: FakeBridge, tmp_path: Path) -> None:
    s = await serving(bridge, seeing=SeeingPass(tmp_path / "none.yaml", DET, CAL))
    try:
        assert hellos(bridge)[-1]["people"] is False
    finally:
        await s.close()


async def test_hello_people_true_with_a_matching_pass(bridge: FakeBridge, tmp_path: Path) -> None:
    write_pass(tmp_path / "p.yaml", DET, CAL, "2026-11-10", {})
    s = await serving(bridge, seeing=SeeingPass(tmp_path / "p.yaml", DET, CAL))
    try:
        assert hellos(bridge)[-1]["people"] is True
    finally:
        await s.close()


async def test_hello_people_false_for_another_detector(bridge: FakeBridge, tmp_path: Path) -> None:
    write_pass(tmp_path / "p.yaml", "yolo26n.pt", CAL, "2026-11-10", {})
    s = await serving(bridge, seeing=SeeingPass(tmp_path / "p.yaml", DET, CAL))
    try:
        assert hellos(bridge)[-1]["people"] is False
    finally:
        await s.close()


# ---- the person stream
async def test_the_person_stream_runs_only_between_game_on_and_off(bridge: FakeBridge) -> None:
    w = world()
    seen_person(w, 0.9, BRIDGE_NOW_S - 0.1)
    s = await serving(bridge, w)
    try:
        await asyncio.sleep(0.3)
        assert msgs(bridge, "person") == []  # no game: nothing streamed
        await bridge.to_skill_server({"t": "game", "on": True})
        await until(lambda: len(msgs(bridge, "person")) >= 1)
        n0, t0 = len(msgs(bridge, "person")), time.monotonic()
        await asyncio.sleep(1.0)
        rate = (len(msgs(bridge, "person")) - n0) / (time.monotonic() - t0)
        assert rate >= 5.0
        m = msgs(bridge, "person")[-1]
        assert m["seen"] is True and m["age_ms"] == 100 and 50 <= m["d_cm"] <= 90
        s.p.bridge_now = BRIDGE_NOW_S + 1.0  # the camera froze: no new picture, the bridge's clock goes on
        await until(lambda: msgs(bridge, "person")[-1]["age_ms"] >= 1100)  # Review Focus 4
        await bridge.to_skill_server({"t": "game", "on": False})
        await asyncio.sleep(0.15)
        n1 = len(msgs(bridge, "person"))
        await asyncio.sleep(0.4)
        assert len(msgs(bridge, "person")) == n1
    finally:
        await s.close()


async def test_nobody_seen_yet_streams_unseen(bridge: FakeBridge) -> None:
    s = await serving(bridge)
    try:
        await bridge.to_skill_server({"t": "game", "on": True})
        await until(lambda: len(msgs(bridge, "person")) >= 2)
        m = msgs(bridge, "person")[-1]
        assert m["seen"] is False and m["d_cm"] == -1
    finally:
        await s.close()


async def test_a_new_link_streams_nothing_until_game_on_again(bridge: FakeBridge) -> None:  # Review Focus 3
    s = await serving(bridge)
    try:
        await bridge.to_skill_server({"t": "game", "on": True})
        await until(lambda: len(msgs(bridge, "person")) >= 1)
        assert bridge.skill_ws is not None
        await bridge.skill_ws.close()
        await until(lambda: len(hellos(bridge)) == 2 and s.app.state == "idle", timeout_s=6.0)
        n = len(msgs(bridge, "person"))
        await asyncio.sleep(0.4)
        assert len(msgs(bridge, "person")) == n
    finally:
        await s.close()


# ---- back_ok
def trusted_room(w: World, t_s: float) -> None:
    pts = [(float(x), float(y)) for x in np.arange(-0.6, 0.0, 0.02) for y in np.arange(-0.2, 0.21, 0.02)]
    w.map_run.room.update_picture(marks(floor=pts), round(t_s * S), (0.0, 0.0))


@pytest.mark.parametrize("trusted", [True, False])
async def test_back_ok_answers_from_the_map(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch, trusted: bool
) -> None:
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    if trusted:
        trusted_room(w, BRIDGE_NOW_S - 1.0)
    s = await serving(bridge, w)
    try:
        t0 = time.monotonic()
        await bridge.to_skill_server({"t": "skill_ask", "id": 7, "q": "back_ok", "cm": 30})
        await until(lambda: len(msgs(bridge, "skill_answer")) == 1)
        assert time.monotonic() - t0 < 0.3
        assert msgs(bridge, "skill_answer")[0] == {"t": "skill_answer", "id": 7, "value": trusted}
    finally:
        await s.close()


# ---- the game words
def test_the_game_words_take_only_a_person_word() -> None:
    c = skill_call(start("face", thing="Baby"), BOOK, NAMES)
    assert isinstance(c, SkillCall) and c.skill == "face"
    assert skill_call(start("face", thing="teddy"), BOOK, NAMES) == "unknown_thing"
    assert skill_call(start("find", thing="baby"), BOOK, NAMES) == "unknown_thing"  # never a find
    assert skill_call(start("escape", thing="kid"), BOOK, NAMES) == "stale"  # no cm


def test_the_game_words_build_the_game_skills() -> None:
    w = world()
    face = skill_call(start("face", thing="baby"), BOOK, NAMES)
    esc = skill_call(serve.Start(1, "escape", "baby", None, None, cm=40.0), BOOK, NAMES)
    fol = skill_call(serve.Start(1, "follow", "person", 5.0, None, stop_cm=20.0), BOOK, NAMES)
    assert isinstance(face, SkillCall) and isinstance(esc, SkillCall) and isinstance(fol, SkillCall)
    assert isinstance(words.make_word_skill(face, w, 0), FaceSkill)
    e = words.make_word_skill(esc, w, 0)
    assert isinstance(e, EscapeSkill) and e.run_m == pytest.approx(0.40)  # cm: how far it runs (§28.24)
    f = words.make_word_skill(fol, w, 0)
    assert isinstance(f, FollowSkill) and f.seconds == 5.0 and f.stop_m == pytest.approx(0.30)  # never < 30


async def test_skill_start_face_runs_and_find_baby_is_unknown(bridge: FakeBridge) -> None:
    maker = Maker()
    s = await serving(bridge, maker=maker)
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 3, "skill": "find", "thing": "baby"})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 1)
        assert msgs(bridge, "skill_failed")[0]["reason"] == "unknown_thing"
        await bridge.to_skill_server({"t": "game", "on": True})  # the bridge's game mode first (M6)
        await bridge.to_skill_server({"t": "skill_start", "id": 4, "skill": "face", "thing": "baby"})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        assert [c.skill for c in maker.calls] == ["face"]
    finally:
        await s.close()


# ---- the person questions
async def test_howfar_baby_answers_only_in_a_game(bridge: FakeBridge) -> None:
    w = world()
    seen_person(w, 0.9, BRIDGE_NOW_S - 0.1)
    s = await serving(bridge, w)
    try:
        ask = {"t": "skill_ask", "q": "howfar", "thing": "baby"}
        await bridge.to_skill_server({**ask, "id": 1, "game": True})
        await bridge.to_skill_server({**ask, "id": 2})
        await bridge.to_skill_server({"t": "skill_ask", "id": 3, "q": "see?", "thing": "baby", "game": True})
        await until(lambda: len(msgs(bridge, "skill_answer")) == 3)
        got = {m["id"]: m["value"] for m in msgs(bridge, "skill_answer")}
        e = w.person.latest(round(BRIDGE_NOW_S * S))
        assert e is not None and e.d_m is not None
        assert got == {1: round(e.d_m * 100), 2: -1, 3: True}
    finally:
        await s.close()


# ---- caught
async def test_skill_end_caught_ends_a_follow_quietly(bridge: FakeBridge) -> None:
    maker = Maker(lambda: Scripted(None))
    s = await serving(bridge, maker=maker)
    try:
        await bridge.to_skill_server({"t": "game", "on": True})
        await bridge.to_skill_server(
            {"t": "skill_start", "id": 5, "skill": "follow", "thing": "baby", "s": 10}
        )
        await until(lambda: len(msgs(bridge, "skill_drive")) >= 3)
        await bridge.to_skill_server({"t": "skill_end", "id": 5, "why": "caught"})
        await until(lambda: s.app.state == "idle")
        await asyncio.sleep(0.2)
        assert msgs(bridge, "skill_failed") == [] and msgs(bridge, "skill_done") == []
        assert s.app.last_result == Result.CAUGHT
    finally:
        await s.close()


async def test_back_ok_for_an_arc_or_without_cm_is_no(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = world()  # final review I3, M5: an arc is not checked yet; a malformed ask still gets its no at once
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    trusted_room(w, BRIDGE_NOW_S - 1.0)
    s = await serving(bridge, w)
    try:
        arc = {"t": "skill_ask", "id": 8, "q": "back_ok", "cm": 30, "arc": {"r_cm": 40, "deg": 45}}
        await bridge.to_skill_server(arc)
        await bridge.to_skill_server({"t": "skill_ask", "id": 9, "q": "back_ok"})
        await until(lambda: len(msgs(bridge, "skill_answer")) == 2)
        assert {m["id"]: m["value"] for m in msgs(bridge, "skill_answer")} == {8: False, 9: False}
    finally:
        await s.close()


async def test_a_stream_that_breaks_says_so_and_goes_on(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:  # final review M3
    from conqueror_ai.app import game_serve

    calls = {"n": 0}
    real = game_serve.person_message

    def flaky(watch: object, now_us: int, at: object = None) -> dict[str, Any]:
        calls["n"] += 1
        if calls["n"] == 2:
            raise ValueError("boom")
        return real(watch, now_us, at)  # type: ignore[arg-type]

    monkeypatch.setattr(game_serve, "person_message", flaky)
    s = await serving(bridge)
    try:
        await bridge.to_skill_server({"t": "game", "on": True})
        await until(lambda: len(msgs(bridge, "person")) >= 3)
        assert "person stream" in capsys.readouterr().out
    finally:
        await s.close()


# ---- Plan G3: the GAMES card's numbers on the AI feed
async def test_the_feed_gets_people_and_the_person_in_a_game(bridge: FakeBridge, tmp_path: Path) -> None:
    from conqueror_ai.app.feed import FeedPublisher
    from tests.test_feed_publisher import FakeServer

    write_pass(tmp_path / "p.yaml", DET, CAL, "2026-11-10", {})
    w = world()
    seen_person(w, 0.9, BRIDGE_NOW_S - 0.1)
    p = FakePerception()
    link = SkillLink(f"ws://127.0.0.1:{bridge.ws_port}/ws", NAMES.wire())
    app = ServeApp(
        link,
        p,
        w,
        NAMES,
        None,
        None,
        skills=Maker(),
        seeing=SeeingPass(tmp_path / "p.yaml", DET, CAL),
        models=FakeModels(),
    )
    pub = FeedPublisher(FakeServer(), lambda: [])  # pyright: ignore[reportArgumentType]
    app.pages.publisher = pub  # the GAMES card only (no feed server to run)
    stop = asyncio.Event()
    task = asyncio.create_task(app.run(stop))
    s = Serving(app, task, stop, p)
    try:
        await until(lambda: app.state == "idle")
        st = pub.greeting()[0]
        assert st["people"] is True and "person" not in st
        await bridge.to_skill_server({"t": "game", "on": True})
        await until(lambda: "person" in pub.greeting()[0])
        await until(lambda: len(msgs(bridge, "person")) >= 1)
        shown = pub.greeting()[0]["person"]
        assert isinstance(shown, dict) and shown["d_cm"] == msgs(bridge, "person")[-1]["d_cm"]
    finally:
        await s.close()


def test_the_person_words_are_tank_logos() -> None:  # G3 final review M4: one list, two places
    import yaml

    from conqueror_ai.app.game_serve import PERSON_WORDS

    spec = Path(__file__).resolve().parents[2] / "logo" / "spec" / "words.yaml"
    assert set(yaml.safe_load(spec.read_text())["person_words"]) == set(PERSON_WORDS)


async def test_a_game_word_without_game_mode_is_refused(bridge: FakeBridge) -> None:  # G3 final review M6
    maker = Maker()
    s = await serving(bridge, maker=maker)
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 9, "skill": "face", "thing": "baby"})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 1)
        assert msgs(bridge, "skill_failed")[0]["reason"] == "stale" and maker.calls == []
    finally:
        await s.close()


async def test_a_game_word_keeps_the_camera_where_it_points(bridge: FakeBridge) -> None:  # design-notes §236
    w = world()
    w.map_run.pan_servo_deg = 120.0  # the camera 30 deg left (FACE panned it there)
    s = await serving(bridge, w=w)
    try:
        await bridge.to_skill_server({"t": "game", "on": True})
        await bridge.to_skill_server({"t": "skill_start", "id": 4, "skill": "face", "thing": "baby"})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        first = msgs(bridge, "cam_set")[0]
        assert first["pan"] == pytest.approx(-30.0, abs=0.5)  # pan + = right: still 30 deg left
    finally:
        await s.close()


async def test_other_words_start_from_straight_ahead(bridge: FakeBridge) -> None:
    w = world()
    w.map_run.pan_servo_deg = 120.0
    s = await serving(bridge, w=w)
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 5, "skill": "wander", "seconds": 1})
        await until(lambda: len(msgs(bridge, "cam_set")) >= 1)
        assert msgs(bridge, "cam_set")[0]["pan"] == pytest.approx(0.0)
    finally:
        await s.close()


async def test_a_new_estimate_is_sent_at_once() -> None:  # design-notes §237: no 10 Hz wait
    import time
    from types import SimpleNamespace
    from typing import cast

    from conqueror_ai.app.game_serve import PersonStream
    from conqueror_ai.domain.person import PersonWatch

    watch = PersonWatch()
    sent: list[float] = []

    async def send(_: dict[str, Any]) -> None:
        sent.append(time.monotonic())

    stream = PersonStream(
        cast(World, SimpleNamespace(person=watch, pose_at=lambda: None)), send, lambda: 100.0
    )
    stream.on = True
    task = asyncio.create_task(stream.run())
    try:
        await asyncio.sleep(0.25)
        quiet = len(sent)
        assert 2 <= quiet <= 3  # nothing new: one message per 100 ms
        cam = cam_down()
        t0 = time.monotonic()
        watch.update([box_at(cam, 1.0, 0.0)], cam, None, 100 * S)
        stream.poke()  # as Perception does after each picture (review E-E9: no polling)
        await until(lambda: len(sent) > quiet)
        assert sent[quiet] - t0 < 0.03
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def test_follow_by_default_stops_at_30_cm() -> None:  # design-notes §244, §248
    from conqueror_ai.app.game_serve import game_skill
    from conqueror_ai.domain.drive.limits import Limits

    s = game_skill("follow", Limits(), None, 5.0, None)
    assert isinstance(s, FollowSkill) and s.stop_m == pytest.approx(0.30)
    near = game_skill("follow", Limits(), None, 5.0, 0.20)  # asked nearer: S4 still holds
    assert isinstance(near, FollowSkill) and near.stop_m == pytest.approx(0.30)


def test_a_close_sighting_is_traced_with_its_reason_and_pics() -> None:  # design-notes §273
    from conqueror_ai.app.game_serve import close_note
    from conqueror_ai.domain.person import PersonEst

    near = PersonEst(True, 0.15, -20.0, 0, 0.6, 0, 0, 1, "cut")
    assert close_note(near) == "close sighting: d=15 bearing=-20 reason=cut pics=1"
    assert close_note(PersonEst(True, 0.45, 0.0, 0, 0.9, 0)) is None  # not close
    assert close_note(PersonEst(False, 0.15, 0.0, 0, 0.5, 0)) is None  # out of view: no sighting
    assert close_note(None) is None


async def test_the_person_stream_sleeps_with_no_game_and_wakes_at_game_on() -> None:
    """Review 2026-12-14 E-E9: no game, no work (was a look every 20 ms); game on starts it at once."""
    from types import SimpleNamespace
    from typing import cast

    from conqueror_ai.app.game_serve import PersonStream
    from conqueror_ai.domain.person import PersonWatch

    looks: list[float] = []
    sent: list[float] = []

    def clock() -> float:
        looks.append(time.monotonic())
        return 100.0

    async def send(_: dict[str, Any]) -> None:
        sent.append(time.monotonic())

    stream = PersonStream(
        cast(World, SimpleNamespace(person=PersonWatch(), pose_at=lambda: None)), send, clock
    )
    task = asyncio.create_task(stream.run())
    try:
        for _ in range(10):  # pictures keep coming with no game
            stream.poke()
            await asyncio.sleep(0.02)
        assert looks == [] and sent == []
        t0 = time.monotonic()
        stream.on = True
        await until(lambda: len(sent) >= 1)
        assert sent[0] - t0 < 0.03
        await asyncio.sleep(0.5)
        assert 5 <= len(sent) <= 7  # >= 5 Hz with nothing new (one a 100 ms)
        stream.on = False
        await asyncio.sleep(0.05)
        n = len(sent)
        await asyncio.sleep(0.3)
        assert len(sent) == n
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
