"""The laptop Logo runner in step mode, over stdin / stdout (Plan K6, AI engine LLD §42.3, bridge LLD R37.6).

The engine owns the time: the runner moves only in `step_to`, stops early after its first frame to the engine,
and takes each frame the engine sends at its current time. One conversation, no socket: an engine with nothing
to read means no frame is coming. A runner without step mode (built before Plan K6) is refused at `start`."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import select
import signal
import subprocess
from pathlib import Path
from typing import Any

from websockets.exceptions import ConnectionClosed

ROOT = Path(__file__).resolve().parents[4]
RUNNER = ROOT / "tools" / "sim" / "bin" / "cq-logo-run"
ENGINE_FD = 1
WATCHDOG_S = 10.0  # real seconds a runner may take to answer: more is a stuck runner, never a 7052


class RunnerError(Exception):
    """The runner is stale, stuck or gone (a harness failure: `runner_stuck`)."""


class RunnerPipe:
    def __init__(self, cmd: list[str], watchdog_s: float = WATCHDOG_S) -> None:
        self.cmd = cmd
        self.watchdog_s = watchdog_s
        self.now_ms = 0
        self.ended: dict[str, Any] | None = None  # the runner's end line's "end", once it came
        self._proc: subprocess.Popen[bytes] | None = None
        self._buf = b""

    @classmethod
    def for_program(cls, program: Path, library: str = "off", stop_cm: int = 10) -> RunnerPipe:
        cmd = [str(RUNNER), "--program", str(program.resolve()), "--library", library]
        cmd += ["--stop-cm", str(stop_cm)]
        return cls([*cmd, "--step"])

    def start(self) -> None:
        self._proc = subprocess.Popen(
            self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True
        )
        first = self._json(self._line())
        if first.get("step") != 1:
            raise RunnerError(f"the runner has no step mode (rebuild: tools/sim/build_runner.sh): {first}")
        self.now_ms = int(first["at_ms"])

    def open(self) -> None:
        """The engine's link opens (host_link.py says the same when the engine's socket connects)."""
        self._write({"fd": ENGINE_FD, "open": True})

    def close_link(self) -> None:
        """The engine's link closes."""
        if self.ended is None:
            self._write({"fd": ENGINE_FD, "close": True})

    def send(self, text: str) -> None:
        """A frame from the engine, taken at the runner's current time."""
        if self.ended is None:
            self._write({"fd": ENGINE_FD, "text": text})

    def step_to(self, ms: int) -> list[str]:
        """Runs the runner up to `ms` (it stops after its first frame to the engine): those frames' texts."""
        if self.ended is not None:
            return []
        self._write({"fd": 0, "to_ms": ms})
        texts: list[str] = []
        while True:
            m = self._json(self._line())
            if "end" in m:
                self.ended = dict(m["end"])
                self.now_ms = int(m.get("at_ms", self.now_ms))
                self._reap()  # the runner exits after its end line
                return texts
            if m.get("fd") == 0 and "at_ms" in m:
                self.now_ms = int(m["at_ms"])
                return texts
            if m.get("fd") == ENGINE_FD and "text" in m:
                texts.append(str(m["text"]))

    @property
    def pid(self) -> int:
        return self._proc.pid if self._proc is not None else 0

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def close(self) -> None:
        """The runner and anything it started (its own process group)."""
        p = self._proc
        if p is None or p.poll() is not None:
            return
        # the runner may exit between the poll and the kill (macOS then says EPERM, not ESRCH)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(p.pid, signal.SIGTERM)
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(p.pid, signal.SIGKILL)
            p.wait()

    def _reap(self) -> None:
        p = self._proc
        if p is not None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                p.wait(self.watchdog_s)

    def _write(self, frame: dict[str, object]) -> None:
        p = self._proc
        if p is None or p.stdin is None:
            raise RunnerError("the runner is not started")
        try:
            p.stdin.write((json.dumps(frame, separators=(",", ":")) + "\n").encode())
            p.stdin.flush()
        except BrokenPipeError as e:
            raise RunnerError("the runner is gone") from e

    def _line(self) -> bytes:
        p = self._proc
        if p is None or p.stdout is None:
            raise RunnerError("the runner is not started")
        fd = p.stdout.fileno()
        while b"\n" not in self._buf:
            ready, _, _ = select.select([fd], [], [], self.watchdog_s)
            if not ready:
                raise RunnerError(f"runner_stuck: no answer in {self.watchdog_s:.0f} s")
            chunk = os.read(fd, 65536)
            if not chunk:
                raise RunnerError("the runner exited without an end line")
            self._buf += chunk
        line, _, self._buf = self._buf.partition(b"\n")
        return line

    @staticmethod
    def _json(line: bytes) -> dict[str, Any]:
        try:
            got = json.loads(line)
        except json.JSONDecodeError as e:
            raise RunnerError(f"not a runner line: {line[:120]!r}") from e
        if not isinstance(got, dict):
            raise RunnerError(f"not a runner line: {line[:120]!r}")
        return got  # pyright: ignore[reportUnknownVariableType]


class _Abort:
    def __init__(self, sock: PipeSocket) -> None:
        self._sock = sock

    def abort(self) -> None:
        self._sock.end()


class PipeSocket:
    """The engine's link to the runner in virtual time, in place of the bridge's websocket: what SkillLink
    uses of one (send, recv, reading frame by frame, close, transport.abort). The virtual loop's selector
    delivers the runner's frames; the runner's end closes it."""

    def __init__(self, pipe: RunnerPipe) -> None:
        self.pipe = pipe
        self._inbox: asyncio.Queue[str | None] = asyncio.Queue()
        self._closed = False
        self.transport = _Abort(self)

    def deliver(self, texts: list[str]) -> None:
        for t in texts:
            self._inbox.put_nowait(t)

    def end(self) -> None:
        if not self._closed:
            self._closed = True
            self._inbox.put_nowait(None)

    async def send(self, message: str) -> None:
        if self._closed:
            raise ConnectionClosed(None, None)
        self.pipe.send(message)

    async def recv(self) -> str:
        t = await self._inbox.get()
        if t is None:
            self._inbox.put_nowait(None)  # every later read ends too
            raise ConnectionClosed(None, None)
        return t

    def __aiter__(self) -> PipeSocket:
        return self

    async def __anext__(self) -> str:
        try:
            return await self.recv()
        except ConnectionClosed:
            raise StopAsyncIteration from None

    async def close(self) -> None:
        if not self._closed and self.pipe.ended is None:
            self.pipe.close_link()
        self.end()
