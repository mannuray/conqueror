"""Talk (AI engine LLD §34.2-§34.5, Plan T1): the /logo pages' asks on the AI feed. One conversation per page
(the last `history` turns, for follow-ups); one ask in flight per page; each ask and each fix bounded by
`limit_s`; an answer goes only to the page that asked, and never after that page closed or started over."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from conqueror_ai.domain.talk import (
    DIAGS_MAX,
    PROGRAM_MAX,
    TEXT_MAX,
    Cannot,
    Diag,
    Failed,
    Program,
    ProgramWriter,
    Turn,
    WriteReply,
    WriteRequest,
)

Reply = Callable[[int, dict[str, object]], None]
LIMIT_S = 15.0  # the page is promised an answer within this (Spec 13 G5)


@dataclass
class Conversation:
    turns: deque[Turn]
    gen: int = 0  # start over: answers to an older generation are dropped
    task: asyncio.Task[None] | None = None
    last: WriteRequest | None = None  # the last ask (without its fix), for a fix
    last_id: int | None = None
    last_program: str | None = None  # what the last answer was (the base of a fix)
    fixed: set[int] = field(default_factory=lambda: set[int]())


class Talk:
    def __init__(
        self,
        writer: ProgramWriter,
        reply: Reply,
        history: int = 6,
        limit_s: float = LIMIT_S,
        log: Path | None = None,
    ) -> None:
        self.writer, self.reply, self.history, self.limit_s, self.log = writer, reply, history, limit_s, log
        self._convs: dict[int, Conversation] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    def on_message(self, page: int, msg: dict[str, Any]) -> bool:
        """A page's message: True when it was Talk's (ask, fix, start_over, the page closing)."""
        t = msg.get("t")
        if t == "ask":
            self._ask(page, msg)
        elif t == "fix":
            self._fix(page, msg)
        elif t == "start_over":
            conv = self._convs.get(page)
            if conv is not None:
                conv.gen += 1
                conv.turns.clear()
                conv.last = conv.last_id = conv.last_program = None
                self._cancel(conv)
        elif t == "_closed":
            conv = self._convs.pop(page, None)
            if conv is not None:
                self._cancel(conv)
        else:
            return False
        return True

    async def idle(self) -> None:
        """Every ask's task done (tests)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
            await asyncio.sleep(0)  # the done callbacks that empty the set run on the next loop turn

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # ---- asks

    def _conv(self, page: int) -> Conversation:
        conv = self._convs.get(page)
        if conv is None:
            conv = self._convs[page] = Conversation(deque(maxlen=self.history))
        return conv

    def _ask(self, page: int, msg: dict[str, Any]) -> None:
        rid, text, base = msg.get("id"), msg.get("text"), msg.get("base")
        if not isinstance(rid, int):
            return
        if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MAX:
            return self._failed(
                page, rid, "too long" if isinstance(text, str) and text.strip() else "nothing asked"
            )
        if base is not None and (not isinstance(base, str) or len(base.encode()) > PROGRAM_MAX):
            return self._failed(page, rid, "too long")
        conv = self._conv(page)
        if conv.task is not None and not conv.task.done():
            return self._failed(page, rid, "still thinking")
        req = WriteRequest(text.strip(), base or None, msg.get("lib") is True, tuple(conv.turns))
        conv.last, conv.last_id, conv.last_program = req, rid, None
        self._start(page, rid, conv, req)

    def _fix(self, page: int, msg: dict[str, Any]) -> None:
        rid, raw = msg.get("id"), msg.get("diags")
        if not isinstance(rid, int):
            return
        conv = self._convs.get(page)
        if conv is None or conv.last is None or conv.last_id != rid or conv.last_program is None:
            return self._failed(page, rid, "nothing to fix")
        if rid in conv.fixed:
            return self._failed(page, rid, "already fixed once")
        diags = _diags(raw)
        if diags is None:
            return self._failed(page, rid, "too long")
        if conv.task is not None and not conv.task.done():
            return self._failed(page, rid, "still thinking")
        conv.fixed.add(rid)
        req = WriteRequest(conv.last.text, conv.last_program, conv.last.lib, conv.last.history, fix=diags)
        self._start(page, rid, conv, req)

    def _start(self, page: int, rid: int, conv: Conversation, req: WriteRequest) -> None:
        task = asyncio.create_task(self._run(page, rid, conv, conv.gen, req))
        conv.task = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, page: int, rid: int, conv: Conversation, gen: int, req: WriteRequest) -> None:
        t0 = time.monotonic()
        try:
            out: WriteReply = await asyncio.wait_for(self.writer.write(req), self.limit_s)
        except TimeoutError:
            out = Failed("no answer in time")
        if self._convs.get(page) is not conv or conv.gen != gen:
            return  # the page closed or started over: dropped
        if isinstance(out, Program):
            if req.fix is not None and conv.turns:
                conv.turns.pop()  # the fixed program replaces the one that had mistakes
            conv.turns.append(Turn(req.text, out.program, out.say))
            conv.last_program = out.program
            self.reply(page, {"t": "answer", "id": rid, "program": out.program, "say": out.say})
        elif isinstance(out, Cannot):
            conv.turns.append(Turn(req.text, None, out.say))
            self.reply(page, {"t": "cannot", "id": rid, "say": out.say})
        else:
            self.reply(page, {"t": "ask_failed", "id": rid, "why": out.why})
        self._record(page, rid, req, out, time.monotonic() - t0)

    def _failed(self, page: int, rid: int, why: str) -> None:
        self.reply(page, {"t": "ask_failed", "id": rid, "why": why})

    def _cancel(self, conv: Conversation) -> None:
        if conv.task is not None and not conv.task.done():
            conv.task.cancel()

    def _record(self, page: int, rid: int, req: WriteRequest, out: WriteReply, took_s: float) -> None:
        if self.log is None:
            return
        line: dict[str, object] = {
            "wall": round(time.time(), 3),
            "page": page,
            "id": rid,
            "text": req.text,
            "base_len": len(req.base or ""),
            "lib": req.lib,
            "fix": req.fix is not None,
            "time_s": round(took_s, 3),
        }
        if isinstance(out, Program):
            line |= {"kind": "program", "program": out.program, "say": out.say, "usage": out.usage.__dict__}
        elif isinstance(out, Cannot):
            line |= {"kind": "cannot", "say": out.say, "usage": out.usage.__dict__}
        else:
            line |= {"kind": "failed", "why": out.why}
        with contextlib.suppress(OSError), self.log.open("a") as f:
            f.write(json.dumps(line) + "\n")


def _diags(raw: object) -> tuple[Diag, ...] | None:
    if not isinstance(raw, list):
        return ()
    items = cast("list[Any]", raw)
    if len(items) > DIAGS_MAX:
        return None
    out: list[Diag] = []
    for d in items:
        if isinstance(d, dict):
            dd = cast("dict[str, Any]", d)
            out.append(
                Diag(
                    int(dd.get("line", 0)),
                    int(dd.get("col", 0)),
                    int(dd.get("code", 0)),
                    str(dd.get("msg", "")),
                )
            )
    return tuple(out)
