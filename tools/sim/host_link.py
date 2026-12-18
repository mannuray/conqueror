"""The laptop Logo runner's bridge socket (bridge LLD R37.2, Plan S1).

Starts `cq-logo-run` and serves its fd 1 as the bridge's WebSocket (`ws://127.0.0.1:PORT/ws`) for one engine
(`cq-drive serve --sim ROOM --host 127.0.0.1:PORT`). Frames go both ways as the runner's JSON lines
(`{"fd":1,"text":...}`); the engine's socket opening / closing reaches the runner as `{"fd":1,"open":true}` /
`{"fd":1,"close":true}`. Under `--record DIR` every frame is kept in `DIR/run.jsonl` with its monotonic time.

The runner's end line is printed and the link exits 0; a runner that dies without one: `runner_failed`,
exit 3. Either way the engine's socket is closed. Loopback only: the sim never talks to a tank.

    python tools/sim/host_link.py --program FILE --port P [--library off] [--stop-cm 10] [--record DIR]
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
import time
from pathlib import Path
from typing import IO, Any

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

RUNNER = Path(__file__).resolve().parent / "bin" / "cq-logo-run"
ENGINE_FD = 1
EXIT_RUNNER_FAILED = 3


class Record:
    """run.jsonl: one line per frame - {"mono", "dir" ("to_runner" / "from_runner"), "fd", "text" | "open"
    | "close" | "end"}."""

    def __init__(self, folder: Path | None) -> None:
        self._f: IO[str] | None = None
        if folder is not None:
            folder.mkdir(parents=True, exist_ok=True)
            self._f = (folder / "run.jsonl").open("w")

    def put(self, direction: str, frame: dict[str, Any]) -> None:
        if self._f is not None:
            self._f.write(json.dumps({"mono": round(time.monotonic(), 4), "dir": direction, **frame}) + "\n")

    def close(self) -> None:
        if self._f is not None:
            self._f.close()


class HostLink:
    def __init__(self, runner: asyncio.subprocess.Process, record: Record) -> None:
        self.runner = runner
        self.record = record
        self.engine: ServerConnection | None = None
        self.end_line: str | None = None

    async def to_runner(self, frame: dict[str, Any]) -> None:
        self.record.put("to_runner", frame)
        stdin = self.runner.stdin
        if stdin is None or stdin.is_closing():
            return
        stdin.write((json.dumps(frame, separators=(",", ":")) + "\n").encode())
        with contextlib.suppress(ConnectionError):
            await stdin.drain()

    async def serve_engine(self, ws: ServerConnection) -> None:
        if ws.request is None or ws.request.path != "/ws" or self.engine is not None:
            await ws.close(1008, "one engine, on /ws")
            return
        self.engine = ws
        await self.to_runner({"fd": ENGINE_FD, "open": True})
        try:
            async for msg in ws:
                text = msg if isinstance(msg, str) else msg.decode()
                await self.to_runner({"fd": ENGINE_FD, "text": text})
        except ConnectionClosed:
            pass
        finally:
            self.engine = None
            await self.to_runner({"fd": ENGINE_FD, "close": True})

    async def from_runner(self) -> None:
        """The runner's lines until its end line or its exit."""
        stdout = self.runner.stdout
        assert stdout is not None
        while line := await stdout.readline():
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(frame, dict):
                continue
            self.record.put("from_runner", frame)  # pyright: ignore[reportUnknownArgumentType]
            if "end" in frame:
                self.end_line = line.decode().strip()
                return
            ws = self.engine
            if frame.get("fd") == ENGINE_FD and ws is not None:  # pyright: ignore[reportUnknownMemberType]
                with contextlib.suppress(ConnectionClosed):
                    await ws.send(str(frame["text"]))  # pyright: ignore[reportUnknownArgumentType]


async def run(args: argparse.Namespace) -> int:
    cmd = [str(args.runner), "--program", str(args.program), "--library", args.library]
    cmd += ["--stop-cm", str(args.stop_cm)]
    runner = await asyncio.create_subprocess_exec(
        *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=1 << 20
    )
    record = Record(args.record)
    link = HostLink(runner, record)
    async with serve(link.serve_engine, "127.0.0.1", args.port, ping_interval=None):
        await link.from_runner()
        if link.engine is not None:  # the run is over (or the runner died): the engine's link goes
            await link.engine.close()
    with contextlib.suppress(ProcessLookupError):
        runner.terminate()
    await runner.wait()
    record.close()
    if link.end_line is None:
        print(json.dumps({"fd": 0, "end": None, "error": "runner_failed", "exit": runner.returncode}))
        return EXIT_RUNNER_FAILED
    print(link.end_line)
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--program", type=Path, required=True)
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--library", default="off", choices=["off", "on"])
    p.add_argument("--stop-cm", type=int, default=10)
    p.add_argument("--record", type=Path, default=None)
    p.add_argument("--runner", type=Path, default=RUNNER)
    args = p.parse_args()
    if not args.runner.exists():
        sys.exit(f"{args.runner} is missing: run tools/sim/build_runner.sh")
    sys.exit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
