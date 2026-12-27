"""`cq-drive serve`: the skill server session (AI engine LLD §21) against the fake bridge, with a fake
perception (no camera, no tank) and scripted skills."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import math
import threading
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from websockets.asyncio.client import connect

from conqueror_ai.adapters.feed_server import FeedServer
from conqueror_ai.adapters.home_store import HomeStore
from conqueror_ai.adapters.skill_link import SkillBusy, SkillLink, Start, ThingsRefused
from conqueror_ai.adapters.taught_words import TaughtWords
from conqueror_ai.app import serve, words
from conqueror_ai.app.engine_kit import KitError
from conqueror_ai.app.feed import FeedPublisher
from conqueror_ai.app.home import HOME_SAVE_S
from conqueror_ai.app.models import ModelError
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.app.serve import ServeApp
from conqueror_ai.app.teach import Reply, Teacher
from conqueror_ai.app.tick_gate import TickGate
from conqueror_ai.app.words import SkillCall, skill_call
from conqueror_ai.app.world import World
from conqueror_ai.domain.drive.curves import STOP, Command
from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.drive.places import to_map
from conqueror_ai.domain.drive.roam import RoamSkill
from conqueror_ai.domain.drive.skill import Result, Skill, SkillInput, SkillOut
from conqueror_ai.domain.feed import decode_map
from conqueror_ai.domain.names import Names
from conqueror_ai.domain.places import Place
from conqueror_ai.domain.types import ObjectEstimate, Pose
from conqueror_ai.domain.vocabulary import Vocabulary, Word
from conqueror_ai.generated.logo_wire import REASON_TEXT
from tests.fake_bridge import FakeBridge
from tests.test_drive_app import stored_home
from tests.test_world import world

NAMES_VOCAB = Vocabulary.from_dict(
    {
        "words": [
            {"word": "toy", "floor": True, "names": ["car", "racing car"]},
            {"word": "person", "floor": True, "names": ["man"]},
        ]
    }
)
NAMES = Names(NAMES_VOCAB, ["football"])
BRIDGE_NOW_S = 1000.0
FACING_X = Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0)


class FakePerception:
    """No camera: a picture never comes (next_picture waits a little and gives None); the map is fresh."""

    def __init__(self) -> None:
        self.t0 = 0.0
        self.bridge_now: float | None = BRIDGE_NOW_S
        self.pulls = 0
        self.overlaps = 0  # two readers of next_picture at once (there must be one)
        self.started = self.closed = False
        self._pulling = False
        self.listeners: list[Callable[[], None]] = []

    def start(self, stop: asyncio.Event) -> None:
        self.t0 = time.monotonic()
        self.started = True

    def begin(self) -> None:
        pass

    async def next_picture(self, timeout_s: float) -> None:
        if self._pulling:
            self.overlaps += 1
        self._pulling = True
        try:
            self.pulls += 1
            await asyncio.sleep(min(timeout_s, 0.02))
        finally:
            self._pulling = False

    def state(self, now: float) -> str | None:
        return None

    def failure(self) -> str | None:
        return None

    def bridge_now_s(self) -> float | None:
        return self.bridge_now

    async def close(self) -> None:
        self.closed = True

    def listen(self, fn: Callable[[], None]) -> None:
        self.listeners.append(fn)

    def guard(self, gate: TickGate) -> None:
        self.guarded = gate


class Scripted:
    """Drives forward for `ticks` ticks, then ends with `result` (None: drives until stopped)."""

    def __init__(self, ticks: int | None = 5, result: Result = Result.DONE) -> None:
        self.ticks, self.result, self.n = ticks, result, 0

    @property
    def state(self) -> str:
        return "drive"

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        self.n += 1
        if self.ticks is not None and self.n > self.ticks:
            return SkillOut(STOP, result=self.result)
        return SkillOut(Command(20.0, 0.0))

    def cancel(self) -> SkillOut:
        return SkillOut(STOP)

    def notes(self) -> SkillNotes:
        return SkillNotes()


class Maker:
    def __init__(self, make: Callable[[], Skill] = Scripted) -> None:
        self.calls: list[SkillCall] = []
        self.make = make

    def __call__(self, call: SkillCall, w: World, seed: int) -> Skill:
        self.calls.append(call)
        return self.make()


@pytest.fixture
async def bridge() -> AsyncIterator[FakeBridge]:
    b = FakeBridge()
    await b.start()
    yield b
    await b.stop()


async def until(cond: Callable[[], bool], timeout_s: float = 3.0) -> None:
    async with asyncio.timeout(timeout_s):
        while not cond():
            await asyncio.sleep(0.01)


def msgs(b: FakeBridge, kind: str) -> list[dict[str, Any]]:
    return [m for m in b.received if m.get("t") == kind]


class Serving:
    def __init__(
        self, app: ServeApp, task: asyncio.Task[None], stop: asyncio.Event, p: FakePerception
    ) -> None:
        self.app, self.task, self.stop, self.p = app, task, stop, p
        self.m = FakeModels()  # the picture models a teach goes to (Plan K2); serving() hands its own

    async def close(self) -> None:
        self.stop.set()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(self.task, 3)


async def serving(
    b: FakeBridge,
    maker: Maker | None = None,
    w: World | None = None,
    home: str | None = None,
    store: HomeStore | None = None,
    feed: tuple[FeedServer, FeedPublisher] | None = None,
    record: Path | None = None,
) -> Serving:
    p, m = FakePerception(), FakeModels()
    link = SkillLink(f"ws://127.0.0.1:{b.ws_port}/ws", NAMES.wire())
    app = ServeApp(
        link, p, w or world(), NAMES, home, record, store=store, skills=maker or Maker(), feed=feed, models=m
    )
    stop = asyncio.Event()
    task = asyncio.create_task(app.run(stop))
    await until(lambda: app.state == "idle")
    s = Serving(app, task, stop, p)
    s.m = m  # the ServeApp's own
    return s


# ---- the skill call: the words and places (pure)
def start(skill: str, **kw: Any) -> Start:
    return Start(
        kw.pop("id", 1), skill, kw.pop("thing", None), kw.pop("seconds", None), kw.pop("to", None), **kw
    )


def book_at(origin: Pose | None, run: int = 3, area: tuple[float, float, float] | None = None) -> RunBook:
    """A RunBook of run `run` whose origin is `origin` (None: no pose yet)."""
    b = RunBook()
    b.start(run)
    if origin is not None:
        b.on_pose(origin)
    b.area = area
    return b


def test_a_find_resolves_its_name_and_takes_the_runs_area() -> None:
    c = skill_call(start("find", thing="Racing  Car"), book_at(FACING_X, area=(1.0, 2.5, 2.0)), NAMES)
    assert isinstance(c, SkillCall)
    assert (c.skill, c.word, c.area_m, c.centre) == ("find", "toy", 2.0, (1.0, 2.5))


def test_a_find_right_after_an_area_with_no_pose_yet_keeps_the_area() -> None:
    """Plan S1 (found by the sim): AREA before any pose waits for the next pose (final review M4); a FIND
    that starts before that pose still stays in the area - round its own first pose (centre None), never
    anywhere."""
    b = book_at(None)
    b.ask_area(2.0, None)
    c = skill_call(start("find", thing="ball"), b, NAMES)
    assert isinstance(c, SkillCall)
    assert (c.area_m, c.centre) == (2.0, None)


def test_setxy_lands_where_it_did() -> None:
    """LLD §29.2: `to: [x, y]` in the run frame lands where the old `fwd` / `left` from the same pose did."""
    origin = Pose(0, 0.5, 0.2, math.pi / 2, 0.0, 0.0)
    for to, (fwd, left) in (
        ((0.0, 100.0), (100.0, 0.0)),
        ((-30.0, 0.0), (0.0, 30.0)),
        ((40.0, -20.0), (-20.0, -40.0)),
    ):
        c = skill_call(start("setxy", to=to, run=3), book_at(origin), NAMES)
        assert isinstance(c, SkillCall)
        assert c.point == pytest.approx(to_map(0.5, 0.2, math.pi / 2, fwd, left))


def test_no_area_is_anywhere_and_wander_keeps_its_seconds() -> None:
    c = skill_call(start("wander", seconds=30.0), book_at(FACING_X), NAMES)
    assert isinstance(c, SkillCall) and (c.seconds, c.area_m, c.centre) == (30.0, None, None)
    c = skill_call(start("explore"), RunBook(), NAMES)  # no run, no pose yet: the skill waits for one
    assert isinstance(c, SkillCall) and c.skill == "explore"


def test_what_cannot_start() -> None:
    b = book_at(FACING_X)
    for name in ("dragon", "person", "man", ""):
        assert skill_call(start("find", thing=name), b, NAMES) == "unknown_thing"
    assert skill_call(start("find"), b, NAMES) == "unknown_thing"
    assert (
        skill_call(start("setxy", to=(10.0, 0.0), run=3), book_at(None), NAMES) == "no_frame"
    )  # no pose yet
    assert skill_call(start("setxy", to=(10.0, 0.0), run=2), b, NAMES) == "no_frame"  # another run's
    assert skill_call(start("setxy", to=(10.0, 0.0)), b, NAMES) == "no_frame"  # no run
    assert skill_call(start("setxy", run=3), b, NAMES) == "stale"  # no place
    assert skill_call(start("dance"), b, NAMES) == "stale"


def test_the_skills_are_roam_skills() -> None:
    w = world()
    for c in (
        SkillCall("find", "toy", None, None, 2.0, (0.0, 0.0)),
        SkillCall("wander", None, 30.0, None, None, None),
        SkillCall("explore", None, None, None, None, None),
        SkillCall("setxy", None, None, (1.0, 0.0), None, None),
    ):
        s = words.make_word_skill(c, w, 0)
        assert isinstance(s, RoamSkill)
        assert s.mode == {"setxy": "point"}.get(c.skill, c.skill)
    s = words.make_word_skill(SkillCall("setxy", None, None, (1.0, 0.5), 3.0, (1.0, 1.0)), w, 0)
    assert isinstance(s, RoamSkill) and s.point == (1.0, 0.5) and s.area_m == 3.0


# ---- the session
async def test_ask_answered(bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch) -> None:
    w = world()
    toy = ObjectEstimate(1, "toy", 1.0, 0.0, 0.0, 0.0, 0.05, 0, round((BRIDGE_NOW_S - 0.1) * 1e6), "seen")
    monkeypatch.setattr(w.map_run.p, "objects", lambda: [toy])
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    s = await serving(bridge, w=w)
    try:
        asks = [
            (1, "see?", "car"),
            (2, "howfar", "Racing car"),
            (3, "see?", "dragon"),
            (4, "howfar", "man"),
            (5, "see?", "person"),
        ]
        for i, q, thing in asks:
            await bridge.to_skill_server({"t": "skill_ask", "id": i, "q": q, "thing": thing})
        await until(lambda: len(msgs(bridge, "skill_answer")) == 5)
        got = {m["id"]: m["value"] for m in msgs(bridge, "skill_answer")}
        lens = w.lim.cam_x_m
        assert got == {1: True, 2: round((1.0 - lens) * 100), 3: False, 4: -1, 5: False}
        s.p.bridge_now = None  # no bridge clock yet: nothing is seen now
        await bridge.to_skill_server({"t": "skill_ask", "id": 6, "q": "see?", "thing": "toy"})
        await until(lambda: len(msgs(bridge, "skill_answer")) == 6)
        assert msgs(bridge, "skill_answer")[-1]["value"] is False
        assert msgs(bridge, "skill_drive") == []
    finally:
        await s.close()


async def test_find_drives_then_done(bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch) -> None:
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    maker = Maker()
    s = await serving(bridge, maker, w)
    try:
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await bridge.to_skill_server({"t": "skill_area", "run": 1, "r_m": 2})
        await until(lambda: w.area is not None)
        t0 = time.monotonic()
        await bridge.to_skill_server({"t": "skill_start", "id": 4, "skill": "find", "thing": "car"})
        await until(lambda: len(msgs(bridge, "skill_drive")) >= 1)
        assert time.monotonic() - t0 < 0.3  # the first frame within the bridge's 300 ms
        assert msgs(bridge, "skill_drive")[0]["v"] == 0
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        assert msgs(bridge, "skill_done") == [{"t": "skill_done", "id": 4}]
        frames = msgs(bridge, "skill_drive")
        assert {m["id"] for m in frames} == {4} and any(m["v"] > 0 for m in frames)
        assert frames[-1]["v"] == 0  # finish: one stop
        assert maker.calls == [SkillCall("find", "toy", None, None, 2.0, (0.0, 0.0))]
        assert msgs(bridge, "skill_failed") == []
        n = len(frames)
        await asyncio.sleep(0.35)
        assert len(msgs(bridge, "skill_drive")) == n  # nothing after the word
        assert s.app.state == "idle" and w.goal is None
        assert s.p.overlaps == 0 and s.p.pulls > 0  # one reader of pictures: the word's runner
        assert s.p.guarded is s.app.words.gate  # pictures go into the World between ticks (S-E6)
    finally:
        await s.close()


async def test_a_word_reaches_the_feed(bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch) -> None:
    """§22.3: the pages hear the word, its phase from the runner's ticks, and how it ended."""
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    server = FeedServer("127.0.0.1", 0)
    pub = FeedPublisher(server, NAMES.page_list)
    ticks: list[str] = []
    real_tick = pub.tick
    monkeypatch.setattr(pub, "tick", lambda *a: ticks.append(a[3]) or real_tick(*a))  # pyright: ignore
    s = await serving(bridge, Maker(), w, feed=(server, pub))
    try:
        await until(lambda: server.bound_port != 0)
        await bridge.to_skill_server({"t": "skill_start", "id": 4, "skill": "find", "thing": "car"})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        assert ticks and set(ticks) == {"drive"}
        status = pub.greeting()[0]
        assert status["state"] == "done" and status["say"] == "I found the toy!" and status["id"] == 4
    finally:
        await s.close()


async def test_start_while_learning_fails_learning(bridge: FakeBridge) -> None:
    """Review Focus 2: a word checked just before the teach began ends 7056 at once, never a frame."""
    s = await serving(bridge)
    try:
        s.app.teacher = SimpleNamespace(learning="cup")  # pyright: ignore[reportAttributeAccessIssue]
        await bridge.to_skill_server({"t": "skill_start", "id": 9, "skill": "find", "thing": "car"})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 1)
        assert msgs(bridge, "skill_failed")[0]["reason"] == "learning"
        assert msgs(bridge, "skill_drive") == []
    finally:
        await s.close()


class FakeModels:
    """The picture models as a teach uses them (LLD §32.4): what was prepared, switched and discarded."""

    def __init__(self) -> None:
        self.prepared: list[tuple[Path, list[str]]] = []
        self.switched = self.discarded = 0
        self.prepare_error: Exception | None = None

    async def prepare(self, model: Path, vocab: Vocabulary) -> None:
        if self.prepare_error is not None:
            raise self.prepare_error
        self.prepared.append((model, [x.word for x in vocab.words]))

    async def switch(self) -> None:
        self.switched += 1

    async def discard(self) -> None:
        self.discarded += 1


async def test_a_teach_prepares_on_the_models_not_the_perception(bridge: FakeBridge) -> None:
    """Plan K2 Task 4: a teach goes straight to the picture models; the perception has no teach left."""
    s = await serving(bridge)
    s.app.floor_of = lambda v: frozenset({"toy", "cup"})
    try:
        vocab = Vocabulary.of((*NAMES_VOCAB.words, Word("cup", True, measured=False)))
        await s.app.apply_words(vocab, Path("/taught/model"))
        assert s.m.prepared == [(Path("/taught/model"), [x.word for x in vocab.words])]
        assert (s.m.switched, s.m.discarded) == (1, 0)
        assert not hasattr(s.p, "prepare")
    finally:
        await s.close()


async def test_apply_words_updates_names_floor_things_and_pages(bridge: FakeBridge) -> None:
    w = world()
    server = FeedServer("127.0.0.1", 0)
    pub = FeedPublisher(server, NAMES.page_list)
    s = await serving(bridge, w=w, feed=(server, pub))
    s.app.floor_of = lambda v: frozenset({"toy", "cup"})
    try:
        vocab = Vocabulary.of((*NAMES_VOCAB.words, Word("cup", True, names=("mug",), measured=False)))
        await s.app.apply_words(vocab, Path("/taught/model"))
        fm = s.m
        assert fm.prepared == [(Path("/taught/model"), [x.word for x in vocab.words])]
        assert (fm.switched, fm.discarded) == (1, 0)
        assert s.app.names.resolve("mug") == "cup"
        assert w.map_run.p.floor_classes() == frozenset({"toy", "cup"})
        assert {"word": "cup", "names": ["mug"]} in s.app.link.things
        await until(
            lambda: any(t["word"] == "cup" for m in msgs(bridge, "skill_things") for t in m["things"])
        )
        listed = cast("list[dict[str, object]]", pub.greeting()[2]["list"])
        cup = [t for t in listed if t["word"] == "cup"]
        assert cup == [{"word": "cup", "names": ["mug"], "measured": False}]
    finally:
        await s.close()


async def test_a_page_teach_is_answered(bridge: FakeBridge) -> None:
    """A page's teach goes to the Teacher with what serve knows (names, busy) and its rep comes back."""
    server = FeedServer("127.0.0.1", 0)
    s = await serving(bridge, feed=(server, FeedPublisher(server, NAMES.page_list)))
    asked: list[tuple[str, list[str], bool, bool]] = []

    class FakeTeacher:
        learning: str | None = None

        async def teach(self, word: str, names: list[str], known: Callable[[str], bool], busy: bool) -> Reply:
            asked.append((word, names, known("racing car"), busy))
            return Reply(True, "I know cup now.")

    s.app.teacher = FakeTeacher()  # pyright: ignore[reportAttributeAccessIssue]
    try:
        await until(lambda: server.bound_port != 0)
        async with connect(f"ws://127.0.0.1:{server.bound_port}/feed") as ws:
            await ws.send(json.dumps({"t": "teach", "id": 5, "word": "cup", "names": ["mug"]}))
            async with asyncio.timeout(3):
                while (m := json.loads(await ws.recv()))["t"] != "rep":
                    pass
        assert m == {"t": "rep", "id": 5, "ok": True, "msg": "I know cup now."}
        assert asked == [("cup", ["mug"], True, False)]
    finally:
        await s.close()


async def test_a_page_ask_is_answered_by_talk(bridge: FakeBridge) -> None:
    """Plan T1: a /logo page's ask goes to Talk and its answer comes back to that page (LLD §34.3)."""
    from conqueror_ai.app.talk import Talk
    from conqueror_ai.domain.talk import Program, WriteReply, WriteRequest

    class Writer:
        async def write(self, req: WriteRequest) -> WriteReply:
            return Program("FORWARD 20\n", f"for {req.text}")

    server = FeedServer("127.0.0.1", 0)
    s = await serving(bridge, feed=(server, FeedPublisher(server, NAMES.page_list)))
    s.app.talk = Talk(Writer(), server.reply)
    try:
        await until(lambda: server.bound_port != 0)
        async with connect(f"ws://127.0.0.1:{server.bound_port}/feed") as ws:
            await ws.send(json.dumps({"t": "ask", "id": 3, "text": "drive", "lib": False}))
            async with asyncio.timeout(3):
                while (m := json.loads(await ws.recv()))["t"] != "answer":
                    pass
        assert m == {"t": "answer", "id": 3, "program": "FORWARD 20\n", "say": "for drive"}
    finally:
        await s.close()


async def test_a_talk_that_raises_does_not_stop_the_pages_requests(bridge: FakeBridge) -> None:
    """Final review I3: a message Talk chokes on must not end the page-request loop (teach uses it)."""

    class Choking:
        def on_message(self, page: int, msg: dict[str, Any]) -> bool:
            raise ValueError("bad page message")

        async def close(self) -> None:
            return

    server = FeedServer("127.0.0.1", 0)
    s = await serving(bridge, feed=(server, FeedPublisher(server, NAMES.page_list)))
    s.app.pages.talk = Choking()  # type: ignore[assignment]

    class FakeTeacher:
        learning: str | None = None

        async def teach(self, word: str, names: list[str], known: Callable[[str], bool], busy: bool) -> Reply:
            return Reply(True, "I know cup now.")

    s.app.teacher = FakeTeacher()  # pyright: ignore[reportAttributeAccessIssue]
    try:
        await until(lambda: server.bound_port != 0)
        async with connect(f"ws://127.0.0.1:{server.bound_port}/feed") as ws:
            await ws.send(json.dumps({"t": "ask", "id": 1, "text": "x"}))
            await ws.send(json.dumps({"t": "teach", "id": 5, "word": "cup", "names": ["mug"]}))
            async with asyncio.timeout(3):
                while (m := json.loads(await ws.recv()))["t"] != "rep":
                    pass
        assert m["ok"] is True
    finally:
        await s.close()


def test_the_talk_is_built_without_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No credentials: the engine still starts; every ask answers "no model set up" (LLD §34.2)."""
    from conqueror_ai.adapters.claude_writer import ClaudeWriter
    from conqueror_ai.app.serve import make_talk

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    talk = make_talk(lambda page, msg: None, lambda: ["ball"], tmp_path)
    assert isinstance(talk.writer, ClaudeWriter) and talk.log == tmp_path / "talk.jsonl"
    assert make_talk(lambda page, msg: None, lambda: ["ball"], None).log is None


async def test_a_refused_things_list_fails_the_teach(bridge: FakeBridge) -> None:
    """Final review M7: the tank did not take the new list - the teach fails and nothing is swapped."""
    s = await serving(bridge)
    s.app.floor_of = lambda v: frozenset({"toy", "cup"})
    try:
        bridge.things_nack = "TOO_BIG"
        vocab = Vocabulary.of((*NAMES_VOCAB.words, Word("cup", True, measured=False)))
        with pytest.raises(ThingsRefused):
            await s.app.apply_words(vocab, Path("/taught/model"))
        fm = s.m
        assert (fm.switched, fm.discarded) == (0, 1) and s.app.names.resolve("cup") is None
        assert {"word": "cup", "names": []} not in s.app.link.things
    finally:
        bridge.things_nack = None
        await s.close()


async def test_a_model_that_does_not_load_fails_the_teach_and_changes_nothing(bridge: FakeBridge) -> None:
    """LLD §32.4: the child could not load the taught model - the teach fails before the tank hears of it."""
    w = world()
    s = await serving(bridge, w=w)
    s.app.floor_of = lambda v: frozenset({"toy", "cup"})
    fm = s.m
    fm.prepare_error = ModelError("no 'cup'")
    floor_before = w.map_run.p.floor_classes()
    try:
        vocab = Vocabulary.of((*NAMES_VOCAB.words, Word("cup", True, measured=False)))
        with pytest.raises(ModelError):
            await s.app.apply_words(vocab, Path("/taught/model"))
        await asyncio.sleep(0.1)
        assert (fm.switched, fm.discarded) == (0, 0) and s.app.names.resolve("cup") is None
        assert w.map_run.p.floor_classes() == floor_before
        assert not any(t["word"] == "cup" for m in msgs(bridge, "skill_things") for t in m["things"])
    finally:
        await s.close()


async def test_a_busy_page_port_is_said(bridge: FakeBridge, capsys: pytest.CaptureFixture[str]) -> None:
    """Final review M6: port 8770 taken (another cq-drive serve) is said on the laptop, not silent."""
    import socket

    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    port = taken.getsockname()[1]
    server = FeedServer("127.0.0.1", port)
    s = await serving(bridge, feed=(server, FeedPublisher(server, NAMES.page_list)))
    try:
        await until(lambda: "could not start" in capsys.readouterr().out, 3.0)
    finally:
        await s.close()
        taken.close()


async def test_stopping_during_a_teach_takes_the_word_out(bridge: FakeBridge, tmp_path: Path) -> None:
    """Review Focus 3 / final review M9: Ctrl-C (stop) through ServeApp.run while a word is being learnt - the
    taught entry is removed and the tank leaves learning (the off, or the link's close)."""
    server = FeedServer("127.0.0.1", 0)
    s = await serving(bridge, feed=(server, FeedPublisher(server, NAMES.page_list)))
    taught = TaughtWords(tmp_path / "taught")

    async def hangs(extra: Path, out: Path) -> int:
        await asyncio.sleep(30)
        return 0

    async def installed() -> None:
        raise AssertionError("never reached")

    teacher = Teacher(taught, hangs, learning=s.app.on_learning, installed=installed)
    s.app.teacher = teacher
    await until(lambda: server.bound_port != 0)
    async with connect(f"ws://127.0.0.1:{server.bound_port}/feed") as ws:
        await ws.send(json.dumps({"t": "teach", "id": 1, "word": "cup", "names": []}))
        await until(lambda: teacher.learning == "cup")
        assert [w.word for w in taught.words()] == ["cup"]
        await s.close()
    assert taught.words() == [] and teacher.learning is None
    learning = [m["on"] for m in msgs(bridge, "skill_learning")]
    assert learning[0] is True
    # the tank leaves learning by the "off" or by the server's close (bridge LLD R27.1: the close clears it)
    await until(lambda: learning[-1] is False or bridge.skill_ws is None)


async def test_a_find_gives_the_world_its_goal(bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch) -> None:
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    seen: list[bool] = []

    def make() -> Skill:
        seen.append(w.goal is not None and w.goal.kind("toy") and not w.goal.kind("box"))
        seen.append(w.area == (0.0, 0.0, 2.0))  # the World's cost maps carry the run's play area
        return Scripted()

    s = await serving(bridge, Maker(make), w)
    try:
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await bridge.to_skill_server({"t": "skill_area", "run": 1, "r_m": 2})
        await until(lambda: w.area is not None)
        await bridge.to_skill_server({"t": "skill_start", "id": 4, "skill": "find", "thing": "car"})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        assert seen == [True, True] and w.goal is None
        assert w.area == (0.0, 0.0, 2.0)  # the area is the run's: it stays for the next word
    finally:
        await s.close()


async def test_unknown_thing_fails_without_frames(bridge: FakeBridge) -> None:
    """Review Focus 5: a thing computed at run time is checked here; never a frame for it."""
    maker = Maker()
    s = await serving(bridge, maker)
    try:
        for i, thing in enumerate(("dragon", "person", "man"), start=10):
            await bridge.to_skill_server({"t": "skill_start", "id": i, "skill": "find", "thing": thing})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 3)
        assert [(m["id"], m["reason"], m["thing"]) for m in msgs(bridge, "skill_failed")] == [
            (10, "unknown_thing", "dragon"),
            (11, "unknown_thing", "person"),
            (12, "unknown_thing", "man"),
        ]
        await asyncio.sleep(0.1)
        assert msgs(bridge, "skill_drive") == [] and maker.calls == []
    finally:
        await s.close()


async def test_a_word_refused_at_its_start_reaches_the_feed(bridge: FakeBridge) -> None:
    """Review 2026-12-25 (open from §317): a word refused before it starts (unknown thing, no place,
    learning, no depth) said nothing on /ai while /logo showed the code. The feed now says why - except "one
    word at a time", which would hide the running word."""
    server = FeedServer("127.0.0.1", 0)
    pub = FeedPublisher(server, NAMES.page_list)
    s = await serving(bridge, Maker(), feed=(server, pub))
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 10, "skill": "find", "thing": "dragon"})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 1)
        status = pub.greeting()[0]
        assert status["state"] == "failed" and status["id"] == 10
        assert status["say"] == REASON_TEXT["unknown_thing"].format(thing="dragon")
    finally:
        await s.close()


async def test_second_start_refused(bridge: FakeBridge) -> None:
    s = await serving(bridge, Maker(lambda: Scripted(None)))
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 5, "skill": "wander", "s": 30})
        await until(lambda: len(msgs(bridge, "skill_drive")) >= 2)
        await bridge.to_skill_server({"t": "skill_start", "id": 6, "skill": "explore"})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 1)
        assert msgs(bridge, "skill_failed")[0] | {"thing": ""} == {
            "t": "skill_failed",
            "id": 6,
            "reason": "stale",
            "thing": "",
        }
        await asyncio.sleep(0.15)
        assert {m["id"] for m in msgs(bridge, "skill_drive")} == {5}  # none for 6; 5 drives on
        assert s.app.state == "driving"
    finally:
        await s.close()


async def test_end_from_bridge_stops_at_once(bridge: FakeBridge) -> None:
    s = await serving(bridge, Maker(lambda: Scripted(None)))
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 7, "skill": "wander", "s": 30})
        await until(lambda: len(msgs(bridge, "skill_drive")) >= 3)
        await bridge.to_skill_server({"t": "skill_end", "id": 99, "why": "stop"})  # an old id: ignored
        await asyncio.sleep(0.15)
        assert s.app.state == "driving"
        await bridge.to_skill_server({"t": "skill_end", "id": 7, "why": "stop"})
        await until(lambda: s.app.state == "idle", 1.0)
        await asyncio.sleep(0.03)
        n = len(msgs(bridge, "skill_drive"))
        await asyncio.sleep(0.4)
        assert len(msgs(bridge, "skill_drive")) == n  # nothing more, not even finish's stop
        assert msgs(bridge, "skill_failed") == [] and msgs(bridge, "skill_done") == []  # the tank knows
    finally:
        await s.close()


async def test_link_lost_mid_skill_reconnects_idle(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review Focus 3: the WiFi drops while the tank drives - stop sending, reconnect, never resume."""
    monkeypatch.setattr(serve, "RECONNECT_S", 0.1)
    s = await serving(bridge, Maker(lambda: Scripted(None)))
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 8, "skill": "wander", "s": 30})
        await until(lambda: len(msgs(bridge, "skill_drive")) >= 3)
        hellos = len(msgs(bridge, "hello"))
        assert bridge.skill_ws is not None
        await bridge.skill_ws.close()
        await until(lambda: len(msgs(bridge, "hello")) > hellos)  # it came back
        await until(lambda: s.app.state == "idle")
        n = len(msgs(bridge, "skill_drive"))
        await asyncio.sleep(0.4)
        assert len(msgs(bridge, "skill_drive")) == n  # the old lease is not resumed
        assert msgs(bridge, "skill_failed") == [] and msgs(bridge, "skill_done") == []
        await bridge.to_skill_server({"t": "skill_ask", "id": 9, "q": "see?", "thing": "toy"})
        await until(lambda: len(msgs(bridge, "skill_answer")) == 1)  # and it serves again
    finally:
        await s.close()


async def test_home_saved_after_each_word(bridge: FakeBridge, tmp_path: Path) -> None:
    store = stored_home(tmp_path)
    saves: list[tuple[str, ...]] = []
    real = store.save

    def counted(name: str, home: Any) -> None:
        saves.append(home.runs)
        real(name, home)

    store.save = counted  # type: ignore[method-assign]
    s = await serving(bridge, home="h", store=store)
    try:
        for i in (1, 2):
            await bridge.to_skill_server({"t": "skill_start", "id": i, "skill": "wander", "s": 5})
            await until(lambda i=i: len(msgs(bridge, "skill_done")) == i)
            await until(lambda i=i: len(saves) == i)
        await bridge.to_skill_server({"t": "skill_ask", "id": 3, "q": "see?", "thing": "toy"})
        await until(lambda: len(msgs(bridge, "skill_answer")) == 1)
        assert len(saves) == 2  # a question is not an action word
        run_id = s.app.world.run_id
        assert run_id and saves == [("r0", run_id), ("r0", run_id)]  # one run: the session
        home = store.load("h")
        assert home is not None and [t.word for t in home.things] == ["ball"]  # the memory kept
    finally:
        await s.close()


async def test_home_saved_off_the_event_loop(bridge: FakeBridge, tmp_path: Path) -> None:
    """Review 2026-12-14 E-E3: the save (compress + fsync, 7-35 ms) runs in a worker thread, so telemetry, the
    lease frames and the person stream keep going; the home on disk is the newest."""

    store = stored_home(tmp_path)
    threads: list[int] = []
    real = store.save

    def counted(name: str, home: Any) -> None:
        real(name, home)
        threads.append(threading.get_ident())  # after the write: the test reads the file next

    store.save = counted  # type: ignore[method-assign]
    s = await serving(bridge, home="h", store=store)
    try:
        loop_thread = threading.get_ident()
        await bridge.to_skill_server({"t": "skill_start", "id": 1, "skill": "wander", "s": 5})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        await until(lambda: len(threads) == 1)
        assert threads[0] != loop_thread
        home = store.load("h")
        assert home is not None and home.runs == ("r0", s.app.world.run_id)
    finally:
        await s.close()


async def test_ctrl_c_saves_the_home_and_sends_nothing(bridge: FakeBridge, tmp_path: Path) -> None:
    store = stored_home(tmp_path)
    s = await serving(bridge, Maker(lambda: Scripted(None)), home="h", store=store)
    await bridge.to_skill_server({"t": "skill_start", "id": 3, "skill": "wander", "s": 30})
    await until(lambda: len(msgs(bridge, "skill_drive")) >= 3)
    saves: list[str] = []
    real = store.save

    def counted(name: str, home: Any) -> None:
        saves.append(name)
        real(name, home)

    store.save = counted  # type: ignore[method-assign]
    s.task.cancel()  # asyncio.run cancels the main task on Ctrl-C
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(s.task, 3)
    n = len(msgs(bridge, "skill_drive"))
    await asyncio.sleep(0.4)
    assert len(msgs(bridge, "skill_drive")) == n  # no frame after the cancel
    assert saves == ["h"]  # saved once
    home = store.load("h")
    assert home is not None and home.runs == ("r0", s.app.world.run_id)
    assert msgs(bridge, "skill_failed") == [] and msgs(bridge, "skill_done") == []  # the close rule: 7052
    assert s.p.closed
    await until(lambda: bridge.skill_ws is None)  # the link closed


async def test_another_server_is_a_plain_error(bridge: FakeBridge) -> None:
    s = await serving(bridge)
    try:
        p = FakePerception()
        other = ServeApp(
            SkillLink(f"ws://127.0.0.1:{bridge.ws_port}/ws", NAMES.wire()),
            p,
            world(),
            NAMES,
            None,
            None,
            models=FakeModels(),
        )
        with pytest.raises(SkillBusy):
            await asyncio.wait_for(other.run(asyncio.Event()), 3)
        assert p.closed
    finally:
        await s.close()


def test_serve_help(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from conqueror_ai.app import drive

    monkeypatch.setattr(sys, "argv", ["cq-drive", "serve", "--help"])
    with pytest.raises(SystemExit) as e:
        drive.main()
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "cq-drive serve" in out and "--home" in out and "--record" in out and "--view" in out


async def test_a_broken_skill_answers_stale(bridge: FakeBridge) -> None:
    def broken() -> Skill:
        raise RuntimeError("no planner")

    s = await serving(bridge, Maker(broken))
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 2, "skill": "explore"})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 1)
        assert msgs(bridge, "skill_failed")[0]["reason"] == "stale"
        assert s.app.state == "idle"
    finally:
        await s.close()


def test_a_refused_things_list_is_a_plain_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from conqueror_ai.adapters.skill_link import ThingsRefused

    class Refused:
        async def run(self, stop: asyncio.Event) -> None:
            raise ThingsRefused("TOO_BIG: Too many things or names, or one is too long")

    def build(*a: object) -> tuple[Refused, None]:
        return Refused(), None

    monkeypatch.setattr(serve, "_build", build)
    with pytest.raises(SystemExit, match="TOO_BIG: Too many things"):
        serve.main([])


async def test_find_and_explore_need_the_depth_model(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As cq-drive's refusal: without depth only the sensor marks the map - find and explore would end at
    once. Refused before any frame; wander and setxy still go."""
    from conqueror_ai.domain.drive.limits import Limits
    from tests.test_world import CAL, CFG

    w = World(CAL, CFG, None, frozenset(), {}, Limits(), None)
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    maker = Maker()
    s = await serving(bridge, maker, w)
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 1, "skill": "find", "thing": "toy"})
        await bridge.to_skill_server({"t": "skill_start", "id": 2, "skill": "explore"})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 2)
        assert [(m["id"], m["reason"]) for m in msgs(bridge, "skill_failed")] == [(1, "stale"), (2, "stale")]
        assert msgs(bridge, "skill_drive") == [] and maker.calls == []
        await bridge.to_skill_server({"t": "skill_start", "id": 3, "skill": "wander", "s": 5})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
    finally:
        await s.close()


async def test_find_goes_when_the_depth_model_runs_in_the_model_process(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 2026-12-25 P1.1: `serve` builds the World with depth=None and depth_elsewhere (the models in
    their own process, LLD §32) - FIND and EXPLORE are not refused then."""
    from conqueror_ai.domain.drive.limits import Limits
    from tests.test_world import CAL, CFG

    w = World(CAL, CFG, None, frozenset(), {}, Limits(), None, depth_elsewhere=True)
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    maker = Maker()
    s = await serving(bridge, maker, w)
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 1, "skill": "find", "thing": "toy"})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        await bridge.to_skill_server({"t": "skill_start", "id": 2, "skill": "explore"})
        await until(lambda: len(msgs(bridge, "skill_done")) == 2)
        assert msgs(bridge, "skill_failed") == [] and [c.skill for c in maker.calls] == ["find", "explore"]
    finally:
        await s.close()


async def test_websocket_errors_while_reconnecting_are_retried(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review I1: a refused handshake and a socket closed during the hello, on flaky WiFi - serve retries
    every RECONNECT_S and later connects, never a traceback."""
    monkeypatch.setattr(serve, "RECONNECT_S", 0.1)
    s = await serving(bridge)
    try:
        bridge.reject_handshakes, bridge.drop_hellos = 1, 1
        hellos = len(msgs(bridge, "hello"))
        assert bridge.skill_ws is not None
        await bridge.skill_ws.close()
        await until(lambda: len(msgs(bridge, "hello")) >= hellos + 2)  # the dropped one, then the good one
        await until(lambda: s.app.state == "idle")
        assert not s.task.done() and bridge.reject_handshakes == 0 and bridge.drop_hellos == 0
        await bridge.to_skill_server({"t": "skill_ask", "id": 1, "q": "see?", "thing": "toy"})
        await until(lambda: len(msgs(bridge, "skill_answer")) == 1)
    finally:
        await s.close()


async def test_decisions_folders_never_overwrite(bridge: FakeBridge, tmp_path: Path) -> None:
    """Review minor 5: a bridge restart reuses skill ids; each word's folder has the session's own number."""
    p = FakePerception()
    link = SkillLink(f"ws://127.0.0.1:{bridge.ws_port}/ws", NAMES.wire())
    app = ServeApp(link, p, world(), NAMES, None, tmp_path, skills=Maker(), models=FakeModels())
    stop = asyncio.Event()
    task = asyncio.create_task(app.run(stop))
    try:
        await until(lambda: app.state == "idle")
        for n in (1, 2):
            await bridge.to_skill_server({"t": "skill_start", "id": 7, "skill": "wander", "s": 5})
            await until(lambda n=n: len(msgs(bridge, "skill_done")) == n)
        assert sorted(d.name for d in tmp_path.iterdir()) == ["word-1-7", "word-2-7"]
        assert all((d / "decisions.jsonl").exists() for d in tmp_path.iterdir())
    finally:
        stop.set()
        await asyncio.wait_for(task, 3)


def test_a_setxy_word_with_an_area_centre_replays_identically(tmp_path: Path) -> None:
    """Review minor 6: `cq-drive --replay` rebuilds a serve word - setxy's point and the area's centre come
    from the decisions log, not the first pose."""
    from conqueror_ai.app.drive import replay_text
    from conqueror_ai.domain.drive.costmap import CostSettings
    from conqueror_ai.domain.drive.limits import Limits
    from conqueror_ai.domain.drive.sim import SimRoom, SimTank
    from conqueror_ai.domain.drive.skill import make_input
    from conqueror_ai.domain.memory import ThingMemory
    from conqueror_ai.domain.room_map import RoomMap

    lim, cost, memory = Limits(), CostSettings(), ThingMemory()
    call = SkillCall("setxy", None, None, (1.0, 0.4), 1.5, (0.6, 0.3))  # the centre is not the first pose
    folder = tmp_path / "word-1-4"
    log = words.word_log(folder, call, 9, lim, cost, memory)
    skill = words.word_skill(call, lim, cost, memory, 9)
    sim, room, tank = SimRoom([], walls_m=2.5), RoomMap(), SimTank()
    result = None
    for k in range(300):
        at, t_us = tank.at, k * 100_000
        room.update_picture(sim.marks(at), t_us)
        snap = room.snapshot(t_us, Pose(t_us, at[0], at[1], at[2], 0.0, 0.0), False, True)
        inp = make_input(at=at, snap=snap, map_ok=True, settings=cost, sonar_m=sim.sonar(at))
        out = skill.tick(k * 0.1, inp)
        log.tick(k * 0.1, inp, out, skill.state, skill.notes())
        tank.step(out.cmd, 0.1)
        if (result := out.result) is not None:
            break
    log.close()
    assert result == Result.DONE
    text = replay_text(folder)
    assert "identical" in text, text


async def test_names_from_home_and_saved(bridge: FakeBridge, tmp_path: Path) -> None:
    """LLD §23.3: a home's names come back on the ROOM tab; a new name is saved with the home."""
    store = stored_home(tmp_path)
    earlier = store.load("h")
    assert earlier is not None
    store.save("h", replace(earlier, places=(Place(1, "bed", 1.0, 0.0),)))
    server = FeedServer("127.0.0.1", 0)
    s = await serving(bridge, home="h", store=store, feed=(server, FeedPublisher(server, NAMES.page_list)))
    try:
        await until(lambda: server.bound_port != 0)
        async with connect(f"ws://127.0.0.1:{server.bound_port}/feed") as ws:
            await ws.send(json.dumps({"t": "room", "on": True}))
            async with asyncio.timeout(3):
                while not isinstance(raw := await ws.recv(), str) or json.loads(raw)["t"] != "room":
                    pass
            assert [n["name"] for n in json.loads(raw)["names"]] == ["bed"]
            await ws.send(json.dumps({"t": "name", "id": 2, "place": 1, "name": "cot"}))
            async with asyncio.timeout(3):
                while not isinstance(raw := await ws.recv(), str) or json.loads(raw)["t"] != "rep":
                    pass
            assert json.loads(raw) == {"t": "rep", "id": 2, "ok": True, "msg": "Renamed it cot."}
    finally:
        await s.close()
    home = store.load("h")
    assert home is not None and [p.name for p in home.places] == ["cot"]


async def test_room_on_again_after_reconnect(bridge: FakeBridge) -> None:
    """A new page connection starts with room off; after its room on it gets the map and room at once."""
    w = world()
    w.map_run.room.seen[70:90, 70:90] = True
    server = FeedServer("127.0.0.1", 0)
    s = await serving(bridge, w=w, feed=(server, FeedPublisher(server, NAMES.page_list)))
    try:
        await until(lambda: server.bound_port != 0)
        for _ in range(2):
            async with connect(f"ws://127.0.0.1:{server.bound_port}/feed") as ws:
                await ws.send(json.dumps({"t": "room", "on": True}))
                got: set[str] = set()
                async with asyncio.timeout(3):
                    while got != {"map", "room"}:
                        raw = await ws.recv()
                        if isinstance(raw, bytes):
                            got.add(str(decode_map(raw)[0]["kind"]))
                        elif json.loads(raw)["t"] == "room":
                            got.add("room")
    finally:
        await s.close()


# ---- the run frame and the run's memory (LLD §29.2-§29.3)
async def test_request_before_first_pose_is_no_frame(bridge: FakeBridge) -> None:
    w = world()  # no telemetry: no pose
    s = await serving(bridge, w=w)
    try:
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await bridge.to_skill_server({"t": "skill_ask", "id": 2, "run": 1, "q": "pos"})
        await bridge.to_skill_server({"t": "skill_start", "id": 3, "run": 1, "skill": "setxy", "to": [0, 50]})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 2)
        # questions are answered beside the event reader (final review M1): the two replies in any order
        assert sorted((m["id"], m["reason"]) for m in msgs(bridge, "skill_failed")) == [
            (2, "no_frame"),
            (3, "no_frame"),
        ]
        assert msgs(bridge, "skill_drive") == [] and msgs(bridge, "skill_answer") == []
    finally:
        await s.close()


async def test_a_question_at_the_runs_start_waits_for_its_first_pose(bridge: FakeBridge) -> None:
    """Plan S2 (found by the sim): the library's first question comes ~10 ms after `skill_run`, before the
    run's first pose - it waits for that pose (up to FRAME_WAIT_S), it is not no_frame (7052)."""
    from conqueror_ai.app.asker import FRAME_WAIT_S
    from conqueror_ai.domain.types import Pose

    w = world()  # no telemetry yet
    s = await serving(bridge, w=w)
    try:
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await bridge.to_skill_server({"t": "skill_ask", "id": 2, "run": 1, "q": "pos"})
        await asyncio.sleep(FRAME_WAIT_S / 3)
        assert msgs(bridge, "skill_failed") == []
        s.app.book.on_pose(Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0))  # the first pose comes
        await until(lambda: len(msgs(bridge, "skill_answer")) == 1)
        assert msgs(bridge, "skill_answer")[0]["id"] == 2 and msgs(bridge, "skill_failed") == []
    finally:
        await s.close()


async def test_no_frame_only_for_frame_words(bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review Focus 3: an engine restarted mid-run (it missed `skill_run 4`): frame words end no_frame (7052),
    SEE? and FIND, which carry no run, still work."""
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    s = await serving(bridge, w=w)
    try:
        await bridge.to_skill_server({"t": "skill_ask", "id": 1, "run": 4, "q": "maybes", "thing": "car"})
        await bridge.to_skill_server({"t": "skill_ask", "id": 2, "q": "see?", "thing": "car"})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 1 and len(msgs(bridge, "skill_answer")) == 1)
        assert (
            msgs(bridge, "skill_failed")[0]["id"] == 1
            and msgs(bridge, "skill_failed")[0]["reason"] == "no_frame"
        )
        assert msgs(bridge, "skill_answer") == [{"t": "skill_answer", "id": 2, "value": False}]
        await bridge.to_skill_server({"t": "skill_start", "id": 3, "skill": "find", "thing": "car"})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        assert msgs(bridge, "skill_done")[0]["id"] == 3
        await bridge.to_skill_server({"t": "skill_run", "run": 5})  # the next run has a frame
        await until(lambda: s.app.book.ready(5))
        await bridge.to_skill_server({"t": "skill_ask", "id": 4, "run": 4, "q": "pos"})  # an old run's
        await until(lambda: len(msgs(bridge, "skill_failed")) == 2)
        assert msgs(bridge, "skill_failed")[1]["id"] == 4
    finally:
        await s.close()


async def test_old_word_of_a_run_the_engine_missed_is_no_frame(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review (2026-12-13): an engine that joined mid-run missed `skill_run` and `skill_area`; a FIND of that
    run would search with no play area, so it ends no_frame (7064) like the frame words."""
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    s = await serving(bridge, w=w)
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 3, "run": 4, "skill": "find", "thing": "car"})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 1)
        assert msgs(bridge, "skill_failed")[0]["reason"] == "no_frame"
        assert msgs(bridge, "skill_drive") == []
    finally:
        await s.close()


async def test_area_between_moves(bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch) -> None:
    """`AREA` is a setting of the run: held between words, round the pose when it was set; 0 clears it;
    another run's is ignored; a new run starts with none."""
    w = world()
    pose = [Pose(0, 1.0, -0.5, 0.0, 0.0, 0.0)]
    monkeypatch.setattr(w.map_run.p, "pose", lambda: pose[0])
    maker = Maker()
    s = await serving(bridge, maker, w)
    try:
        await bridge.to_skill_server({"t": "skill_run", "run": 2})
        await bridge.to_skill_server({"t": "skill_area", "run": 2, "r_m": 3})
        await until(lambda: w.area is not None)
        assert w.area == (1.0, -0.5, 3.0) and s.app.book.area == w.area
        pose[0] = Pose(1, 2.0, 2.0, 0.0, 0.0, 0.0)  # the tank moved: the area stays where it was set
        await bridge.to_skill_server({"t": "skill_start", "id": 7, "skill": "wander", "s": 1})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        assert (maker.calls[0].area_m, maker.calls[0].centre) == (3.0, (1.0, -0.5))
        assert w.area == (1.0, -0.5, 3.0)
        await bridge.to_skill_server({"t": "skill_area", "run": 1, "r_m": 1})  # not this run's
        await bridge.to_skill_server({"t": "skill_area", "run": 2, "r_m": 0})
        await until(lambda: w.area is None)
        await bridge.to_skill_server({"t": "skill_area", "run": 2, "r_m": 1})
        await until(lambda: w.area is not None)
        await bridge.to_skill_server({"t": "skill_run", "run": 3})
        await until(lambda: s.app.book.run == 3)
        assert w.area is None
    finally:
        await s.close()


async def test_old_find_puts_look_for_back(bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch) -> None:
    """LLD §29.3: an old FIND seeks its own thing, then the run's LOOKFOR thing again."""
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    during: list[bool] = []

    def make() -> Skill:
        during.append(w.goal is not None and w.goal.kind("toy") and not w.goal.kind("ball"))
        return Scripted()

    s = await serving(bridge, Maker(make), w)
    try:
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await bridge.to_skill_server({"t": "skill_look", "run": 1, "thing": "football"})
        await until(lambda: w.book.look_for is not None)
        looking = w.book.look_for
        assert w.goal is not None and w.goal.kind(looking or "")
        await bridge.to_skill_server({"t": "skill_start", "id": 2, "skill": "find", "thing": "car"})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        assert during == [True] and w.book.look_for == looking
        await bridge.to_skill_server({"t": "skill_look", "run": 1, "thing": ""})
        await until(lambda: w.book.look_for is None)
        assert w.goal is None
    finally:
        await s.close()


def test_a_find_word_starting_from_the_runs_memory_replays_identically(tmp_path: Path) -> None:
    """LLD §29.3: a find shares the run's memory, so its log keeps the memory it started from - a replay
    rebuilds it (floor looked at before, a maybe left by an earlier word, a remembered thing)."""
    from conqueror_ai.app.drive import replay_text
    from conqueror_ai.domain.drive.costmap import CostSettings
    from conqueror_ai.domain.drive.limits import Limits
    from conqueror_ai.domain.drive.search_book import SearchBook
    from conqueror_ai.domain.drive.sim import SimRoom, SimTank
    from conqueror_ai.domain.drive.skill import make_input
    from conqueror_ai.domain.memory import Remembered, ThingMemory
    from conqueror_ai.domain.room_map import RoomMap

    lim, cost = Limits(), CostSettings()
    memory = ThingMemory([Remembered("toy", 1.2, -0.8, 0.0, "r1")])
    book = SearchBook()
    book.looked.mark((0.0, 0.0, 0.0), 0.0, lim.cam_x_m)  # LOOK ahead before the find
    book.candidates.add((-0.6, 0.9))
    book.candidates.seed(memory.of_kind(lambda c: c == "toy"))
    book.visited.visits[(0, 0)] = 0.5
    call = SkillCall("find", "toy", None, None, None, None)
    folder = tmp_path / "word-1-5"
    log = words.word_log(folder, call, 4, lim, cost, memory, book)
    skill = words.word_skill(call, lim, cost, memory, 4, book)
    sim, room, tank = SimRoom([], walls_m=2.5), RoomMap(), SimTank()
    for k in range(200):
        at, t_us = tank.at, k * 100_000
        room.update_picture(sim.marks(at), t_us)
        snap = room.snapshot(t_us, Pose(t_us, at[0], at[1], at[2], 0.0, 0.0), False, True)
        inp = make_input(at=at, snap=snap, map_ok=True, settings=cost, sonar_m=sim.sonar(at), used=True)
        out = skill.tick(k * 0.1, inp)
        log.tick(k * 0.1, inp, out, skill.state, skill.notes())
        tank.step(out.cmd, 0.1)
        if out.result is not None:
            break
    log.close()
    text = replay_text(folder)
    assert "identical" in text, text


async def test_map_questions_answered_in_the_run_frame(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LLD §29.4: a map question is answered from a snapshot (in a worker thread); a person or an unknown
    thing is unknown_thing; RULEOUT / MISSED change the run's memory and answer true."""
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    s = await serving(bridge, w=w)
    try:
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await until(lambda: s.app.book.ready(1))
        s.app.book.maybes_of("toy").add((1.0, 0.0))
        asks: list[dict[str, Any]] = [
            {"q": "pos"},
            {"q": "inarea?", "at": [0, 50]},
            {"q": "maybes", "thing": "man"},
            {"q": "maybes", "thing": "dragon"},
            {"q": "ruleout", "at": [0, 105]},
            {"q": "missed", "at": [0, 105]},
            {"q": "free?"},  # no spot
        ]
        for i, a in enumerate(asks, start=1):
            await bridge.to_skill_server({"t": "skill_ask", "id": i, "run": 1, **a})
        await until(
            lambda: len(msgs(bridge, "skill_answer")) + len(msgs(bridge, "skill_failed")) == len(asks)
        )
        answers = {m["id"]: m["value"] for m in msgs(bridge, "skill_answer")}
        failed = {m["id"]: m["reason"] for m in msgs(bridge, "skill_failed")}
        assert answers == {1: [0, 0], 2: True, 5: True, 6: True}
        assert failed == {3: "unknown_thing", 4: "unknown_thing", 7: "stale"}
        assert s.app.book.maybes_of("toy").pending() == []  # ruled out at (1.05, 0)
    finally:
        await s.close()


# ---- the moves (AI engine LLD §29.5, Plan N11 Task 8)
def test_move_calls() -> None:
    b = book_at(FACING_X, area=(0.0, 0.0, 2.0))
    c = skill_call(start("goto", to=(0.0, 100.0), run=3, look_for="car"), b, NAMES)
    assert isinstance(c, SkillCall) and (c.skill, c.look_for, c.area_m) == ("goto", "toy", 2.0)
    assert c.point == pytest.approx((1.0, 0.0))
    c = skill_call(start("goto_near", to=(0.0, 100.0), run=3, cm=50), b, NAMES)
    assert isinstance(c, SkillCall) and c.near_m == 0.5 and c.look_for is None
    c = skill_call(start("goto_for", to=(0.0, 100.0), run=3, seconds=20.0), b, NAMES)
    assert isinstance(c, SkillCall) and c.seconds == 20.0
    c = skill_call(start("spin", deg=-90.0, run=3), b, NAMES)
    assert isinstance(c, SkillCall) and c.deg == -90.0
    c = skill_call(start("lookstill", pan=30.0, ms=800, run=3, look_for="ball"), b, NAMES)
    assert isinstance(c, SkillCall) and (c.pan, c.ms, c.look_for) == (30.0, 800, "ball")
    assert skill_call(start("goto", run=3), b, NAMES) == "stale"  # no spot, no place
    assert skill_call(start("goto", to=(0.0, 100.0), run=2), b, NAMES) == "no_frame"
    for thing in ("dragon", "man"):  # a person never resolves (Spec 10 S4)
        assert skill_call(start("goto", to=(0.0, 1.0), run=3, look_for=thing), b, NAMES) == "unknown_thing"


def test_goto_unknown_place_no_place() -> None:
    b = book_at(FACING_X)
    spots = {"door": (2.0, 1.0)}
    c = skill_call(start("goto", place="door", run=3), b, NAMES, spots.get)
    assert isinstance(c, SkillCall) and c.point == (2.0, 1.0)
    assert skill_call(start("goto", place="sofa", run=3), b, NAMES, spots.get) == "no_place"
    assert skill_call(start("goto", place="door", run=3), b, NAMES) == "no_place"  # no names on the map


def test_the_moves_are_built() -> None:
    from conqueror_ai.domain.drive.moves import GotoMove, LookStillMove, SpinMove

    w = world()
    for c, kind in (
        (SkillCall("goto", None, None, (1.0, 0.0), None, None), GotoMove),
        (SkillCall("goto_near", None, None, (1.0, 0.0), None, None, near_m=0.5), GotoMove),
        (SkillCall("goto_for", None, 5.0, (1.0, 0.0), 2.0, (0.0, 0.0), look_for="toy"), GotoMove),
        (SkillCall("spin", None, None, None, None, None, deg=90.0), SpinMove),
        (SkillCall("lookstill", None, None, None, None, None, pan=-30.0, ms=500), LookStillMove),
    ):
        assert isinstance(words.make_word_skill(c, w, 0), kind)


class Ends:
    """Ends at once as a move does: `ended`, `value`."""

    def __init__(self, ended: str, value: bool | None = None) -> None:
        self.ended, self.value = ended, value

    @property
    def state(self) -> str:
        return "drive"

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        return SkillOut(STOP, None, Result.DONE, "", self.ended, self.value)

    def cancel(self) -> SkillOut:
        return SkillOut(STOP)

    def notes(self) -> SkillNotes:
        return SkillNotes()


async def test_a_move_ends_with_ended_and_value(bridge: FakeBridge) -> None:
    ends = [Ends("seen"), Ends("done", True)]
    s = await serving(bridge, Maker(lambda: ends.pop(0)))
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 5, "skill": "spin", "deg": 90})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        await bridge.to_skill_server({"t": "skill_start", "id": 6, "skill": "lookstill", "pan": 0, "ms": 500})
        await until(lambda: len(msgs(bridge, "skill_done")) == 2)
        assert msgs(bridge, "skill_done") == [
            {"t": "skill_done", "id": 5, "ended": "seen"},
            {"t": "skill_done", "id": 6, "ended": "done", "value": True},
        ]
    finally:
        await s.close()


async def test_goto_an_unknown_place_fails_no_place(bridge: FakeBridge) -> None:
    s = await serving(bridge)
    try:
        await bridge.to_skill_server(
            {"t": "skill_start", "id": 7, "skill": "goto", "place": "sofa", "run": 1}
        )
        await until(lambda: len(msgs(bridge, "skill_failed")) == 1)
        assert msgs(bridge, "skill_failed")[0]["reason"] == "no_place"
        assert msgs(bridge, "skill_drive") == []
    finally:
        await s.close()


async def test_questions_during_a_move_keep_the_drive_stream(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review Focus 2: ten EDGES questions during a GOTO, each a slow planner pass (0.25 s): the drive frames
    keep coming under the bridge's 300 ms deadman."""
    from conqueror_ai.app import word_questions as wq

    def slow(*_: Any) -> list[object]:
        time.sleep(0.25)
        return []

    monkeypatch.setattr(wq, "answer", slow)
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    s = await serving(bridge, Maker(lambda: Scripted(None)), w)
    try:
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await until(lambda: s.app.book.ready(1))
        await bridge.to_skill_server({"t": "skill_start", "id": 8, "skill": "goto", "to": [0, 100], "run": 1})
        await until(lambda: len(msgs(bridge, "skill_drive")) >= 3)
        t0 = time.monotonic()
        for i in range(10):
            await bridge.to_skill_server({"t": "skill_ask", "id": 20 + i, "run": 1, "q": "edges"})
        await until(lambda: len(msgs(bridge, "skill_answer")) == 10, 10.0)
        t1 = time.monotonic()
        at = [
            t for m, t in zip(bridge.received, bridge.received_at, strict=True) if m.get("t") == "skill_drive"
        ]
        during = [t for t in at if t0 <= t <= t1]
        assert len(during) > 10
        assert max(b - a for a, b in itertools.pairwise(during)) < 0.3
    finally:
        await s.close()


async def test_replay_log_has_new_messages(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """LLD §29.5: skill_run / skill_look / skill_area and every question with its answer go in the session's
    messages log; a move's log head keeps its new fields, so a replay rebuilds it."""
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    s = await serving(bridge, Maker(lambda: Scripted(2)), w, record=tmp_path)
    try:
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await bridge.to_skill_server({"t": "skill_look", "run": 1, "thing": "car"})
        await bridge.to_skill_server({"t": "skill_area", "run": 1, "r_m": 2})
        await bridge.to_skill_server({"t": "skill_ask", "id": 2, "run": 1, "q": "pos"})
        await until(lambda: len(msgs(bridge, "skill_answer")) == 1)
        msg = {"t": "skill_start", "id": 3, "skill": "goto_near", "to": [0, 100], "cm": 40, "run": 1}
        await bridge.to_skill_server({**msg, "look_for": "car"})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
    finally:
        await s.close()
    lines = [json.loads(x) for x in (tmp_path / "messages.jsonl").read_text().splitlines()]
    assert [m["t"] for m in lines] == ["skill_run", "skill_look", "skill_area", "skill_ask"]
    assert lines[1]["thing"] == "car" and lines[2]["r_m"] == 2
    assert lines[3]["q"] == "pos" and lines[3]["answer"] == [0, 0]
    (folder,) = tmp_path.glob("word-*")
    head = json.loads((folder / "decisions.jsonl").read_text().splitlines()[0])
    call = words.call_of(head)
    assert call is not None and (call.skill, call.near_m, call.look_for) == ("goto_near", 0.4, "toy")
    assert call.point == pytest.approx((1.0, 0.0)) and call.area_m == 2.0


async def test_home_saved_at_most_every_10s(bridge: FakeBridge, tmp_path: Path) -> None:
    """A Logo search is many short moves: the home is saved after a move at most every HOME_SAVE_S; an old
    word still saves after each, and a new run saves what the last one learned."""
    assert HOME_SAVE_S == 10.0
    store = stored_home(tmp_path)
    saves: list[int] = []
    real = store.save

    def counted(name: str, home: Any) -> None:
        saves.append(1)
        real(name, home)

    store.save = counted  # type: ignore[method-assign]
    s = await serving(bridge, Maker(lambda: Scripted(1)), home="h", store=store)
    try:
        for i in (1, 2, 3):
            await bridge.to_skill_server({"t": "skill_start", "id": i, "skill": "spin", "deg": 90})
            await until(lambda i=i: len(msgs(bridge, "skill_done")) == i)
        await asyncio.sleep(0.1)
        assert len(saves) == 1  # the first move's, then none within 10 s
        await bridge.to_skill_server({"t": "skill_start", "id": 4, "skill": "wander", "s": 5})
        await until(lambda: len(msgs(bridge, "skill_done")) == 4)
        await until(lambda: len(saves) == 2)
    finally:
        await s.close()


def test_a_goto_word_watching_for_a_thing_replays_identically(tmp_path: Path) -> None:
    """LLD §29.5: a move's log rebuilds it - its spot, how near, its LOOKFOR thing and the run's memory."""
    from conqueror_ai.app.drive import replay_text
    from conqueror_ai.domain.drive.costmap import CostSettings
    from conqueror_ai.domain.drive.limits import Limits
    from conqueror_ai.domain.drive.search_book import SearchBook
    from conqueror_ai.domain.drive.sim import SimRoom, SimTank
    from conqueror_ai.domain.drive.skill import make_input
    from conqueror_ai.domain.memory import ThingMemory
    from conqueror_ai.domain.room_map import RoomMap

    lim, cost, memory = Limits(), CostSettings(), ThingMemory([])
    book = SearchBook()
    book.candidates.add((1.6, 0.4))
    call = SkillCall("goto_near", None, None, (1.6, 0.4), 2.5, (0.0, 0.0), near_m=0.5, look_for="toy")
    folder = tmp_path / "word-1-6"
    log = words.word_log(folder, call, 4, lim, cost, memory, book)
    skill = words.word_skill(call, lim, cost, memory, 4, book)
    sim, room, tank = SimRoom([], walls_m=2.5), RoomMap(), SimTank()
    ended = None
    for k in range(300):
        at, t_us = tank.at, k * 100_000
        room.update_picture(sim.marks(at), t_us)
        snap = room.snapshot(t_us, Pose(t_us, at[0], at[1], at[2], 0.0, 0.0), False, True)
        maybes = [(1.6, 0.4)] if k % 5 == 0 else []
        inp = make_input(at=at, snap=snap, map_ok=True, area=(0.0, 0.0, 2.5), settings=cost, maybes=maybes)
        out = skill.tick(k * 0.1, inp)
        log.tick(k * 0.1, inp, out, skill.state, skill.notes())
        tank.step(out.cmd, 0.1)
        if out.result is not None:
            ended = out.ended
            break
    log.close()
    assert ended == "done"
    text = replay_text(folder)
    assert "identical" in text, text


def test_approach_and_check_calls() -> None:
    b = book_at(FACING_X)
    c = skill_call(start("approach", thing="car", cm=40, run=3), b, NAMES)
    assert isinstance(c, SkillCall) and (c.word, c.near_m, c.look_for) == ("toy", 0.4, None)
    c = skill_call(start("check", thing="car", at=(0.0, 50.0), run=3), b, NAMES)
    assert isinstance(c, SkillCall) and c.word == "toy" and c.point == pytest.approx((0.5, 0.0))
    assert skill_call(start("check", thing="car", run=3), b, NAMES) == "stale"  # no spot
    assert skill_call(start("check", thing="car", at=(0.0, 50.0), run=2), b, NAMES) == "no_frame"
    for thing in ("dragon", "man"):
        assert skill_call(start("approach", thing=thing, cm=40, run=3), b, NAMES) == "unknown_thing"
    from conqueror_ai.domain.drive.moves import ApproachMove, CheckMove

    w = world()
    assert isinstance(words.make_word_skill(c, w, 0), CheckMove)
    a = skill_call(start("approach", thing="car", cm=40, run=3), b, NAMES)
    assert isinstance(a, SkillCall) and isinstance(words.make_word_skill(a, w, 0), ApproachMove)


def test_a_goto_stopped_by_a_person_replays_identically(tmp_path: Path) -> None:
    """The person is in the decisions log, so a move that stopped for one replays (LLD §29.5, §275.4)."""
    from conqueror_ai.app.drive import replay_text
    from conqueror_ai.domain.drive.costmap import CostSettings
    from conqueror_ai.domain.drive.limits import Limits
    from conqueror_ai.domain.drive.sim import SimRoom, SimTank
    from conqueror_ai.domain.drive.skill import make_input
    from conqueror_ai.domain.memory import ThingMemory
    from conqueror_ai.domain.person import PersonEst
    from conqueror_ai.domain.room_map import RoomMap

    lim, cost, memory = Limits(), CostSettings(), ThingMemory([])
    call = SkillCall("goto", None, None, (2.0, 0.0), None, None)
    folder = tmp_path / "word-1-7"
    log = words.word_log(folder, call, 4, lim, cost, memory, None)
    skill = words.word_skill(call, lim, cost, memory, 4, None)
    sim, room, tank = SimRoom([], walls_m=2.5), RoomMap(), SimTank()
    ended = None
    for k in range(300):
        at, t_us = tank.at, k * 100_000
        room.update_picture(sim.marks(at), t_us)
        snap = room.snapshot(t_us, Pose(t_us, at[0], at[1], at[2], 0.0, 0.0), False, True)
        gap = 1.2 - (at[0] + lim.body_front_m)
        person = PersonEst(True, gap, 3.0, 1, 0.8, t_us) if k >= 20 else None
        inp = make_input(at=at, snap=snap, map_ok=True, settings=cost, person=person)
        out = skill.tick(k * 0.1, inp)
        log.tick(k * 0.1, inp, out, skill.state, skill.notes())
        tank.step(out.cmd, 0.1)
        if out.result is not None:
            ended = out.ended
            break
    log.close()
    assert ended == "person"
    text = replay_text(folder)
    assert "identical" in text, text


async def test_a_broken_question_answers_stale_and_the_session_goes_on(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Final review I1b: a question that throws answers `stale`; the session and its link stay."""
    from conqueror_ai.app import word_questions as wq

    def broken(*_: Any) -> list[object]:
        raise RuntimeError("dictionary changed size during iteration")

    monkeypatch.setattr(wq, "answer", broken)
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    s = await serving(bridge, w=w)
    try:
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await until(lambda: s.app.book.ready(1))
        await bridge.to_skill_server({"t": "skill_ask", "id": 2, "run": 1, "q": "edges"})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 1)
        assert msgs(bridge, "skill_failed")[0]["reason"] == "stale"
        await bridge.to_skill_server({"t": "skill_ask", "id": 3, "q": "see?", "thing": "toy"})
        await until(lambda: len(msgs(bridge, "skill_answer")) == 1)
        assert bridge.connections == 1  # never reconnected
    finally:
        await s.close()


async def test_a_start_behind_a_slow_question_drives_at_once(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Final review M1: a question is answered beside the event reader, so a skill_start right behind a
    slow one gets its first drive frame within the bridge's 300 ms."""
    from conqueror_ai.app import word_questions as wq

    def slow(*_: Any) -> list[object]:
        time.sleep(0.6)
        return []

    monkeypatch.setattr(wq, "answer", slow)
    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    s = await serving(bridge, Maker(lambda: Scripted(None)), w)
    try:
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await until(lambda: s.app.book.ready(1))
        await bridge.to_skill_server({"t": "skill_ask", "id": 2, "run": 1, "q": "edges"})
        await asyncio.sleep(0.05)
        t0 = time.monotonic()
        await bridge.to_skill_server({"t": "skill_start", "id": 3, "skill": "spin", "deg": 90})
        await until(lambda: len(msgs(bridge, "skill_drive")) >= 1)
        assert time.monotonic() - t0 < 0.3
        await until(lambda: len(msgs(bridge, "skill_answer")) == 1)
    finally:
        await s.close()


async def test_the_messages_log_stays_open(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Final review M6: one open file for the session's messages, not an open per line on the loop."""
    s = await serving(bridge, record=tmp_path)
    log = tmp_path / "messages.jsonl"

    def lines() -> int:
        if not log.exists():
            return 0
        with open(log) as f:  # not Path.open: that is what is counted
            return len(f.read().splitlines())

    opens: list[str] = []
    real_open = Path.open

    def counted(self: Path, *a: Any, **k: Any) -> Any:
        opens.append(self.name)
        return real_open(self, *a, **k)  # pyright: ignore[reportUnknownVariableType]

    monkeypatch.setattr(Path, "open", counted)
    try:
        for r in (1, 2, 3):
            await bridge.to_skill_server({"t": "skill_run", "run": r})
        await until(lambda: lines() == 3)
        assert opens.count("messages.jsonl") <= 1
    finally:
        await s.close()


async def test_the_live_memory_is_pruned_as_a_home_after_a_word(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 2026-12-14 E-E9: a long session's memory never grows past a home's (gone ones dropped, the
    newest five of a word); a run's memory that still names a pruned spot logs it as a plain spot."""
    from conqueror_ai.domain.drive.candidates import Candidate
    from conqueror_ai.domain.memory import Remembered, ThingMemory

    w = world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    toys = [Remembered("toy", float(i), 0.0, 100.0 + i, "r") for i in range(7)]
    w.memory = ThingMemory([*toys, Remembered("ball", 0.0, 2.0, 90.0, "r", gone=True)])
    s = await serving(bridge, Maker(), w)
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 4, "skill": "wander", "seconds": 1})
        await until(lambda: len(msgs(bridge, "skill_done")) == 1)
        await until(lambda: len(w.memory.things()) == 5)
        assert [t.x_m for t in w.memory.things()] == [2.0, 3.0, 4.0, 5.0, 6.0]
        book = w.book.search_book("toy")
        book.candidates.restore(Candidate(0.0, 0.0, remembered=toys[0]))  # pruned meanwhile
        assert book.to_json(w.memory.things())["candidates"][0]["r"] is None
    finally:
        await s.close()


def test_the_words_table_has_every_word_and_a_call_round_trips_by_keyword(tmp_path: Path) -> None:
    """Review 2026-12-14 S-E4: one row a word; the call goes to the log whole and comes back by keyword; a
    serve log from before (its fields beside the mission) still reads."""
    import json

    assert set(words.WORDS) == {
        "find", "wander", "explore", "setxy", "face", "escape", "follow",
        "goto", "goto_near", "goto_for", "approach", "spin", "lookstill", "check",
    }  # fmt: skip
    assert [w for w, s in words.WORDS.items() if s.game] == ["face", "escape", "follow"]
    assert [w for w, s in words.WORDS.items() if s.needs_depth] == ["find", "explore"]
    call = SkillCall(
        skill="goto_near", word=None, seconds=None, point=(1.0, 0.5), area_m=2.0, centre=(0.0, 0.0),
        near_m=0.4, look_for="toy",
    )  # fmt: skip
    from conqueror_ai.domain.drive.costmap import CostSettings
    from conqueror_ai.domain.drive.limits import Limits
    from conqueror_ai.domain.memory import ThingMemory

    words.word_log(tmp_path, call, 1, Limits(), CostSettings(), ThingMemory()).close()
    head = json.loads((tmp_path / "decisions.jsonl").read_text().splitlines()[0])
    assert words.call_of(head) == call
    old = {
        "mission": {"action": "setxy", "thing": None, "seconds": None, "area_m": 1.0},
        "point": [1.0, 2.0], "centre": [0.0, 0.0], "back_m": None, "deg": None,
    }  # fmt: skip
    assert words.call_of(old) == SkillCall("setxy", None, None, (1.0, 2.0), 1.0, (0.0, 0.0))
    assert words.call_of({"mission": {"action": "wander"}}) is None  # an older cq-drive log


async def test_drive_frames_keep_coming_with_real_pictures(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review S-E6: Perception's own picture loop (models 45 ms a picture, 12 pictures/s), a skill whose tick
    costs 15 ms and a slow question every 0.3 s: the drive frames keep the bridge's 300 ms deadman with room
    to spare (the floor, N11: median 88 ms, longest 174 ms)."""
    from conqueror_ai.adapters.bridge_ws import BridgeLink
    from conqueror_ai.adapters.mjpeg_source import MjpegSource
    from conqueror_ai.app import word_questions as wq
    from conqueror_ai.app.models import LocalModels
    from conqueror_ai.app.perception import Perception
    from tests.test_objects_app import GREY_JPEG
    from tests.test_perception import world as cal_world

    class Models:
        def detect(self, rgb: object, cam: object) -> list[object]:
            time.sleep(0.045)
            return []

    class Planning(Scripted):
        def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
            time.sleep(0.015)
            return SkillOut(Command(20.0, 0.0))

    def slow(*_: Any) -> list[object]:
        time.sleep(0.25)
        return []

    monkeypatch.setattr(wq, "answer", slow)
    b = FakeBridge(jpeg=GREY_JPEG, pan_tilt=(90.0, 90.0), fps=12.0)
    await b.start()
    w = cal_world()
    monkeypatch.setattr(w.map_run.p, "pose", lambda: FACING_X)
    p = Perception(
        BridgeLink("127.0.0.1", b.ws_port),
        MjpegSource("127.0.0.1", b.stream_port),
        w,
        LocalModels(Models(), None),  # type: ignore[arg-type]
        None,
    )
    link = SkillLink(f"ws://127.0.0.1:{b.ws_port}/ws", NAMES.wire())
    app = ServeApp(link, p, w, NAMES, None, None, skills=Maker(lambda: Planning(None)), models=FakeModels())
    stop = asyncio.Event()
    task = asyncio.create_task(app.run(stop))
    try:
        await until(lambda: app.state == "idle")
        await b.to_skill_server({"t": "skill_run", "run": 1})
        await until(lambda: app.book.ready(1))
        await b.to_skill_server({"t": "skill_start", "id": 8, "skill": "goto", "to": [0, 100], "run": 1})
        await until(lambda: len(msgs(b, "skill_drive")) >= 3)
        t0 = time.monotonic()
        for i in range(10):
            await b.to_skill_server({"t": "skill_ask", "id": 20 + i, "run": 1, "q": "edges"})
            await asyncio.sleep(0.3)
        at = [t for m, t in zip(b.received, b.received_at, strict=True) if m.get("t") == "skill_drive"]
        gaps = sorted(y - x for x, y in itertools.pairwise(t for t in at if t >= t0))
        assert len(gaps) > 20
        assert gaps[len(gaps) // 2] < 0.15 and gaps[-1] < 0.3
    finally:
        stop.set()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        await b.stop()


async def test_a_second_cancel_still_saves_the_home(monkeypatch: Any) -> None:
    """Review 2026-12-15: a second Ctrl-C while the last save waited for a write in flight skipped the final
    save (main's was synchronous). The final save still happens; the cancel goes on after it."""
    from types import SimpleNamespace

    import conqueror_ai.app.home as home_mod

    saved: list[str] = []
    monkeypatch.setattr(home_mod, "end_home", lambda *a, **k: saved.append("end") or "saved")  # pyright: ignore[reportUnknownLambdaType]
    world = SimpleNamespace(map_run=SimpleNamespace(room=None), memory=None, run_id="r1")
    keeper = home_mod.HomeKeeper("h", object(), world, TickGate(), lambda: True)  # type: ignore[arg-type]
    keeper._task = asyncio.get_running_loop().create_task(asyncio.sleep(10))  # pyright: ignore[reportPrivateUsage]
    finishing = asyncio.create_task(keeper.finish())
    await asyncio.sleep(0.05)
    finishing.cancel()  # the second Ctrl-C
    with contextlib.suppress(asyncio.CancelledError):
        await finishing
    assert saved == ["end"]
    keeper._task.cancel()  # pyright: ignore[reportPrivateUsage]


# ---- the serve root from the EngineKit (Spec 14 item 1, LLD §37)
def _depth(rgb: object) -> object:
    return None


def test_the_serve_root_takes_everything_from_the_kit() -> None:
    from conqueror_ai.app.models import LocalModels
    from tests.kit import make_kit

    kit = make_kit(table=((0.0, 0.0), (10.0, 50.0), (20.0, 100.0)), ball_names=["football"])
    app, rec = serve._build("127.0.0.1:9", None, None, False, 0, kit, LocalModels(None, _depth))  # type: ignore[arg-type]
    assert app.world.map_run.has_depth and app.world.map_run.depth is None
    assert app.world.lim is kit.lim and app.world.sizes == kit.sizes
    assert app.link.table == kit.table
    assert app.pages.ball_names == ["football"]
    assert app.names.wire() == kit.names().wire()
    assert rec is None


async def _serve_root(
    b: FakeBridge, monkeypatch: pytest.MonkeyPatch, models: object
) -> tuple[Serving, FakePerception]:
    """serve._build as `cq-drive serve` runs it, against the FakeBridge: only the camera and telemetry link is
    the tests' FakePerception (the real one dials the tank's fixed ports)."""
    from conqueror_ai.app import perception
    from tests.kit import make_kit

    fp = FakePerception()
    monkeypatch.setattr(perception, "Perception", lambda *a, **k: fp)  # type: ignore[misc]
    kit = make_kit(vocab=NAMES_VOCAB, ball_names=["football"])
    app, _ = serve._build(f"127.0.0.1:{b.ws_port}", None, None, False, 0, kit, models)  # type: ignore[arg-type]
    monkeypatch.setattr(app.world.map_run.p, "pose", lambda: FACING_X)
    stop = asyncio.Event()
    task = asyncio.create_task(app.run(stop))
    await until(lambda: app.state == "idle")
    return Serving(app, task, stop, fp), fp


async def test_the_serve_root_without_depth_refuses_find(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review Focus 2: `serve --no-depth` - FIND and EXPLORE refused stale, WANDER still runs."""
    from conqueror_ai.app.models import LocalModels

    s, _ = await _serve_root(bridge, monkeypatch, LocalModels(None, None))
    try:
        await bridge.to_skill_server({"t": "skill_start", "id": 1, "skill": "find", "thing": "toy"})
        await until(lambda: len(msgs(bridge, "skill_failed")) == 1)
        assert msgs(bridge, "skill_failed")[0]["reason"] == "stale"
        await bridge.to_skill_server({"t": "skill_start", "id": 2, "skill": "wander", "s": 0.2})
        await until(lambda: len(msgs(bridge, "skill_done")) + len(msgs(bridge, "skill_failed")) == 2, 6.0)
        assert len(msgs(bridge, "skill_failed")) == 1
    finally:
        await s.close()


async def test_a_teach_after_start_uses_the_new_words_not_the_kit(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review Focus 1: the kit holds start values; a teach changes the live names, floor words and model."""
    from conqueror_ai.app.engine_kit import floor_classes
    from conqueror_ai.app.models import LocalModels
    from conqueror_ai.app.paths import BALLS

    models, taught = LocalModels(None, _depth), FakeModels()  # type: ignore[arg-type]
    for step in ("prepare", "switch", "discard"):  # the real models would load the taught file
        monkeypatch.setattr(models, step, getattr(taught, step))
    s, _ = await _serve_root(bridge, monkeypatch, models)
    try:
        vocab = Vocabulary.of((*NAMES_VOCAB.words, Word("cup", True, names=("mug",), measured=False)))
        await s.app.apply_words(vocab, Path("/taught/model"))
        assert taught.prepared == [(Path("/taught/model"), [x.word for x in vocab.words])]
        assert {"word": "cup", "names": ["mug"]} in s.app.pages.names.wire()
        assert s.app.world.map_run.p.floor_classes() == floor_classes(vocab, BALLS)
        await until(
            lambda: any(t["word"] == "cup" for m in msgs(bridge, "skill_things") for t in m["things"])
        )
    finally:
        await s.close()


@pytest.mark.parametrize("err", [KitError("no calibration at X"), KitError("a config file has no 'words'")])
def test_serve_main_says_a_bad_config_plainly(monkeypatch: pytest.MonkeyPatch, err: Exception) -> None:
    """Review Focus 4: a bad config file ends cq-drive serve with one plain line."""
    from conqueror_ai.app import models
    from conqueror_ai.app.engine_kit import EngineKit

    def bad(*_: object) -> EngineKit:
        raise err

    async def never(*_: object) -> None:  # the config is read before any model starts
        raise RuntimeError("the models were started")

    monkeypatch.setattr(EngineKit, "load", bad)
    monkeypatch.setattr(models, "start_models", never)
    with pytest.raises(SystemExit) as e:
        serve.main(["--page-port", "0"])
    assert str(e.value) == str(err)
