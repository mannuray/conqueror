"""`cq-drive serve --sim ROOM` (AI engine LLD §31.4, Plan S1): the real engine against a simulated room, for
the laptop Logo runner. One seam: a SimPerception steps the SimWorld every 0.1 s and feeds the real World
below the detector; a SimLink hands every drive and camera command to the SimWorld as well as to the
runner. Loopback only: a simulated world must never answer a real bridge."""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from websockets.exceptions import InvalidURI
from websockets.uri import parse_uri

from conqueror_ai.adapters.clock import now_s
from conqueror_ai.adapters.runner_pipe import PipeSocket, RunnerPipe
from conqueror_ai.adapters.skill_link import End, LinkSocket, SimCam, SkillEvent, SkillLink, Start
from conqueror_ai.app.asker import quietly
from conqueror_ai.app.perception import task_failure
from conqueror_ai.app.picture_board import PictureBoard
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.app.serve import ServeApp
from conqueror_ai.app.sim_result import SimResult, SlowTicks
from conqueror_ai.app.tick_gate import TickGate
from conqueror_ai.app.virtual_loop import StepSelector, run_virtual
from conqueror_ai.app.word_questions import answer, snapshot_of
from conqueror_ai.app.world import GatedPicture, PersonSight, World, taken_at
from conqueror_ai.domain.camera import CameraModel
from conqueror_ai.domain.drive.curves import STOP, Command
from conqueror_ai.domain.sim_world import ROOMS, SimPicture, SimWorld, load_room
from conqueror_ai.domain.types import Pose
from conqueror_ai.domain.vocabulary import Vocabulary

TICK_S = 0.1  # one sim tick: a picture and a telemetry line
LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


def sim_host_ok(host: str) -> bool:
    """`--sim` runs only on this laptop: 127.0.0.1, localhost or ::1, with any port. Judged on the URL the
    link dials (`ws://HOST/ws`, parsed as websockets parses it), so `127.0.0.1:80@tank.lan` is refused (final
    review I1); anything beyond a host and a port (user info, a path, a fragment) is refused too."""
    if host.count(":") > 1 and not host.startswith("["):
        host = f"[{host}]"  # a bare IPv6 address
    try:
        uri = parse_uri(f"ws://{host}/ws")
    except InvalidURI:
        return False
    return uri.user_info is None and uri.resource_name == "/ws" and uri.host.strip("[]") in LOOPBACK


def room_path(room: str) -> Path:
    """A name in ai-engine/sim/rooms/, or a path."""
    p = Path(room)
    return p if p.suffix in (".yaml", ".yml") or p.exists() else ROOMS / f"{room}.yaml"


class SimClock:
    """The sim's one clock: seconds since it started (real time, design-notes §279.3)."""

    def __init__(self) -> None:
        self.t0 = now_s()

    def __call__(self) -> float:
        return now_s() - self.t0


def write_result(folder: Path, row: dict[str, Any]) -> None:
    """One word's sim line, kept in folder/sim_result.json (a list) beside the recording."""
    f = folder / "sim_result.json"
    rows: list[dict[str, Any]] = json.loads(f.read_text()) if f.exists() else []
    rows.append(row)
    folder.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(rows, indent=1))


class SimLink(SkillLink):
    """The skill link to the laptop runner: every drive and camera command also reaches the SimWorld; a
    word's end (done, failed, or the bridge's skill_end) stops the simulated tank, as the bridge does."""

    def __init__(
        self,
        url: str,
        things: Sequence[dict[str, object]],
        sim: SimWorld,
        clock: Callable[[], float],
        on_end: Callable[[int, str, str], None],
    ) -> None:
        super().__init__(url, things)
        self.sim, self.clock, self.on_end = sim, clock, on_end
        self.skills: dict[int, str] = {}

    async def drive(self, id: int, cmd: Command) -> None:
        self.sim.set_cmd(cmd, self.clock())
        await super().drive(id, cmd)

    async def cam(self, pan_deg: float, tilt_deg: float) -> None:
        self.sim.set_cam(pan_deg, tilt_deg, self.clock())
        await super().cam(pan_deg, tilt_deg)

    async def done(self, id: int, ended: str | None = None, value: bool | None = None) -> None:
        self._end(id, ended or "done")
        await super().done(id, ended, value)

    async def failed(self, id: int, reason: str, thing: str) -> None:
        self._end(id, reason)
        await super().failed(id, reason, thing)

    def _end(self, id: int, result: str) -> None:
        self.sim.set_cmd(STOP, self.clock())
        self.on_end(id, self.skills.pop(id, "?"), result)

    async def sim_telem(self, t: dict[str, int]) -> None:
        """The runner's Uno telemetry (heading, sonar, position: bridge LLD R37.2)."""
        if self.connected:
            await self._send({"t": "sim_telem", **t})

    async def events(self) -> AsyncIterator[SkillEvent]:
        async for ev in super().events():
            if isinstance(ev, SimCam):  # a program's LOOK: the sim's camera, never the dispatch
                self.sim.set_cam(ev.pan, ev.tilt, self.clock())
                continue
            if isinstance(ev, Start):
                self.skills[ev.id] = ev.skill
            elif isinstance(ev, End):
                self.sim.set_cmd(STOP, self.clock())
                if ev.id in self.skills:  # the bridge ended it: its row says why (Plan K6, review S2)
                    self.on_end(ev.id, self.skills.pop(ev.id), f"ended:{ev.why}")
            yield ev


def sim_picture_in(world: World, pic: SimPicture) -> None:
    """A simulated picture into the World (AI engine LLD §31.4, §38.2): the sonar, the body's floor and the
    marks onto the map and the pose - the sim's own map writes, in this order - then the World's one
    gated-picture entry. No person in the sim: a used picture updates the estimate with no boxes."""
    x, y, th = pic.at
    pose = Pose(pic.t_us, x, y, th, 0.0, 0.0)
    run = world.map_run
    used = run.p.on_sim(pose, pic.kind, pic.sure, pic.unsure, pic.glimpses, -pic.pan_left_deg, pic.tilt_deg)
    run.pan_servo_deg = 90.0 + pic.pan_left_deg  # from_servo's inverse: right = 90 - servo
    if run.sonar.update(run.room, pose, pic.sonar_m, pic.t_us):
        run.echoes += 1
    lim = world.lim
    run.room.body_over(pose, lim.body_front_m, lim.body_rear_m, lim.body_half_w_m, pic.t_us)
    world.sonar_m = pic.sonar_m
    world.book.on_pose(pose)
    person = None
    if not isinstance(used, str):
        run.used += 1
        if pic.marks is not None:
            run.room.update_picture(pic.marks, pic.t_us, (x, y))
            run.marked += 1
        person = PersonSight([], used, taken_at(used))
    world.after_gate(GatedPicture(pic.t_us, used, pic.pan_left_deg, person, []))


class SimPerception:
    """A ServePerception: a picture every TICK_S from the SimWorld into the World, the runner's telemetry
    after it. next_picture as Perception's: the newest picture's camera when used, its kind when skipped,
    None when none came in time."""

    def __init__(self, sim: SimWorld, world: World, link: SimLink, clock: SimClock) -> None:
        self.sim, self.world, self.link, self.clock = sim, world, link, clock
        self.t0 = clock.t0
        self.tasks: list[asyncio.Task[None]] = []
        self._gate = TickGate()
        self.board = PictureBoard()  # as Perception's (Plan K2)

    def guard(self, gate: TickGate) -> None:
        self._gate = gate

    def listen(self, fn: Callable[[], None]) -> None:
        self.board.listen(fn)

    def _guarded(self) -> contextlib.AbstractAsyncContextManager[None]:
        return self._gate.between()  # as Perception: never block the event loop

    def start(self, stop: asyncio.Event) -> None:
        self.tasks = [asyncio.create_task(self._ticks(stop))]

    async def _ticks(self, stop: asyncio.Event) -> None:
        k = 0
        while not stop.is_set():
            k += 1
            await asyncio.sleep(max(0.0, k * TICK_S - self.clock()))
            now = self.clock()
            pic = self.sim.step(now)
            async with self._guarded():
                sim_picture_in(self.world, pic)
            self.board.went_in()
            cam = self.world.map_run.p.last_camera
            self.board.post(cam if pic.kind == "used" and cam is not None else pic.kind)
            await quietly(self.link.sim_telem(self.sim.telem()))

    def begin(self) -> None:
        self.board.begin()  # the sim posts no errors: nothing to drop

    async def next_picture(self, timeout_s: float) -> CameraModel | str | None:
        return await self.board.next_picture(timeout_s)

    def state(self, now: float) -> str | None:
        return "waiting" if self.board.done == 0 else None

    def failure(self) -> str | None:
        return task_failure(self.tasks)

    def bridge_now_s(self) -> float | None:
        return self.clock()

    async def close(self) -> None:
        for t in self.tasks:
            t.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*self.tasks, return_exceptions=True)


class NoTeach:
    """The sim's picture models for a teach (Plan K2): there is no detector - the sightings come from the
    room - so a taught word's model is never loaded; the names and floor words still change."""

    async def prepare(self, model: Path, vocab: Vocabulary) -> None:
        return None

    async def switch(self) -> None:
        return None

    async def discard(self) -> None:
        return None


@dataclass
class Sim:
    app: ServeApp
    world: SimWorld
    link: SimLink
    engine: World
    clock: SimClock
    result: SimResult
    record: Path | None = None


def _edges_left(world: World, clock: SimClock) -> int:
    """EXPLORE's score: the stretches of frontier not reached yet (the EDGES question), -1 without a run."""
    book: RunBook = world.book
    got = answer("edges", None, snapshot_of(world, None, clock()), book)
    return len(got) if isinstance(got, list) else -1


def build_sim(
    room: Path, start: int, thing: int | None, seed: int, host: str, record: Path | None, page_port: int
) -> Sim:
    """The engine on a SimWorld (no camera, no detector, no depth model, no BridgeLink): one ServeApp, from
    the EngineKit like the tank's (LLD §37) - its depth comes from the room (has_depth)."""
    from conqueror_ai.app.engine_kit import EngineKit
    from conqueror_ai.app.feed import make_feed

    kit = EngineKit.load()  # first: a bad config ends the sim before anything is built
    random.seed(seed)  # each word's seed comes from `random` (WordSession): the same seed, the same words
    spec = load_room(room)
    sim = SimWorld(spec, start, thing, seed)
    names = kit.names()
    world = kit.world(True)
    clock = SimClock()
    touched = {"n": 0, "visited": 0}
    result = SimResult()

    def on_end(id: int, skill: str, result_of: str) -> None:
        touches, visited = sim.touches - touched["n"], len(sim.visited) - touched["visited"]
        touched["n"], touched["visited"] = sim.touches, len(sim.visited)
        edges = _edges_left(world, clock)
        print(
            f"sim: word {id} {skill} result {result_of} touches {touches} visited {visited}",
            f"edges_left {edges}",
        )
        row: dict[str, object] = {
            "word": id,
            "skill": skill,
            "result": result_of,
            "touches": touches,
            "visited": visited,
            "edges_left": edges,
            "seconds": round(clock(), 1),
        }
        result.word(row)
        result.set_totals(sim.touches, len(sim.visited))
        if record is not None:
            write_result(record, row)
            result.write(record)

    link = SimLink(f"ws://{host}/ws", names.wire(), sim, clock, on_end)
    link.table = kit.table  # the words drive with drive.yaml's table, as on the tank (review F3)
    feed = make_feed(page_port, names.page_list) if page_port else None
    perception = SimPerception(sim, world, link, clock)
    app = ServeApp(link, perception, world, names, None, record, feed=feed, models=NoTeach())
    return Sim(app, sim, link, world, clock, result, record)


TOTALS_EVERY_S = (
    1.0  # the run's totals line this often (compare.py: a word the bridge ends prints no word line)
)


def totals_line(world: SimWorld) -> str:
    return f"sim: total touches {world.touches} visited {len(world.visited)}"


async def _with_totals(sim: Sim, stop: asyncio.Event | None = None) -> None:
    async def totals() -> None:
        while True:
            await asyncio.sleep(TOTALS_EVERY_S)
            print(totals_line(sim.world), flush=True)
            sim.result.set_totals(sim.world.touches, len(sim.world.visited))
            if sim.record is not None:
                sim.result.write(sim.record)

    task = asyncio.create_task(totals())
    try:
        await sim.app.run(stop or asyncio.Event())
    finally:
        task.cancel()


END_GRACE_S = 0.5  # after the runner's end: the engine reads its last frames (a skill_end's why), then stops


@dataclass(frozen=True)
class VirtualCase:
    """One sim run in virtual time (`--clock virtual`, AI engine LLD §42)."""

    room: str
    start: int
    thing: int | None
    seed: int
    record: Path | None
    program: Path
    library: str = "off"


def run_sim_virtual(case: VirtualCase) -> None:
    """The engine starts the laptop runner itself (step mode) and owns the time: the run is the same whatever
    else the laptop does. A stale or stuck runner raises RunnerError after the results are written."""
    pipe = RunnerPipe.for_program(case.program, case.library)
    pipe.start()
    print(f"sim: runner pid {pipe.pid}", flush=True)
    slow = SlowTicks()
    try:
        run_virtual(lambda sel: _virtual_main(sel, pipe, case, slow), pipe, on_job=slow.add)
    finally:
        pipe.close()


async def _virtual_main(sel: StepSelector, pipe: RunnerPipe, case: VirtualCase, slow: SlowTicks) -> None:
    sim = build_sim(room_path(case.room), case.start, case.thing, case.seed, "virtual", case.record, 0)
    sock = PipeSocket(pipe)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def ended() -> None:  # the runner's end line, or a stuck runner
        sock.end()
        loop.call_later(END_GRACE_S, stop.set)

    async def connector() -> LinkSocket:
        if pipe.ended is not None or not sel.stepping():
            raise ConnectionError("the laptop runner has ended")
        pipe.open()
        return sock

    sel.on_frames, sel.on_end = sock.deliver, ended
    sim.link.connector = connector
    print(
        f"sim: room {sim.world.spec.name} start {case.start} thing {case.thing} seed {case.seed} virtual time"
    )
    await _with_totals(sim, stop)
    _finish(sim, pipe.ended, sel.error, slow)


def _finish(sim: Sim, end: dict[str, object] | None, error: BaseException | None, slow: SlowTicks) -> None:
    """The run's last results: a word the run's end cut off gets its row, then the end and the totals."""
    for id, skill in list(sim.link.skills.items()):
        sim.link.on_end(id, skill, "ended:run_end")
    sim.link.skills.clear()
    sim.result.end = end if end is not None else {"error": str(error) if error is not None else "no end line"}
    sim.result.set_totals(sim.world.touches, len(sim.world.visited))
    sim.result.slow_ticks = slow.summary()
    if sim.record is not None:
        sim.result.write(sim.record)


def run_sim(
    room: str, start: int, thing: int | None, seed: int, host: str, record: Path | None, port: int
) -> None:
    sim = build_sim(room_path(room), start, thing, seed, host, record, port)
    print(f"sim: room {sim.world.spec.name} start {start} thing {thing} seed {seed} on {host}")
    asyncio.run(_with_totals(sim))
