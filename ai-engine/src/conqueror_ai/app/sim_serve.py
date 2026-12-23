"""`cq-drive serve --sim ROOM` (AI engine LLD §31.4, Plan S1): the real engine against a simulated room, for
the laptop Logo runner. One seam: a SimPerception steps the SimWorld every 0.1 s and feeds the real World
below the detector; a SimLink hands every drive and camera command to the SimWorld as well as to the
runner. Loopback only: a simulated world must never answer a real bridge."""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
import threading
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from websockets.exceptions import InvalidURI
from websockets.uri import parse_uri

from conqueror_ai.adapters.skill_link import End, SimCam, SkillEvent, SkillLink, Start
from conqueror_ai.app.asker import quietly
from conqueror_ai.app.perception import GUARD_POLL_S, task_failure
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.app.serve import ServeApp
from conqueror_ai.app.word_questions import answer, snapshot_of
from conqueror_ai.app.world import World
from conqueror_ai.domain.camera import CameraModel, FloatArray
from conqueror_ai.domain.drive.curves import STOP, Command
from conqueror_ai.domain.names import Names
from conqueror_ai.domain.sim_world import ROOMS, SimWorld, load_room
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


def _no_depth(rgb: NDArray[np.uint8]) -> FloatArray:
    """A depth stand-in: FIND / EXPLORE need depth to start; the sim's marks come from the room."""
    raise AssertionError("the sim never reads depth from a picture")


class SimClock:
    """The sim's one clock: seconds since it started (real time, design-notes §279.3)."""

    def __init__(self) -> None:
        self.t0 = time.monotonic()

    def __call__(self) -> float:
        return time.monotonic() - self.t0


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
            yield ev


class SimPerception:
    """A ServePerception: a picture every TICK_S from the SimWorld into the World, the runner's telemetry
    after it. next_picture as Perception's: the newest picture's camera when used, its kind when skipped,
    None when none came in time."""

    def __init__(self, sim: SimWorld, world: World, link: SimLink, clock: SimClock) -> None:
        self.sim, self.world, self.link, self.clock = sim, world, link, clock
        self.t0 = clock.t0
        self.tasks: list[asyncio.Task[None]] = []
        self._lock: threading.Lock | None = None
        self._listeners: list[Callable[[], None]] = []
        self._done = 0
        self._read = 0
        self._newest: CameraModel | str | None = None
        self._new = asyncio.Event()

    def guard(self, lock: threading.Lock) -> None:
        self._lock = lock

    def listen(self, fn: Callable[[], None]) -> None:
        self._listeners.append(fn)

    @contextlib.asynccontextmanager
    async def _guarded(self) -> AsyncGenerator[None]:
        lock = self._lock
        if lock is None:
            yield
            return
        while not lock.acquire(blocking=False):  # as Perception: never block the event loop
            await asyncio.sleep(GUARD_POLL_S)
        try:
            yield
        finally:
            lock.release()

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
                self.world.on_sim(pic)
            for fn in self._listeners:
                fn()
            cam = self.world.map_run.p.last_camera
            self._newest = cam if pic.kind == "used" and cam is not None else pic.kind
            self._done += 1
            self._new.set()
            await quietly(self.link.sim_telem(self.sim.telem()))

    def begin(self) -> None:
        return None

    async def next_picture(self, timeout_s: float) -> CameraModel | str | None:
        if self._done == self._read:
            self._new.clear()
            try:
                await asyncio.wait_for(self._new.wait(), timeout_s)
            except TimeoutError:
                return None
        self._read = self._done
        return self._newest

    def state(self, now: float) -> str | None:
        return "waiting" if self._done == 0 else None

    def failure(self) -> str | None:
        return task_failure(self.tasks)

    def bridge_now_s(self) -> float | None:
        return self.clock()

    async def close(self) -> None:
        for t in self.tasks:
            t.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*self.tasks, return_exceptions=True)

    async def prepare(self, model: Path, vocab: Vocabulary) -> None:
        return None  # no detector in the sim: the sightings come from the room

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


def _edges_left(world: World, clock: SimClock) -> int:
    """EXPLORE's score: the stretches of frontier not reached yet (the EDGES question), -1 without a run."""
    book: RunBook = world.book
    got = answer("edges", None, snapshot_of(world, None, clock()), book)
    return len(got) if isinstance(got, list) else -1


def build_sim(
    room: Path, start: int, thing: int | None, seed: int, host: str, record: Path | None, page_port: int
) -> Sim:
    """The engine on a SimWorld (no camera, no detector, no depth model, no BridgeLink): one ServeApp."""
    from conqueror_ai.adapters import calibration_store
    from conqueror_ai.adapters.detector_config import load_ball_names
    from conqueror_ai.adapters.drive_config import load_drive
    from conqueror_ai.adapters.map_config import load_map_config
    from conqueror_ai.app.feed import make_feed
    from conqueror_ai.app.objects import detector_words
    from conqueror_ai.app.paths import BALLS, CALIBRATION, DRIVE, MAP_CONFIG, VGA

    random.seed(seed)  # each word's seed comes from `random` (WordSession): the same seed, the same words
    spec = load_room(room)
    sim = SimWorld(spec, start, thing, seed)
    _, vocab = detector_words()
    names = Names(vocab, load_ball_names(BALLS))
    lim, _ = load_drive(DRIVE)
    world = World(
        calibration_store.load(CALIBRATION, VGA),
        load_map_config(MAP_CONFIG),
        _no_depth,
        frozenset(),
        {},
        lim,
        None,
    )
    clock = SimClock()
    touched = {"n": 0, "visited": 0}

    def on_end(id: int, skill: str, result: str) -> None:
        touches, visited = sim.touches - touched["n"], len(sim.visited) - touched["visited"]
        touched["n"], touched["visited"] = sim.touches, len(sim.visited)
        edges = _edges_left(world, clock)
        print(
            f"sim: word {id} {skill} result {result} touches {touches} visited {visited} edges_left {edges}"
        )
        if record is not None:
            write_result(
                record,
                {
                    "word": id,
                    "skill": skill,
                    "result": result,
                    "touches": touches,
                    "visited": visited,
                    "edges_left": edges,
                    "seconds": round(clock(), 1),
                },
            )

    link = SimLink(f"ws://{host}/ws", names.wire(), sim, clock, on_end)
    feed = make_feed(page_port, names.page_list) if page_port else None
    perception = SimPerception(sim, world, link, clock)
    app = ServeApp(link, perception, world, names, None, record, feed=feed)
    return Sim(app, sim, link, world, clock)


TOTALS_EVERY_S = (
    1.0  # the run's totals line this often (compare.py: a word the bridge ends prints no word line)
)


def totals_line(world: SimWorld) -> str:
    return f"sim: total touches {world.touches} visited {len(world.visited)}"


async def _with_totals(sim: Sim) -> None:
    async def totals() -> None:
        while True:
            await asyncio.sleep(TOTALS_EVERY_S)
            print(totals_line(sim.world), flush=True)

    task = asyncio.create_task(totals())
    try:
        await sim.app.run(asyncio.Event())
    finally:
        task.cancel()


def run_sim(
    room: str, start: int, thing: int | None, seed: int, host: str, record: Path | None, port: int
) -> None:
    sim = build_sim(room_path(room), start, thing, seed, host, record, port)
    print(f"sim: room {sim.world.spec.name} start {start} thing {thing} seed {seed} on {host}")
    asyncio.run(_with_totals(sim))
