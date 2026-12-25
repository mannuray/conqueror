"""The home spot for a run or a session (AI engine LLD §20, Plan Z8): load its map and things at the start,
save what the run learned at the end. One place for cq-drive, cq-drive serve and cq-map (review 2026-12-14
S-E5: serve reached into the cq-drive tool for these)."""

from __future__ import annotations

import asyncio
import math
import threading
import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from conqueror_ai.adapters.home_store import HomeStore
from conqueror_ai.app import paths
from conqueror_ai.app.tick_gate import tick_gate
from conqueror_ai.domain.depth import MapSettings
from conqueror_ai.domain.home import KEEP_PER_WORD, Home
from conqueror_ai.domain.memory import ThingMemory
from conqueror_ai.domain.places import Place, Places
from conqueror_ai.domain.room_map import RoomMap

if TYPE_CHECKING:
    from conqueror_ai.app.world import World

HOME_SAVE_S = 10.0  # after a move the home is saved at most this often (a Logo search is many moves)


def home_store() -> HomeStore:
    """The homes folder (paths.HOMES, read when called: tests point it elsewhere)."""
    return HomeStore(paths.HOMES)


def start_home(
    store: HomeStore, name: str, settings: MapSettings
) -> tuple[RoomMap | None, ThingMemory | None, Home | None, str]:
    """The home's starting map and memory (LLD §20.2), the home itself, and what to say."""
    home = store.load(name, size_m=settings.size_m, cell_m=settings.cell_m)
    if home is None:
        return None, None, None, f"home '{name}': new - it is saved at the end of this run"
    room = home.room_for_run(settings)
    cells = int(((room.low > settings.blocked) | (room.high > settings.blocked)).sum())
    runs, things = len(home.runs), len(home.things)
    return (
        room,
        home.memory(),
        home,
        (
            f"home '{name}': {runs} run{'s' * (runs != 1)}, {cells} obstacle cell{'s' * (cells != 1)}, "
            f"{things} thing{'s' * (things != 1)} - "
            "put the tank on the home mark, facing the way it faced last time"
        ),
    )


def save_home(store: HomeStore, name: str, home: Home) -> str:
    """Write a home; a failed save is said, never raised (the result stays)."""
    try:
        store.save(name, home)
    except OSError as e:
        return f"home '{name}' not saved ({e})"
    return f"home '{name}' saved"


def end_home(
    store: HomeStore,
    name: str,
    earlier: Home | None,
    room: RoomMap,
    memory: ThingMemory,
    run_id: str,
    places: Sequence[Place] | None = None,
) -> str:
    """Save what this run leaves for the next. places: the names on the map (None: the earlier home's carried
    through, LLD §23.3)."""
    return save_home(store, name, Home.from_run(room, memory, earlier, run_id, places))


class HomeKeeper:
    """A skill-server session's home (LLD §20, §29.3; review 2026-12-14 S-E3: out of ServeApp): loaded at
    the start, saved after the words in a worker thread (review E-E3), once more at the end; the names on
    the map; the live memory pruned as the saved copy is (review E-E9)."""

    def __init__(
        self,
        home: str | None,
        store: HomeStore | None,
        world: World,
        tick_lock: threading.Lock,
        connected: Callable[[], bool],
    ) -> None:
        """home: its name (None: no --home). connected: the session ever reached the tank (one that never
        did learned nothing, so nothing is saved)."""
        self.home, self.world, self.tick_lock, self.connected = home, world, tick_lock, connected
        self._store = store
        self.places = Places()  # the names on the map (LLD §23.3); a home's come back in load()
        self._earlier: Home | None = None
        self._saved_s = -math.inf  # when a move last saved the home (HOME_SAVE_S)
        self._want = False  # a save asked for, not yet begun by the writer
        self._at_gate = False  # the writer waits for the skill's tick (not writing)
        self._task: asyncio.Task[None] | None = None  # the writer: one save at a time, off the loop

    def store(self) -> HomeStore:
        if self._store is None:
            self._store = home_store()
        return self._store

    def load(self) -> None:
        if self.home is None:
            return
        room, memory, self._earlier, message = start_home(self.store(), self.home, self.world.cfg.map)
        print(message)
        self.world.load_home(room, memory)
        if self._earlier is not None:
            self.places = Places(self._earlier.places)

    def _now(self) -> Home | None:
        """What a save now would write (a copy: the map and memory may change while it is written)."""
        if self.home is None or not self.connected():
            return None
        w = self.world
        return Home.from_run(w.map_run.room, w.memory, self._earlier, w.run_id, self.places.all())

    def after_word(self, move: bool) -> None:
        """After an old word, always; after a move at most every HOME_SAVE_S (a new run and the session's end
        save what the moves since learned)."""
        now = time.monotonic()
        if move and now - self._saved_s < HOME_SAVE_S:
            return
        if move:
            self._saved_s = now
        self.save_soon()

    def save_soon(self) -> None:
        """Save in a worker thread (compress + fsync took 7-35 ms on the event loop). One write at a time; a
        save asked while one is on is made after it, of the newest home, so the file ends as the newest. The
        live memory is pruned as the saved copy is, between the skill's ticks - waiting at the tick gate, so
        a slow or hung tick never freezes the loop (LLD §36) - with or without a home."""
        self._want = True
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._writer())

    async def _writer(self) -> None:
        while self._want:
            self._want = False
            self._at_gate = True
            try:
                async with tick_gate(self.tick_lock):
                    memory = self.world.memory
                    memory.keep_only(memory.kept(None, KEEP_PER_WORD))
            finally:
                self._at_gate = False
            home = self._now()
            if home is not None:
                assert self.home is not None
                print(await asyncio.to_thread(save_home, self.store(), self.home, home))

    async def finish(self) -> None:
        """The session's last save, after a write in flight (the helper is stopping). A second cancel while
        waiting for that write still saves, then goes on (review 2026-12-15; main's save was synchronous).
        A writer still waiting for the skill's tick is cancelled: a hung tick never holds up the end (§36)."""
        cancelled = False
        if self._task is not None and not self._task.done():
            self._want = False
            try:
                if self._at_gate:
                    self._task.cancel()
                    await asyncio.wait([self._task])
                else:
                    await asyncio.shield(self._task)
            except asyncio.CancelledError:
                cancelled = True
            except Exception as e:  # save_home says OSError; anything else is said here (review 2026-12-24)
                print(f"home: the save in flight failed: {e!r}")
        try:
            self._final()
        finally:
            if cancelled:
                raise asyncio.CancelledError

    def _final(self) -> None:
        if self.home is None or not self.connected():
            return
        w = self.world
        print(
            end_home(
                self.store(), self.home, self._earlier, w.map_run.room, w.memory, w.run_id, self.places.all()
            )
        )
