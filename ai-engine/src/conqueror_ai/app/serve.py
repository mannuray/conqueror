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
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast

from conqueror_ai.adapters.clock import now_s
from conqueror_ai.adapters.feed_server import FeedServer
from conqueror_ai.adapters.home_store import HomeStore
from conqueror_ai.adapters.skill_link import (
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
from conqueror_ai.app.asker import Asker, Notes, quietly
from conqueror_ai.app.feed import FeedPublisher, make_feed
from conqueror_ai.app.game_serve import PersonStream, person_message
from conqueror_ai.app.home import HomeKeeper
from conqueror_ai.app.page_hub import Detecting, FloorOf, PageHub
from conqueror_ai.app.paths import DEFAULT_HOST, TALK_CONFIG
from conqueror_ai.app.room_feed import RoomWorld
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.app.runner import Clock, Pictures, TickView
from conqueror_ai.app.seeing_pass import SeeingPass
from conqueror_ai.app.talk import Reply as TalkReply
from conqueror_ai.app.talk import Talk
from conqueror_ai.app.teach import Teacher, run_export
from conqueror_ai.app.tick_gate import TickGate
from conqueror_ai.app.word_session import Gates, WordSession
from conqueror_ai.app.words import SkillMaker, make_word_skill
from conqueror_ai.app.world import World
from conqueror_ai.domain.drive.skill import Result
from conqueror_ai.domain.names import Names
from conqueror_ai.domain.places import Places, name_check
from conqueror_ai.domain.types import Pose
from conqueror_ai.domain.vocabulary import Vocabulary

if TYPE_CHECKING:
    from conqueror_ai.adapters.session import SessionRecorder
    from conqueror_ai.app.engine_kit import EngineKit
    from conqueror_ai.app.models import Models
    from conqueror_ai.domain.camera import CameraModel

PAGE_PORT = 8770  # the /ai pages' AI feed (AI engine LLD §22.1)
RECONNECT_S = 2.0  # the skill link is tried again this often after it was lost


class ServePerception(Pictures, Clock, Protocol):
    """Perception as the session uses it (tests hand in a fake): the runner's pictures, the clocks, and its
    own life (Plan K2: a teach goes to the Models, not through here)."""

    async def next_picture(self, timeout_s: float) -> CameraModel | str | None: ...

    def start(self, stop: asyncio.Event) -> None: ...

    async def close(self) -> None: ...

    def listen(self, fn: Callable[[], None]) -> None: ...

    def guard(self, gate: TickGate) -> None: ...


class ServeApp:
    """The skill server's connection loop and dispatch (LLD §21.6). Its jobs are its parts (review
    2026-12-14 S-E3): `WordSession` one word under the lease, `Asker` the questions and run settings,
    `HomeKeeper` the home, `PageHub` the /ai pages and the word list; `PersonStream` the game's person."""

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
        models: Detecting,
    ) -> None:
        """home: the home's name (--home), in `store` (default: ai-engine/homes). record: each word's
        decisions in record/word-<id>/decisions.jsonl. skills: builds a word's skill (tests script one).
        feed: the /ai pages' AI feed and its publisher (§22; None: --page-port 0). seeing: the seeing test's
        pass (§28.6) - the hello's `people` (None: no games). models: a teach's
        detector (the picture models; the sim's does nothing)."""
        self.link, self.perception, self.world, self.home = link, perception, world, home
        self.seeing = seeing
        world.skill_clock = lambda: now_s() - perception.t0  # the skills' clock (visits, §31.2)
        if not world.run_id:  # the session is one run of the home
            world.run_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        self._connecting = True
        self._connected_once = False
        self._closing = False  # Ctrl-C / stop: run() saves the home once at the end
        # held while a word's skill ticks in its thread: the questions copy or change the run's memory
        # between ticks (final review I1), and Perception's loop puts each picture into the World between
        # them (review S-E6)
        gate = TickGate()
        perception.guard(gate)
        self.pages = PageHub(link, world, names, models, feed)
        self.homes = HomeKeeper(home, store, world, gate, lambda: self._connected_once)
        self.notes = Notes(record)
        self.stream = PersonStream(world, self._send_person, perception.bridge_now_s)
        perception.listen(self.stream.poke)  # a new picture: a new person estimate goes out at once
        self.asker = Asker(
            link, world, lambda: self.pages.names, perception, gate, self.notes, self.homes.save_soon
        )
        self.words = WordSession(
            link,
            world,
            lambda: self.pages.names,
            perception,  # its loop puts the pictures into the World; a word's runner waits for each
            self.homes,
            Gates(self.pages.learning, lambda: self.stream.on, lambda: self._closing),
            skills=skills,
            places=self._place_spot,
            gate=gate,
            publisher=self.pages.publisher,
            view=view,
            record=record,
        )

    # ---- what the tests and the composition root see
    @property
    def state(self) -> str:
        """connecting, idle, driving (LLD §21.6)."""
        if self._connecting:
            return "connecting"
        return "driving" if self.words.busy else "idle"

    @property
    def book(self) -> RunBook:
        """The run's memory (LLD §29.3), the World's."""
        return self.world.book

    @property
    def names(self) -> Names:
        return self.pages.names

    @property
    def places(self) -> Places:
        return self.homes.places

    @property
    def last_result(self) -> Result | None:
        return self.words.last_result

    @property
    def teacher(self) -> Teacher | None:
        return self.pages.teacher

    @teacher.setter
    def teacher(self, t: Teacher | None) -> None:
        self.pages.teacher = t

    @property
    def talk(self) -> Talk | None:
        return self.pages.talk

    @talk.setter
    def talk(self, t: Talk | None) -> None:
        self.pages.talk = t

    @property
    def floor_of(self) -> FloorOf | None:
        return self.pages.floor_of

    @floor_of.setter
    def floor_of(self, f: FloorOf | None) -> None:
        self.pages.floor_of = f

    async def on_learning(self, word: str | None) -> None:
        await self.pages.on_learning(word)

    async def apply_words(self, vocab: Vocabulary, model: Path) -> None:
        await self.pages.apply_words(vocab, model)

    # ---- the connection loop
    async def run(self, stop: asyncio.Event) -> None:
        """Until `stop` (or Ctrl-C: the task cancelled). SkillBusy when another skill server holds the bridge
        at the first connect; ThingsRefused when the bridge refuses the things list."""
        self.homes.load()
        pstop = asyncio.Event()
        self.perception.start(pstop)  # its picture loop: pictures into the World, between words too
        feed = self.pages.tasks(
            pstop, self._telemetry, self._room_world, self.places, self.home, lambda: self.words.busy
        )
        try:
            while not stop.is_set():
                if await self._connect():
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
            await self.homes.finish()
            pstop.set()
            for t in feed:
                t.cancel()
            await asyncio.gather(*feed, return_exceptions=True)
            await self.perception.close()
            await self.link.close()

    async def _connect(self) -> bool:
        """One try at the bridge; False to try again after RECONNECT_S."""
        self._connecting = True
        self.link.people = self.seeing is not None and self.seeing.passed()  # read at each connect
        if self.pages.publisher is not None:  # the GAMES card (design-notes §224)
            self.pages.publisher.set_games(self.link.people, self._game_person)
        try:
            await self.link.connect()
        except SkillBusy:
            if not self._connected_once:
                raise  # another cq-drive serve: a plain error
            print("skill link: the bridge still holds the old session - trying again")
            return False
        except (OSError, TimeoutError, ConnectionError) as e:  # the tank is off, or the WiFi
            print(f"skill link: {type(e).__name__} - trying again in {RECONNECT_S:.0f} s")
            return False
        if not self._connected_once:
            print("serving the tank's AI words (Ctrl-C ends)")
        self._connected_once = True
        self._connecting = False
        return True

    async def _session(self, stop: asyncio.Event) -> None:
        """One connection: the events, the questions beside them, the person stream."""
        self.stream.on = False  # a new link: no person until the bridge says game on (Review Focus 3)
        stopper = asyncio.create_task(stop.wait())
        streamer = asyncio.create_task(self.stream.run())
        asks: asyncio.Queue[Ask] = asyncio.Queue()
        asker = asyncio.create_task(self.asker.run(asks))
        reader = asyncio.create_task(self._events(asks))
        try:
            await asyncio.wait({reader, stopper}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self.stream.on = False
            for t in (reader, stopper, streamer, asker):
                t.cancel()
            await asyncio.gather(reader, stopper, streamer, asker, return_exceptions=True)
            self.notes.close()
            task = asyncio.current_task()
            if stop.is_set() or (task is not None and task.cancelling()):
                self._closing = True  # Ctrl-C or stop: run() saves the home once
            # the link is gone, or the session ends: stop sending, never resume the old lease
            await self.words.drop("stop" if self._closing else "lost")
            self._connecting = True

    async def _events(self, asks: asyncio.Queue[Ask]) -> None:
        """The dispatch: each bridge message to its part."""
        async for ev in self.link.events():
            if isinstance(ev, Run | Look | Area):
                self.asker.on_setting(ev)
            elif isinstance(ev, Ask):  # answered by the Asker's task: a slow one never holds up a start (M1)
                asks.put_nowait(ev)
            elif isinstance(ev, Start):
                await self.words.start(ev)
            elif isinstance(ev, End):
                await self.words.end(ev)
            elif isinstance(ev, Game):
                self.stream.on = ev.on
            else:  # Lost: the events end
                return

    def _place_spot(self, name: str) -> tuple[float, float] | None:
        """GOTO's place: the name's GO THERE spot on the map now (LLD §23.3), None for a name it hasn't."""
        clean = name_check(name)
        place = next((p for p in self.places.all() if p.name == clean), None)
        if place is None:
            return None
        pose = self.world.pose()
        snap = self.world.map_run.snapshot(0 if pose is None else pose.t_us, False)
        return self.places.go_spot(snap, place, pose)

    def _game_person(self) -> dict[str, Any] | None:
        """The person as the bridge gets it, while its game mode is on (the GAMES card's distance)."""
        now = self.perception.bridge_now_s()
        if not self.stream.on or now is None:
            return None
        return person_message(self.world.person, round(now * 1e6), self.world.pose_at())

    async def _send_person(self, msg: dict[str, Any]) -> None:
        await quietly(self.link.person(msg))

    def _telemetry(self) -> tuple[Pose | None, bool, str, float | None]:
        """What the pages' status needs from the tank (§22.3)."""
        state = self.perception.state(now_s()) or "ok"
        return self.world.pose(), False, state, self.world.map_run.camera_pan_left_deg()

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


def main(argv: list[str]) -> None:
    """`cq-drive serve [--home NAME] [--record DIR] [--view] [--host H]`."""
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
        default=None,
        metavar="N",
        help=f"serve the /ai pages' AI feed on this port (default {PAGE_PORT}, with --sim 0; 0: off)",
    )
    ap.add_argument(
        "--sim", metavar="ROOM", help="a simulated room for the laptop Logo runner (loopback only)"
    )
    ap.add_argument("--sim-start", type=int, default=0, metavar="N", help="the room's start (-1: walled in)")
    ap.add_argument("--sim-thing", type=int, default=0, metavar="N", help="the thing's place (-1: outside)")
    ap.add_argument("--seed", type=int, default=0, help="the sim's dice and each word's seed")
    ap.add_argument(
        "--clock",
        choices=("real", "virtual"),
        default="real",
        help="with --sim: virtual - the engine starts the laptop runner itself and owns the time (LLD §42)",
    )
    ap.add_argument("--sim-program", type=Path, metavar="FILE", help="with --clock virtual: the Logo program")
    ap.add_argument("--sim-library", choices=("off", "on"), default="off", help="with --clock virtual")
    a = ap.parse_args(argv)
    if a.sim is not None:
        _sim(a)
        return
    recs: list[SessionRecorder] = []
    a.page_port = PAGE_PORT if a.page_port is None else a.page_port

    from conqueror_ai.app.engine_kit import EngineKit, KitError

    try:
        kit = EngineKit.load()  # the taught words too, when their model is made (§22.4)
    except KitError as err:  # a bad config: one line (a bug later keeps its traceback)
        raise SystemExit(str(err)) from None

    async def serve_live() -> None:
        from conqueror_ai.app import models as model_proc
        from conqueror_ai.app.paths import DEPTH_MODEL

        print("loading the picture models in their own process ...")
        depth = None if a.no_depth else DEPTH_MODEL
        models = await model_proc.start_models(kit.model, kit.vocab, kit.balls, depth)
        try:
            app, rec = _build(a.host, a.home, a.record, a.view, a.page_port, kit, models)
            recs.extend([rec] if rec is not None else [])
            await app.run(asyncio.Event())
        finally:
            await models.close()

    try:
        asyncio.run(serve_live())
    except KeyboardInterrupt:
        print("\nstopped (Ctrl-C)")
    except SkillBusy as e:
        raise SystemExit(f"another skill server is connected to the tank ({e})") from None
    except ThingsRefused as e:
        raise SystemExit(f"the tank refused the things list ({e})") from None
    except (FileNotFoundError, ValueError, RuntimeError) as err:  # a HomeError, no models
        raise SystemExit(str(err)) from None
    finally:
        for rec in recs:
            rec.close()


def _sim(a: argparse.Namespace) -> None:
    """--sim: the engine on a simulated room (AI engine LLD §31.4); never a real bridge, never a home."""
    from conqueror_ai.adapters.runner_pipe import RunnerError
    from conqueror_ai.app.engine_kit import KitError
    from conqueror_ai.app.sim_serve import VirtualCase, run_sim, run_sim_virtual, sim_host_ok
    from conqueror_ai.domain.sim_world import RoomError

    virtual = a.clock == "virtual"
    if virtual and a.sim_program is None:
        raise SystemExit("--clock virtual needs --sim-program FILE (the engine starts the runner itself)")
    if not virtual and not sim_host_ok(a.host):
        raise SystemExit("--sim needs a loopback host (127.0.0.1, localhost or ::1)")
    if a.home is not None:
        raise SystemExit("--home is refused with --sim (a sim must not write a home)")
    try:
        if virtual:
            case = VirtualCase(
                a.sim, a.sim_start, a.sim_thing, a.seed, a.record, a.sim_program, a.sim_library
            )
            run_sim_virtual(case)
        else:
            run_sim(a.sim, a.sim_start, a.sim_thing, a.seed, a.host, a.record, a.page_port or 0)
    except KeyboardInterrupt:
        print("\nstopped (Ctrl-C)")
    except (RoomError, KitError, RunnerError) as e:  # a bad room or config, a stale or stuck runner: one line
        raise SystemExit(str(e)) from None


def _build(
    host: str,
    home: str | None,
    record: Path | None,
    view: bool,
    page_port: int,
    kit: EngineKit,
    models: Models,
) -> tuple[ServeApp, SessionRecorder | None]:
    """The session round its picture models (started by the caller, in their own process - LLD §32), from
    what the EngineKit loaded (LLD §37)."""
    from conqueror_ai.adapters.bridge_ws import BridgeLink
    from conqueror_ai.adapters.mjpeg_source import MjpegSource
    from conqueror_ai.adapters.rerun_view import RerunView, SkillView
    from conqueror_ai.adapters.session import SessionRecorder
    from conqueror_ai.app import perception as perception_mod
    from conqueror_ai.app.engine_kit import detector_words, floor_classes
    from conqueror_ai.app.paths import MODEL, TAUGHT
    from conqueror_ai.app.seeing_pass import PASS_FILE

    names = kit.names()
    world = kit.world(models.has_depth)
    rec = None
    if record is not None:
        when = datetime.datetime.now().isoformat(timespec="seconds")
        rec = SessionRecorder(record, {"host": host, "what": "cq-drive serve", "date": when})
    feed = make_feed(page_port, names.page_list)  # the /ai pages (§22); 0: off
    on_frame = feed[1].on_frame if feed is not None else None
    perception = perception_mod.Perception(BridgeLink(host), MjpegSource(host), world, models, rec, on_frame)
    tick_view = None
    if view:
        try:
            tick_view = SkillView(RerunView(spawn=True))
        except Exception as e:  # a viewer that won't start never stops the session
            print(f"the viewer did not start ({e}); serving without it")
    link = SkillLink(f"ws://{host}/ws", names.wire(), page_port=page_port or None)
    link.table = kit.table  # the words drive with drive.yaml's table (review F3)
    seeing = SeeingPass(PASS_FILE, MODEL.name, kit.cal.date)  # games only after the seeing test (§28.6)
    app = ServeApp(
        link, perception, world, names, home, record, view=tick_view, feed=feed, seeing=seeing, models=models
    )
    app.pages.ball_names = kit.ball_names
    app.floor_of = lambda v: floor_classes(v, kit.balls)

    async def installed() -> None:  # the new model is in taught/: the same choice as at start (§22.4)
        m, v = detector_words()
        await app.apply_words(v, m)

    app.teacher = Teacher(TaughtWords(TAUGHT), run_export, learning=app.on_learning, installed=installed)
    if feed is not None:  # Talk to it (Spec 13): the /logo pages' asks on the same feed

        def things() -> list[str]:
            out: list[str] = []
            for row in app.pages.names.wire():
                out += [str(row["word"]), *(str(n) for n in cast("list[object]", row["names"]))]
            return out

        app.talk = make_talk(feed[0].reply, things, record)
    return app, rec


def make_talk(reply: TalkReply, things: Callable[[], list[str]], record: Path | None) -> Talk:
    """The program writer from config/talk.yaml (AI engine LLD §34.5): built with or without credentials -
    with none, every ask answers "no model set up"; asks recorded in record/talk.jsonl."""
    from conqueror_ai.adapters.claude_writer import ClaudeWriter, TalkConfig
    from conqueror_ai.app.talk_prompt import EXAMPLES, SPEC_DIR, LogoPrompt

    cfg = TalkConfig.load(TALK_CONFIG)
    writer = ClaudeWriter(cfg, LogoPrompt(SPEC_DIR, EXAMPLES, things))
    return Talk(writer, reply, history=cfg.history, log=None if record is None else record / "talk.jsonl")
