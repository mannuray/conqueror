"""The picture models in their own process (AI engine LLD §32, Spec 12): CoreML's `predict` holds the GIL for
its whole run, so in the engine's process it held up the event loop that sends the drive frames. Here a child
process (`spawn`) loads the detector and the depth model and serves one picture at a time.

The engine copies each decoded picture into a shared-memory slot and sends a small message over a pipe; the
child sends back the boxes in its reply and the depth model's raw 392 x 518 output in a second shared-memory
block; the engine resizes the depth to the picture's size (`cv2.resize` releases the GIL). The engine reads
the pipe with the event loop's `add_reader` - no thread blocked on it. The engine creates and unlinks the
blocks; the child only attaches.

A child that dies or takes over 2 s is a failed picture, and a new child starts (§32.5); after more than 3
restarts in 60 s the models are down for 60 s - every picture skipped, moves end `stale`."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import math
import multiprocessing as mp
import signal
import time
from collections import deque
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, replace
from multiprocessing import resource_tracker, shared_memory
from multiprocessing.connection import Connection
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import Any, cast

import cv2
import numpy as np
from numpy.typing import NDArray

from conqueror_ai.adapters.depth_coreml import SIZE
from conqueror_ai.domain.camera import CameraModel
from conqueror_ai.domain.model_types import ModelError, ModelOut, ModelsDown
from conqueror_ai.domain.objects import Detector
from conqueror_ai.domain.types import Detection
from conqueror_ai.domain.vocabulary import Vocabulary

PICTURE_LIMIT_S = 2.0  # a picture's reply (§32.5)
LOAD_LIMIT_S = 30.0  # a taught word's detector loading (§32.4)
START_LIMIT_S = 180.0  # a child's Ready: only catches a hung child (loading took ~70 s on a busy Mac)
RESTARTS = 3  # restarts allowed in RESTART_WINDOW_S; one more failure is down
RESTART_WINDOW_S = 60.0
DOWN_RETRY_S = 60.0  # down: a start is tried again after this
SAY_EVERY_S = 60.0  # down: said in the log at most this often

H, W = 480, 640  # the camera's pictures (VGA)
DEPTH_W, DEPTH_H = SIZE  # the depth model's own output
SLOTS = 2  # each way: a buffer is never rewritten while it is read (not pipelining, §32.3)

RawDepth = Callable[[NDArray[np.uint8]], NDArray[np.float32]]  # RGB -> inverse depth at DEPTH_H x DEPTH_W
Loaded = tuple[Detector | None, RawDepth | None]


@dataclass(frozen=True)
class ModelSpec:
    """What the child loads. factory: "module:function" taking the spec and giving the `Loaded` models (the
    tests hand in fakes; the real one is `app.objects.load_models`). A taught word's detector is the same
    factory with its model and vocabulary and no depth model."""

    model: Path | None  # None: no detector (cq-map)
    vocab: Vocabulary
    balls: Path
    depth_model: Path | None
    factory: str = "conqueror_ai.app.objects:load_models"


# ---- the messages over the pipe (pickled)


@dataclass(frozen=True)
class Ready:
    has_detector: bool
    has_depth: bool


@dataclass(frozen=True)
class Picture:
    id: int
    slot: int
    cam: CameraModel | None
    depth: bool


@dataclass(frozen=True)
class Result:
    id: int
    slot: int
    dets: list[Detection]
    has_inv: bool


@dataclass(frozen=True)
class Failed:
    id: int  # 0: the child's start
    msg: str


@dataclass(frozen=True)
class Prepare:
    id: int
    model: Path
    vocab: Vocabulary


@dataclass(frozen=True)
class Switch:
    id: int


@dataclass(frozen=True)
class Discard:
    id: int


@dataclass(frozen=True)
class Done:
    id: int


Reply = Result | Failed | Done


def _factory(path: str) -> Callable[[ModelSpec], Loaded]:
    module, name = path.split(":")
    return cast("Callable[[ModelSpec], Loaded]", getattr(importlib.import_module(module), name))


def _pictures(buf: Any) -> NDArray[np.uint8]:
    return np.ndarray((SLOTS, H, W, 3), dtype=np.uint8, buffer=buf)


def _depths(buf: Any) -> NDArray[np.float32]:
    return np.ndarray((SLOTS, DEPTH_H, DEPTH_W), dtype=np.float32, buffer=buf)


def _attach(name: str) -> shared_memory.SharedMemory:
    """The engine's block, not tracked here: Python 3.12 registers an attached block with the resource tracker
    the engine shares, which would unlink it when this child ends (the engine owns and unlinks it)."""
    register = resource_tracker.register
    resource_tracker.register = lambda *a, **k: None  # type: ignore[assignment]
    try:
        return shared_memory.SharedMemory(name=name)
    finally:
        resource_tracker.register = register


# ---- the child


class ModelServer:
    """The child's side: the models, the two blocks, one message at a time."""

    def __init__(
        self, conn: Connection, spec: ModelSpec, pics: NDArray[np.uint8], deps: NDArray[np.float32]
    ) -> None:
        self.conn, self.spec, self.pics, self.deps = conn, spec, pics, deps
        self.make = _factory(spec.factory)
        self.det: Detector | None = None
        self.next_det: Detector | None = None
        self.depth: RawDepth | None = None

    def serve(self) -> None:
        try:
            self.det, self.depth = self.make(self.spec)
        except Exception as e:  # a missing or broken model: the engine says it, as it did in-process
            self.conn.send(Failed(0, f"{type(e).__name__}: {e}"))
            return
        self.conn.send(Ready(self.det is not None, self.depth is not None))
        while True:
            try:
                msg = self.conn.recv()
            except (EOFError, OSError):  # the engine closed the pipe, or died
                return
            try:
                self.conn.send(self.answer(msg))
            except OSError:  # the engine gave up on this child (a timeout) and closed the pipe
                return

    def answer(self, msg: object) -> Reply:
        if isinstance(msg, Picture):
            try:
                rgb = self.pics[msg.slot]
                dets = [] if self.det is None else self.det.detect(rgb, msg.cam)
                has_inv = msg.depth and self.depth is not None
                if self.depth is not None and has_inv:
                    self.deps[msg.slot] = self.depth(rgb)
                return Result(msg.id, msg.slot, dets, has_inv)
            except Exception as e:  # a model that raised: the picture failed, the child stays
                return Failed(msg.id, f"{type(e).__name__}: {e}")
        if isinstance(msg, Prepare):
            try:
                self.next_det = self.make(
                    replace(self.spec, model=msg.model, vocab=msg.vocab, depth_model=None)
                )[0]
            except Exception as e:  # vocab.check_model's error and the like: the teach fails, nothing changed
                return Failed(msg.id, str(e))
            return Done(msg.id)
        if isinstance(msg, Switch):
            if self.next_det is not None:
                self.det, self.next_det = self.next_det, None
            return Done(msg.id)
        if isinstance(msg, Discard):
            self.next_det = None
            return Done(msg.id)
        return Failed(getattr(msg, "id", -1), f"unknown message {type(msg).__name__}")


def serve_models(conn: Connection, spec: ModelSpec, pictures: str, depths: str) -> None:
    """The child's entry point."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl-C is the engine's: it closes the child
    pics_block, deps_block = _attach(pictures), _attach(depths)
    try:
        ModelServer(conn, spec, _pictures(pics_block.buf), _depths(deps_block.buf)).serve()
    finally:
        with contextlib.suppress(BufferError):
            pics_block.close()
            deps_block.close()


# ---- the engine's side


class ModelClient:
    """The `Models` port over a child process (LLD §32.2). States: starting, ready, loading, restarting, down,
    closed; in every state but ready a picture is skipped at once."""

    def __init__(self, spec: ModelSpec) -> None:
        self.spec = spec
        self.state = "starting"
        self.has_detector = False
        self.has_depth = False
        self._ctx = mp.get_context("spawn")
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pics_block: shared_memory.SharedMemory | None = None
        self._deps_block: shared_memory.SharedMemory | None = None
        self._pics: NDArray[np.uint8] | None = None
        self._deps: NDArray[np.float32] | None = None
        self._proc: BaseProcess | None = None
        self._conn: Connection | None = None
        self._ready: asyncio.Future[Ready | Failed] | None = None
        self._waiting: tuple[int, asyncio.Future[Reply]] | None = None
        self._next_id = 0
        self._slot = 0
        self._prepared: tuple[Path, Vocabulary, int] | None = None  # model, vocab, the child that loaded it
        self._turn = asyncio.Lock()  # one request in the pipe; a teach waits for the picture in flight
        self._teaching = 0  # teach requests waiting for their turn: pictures are skipped meanwhile
        self._child = 0  # counts the children started
        self._failures: deque[float] = deque()
        self._restart_task: asyncio.Task[None] | None = None
        self._said_s = -math.inf
        self._closed = False

    @property
    def pid(self) -> int:
        assert self._proc is not None and self._proc.pid is not None
        return self._proc.pid

    @property
    def block_names(self) -> tuple[str, str]:
        assert self._pics_block is not None and self._deps_block is not None
        return self._pics_block.name, self._deps_block.name

    async def start(self) -> None:
        """The shared memory and the first child; returns once it said Ready. RuntimeError: it could not load
        its models (the message says why) or said nothing in START_LIMIT_S."""
        self._loop = asyncio.get_running_loop()
        self._pics_block = shared_memory.SharedMemory(create=True, size=SLOTS * H * W * 3)
        self._deps_block = shared_memory.SharedMemory(create=True, size=SLOTS * DEPTH_H * DEPTH_W * 4)
        self._pics, self._deps = _pictures(self._pics_block.buf), _depths(self._deps_block.buf)
        try:
            await self._spawn()
        except BaseException:
            await self.close()
            raise

    # ---- the Models port

    async def run(self, rgb: NDArray[np.uint8], cam: CameraModel | None, depth: bool) -> ModelOut:
        if self.state != "ready":
            if self.state == "down":
                self._say_down()
            raise ModelsDown(self.state, failed=False)
        if rgb.shape != (H, W, 3) or rgb.dtype != np.uint8:
            raise ModelsDown("size", failed=False)
        if self._turn.locked() or self._teaching:  # one picture in flight (§32.3), a teach goes next
            raise ModelsDown("busy", failed=False)
        assert self._pics is not None and self._deps is not None
        async with self._turn:
            slot, self._slot = self._slot, 1 - self._slot
            np.copyto(self._pics[slot], rgb)
            want = depth and self.has_depth
            reply = await self._ask(lambda i: Picture(i, slot, cam, want), PICTURE_LIMIT_S)
        if isinstance(reply, Failed):
            raise ModelsDown(f"failed: {reply.msg}", failed=True)
        if not isinstance(reply, Result):
            raise ModelsDown("unexpected reply", failed=True)
        inv = None
        if reply.has_inv:
            raw = cast(
                "NDArray[np.float32]",
                cv2.resize(self._deps[reply.slot], (W, H), interpolation=cv2.INTER_LINEAR),
            )
            inv = raw.astype(np.float64)
        return ModelOut(reply.dets, inv)

    async def prepare(self, model: Path, vocab: Vocabulary) -> None:
        async with self._teach_turn():
            if self.state != "ready":
                raise ModelError(f"the picture models are {self.state} - try again in a minute")
            await self._load(model, vocab)
            self._prepared = (model, vocab, self._child)

    async def switch(self) -> None:
        """Never dropped: the spec takes the word first, so a child that starts later loads it; a child
        that is ready gets it now (loaded again if it is not the child that prepared it)."""
        if self._prepared is None:
            return
        model, vocab, child = self._prepared
        self._prepared = None
        self.spec = replace(self.spec, model=model, vocab=vocab)
        async with self._teach_turn():
            if self.state != "ready":
                return  # starting (_spawn sees the new spec), restarting or down: the next child loads it
            # a child that fails here restarts with the spec
            with contextlib.suppress(ModelsDown, ModelError):
                if child != self._child:
                    await self._load(model, vocab)
                await self._ask(lambda i: Switch(i), PICTURE_LIMIT_S)

    async def discard(self) -> None:
        self._prepared = None
        async with self._teach_turn():
            if self.state == "ready":
                with contextlib.suppress(ModelsDown):
                    await self._ask(lambda i: Discard(i), PICTURE_LIMIT_S)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.state = "closed"
        if self._restart_task is not None:
            self._restart_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._restart_task
        self._drop_waiting(ModelsDown("closed", failed=False))
        await self._stop_child(gently=True)
        self._pics = self._deps = None  # no view of the blocks left: they can close
        for block in (self._pics_block, self._deps_block):
            if block is not None:
                block.close()
                with contextlib.suppress(FileNotFoundError):
                    block.unlink()
        self._pics_block = self._deps_block = None

    # ---- the pipe

    async def _ask(self, make: Callable[[int], object], limit_s: float) -> Reply:
        assert self._loop is not None and self._conn is not None
        self._next_id += 1
        rid = self._next_id
        fut: asyncio.Future[Reply] = self._loop.create_future()
        self._waiting = (rid, fut)
        try:
            self._conn.send(make(rid))
            return await asyncio.wait_for(fut, limit_s)
        except TimeoutError:
            self._fail()
            raise ModelsDown("timeout", failed=True) from None
        except OSError:  # the pipe broke: the child is gone
            self._fail()
            raise ModelsDown("died", failed=True) from None
        finally:
            self._clear_waiting(rid)

    @contextlib.asynccontextmanager
    async def _teach_turn(self) -> AsyncGenerator[None]:
        """A teach request waits for the picture in flight (at most PICTURE_LIMIT_S); pictures wait for it."""
        self._teaching += 1
        try:
            async with self._turn:
                yield
        finally:
            self._teaching -= 1

    async def _load(self, model: Path, vocab: Vocabulary) -> None:
        """The child loads a detector for the word beside the one it uses. ModelError: it could not."""
        self.state = "loading"
        try:
            reply = await self._ask(lambda i: Prepare(i, model, vocab), LOAD_LIMIT_S)
        except ModelsDown as e:
            raise ModelError(f"the picture models stopped while loading it ({e.reason})") from None
        finally:
            if self.state == "loading":
                self.state = "ready"
        if isinstance(reply, Failed):
            raise ModelError(reply.msg)

    def _on_readable(self) -> None:
        conn = self._conn
        if conn is None:
            return
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            self._child_died()
            return
        self.on_reply(msg)

    def on_reply(self, msg: object) -> None:
        """A reply goes to the request waiting for its id; any other is dropped (a timed-out request's)."""
        if isinstance(msg, Ready) or (isinstance(msg, Failed) and msg.id == 0):
            if self._ready is not None and not self._ready.done():
                self._ready.set_result(msg)
            return
        if not isinstance(msg, Result | Failed | Done) or self._waiting is None or self._waiting[0] != msg.id:
            return
        fut = self._waiting[1]
        self._waiting = None
        if not fut.done():
            fut.set_result(msg)

    # ---- the child's life

    async def _spawn(self) -> None:
        """A child from the spec; started again if a switch changed the spec while it loaded."""
        while True:
            spec = self.spec
            await self._spawn_one(spec)
            if self.spec is spec:
                return
            await self._stop_child(gently=True)

    async def _spawn_one(self, spec: ModelSpec) -> None:
        assert self._loop is not None and self._pics_block is not None and self._deps_block is not None
        self.state = "starting"
        self._child += 1
        parent, child = self._ctx.Pipe(duplex=True)
        proc = self._ctx.Process(
            target=serve_models,
            args=(child, spec, self._pics_block.name, self._deps_block.name),
            name="cq-models",
            daemon=True,
        )
        proc.start()
        child.close()
        self._proc, self._conn = proc, parent
        self._ready = self._loop.create_future()
        self._loop.add_reader(parent.fileno(), self._on_readable)
        try:
            said = await asyncio.wait_for(self._ready, START_LIMIT_S)
        except TimeoutError:
            raise RuntimeError(f"the picture models said nothing in {START_LIMIT_S:.0f} s") from None
        finally:
            self._ready = None
        if isinstance(said, Failed):
            raise RuntimeError(f"the picture models did not load: {said.msg}")
        self.has_detector, self.has_depth = said.has_detector, said.has_depth
        if self.spec is spec:
            self.state = "ready"

    def _child_died(self) -> None:
        if self._ready is not None and not self._ready.done():  # starting: _spawn says it
            self._ready.set_exception(RuntimeError("the picture models' process ended"))
        if self._conn is not None and self._loop is not None:
            with contextlib.suppress(Exception):
                self._loop.remove_reader(self._conn.fileno())
        self._fail()

    def _fail(self) -> None:
        """This child is done for: the waiting request fails, and a new child is started (or down)."""
        self._drop_waiting(ModelsDown("died", failed=True))
        if self._closed or self.state not in ("ready", "loading"):
            return
        self.state = "restarting"
        assert self._loop is not None
        self._restart_task = self._loop.create_task(self._restart())

    async def _restart(self) -> None:
        while not self._closed:
            await self._stop_child(gently=False)
            now = time.monotonic()
            self._failures.append(now)
            while self._failures and now - self._failures[0] > RESTART_WINDOW_S:
                self._failures.popleft()
            if len(self._failures) > RESTARTS:
                self.state = "down"
                self._say_down()
                await asyncio.sleep(DOWN_RETRY_S)
                self._failures.clear()
            try:
                await self._spawn()
                return
            except Exception as e:  # the next child failed to start: that is one more failure
                print(f"the picture models did not start again: {e}")

    async def _stop_child(self, gently: bool) -> None:
        conn, proc = self._conn, self._proc
        self._conn = None
        if conn is not None:
            if self._loop is not None:
                with contextlib.suppress(Exception):
                    self._loop.remove_reader(conn.fileno())
            conn.close()  # the child's recv ends: it leaves on its own
        if proc is None:
            return
        if gently:
            await asyncio.to_thread(proc.join, 2.0)
        if proc.is_alive():
            proc.terminate()
            await asyncio.to_thread(proc.join, 1.0)
        if proc.is_alive():
            proc.kill()
            await asyncio.to_thread(proc.join, 1.0)

    def _clear_waiting(self, rid: int) -> None:
        if self._waiting is not None and self._waiting[0] == rid:
            self._waiting = None

    def _drop_waiting(self, why: ModelsDown) -> None:
        if self._waiting is not None:
            fut = self._waiting[1]
            self._waiting = None
            if not fut.done():
                fut.set_exception(why)

    def _say_down(self) -> None:
        now = time.monotonic()
        if now - self._said_s >= SAY_EVERY_S:
            self._said_s = now
            print(f"the picture models are down - pictures skipped; trying again within {DOWN_RETRY_S:.0f} s")
