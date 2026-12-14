"""`cq-drive serve`: the skill server for Tank Logo's AI words (AI engine LLD §21, bridge LLD R26).

    uv run cq-drive serve                     # FIND, WANDER, EXPLORE, SETXY, SEE?, HOWFAR from /logo
    uv run cq-drive serve --home room2        # start from the home mark; the home is saved after each word
    uv run cq-drive serve --record recordings/logo-1
    uv run cq-drive serve --page-port 0       # no AI feed for the /ai pages (default port 8770)

One long session: perception and the map run all the time, so a question is answered from a fresh World
and a word starts from the map built so far. Each action word (`skill_start`) runs one skill under the
bridge's lease (LeaseDriver): it never drives outside one, and stops sending the moment the lease ends.
Ctrl-C ends it: a running word is cancelled (the bridge ends the program with 7052), the home is saved.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime
import json
import math
import random
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, TextIO, cast

from conqueror_ai.adapters.decisions import DecisionLog
from conqueror_ai.adapters.feed_server import FeedServer
from conqueror_ai.adapters.home_store import HomeStore
from conqueror_ai.adapters.lease_driver import LeaseDriver, wire_reason
from conqueror_ai.adapters.skill_link import (
    AnswerValue,
    Area,
    Ask,
    End,
    Game,
    Look,
    Run,
    SkillBusy,
    SkillLink,
    Start,
    ThingsRefused,
)
from conqueror_ai.adapters.taught_words import TaughtWords
from conqueror_ai.app import word_questions as wq
from conqueror_ai.app.feed import FeedPublisher, TickFan, make_feed
from conqueror_ai.app.game_serve import (
    GAME_SKILLS,
    PersonStream,
    back_ok,
    game_refusal,
    game_skill,
    is_person,
    person_answer,
    person_message,
)
from conqueror_ai.app.questions import Questions
from conqueror_ai.app.room_feed import RoomFeed, RoomWorld
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.app.runner import TICK_S, SkillRunner, TickView
from conqueror_ai.app.seeing_pass import SeeingPass
from conqueror_ai.app.teach import Reply, Teacher, run_export
from conqueror_ai.app.world import World
from conqueror_ai.domain.drive.costmap import CostSettings
from conqueror_ai.domain.drive.goal import kind_of
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.moves import ApproachMove, CheckMove, GotoMove, LookStillMove, SpinMove
from conqueror_ai.domain.drive.planner import Planner
from conqueror_ai.domain.drive.roam import RoamSkill
from conqueror_ai.domain.drive.search_book import SearchBook
from conqueror_ai.domain.drive.skill import Result, Skill
from conqueror_ai.domain.home import KEEP_PER_WORD, Home
from conqueror_ai.domain.memory import ThingMemory
from conqueror_ai.domain.names import Names
from conqueror_ai.domain.objects import Detector
from conqueror_ai.domain.places import Places, name_check
from conqueror_ai.domain.types import Pose
from conqueror_ai.domain.vocabulary import Vocabulary

if TYPE_CHECKING:
    from conqueror_ai.adapters.session import SessionRecorder
    from conqueror_ai.domain.camera import CameraModel

MakeDetector = Callable[[Path, Vocabulary], tuple[Detector, frozenset[str]]]
PAGE_PORT = 8770  # the /ai pages' AI feed (AI engine LLD §22.1)
RECONNECT_S = 2.0  # the skill link is tried again this often after it was lost
MOVES = ("goto", "goto_near", "goto_for", "approach", "spin", "lookstill", "check")  # the moves (LLD §29.5)
THING_MOVES = ("approach", "check")  # moves with a thing of their own (not LOOKFOR's)
SKILLS = ("find", "wander", "explore", "setxy", *GAME_SKILLS, *MOVES)
GOTOS = ("goto", "goto_near", "goto_for")
HOME_SAVE_S = 10.0  # after a move the home is saved at most this often (a Logo search is many moves)
NEEDS_DEPTH = ("find", "explore")  # without depth find would end at once, explore has nowhere to go


@dataclass(frozen=True)
class SkillCall:
    """One action word, its places in the map frame (`to` from the run's frame, the run's area; LLD §29.2)."""

    skill: str  # find, wander, explore, setxy; the game words face, escape, follow (LLD §28.3)
    word: str | None  # find: the resolved word (never a person; the game words' person is not a word)
    seconds: float | None  # wander
    point: tuple[float, float] | None  # setxy: the map point
    area_m: float | None  # the play area's radius (None: anywhere, AREA 0)
    centre: tuple[float, float] | None  # its centre (None: round the word's first pose)
    back_m: float | None = None  # escape: how far
    stop_m: float | None = None  # follow: the follow distance (None: the default)
    near_m: float | None = None  # goto_near: the lens this near the spot
    deg: float | None = None  # spin: right +
    pan: float | None = None  # lookstill: cam_set's pan, right +
    ms: int | None = None  # lookstill: still pictures this long
    look_for: str | None = None  # a move: the LOOKFOR thing it watches for (the resolved word)


PlaceSpot = Callable[[str], tuple[float, float] | None]  # a name on the map -> its GO THERE spot


def skill_call(ev: Start, book: RunBook, names: Names, places: PlaceSpot | None = None) -> SkillCall | str:
    """The call for a `skill_start`, or the `skill_failed` reason it gets at once (no frame sent): a thing
    the engine doesn't know (a person never resolves) is `unknown_thing`; a word it can't start `stale`; a
    spot in a run whose origin the engine doesn't have `no_frame` (LLD §29.2); a GOTO to a name the map
    doesn't have `no_place` (Tank Logo LLD §29.2, 7068)."""
    if ev.skill not in SKILLS:
        return "stale"
    if ev.skill in GAME_SKILLS and (no := game_refusal(ev.skill, ev.thing, ev.cm, ev.seconds)) is not None:
        return no
    word = None
    if ev.skill in ("find", *THING_MOVES):
        word = names.resolve(ev.thing or "")
        if word is None:
            return "unknown_thing"
    look_for = None
    if ev.skill in MOVES and ev.skill not in THING_MOVES and ev.look_for:
        look_for = names.resolve(ev.look_for)
        if look_for is None:
            return "unknown_thing"
    if ev.skill in ("find", "wander", "explore") and ev.run is not None and not book.ready(ev.run):
        return "no_frame"  # a run the engine missed: its AREA too (review 2026-12-13)
    point = None
    if ev.skill in GOTOS and ev.to is None:  # a name on the map instead of a spot
        if ev.place is None:
            return "stale"
        point = None if places is None else places(ev.place)
        if point is None:
            return "no_place"
    elif ev.skill in ("setxy", "check", *GOTOS):
        spot = ev.at if ev.skill == "check" else ev.to
        if spot is None:
            return "stale"  # no place given
        if book.frame is None or not book.ready(ev.run):
            return "no_frame"
        point = book.frame.to_map(spot)
    area_m, centre = (None, None) if book.area is None else (book.area[2], book.area[:2])
    cm_m = None if ev.cm is None else ev.cm / 100
    back_m = cm_m if ev.skill in GAME_SKILLS else None
    near_m = cm_m if ev.skill in ("goto_near", "approach") else None
    stop_m = None if ev.stop_cm is None else ev.stop_cm / 100
    return SkillCall(
        ev.skill,
        word,
        ev.seconds,
        point,
        area_m,
        centre,
        back_m,
        stop_m,
        near_m,
        ev.deg,
        ev.pan,
        None if ev.ms is None else round(ev.ms),
        look_for,
    )


def word_skill(
    call: SkillCall,
    lim: Limits,
    cost: CostSettings,
    memory: ThingMemory,
    seed: int,
    book: SearchBook | None = None,
) -> Skill:
    """The skill for a word (LLD §21.2, the game words §28.3), from what the decisions log keeps (so a
    replay builds the same one); seed: wander's random choices; book: the run's memory for the word's thing
    (LLD §29.3)."""
    if call.skill in GAME_SKILLS:
        return game_skill(call.skill, lim, call.back_m, call.seconds, call.stop_m)
    planner, rng = Planner(lim), random.Random(seed)
    area_m, centre = call.area_m, call.centre
    if call.skill in MOVES:
        return move_skill(call, planner, cost, rng, book)
    if call.skill == "find":
        kind = kind_of(call.word or "")
        return RoamSkill(
            planner,
            "find",
            rng=rng,
            cost=cost,
            area_m=area_m,
            centre=centre,
            memory=memory,
            kind=kind,
            book=book,
        )
    if call.skill == "setxy":
        return RoamSkill(
            planner, "point", rng=rng, cost=cost, area_m=area_m, centre=centre, point=call.point, book=book
        )
    mode = "wander" if call.skill == "wander" else "explore"
    return RoamSkill(
        planner, mode, seconds=call.seconds, rng=rng, cost=cost, area_m=area_m, centre=centre, book=book
    )


def move_skill(
    call: SkillCall, planner: Planner, cost: CostSettings, rng: random.Random, book: SearchBook | None
) -> Skill:
    """A move (LLD §29.5) in the run's area, watching for its LOOKFOR thing."""
    area = None if call.area_m is None or call.centre is None else (*call.centre, call.area_m)
    look = call.look_for is not None
    if call.skill == "spin":
        return SpinMove(planner, call.deg or 0.0, area=area, book=book, cost=cost)
    if call.skill == "lookstill":
        return LookStillMove(planner.lim, call.pan or 0.0, call.ms or 0, look_for=look, area=area, book=book)
    if call.skill == "approach":
        return ApproachMove(planner, call.near_m or planner.lim.stop_range_m, area=area, book=book, cost=cost)
    if call.point is None:
        raise ValueError(f"{call.skill} needs a point")
    if call.skill == "check":
        return CheckMove(planner.lim, call.point, area=area, book=book)
    return GotoMove(
        planner,
        call.point,
        near_m=call.near_m if call.skill == "goto_near" else None,
        for_s=call.seconds if call.skill == "goto_for" else None,
        look_for=look,
        area=area,
        book=book,
        cost=cost,
        rng=rng,
    )


def sought(call: SkillCall) -> str | None:
    """The thing a word looks for: find's, APPROACH's and CHECK's own, another move's LOOKFOR."""
    return call.word if call.skill in ("find", *THING_MOVES) else call.look_for


def remember_found(memory: ThingMemory, word: str, at: tuple[float, float], wall_s: float, run: str) -> None:
    """What a CHECK found is remembered for the run (Tank Logo LLD §29.2: TRUE = found and remembered)."""
    memory.remember(word, at, wall_s, run)


def book_for(call: SkillCall, world: World) -> SearchBook:
    """The run's memory for a word: find's or a move's own thing, the others the LOOKFOR thing's (§29.3)."""
    own = call.skill == "find" or call.skill in MOVES
    return world.book.search_book(sought(call) if own else world.book.look_for)


def make_word_skill(call: SkillCall, world: World, seed: int) -> Skill:
    return word_skill(call, world.lim, world.cfg.cost, world.memory, seed, book_for(call, world))


def word_log(
    folder: Path,
    call: SkillCall,
    seed: int,
    lim: Limits,
    cost: CostSettings,
    memory: ThingMemory,
    book: SearchBook | None = None,
) -> DecisionLog:
    """A word's decisions log: the mission, the limits, cost settings and memory, the word's point and area
    centre, and the run's memory it starts from - all `cq-drive --replay` needs to rebuild the skill
    (`call_of`, `book_of`)."""
    folder.mkdir(parents=True, exist_ok=True)
    mission = {"action": call.skill, "thing": call.word, "seconds": call.seconds, "area_m": call.area_m}
    log = DecisionLog(folder / "decisions.jsonl", mission, seed)
    things = memory.things()
    log.head(
        limits=asdict(lim),
        cost=asdict(cost),
        remembered=[asdict(r) for r in things],
        point=call.point,
        centre=call.centre,
        back_m=call.back_m,
        stop_m=call.stop_m,
        near_m=call.near_m,
        deg=call.deg,
        pan=call.pan,
        ms=call.ms,
        look_for=call.look_for,
        book=None if book is None else book.to_json(things),
    )
    return log


def book_of(head: dict[str, Any], memory: ThingMemory) -> SearchBook | None:
    """The run's memory a serve word started from, from its log's first line (None: an older log - a fresh
    one, as the word had then)."""
    d = head.get("book")
    return None if d is None else SearchBook.from_json(d, memory.things())


def call_of(head: dict[str, Any]) -> SkillCall | None:
    """A serve word's call from its log's first line, None for a cq-drive run's (no `centre` key)."""
    if "centre" not in head:
        return None
    m = head["mission"]

    def xy(v: Any) -> tuple[float, float] | None:
        return None if v is None else (float(v[0]), float(v[1]))

    return SkillCall(
        m["action"],
        m["thing"],
        m["seconds"],
        xy(head["point"]),
        m["area_m"],
        xy(head["centre"]),
        head.get("back_m"),
        head.get("stop_m"),
        head.get("near_m"),
        head.get("deg"),
        head.get("pan"),
        head.get("ms"),
        head.get("look_for"),
    )


SkillMaker = Callable[[SkillCall, World, int], Skill]


def _ask_note(ev: Ask) -> dict[str, Any]:
    return {"t": "skill_ask", "id": ev.id, "run": ev.run, "q": ev.q, "thing": ev.thing, "at": ev.at}


class ServePerception(Protocol):
    """Perception as the session uses it (tests hand in a fake)."""

    t0: float

    def start(self, stop: asyncio.Event) -> None: ...

    async def next_picture(self, timeout_s: float) -> CameraModel | str | None: ...

    def state(self, now: float) -> str | None: ...

    def failure(self) -> str | None: ...

    def bridge_now_s(self) -> float | None: ...

    async def close(self) -> None: ...

    def reload_detector(self, det: Detector) -> None: ...

    def listen(self, fn: Callable[[], None]) -> None: ...


class _OnePuller:
    """The runner's pictures through the session's lock: one puller of next_picture at a time."""

    def __init__(self, p: ServePerception, lock: asyncio.Lock) -> None:
        self.p, self.lock = p, lock
        self.t0 = p.t0  # one per word: perception's start, the skill's clock (it counts its own times)

    async def next_picture(self, timeout_s: float) -> object:
        async with self.lock:
            return await self.p.next_picture(timeout_s)

    def state(self, now: float) -> str | None:
        return self.p.state(now)

    def failure(self) -> str | None:
        return self.p.failure()


@dataclass
class _Word:
    id: int
    driver: LeaseDriver
    keep: asyncio.Event  # set: the lease's keep-alive stops
    keep_task: asyncio.Task[None]
    task: asyncio.Task[None] | None = None
    silent: bool = False  # the bridge ended it, the link was lost, or Ctrl-C: nothing is sent back
    why: str = ""  # the bridge's reason when it ended the word (skill_end), "lost", "stop"


class ServeApp:
    def __init__(
        self,
        link: SkillLink,
        perception: ServePerception,
        world: World,
        names: Names,
        home: str | None,
        record: Path | None,
        *,
        store: HomeStore | None = None,
        skills: SkillMaker = make_word_skill,
        view: TickView | None = None,
        feed: tuple[FeedServer, FeedPublisher] | None = None,
        seeing: SeeingPass | None = None,
    ) -> None:
        """home: the home's name (--home), in `store` (default: ai-engine/homes). record: each word's
        decisions in record/word-<id>/decisions.jsonl. skills: builds a word's skill (tests script one).
        feed: the /ai pages' AI feed and its publisher (§22; None: --page-port 0). seeing: the seeing test's
        pass (§28.6) - the hello's `people` (None: no games)."""
        self.link, self.perception, self.world, self.names = link, perception, world, names
        self.home, self.record, self.skills, self.view = home, record, skills, view
        self.store = store
        self.feed_server, self.publisher = feed if feed is not None else (None, None)
        self.teacher: Teacher | None = None  # set by _build: it calls back into this app
        self.make_detector: MakeDetector | None = None  # a taught word's model -> the detector (§22.4)
        self.ball_names: list[str] = []  # the names of the word "ball" (balls.yaml), kept when names change
        self._teaching: set[asyncio.Task[None]] = set()
        if not world.run_id:  # the session is one run of the home
            world.run_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.state = "connecting"  # connecting, idle, driving (LLD §21.6)
        self.questions = Questions()
        self._lock = asyncio.Lock()  # one puller of pictures: the pump between words, a word's runner
        self._word: _Word | None = None
        self._earlier: Home | None = None
        self._connected_once = False
        self._closing = False  # Ctrl-C / stop: run() saves the home once at the end
        self._seq = 0  # words in this session (the decisions folders)
        self.places = Places()  # the names on the map (LLD §23.3); a home's come back in _load_home
        self.seeing = seeing
        self.stream = PersonStream(world, self._send_person, perception.bridge_now_s)
        perception.listen(self.stream.poke)  # a new picture: a new person estimate goes out at once
        self.last_result: Result | None = None  # the last word's ending (CAUGHT when the bridge caught it)
        self._home_saved_s = -math.inf  # when a move last saved the home (HOME_SAVE_S)
        self._home_next: Home | None = None  # the newest home waiting for the writer (review E-E3)
        self._home_task: asyncio.Task[None] | None = None  # the writer: one save at a time, off the loop
        # held while a word's skill ticks in its thread: the questions copy or change the run's memory
        # between ticks (final review I1)
        self._tick_lock = threading.Lock()
        self._notes: TextIO | None = None  # record/messages.jsonl, open for the session (final review M6)

    async def run(self, stop: asyncio.Event) -> None:
        """Until `stop` (or Ctrl-C: the task cancelled). SkillBusy when another skill server holds the bridge
        at the first connect; ThingsRefused when the bridge refuses the things list."""
        self._load_home()
        pstop = asyncio.Event()
        self.perception.start(pstop)
        pump = asyncio.create_task(self._pump(pstop))
        feed = self._feed_tasks(pstop)
        try:
            while not stop.is_set():
                self.state = "connecting"
                self.link.people = self.seeing is not None and self.seeing.passed()  # read at each connect
                if self.publisher is not None:  # the GAMES card (design-notes §224)
                    self.publisher.people, self.publisher.person = self.link.people, self._game_person
                try:
                    await self.link.connect()
                except SkillBusy:
                    if not self._connected_once:
                        raise  # another cq-drive serve: a plain error
                    print("skill link: the bridge still holds the old session - trying again")
                except (OSError, TimeoutError, ConnectionError) as e:  # the tank is off, or the WiFi
                    print(f"skill link: {type(e).__name__} - trying again in {RECONNECT_S:.0f} s")
                else:
                    if not self._connected_once:
                        print("serving the tank's AI words (Ctrl-C ends)")
                    self._connected_once = True
                    self.state = "idle"
                    await self._session(stop)
                    await self.link.close()
                    if stop.is_set():
                        break
                    print("skill link lost - trying again")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), RECONNECT_S)
        finally:
            # a word is only ever running inside _session, whose clean-up dropped it (silently: the bridge's
            # close rule ends the program with 7052); the home is saved here, once, after a save in flight
            if self._home_task is not None and not self._home_task.done():
                self._home_next = None
                with contextlib.suppress(Exception):
                    await asyncio.shield(self._home_task)
            self._save_home()
            pstop.set()
            pump.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pump
            for t in feed:
                t.cancel()
            await asyncio.gather(*feed, return_exceptions=True)
            await self.perception.close()
            await self.link.close()

    def _feed_tasks(self, stop: asyncio.Event) -> list[asyncio.Task[None]]:
        """The /ai pages' feed server and the status publisher (§22.1), until `stop`."""
        if self.feed_server is None or self.publisher is None:
            return []

        def telemetry() -> tuple[Pose | None, bool, str, float | None]:
            run = self.world.map_run
            return (
                run.p.pose(),
                False,
                self.perception.state(time.monotonic()) or "ok",
                run.camera_pan_left_deg(),
            )

        self.publisher.room = RoomFeed(self.feed_server, self._room_world, self.places, self.home)

        server = asyncio.create_task(self.feed_server.run(stop))
        server.add_done_callback(_said_if_failed)
        return [
            server,
            asyncio.create_task(self.publisher.run(stop, telemetry)),
            asyncio.create_task(self._page_requests()),
        ]

    async def _page_requests(self) -> None:
        """The pages' requests: teach a word (§22.4), each in its own task so the reading goes on."""
        if self.feed_server is None:
            return
        try:
            async for page, msg in self.feed_server.requests():
                if msg.get("t") == "teach":
                    task = asyncio.create_task(self._on_teach(page, msg))
                    self._teaching.add(task)
                    task.add_done_callback(self._teaching.discard)
                elif msg.get("t") in ("name", "unname"):  # names on the map (LLD §23.3)
                    room = None if self.publisher is None else self.publisher.room
                    if room is not None:
                        self.feed_server.reply(page, room.on_name(msg))
        finally:
            for task in list(self._teaching):  # Ctrl-C: the teach takes its word out again
                task.cancel()
            await asyncio.gather(*self._teaching, return_exceptions=True)

    async def _on_teach(self, page: int, msg: dict[str, Any]) -> None:
        word, names = msg.get("word"), cast("object", msg.get("names") or [])
        if self.teacher is None or not isinstance(word, str) or not isinstance(names, list):
            reply = Reply(False, "I can't learn words here.")
        else:
            reply = await self.teacher.teach(
                word,
                [str(n) for n in cast("list[Any]", names)],
                lambda n: self.names.resolve(n) is not None,
                busy=self._word is not None,
            )
        if self.feed_server is not None:
            self.feed_server.reply(page, {"t": "rep", "id": msg.get("id"), "ok": reply.ok, "msg": reply.msg})

    async def on_learning(self, word: str | None) -> None:
        """Around a teach: the pages see it, the bridge gives 7056 for AI words meanwhile."""
        if self.publisher is not None:
            self.publisher.learning(word)
        await self._send(self.link.learning(word is not None))

    async def apply_words(self, vocab: Vocabulary, model: Path) -> None:
        """Everything a word list touches (§22.4): the detector (swapped between two pictures), the names,
        the floor words, the things list the bridge checks (sent again on every reconnect) and the pages'."""
        if self.make_detector is None:
            raise RuntimeError("no detector maker")
        names = Names(vocab, self.ball_names)
        det, floor = await asyncio.to_thread(self.make_detector, model, vocab)
        # the tank's list first: a refused list (ThingsRefused) fails the teach with nothing swapped
        # (review M7); a lost link is fine - a reconnect sends link.things
        with contextlib.suppress(ConnectionError):
            await self.link.set_things(names.wire())
        self.link.things = names.wire()
        self.perception.reload_detector(det)
        self.names = names
        self.world.set_floor_classes(floor)
        if self.publisher is not None:
            self.publisher.things = self.names.page_list

    # ---- one connection
    async def _session(self, stop: asyncio.Event) -> None:
        self.stream.on = False  # a new link: no person until the bridge says game on (Review Focus 3)
        stopper = asyncio.create_task(stop.wait())
        streamer = asyncio.create_task(self.stream.run())
        asks: asyncio.Queue[Ask] = asyncio.Queue()
        asker = asyncio.create_task(self._asks(asks))
        reader = asyncio.create_task(self._events(asks))
        try:
            await asyncio.wait({reader, stopper}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self.stream.on = False
            for t in (reader, stopper, streamer, asker):
                t.cancel()
            await asyncio.gather(reader, stopper, streamer, asker, return_exceptions=True)
            if self._notes is not None:
                self._notes.close()
                self._notes = None
            task = asyncio.current_task()
            if stop.is_set() or (task is not None and task.cancelling()):
                self._closing = True  # Ctrl-C or stop: run() saves the home once
            # the link is gone, or the session ends: stop sending, never resume the old lease
            await self._drop_word("stop" if self._closing else "lost")

    @property
    def book(self) -> RunBook:
        """The run's memory (LLD §29.3), the World's."""
        return self.world.book

    async def _events(self, asks: asyncio.Queue[Ask]) -> None:
        async for ev in self.link.events():
            if isinstance(ev, Run | Look | Area):
                self._on_setting(ev)
            elif isinstance(ev, Ask):  # answered by _asks: a slow one never holds up a skill_start (M1)
                asks.put_nowait(ev)
            elif isinstance(ev, Start):
                await self._on_start(ev)
            elif isinstance(ev, End):
                await self._on_end(ev)
            elif isinstance(ev, Game):
                self.stream.on = ev.on
            else:  # Lost: the events end
                return

    async def _asks(self, asks: asyncio.Queue[Ask]) -> None:
        """The questions, one at a time, beside the event reader. A question that breaks answers `stale`
        and the session goes on (final review I1b)."""
        while True:
            ev = await asks.get()
            try:
                await self._on_ask(ev)
            except Exception as e:
                print(f"question {ev.id} {ev.q}: {type(e).__name__}: {e}")
                with contextlib.suppress(Exception):
                    await self._ask_failed(ev, "stale")

    def _note(self, msg: dict[str, Any]) -> None:
        """A message a replay needs that no word's log has (LLD §29.5): the run's settings and the questions
        with their answers, in record/messages.jsonl."""
        if self.record is None:
            return
        if self._notes is None:
            self.record.mkdir(parents=True, exist_ok=True)
            self._notes = (self.record / "messages.jsonl").open("a")
        self._notes.write(json.dumps({"wall": round(time.time(), 3), **msg}) + "\n")
        self._notes.flush()

    def _on_setting(self, ev: Run | Look | Area) -> None:
        """`skill_run` / `skill_look` / `skill_area` (LLD §29.2-§29.3): no answer. A setting of another run
        than the book's is left (an engine that missed the run's start: its frame words end no_frame)."""
        pose = self.world.map_run.p.pose()
        if isinstance(ev, Run):
            self._note({"t": "skill_run", "run": ev.run})
        elif isinstance(ev, Look):
            self._note({"t": "skill_look", "run": ev.run, "thing": ev.thing})
        else:
            self._note({"t": "skill_area", "run": ev.run, "r_m": ev.r_m})
        if isinstance(ev, Run):
            if self.book.run is not None:
                self._save_home_soon()  # a run's end: what it learned is kept (not after every move, §29.3)
            self.book.start(ev.run)
            if pose is not None:  # the pose at the run's start is its origin; else the next one
                self.book.on_pose(pose)
            return
        if ev.run != self.book.run:
            return
        if isinstance(ev, Look):
            self.book.look_for = self.names.resolve(ev.thing) if ev.thing else None
        else:  # no pose yet: round the next one (final review M4)
            self.book.ask_area(ev.r_m, pose)

    async def _answer(self, ev: Ask, value: AnswerValue) -> None:
        self._note({**_ask_note(ev), "answer": value})
        await self._send(self.link.answer(ev.id, value))

    async def _ask_failed(self, ev: Ask, reason: str) -> None:
        self._note({**_ask_note(ev), "failed": reason})
        await self._send(self.link.failed(ev.id, reason, ev.thing if reason == "unknown_thing" else ""))

    async def _on_ask(self, ev: Ask) -> None:
        if ev.run is not None:  # a map question (LLD §29.4): in the run's frame
            if not self.book.ready(ev.run):
                await self._ask_failed(ev, "no_frame")
                return
            await self._map_answer(ev)
            return
        word, now = self.names.resolve(ev.thing), self.perception.bridge_now_s()
        value: bool | int
        if ev.q == "back_ok":  # a game's backward move (bridge LLD R34.2)
            value = not ev.arc and now is not None and back_ok(self.world, ev.cm, round(now * 1e6))
        elif ev.game and is_person(ev.thing):  # the game's person, from PersonWatch (LLD §28.1)
            value = (
                (-1 if ev.q == "howfar" else False)
                if now is None
                else person_answer(self.world, ev.q, round(now * 1e6))
            )
        elif ev.q == "howfar":
            value = -1 if word is None or now is None else self.questions.howfar(self.world, word, now)
        else:
            value = word is not None and now is not None and self.questions.see(self.world, word, now)
        await self._answer(ev, value)

    async def _map_answer(self, ev: Ask) -> None:
        """A map question (LLD §29.4): RULEOUT / MISSED change the run's memory here, on the loop; the rest
        are answered in a worker thread from a snapshot, so a planner pass never holds up a word's drive
        frames (the bridge's 300 ms deadman)."""
        frame = self.book.frame
        if frame is None or ev.q not in wq.QUESTIONS:
            await self._ask_failed(ev, "stale")
            return
        arg: wq.Arg = None
        if ev.q in wq.SPOT_QUESTIONS:
            if ev.at is None:
                await self._ask_failed(ev, "stale")
                return
            arg = ev.at
        elif ev.q in wq.THING_QUESTIONS:
            arg = wq.resolve_thing(self.names, ev.thing)
            if arg is None:
                await self._ask_failed(ev, "unknown_thing")
                return
        if ev.q in ("ruleout", "missed"):
            spot = frame.to_map(ev.at or (0.0, 0.0))
            with self._tick_lock:  # between the running skill's ticks (final review I1)
                if ev.q == "ruleout":
                    wq.rule_out(self.book, self.world.memory, spot)
                else:
                    wq.missed(self.book, spot)
            await self._answer(ev, True)
            return
        now = self.perception.bridge_now_s()
        snap = wq.snapshot_of(self.world, now, time.monotonic() - self.perception.t0)
        value = await asyncio.to_thread(wq.answer, ev.q, arg, snap, wq.copy_book(self.book, self._tick_lock))
        await self._answer(ev, value)

    async def _on_start(self, ev: Start) -> None:
        if self.teacher is not None and self.teacher.learning is not None:  # checked before the teach (7056)
            await self._send(self.link.failed(ev.id, "learning", ev.thing or ""))
            return
        if self._word is not None:  # one word at a time
            await self._send(self.link.failed(ev.id, "stale", ev.thing or ""))
            return
        call = skill_call(ev, self.book, self.names, self._place_spot)
        if not isinstance(call, str) and call.skill in GAME_SKILLS and not self.stream.on:
            call = "stale"  # a game word only inside the bridge's game mode (G3 final review M6)
        if isinstance(call, str):  # before any frame: the lease's first v 0 would be one
            await self._send(self.link.failed(ev.id, call, ev.thing or ""))
            return
        if call.skill in NEEDS_DEPTH and self.world.map_run.depth is None:  # as cq-drive's refusal (§188)
            print(
                f"word {ev.id} {call.skill} refused: it needs the depth model (the map has only the sensor)"
            )
            await self._send(self.link.failed(ev.id, "stale", ev.thing or ""))
            return
        driver = LeaseDriver(self.link, ev.id)
        keep = asyncio.Event()
        w = _Word(ev.id, driver, keep, asyncio.create_task(driver.run(keep)))  # the first frame at once
        w.task = asyncio.create_task(self._run_word(w, call, ev.thing or ""))
        if self.publisher is not None:
            self.publisher.word(call.skill, call.word, ev.id)
            area_m, centre = call.area_m, call.centre
            self.publisher.area = (
                (centre[0], centre[1], area_m) if area_m is not None and centre is not None else None
            )
        self._word, self.state = w, "driving"

    def _place_spot(self, name: str) -> tuple[float, float] | None:
        """GOTO's place: the name's GO THERE spot on the map now (LLD §23.3), None for a name it hasn't."""
        clean = name_check(name)
        place = next((p for p in self.places.all() if p.name == clean), None)
        if place is None:
            return None
        run = self.world.map_run
        pose = run.p.pose()
        return self.places.go_spot(run.snapshot(0 if pose is None else pose.t_us, False), place, pose)

    async def _on_end(self, ev: End) -> None:
        if self._word is not None and self._word.id == ev.id:  # an old id is not this word's
            await self._drop_word(ev.why)

    async def _drop_word(self, why: str) -> None:
        """The word ends without an answer: the lease ended (`why`: the bridge's reason, "lost", "stop" for
        Ctrl-C) - nothing more goes out, not a frame, not the finish's stop; the bridge stops the tank."""
        w = self._word
        if w is None:
            return
        w.silent, w.why = True, why
        w.driver.end(why)
        if w.task is not None:
            w.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await w.task

    # ---- one word
    async def _run_word(self, w: _Word, call: SkillCall, thing: str) -> None:
        ended: str | None = None
        value: bool | None = None
        try:
            result, ended, value = await self._drive_word(w, call)
        except Exception as e:  # a skill that breaks answers stale (7064) instead of going quiet
            print(f"word {w.id} {call.skill} failed: {type(e).__name__}: {e}")
            result = Result.FAILED
        finally:
            if w.why == "caught":  # the bridge caught the person: not an error, the program goes on
                self.last_result = Result.CAUGHT
            if self._word is w:
                self._word = None
            if self.state == "driving":
                self.state = "idle"
            if w.silent and not self._closing:  # ended or lost: the home still keeps what the word learned
                self._save_home_after(call)
        if w.why != "caught":
            self.last_result = result
        reason = wire_reason(result)
        if self.publisher is not None and w.silent:  # ended by the bridge or lost: back to ready
            self.publisher.word(None, None, None)
        elif self.publisher is not None:
            self.publisher.ended(reason or "done")
        if w.silent:
            return
        if reason is None:
            await self._send(self.link.done(w.id, ended, value))
        else:
            await self._send(self.link.failed(w.id, reason, thing))
        self._save_home_after(call)

    def _save_home_after(self, call: SkillCall) -> None:
        """After an old word, always; after a move at most every HOME_SAVE_S (a new run and the session's end
        save what the moves since learned)."""
        now = time.monotonic()
        if call.skill in MOVES and now - self._home_saved_s < HOME_SAVE_S:
            return
        if call.skill in MOVES:
            self._home_saved_s = now
        self._save_home_soon()

    def _first_pan(self, call: SkillCall) -> float:
        """A game word keeps the camera where it points (FACE may have panned it to the person, design-notes
        §236); the other words start from straight ahead. cam_set's pan: + = right."""
        left = self.world.map_run.camera_pan_left_deg() if call.skill in GAME_SKILLS else None
        return 0.0 if left is None else -left

    async def _drive_word(self, w: _Word, call: SkillCall) -> tuple[Result, str | None, bool | None]:
        """The word's result, and a move's end word and value (LLD §29.5)."""
        seed = random.randrange(1 << 31)
        log = self._log(w.id, call, seed)
        looking = self.book.look_for  # an old find seeks its own thing, then the run's again (LLD §29.3)
        thing = sought(call)
        try:
            if thing is not None:
                self.book.look_for = thing
            self.world.start_word()  # the skill writes the run's memory now (one writer)
            skill = self.skills(call, self.world, seed)
            await w.driver.cam(self._first_pan(call), self.world.lim.drive_tilt_deg)
            views = [v for v in (self.view, self.publisher) if v is not None]
            runner = SkillRunner(
                self.world,
                _OnePuller(self.perception, self._lock),
                w.driver,
                log,
                view=TickFan(views) if views else None,
                tick_lock=self._tick_lock,
            )
            result, detail = await runner.run(skill)
            if detail:
                print(f"word {w.id} {call.skill}: {result} - {detail}")
            last = runner.last if result == Result.DONE else None
            if isinstance(skill, CheckMove) and skill.found is not None and call.word is not None:
                remember_found(self.world.memory, call.word, skill.found, time.time(), self.world.run_id)
            return result, None if last is None else last.ended, None if last is None else last.value
        finally:
            self.world.word_running = False
            if thing is not None:
                self.book.look_for = looking
            w.keep.set()
            with contextlib.suppress(asyncio.CancelledError):
                await w.keep_task
            if log is not None:
                log.close()

    def _log(self, id: int, call: SkillCall, seed: int) -> DecisionLog | None:
        if self.record is None:
            return None
        self._seq += 1  # the session's own number first: a restarted bridge reuses skill ids
        w = self.world
        folder = self.record / f"word-{self._seq}-{id}"
        return word_log(folder, call, seed, w.lim, w.cfg.cost, w.memory, book_for(call, w))

    # ---- between words
    async def _pump(self, stop: asyncio.Event) -> None:
        """Pictures into the World between words (a word's runner pulls its own)."""
        while not stop.is_set():
            if self._word is not None:
                await asyncio.sleep(TICK_S)
                continue
            try:
                async with self._lock:
                    await self.perception.next_picture(TICK_S)
            except Exception as e:  # a picture that fails is skipped; the next one may not
                print(f"picture failed: {type(e).__name__}: {e}")
                await asyncio.sleep(TICK_S)

    def _game_person(self) -> dict[str, Any] | None:
        """The person as the bridge gets it, while its game mode is on (the GAMES card's distance)."""
        now = self.perception.bridge_now_s()
        if not self.stream.on or now is None:
            return None
        return person_message(self.world.person, round(now * 1e6), self.world.pose_at())

    async def _send_person(self, msg: dict[str, Any]) -> None:
        await self._send(self.link.person(msg))

    async def _send(self, msg: Awaitable[None]) -> None:
        """An answer to the bridge; a link that went down meanwhile is the events' Lost to handle."""
        with contextlib.suppress(ConnectionError):
            await msg

    # ---- the home
    def _home_store(self) -> HomeStore:
        if self.store is None:
            from conqueror_ai.app.drive import HOMES

            self.store = HomeStore(HOMES)
        return self.store

    def _load_home(self) -> None:
        if self.home is None:
            return
        from conqueror_ai.app.drive import start_home

        room, memory, self._earlier, message = start_home(self._home_store(), self.home, self.world.cfg.map)
        print(message)
        if room is not None:
            self.world.map_run.room = room
        if memory is not None:
            self.world.memory = memory
        if self._earlier is not None:
            self.places = Places(self._earlier.places)

    def _home_now(self) -> Home | None:
        """What a save now would write (a copy: the map and memory may change while it is written)."""
        if self.home is None or not self._connected_once:  # a session that never connected learned nothing
            return None
        w = self.world
        return Home.from_run(w.map_run.room, w.memory, self._earlier, w.run_id, self.places.all())

    def _save_home_soon(self) -> None:
        """Save in a worker thread (review 2026-12-14 E-E3: compress + fsync took 7-35 ms on the event loop,
        in the `skill_run` handler just before the first word's lease frames). One write at a time; a newer
        home waiting replaces an older one, so the file ends as the newest. The live memory is pruned as the
        saved copy is, between the skill's ticks (review E-E9), with or without a home."""
        memory = self.world.memory
        with self._tick_lock:
            memory.keep_only(memory.kept(None, KEEP_PER_WORD))
        home = self._home_now()
        if home is None:
            return
        self._home_next = home
        if self._home_task is None or self._home_task.done():
            self._home_task = asyncio.get_running_loop().create_task(self._home_writer())

    async def _home_writer(self) -> None:
        while (home := self._home_next) is not None:
            self._home_next = None
            print(await asyncio.to_thread(self._write_home, self._home_store(), home))

    def _write_home(self, store: HomeStore, home: Home) -> str:
        assert self.home is not None
        try:
            store.save(self.home, home)
        except OSError as e:
            return f"home '{self.home}' not saved ({e})"
        return f"home '{self.home}' saved"

    def _save_home(self) -> None:
        """The session's last save, here and now (the helper is stopping)."""
        if self.home is None or not self._connected_once:
            return
        from conqueror_ai.app.drive import end_home

        w = self.world
        print(
            end_home(
                self._home_store(),
                self.home,
                self._earlier,
                w.map_run.room,
                w.memory,
                w.run_id,
                self.places.all(),
            )
        )

    def _room_world(self) -> RoomWorld:
        """What the ROOM tab reads (LLD §23.4): the map now, the floor seen before, the remembered things, the
        words the things list knows."""
        run = self.world.map_run
        return RoomWorld(
            run.snapshot(0, False),
            run.room.seen_before,
            self.world.memory.of_kind(lambda _: True),
            {str(r["word"]) for r in self.names.page_list()},
        )


def _said_if_failed(task: asyncio.Task[None]) -> None:
    """The /ai pages' feed server ended with an error (port 8770 taken: another cq-drive serve) - said at once
    (final review M6); the words still work, only the /ai page has no AI feed."""
    if not task.cancelled() and task.exception() is not None:
        print(f"the AI feed for the /ai page could not start: {task.exception()} (try --page-port)")


def main(argv: list[str]) -> None:
    """`cq-drive serve [--home NAME] [--record DIR] [--view] [--host H]`."""
    from conqueror_ai.app.objects import DEFAULT_HOST

    ap = argparse.ArgumentParser(
        prog="cq-drive serve", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--record", type=Path, metavar="DIR", help="record pictures, telemetry and decisions")
    ap.add_argument("--view", action="store_true", help="show what the engine thinks in the Rerun viewer")
    ap.add_argument(
        "--home",
        nargs="?",
        const="home",
        metavar="NAME",
        help="start from the home mark: load and save its map",
    )
    ap.add_argument(
        "--no-depth", action="store_true", help="leave the depth model out (the servo's tilt only)"
    )
    ap.add_argument(
        "--page-port",
        type=int,
        default=PAGE_PORT,
        metavar="N",
        help=f"serve the /ai pages' AI feed on this port (default {PAGE_PORT}; 0: off)",
    )
    a = ap.parse_args(argv)
    rec = None
    try:
        app, rec = _build(a.host, a.home, a.record, not a.no_depth, a.view, a.page_port)
        asyncio.run(app.run(asyncio.Event()))
    except KeyboardInterrupt:
        print("\nstopped (Ctrl-C)")
    except SkillBusy as e:
        raise SystemExit(f"another skill server is connected to the tank ({e})") from None
    except ThingsRefused as e:
        raise SystemExit(f"the tank refused the things list ({e})") from None
    except (FileNotFoundError, ValueError) as err:  # a HomeError, a bad config: said plainly
        raise SystemExit(str(err)) from None
    finally:
        if rec is not None:
            rec.close()


def _build(
    host: str, home: str | None, record: Path | None, use_depth: bool, view: bool, page_port: int
) -> tuple[ServeApp, SessionRecorder | None]:
    from conqueror_ai.adapters import calibration_store
    from conqueror_ai.adapters.bridge_ws import BridgeLink
    from conqueror_ai.adapters.detector_config import load_ball_names, load_balls
    from conqueror_ai.adapters.drive_config import load_drive
    from conqueror_ai.adapters.map_config import load_map_config
    from conqueror_ai.adapters.mjpeg_source import MjpegSource
    from conqueror_ai.adapters.session import SessionRecorder
    from conqueror_ai.app.drive import DRIVE, live_view
    from conqueror_ai.app.objects import (
        BALLS,
        CALIBRATION,
        DEPTH_MODEL,
        MAP_CONFIG,
        MODEL,
        TAUGHT,
        VGA,
        detector_words,
        detectors,
        load_depth,
    )
    from conqueror_ai.app.perception import Perception
    from conqueror_ai.app.seeing_pass import PASS_FILE

    model, vocab = detector_words()  # the taught words too, when their model is made (§22.4)
    names = Names(vocab, load_ball_names(BALLS))
    cal = calibration_store.load(CALIBRATION, VGA)
    det, floor = detectors(model, vocab, BALLS)
    sizes = {f"ball:{b.name}": b.size_cm for b in load_balls(BALLS) if b.size_cm is not None}
    lim, _ = load_drive(DRIVE)
    depth = load_depth(DEPTH_MODEL) if use_depth else None
    world = World(cal, load_map_config(MAP_CONFIG), depth, floor, sizes, lim, None)
    rec = None
    if record is not None:
        when = datetime.datetime.now().isoformat(timespec="seconds")
        rec = SessionRecorder(record, {"host": host, "what": "cq-drive serve", "date": when})
    feed = make_feed(page_port, names.page_list)  # the /ai pages (§22); 0: off
    on_frame = feed[1].on_frame if feed is not None else None
    perception = Perception(BridgeLink(host), MjpegSource(host), world, det, depth, rec, on_frame)
    tick_view = None
    if view:
        try:
            tick_view = live_view()
        except Exception as e:  # a viewer that won't start never stops the session
            print(f"the viewer did not start ({e}); serving without it")
    link = SkillLink(f"ws://{host}/ws", names.wire(), page_port=page_port or None)
    seeing = SeeingPass(PASS_FILE, MODEL.name, cal.date)  # games only after the seeing test (§28.6)
    app = ServeApp(link, perception, world, names, home, record, view=tick_view, feed=feed, seeing=seeing)
    app.ball_names = load_ball_names(BALLS)
    app.make_detector = lambda m, v: detectors(m, v, BALLS)

    async def installed() -> None:  # the new model is in taught/: the same choice as at start (§22.4)
        m, v = detector_words()
        await app.apply_words(v, m)

    app.teacher = Teacher(TaughtWords(TAUGHT), run_export, learning=app.on_learning, installed=installed)
    return app, rec
