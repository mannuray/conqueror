"""Talk (AI engine LLD §34.2-§34.5, Plan T1 Task 4): asks and fixes from the /logo pages on the AI feed, one
conversation per page, a fake writer."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import IO, Any, cast

import pytest

from conqueror_ai.app.talk import Talk
from conqueror_ai.domain.talk import Cannot, Failed, Program, WriteReply, WriteRequest


class FakeWriter:
    def __init__(self) -> None:
        self.reqs: list[WriteRequest] = []
        self.gate: asyncio.Event | None = None
        self.answer: WriteReply = Program("FORWARD 20\n", "I'll drive 20 cm.")

    async def write(self, req: WriteRequest) -> WriteReply:
        self.reqs.append(req)
        if self.gate is not None:
            await self.gate.wait()
        return self.answer


class Pages:
    def __init__(self) -> None:
        self.sent: list[tuple[int, dict[str, Any]]] = []

    def reply(self, page: int, msg: dict[str, object]) -> None:
        self.sent.append((page, dict(msg)))

    def last(self, page: int) -> dict[str, Any]:
        return [m for p, m in self.sent if p == page][-1]


def ask(id: int, text: str = "drive", base: str | None = None, lib: bool = False) -> dict[str, Any]:
    return {"t": "ask", "id": id, "text": text, "base": base, "lib": lib}


async def settle(talk: Talk) -> None:
    await asyncio.sleep(0)
    await talk.idle()


def make(
    writer: FakeWriter | None = None, log: Path | None = None, limit_s: float = 15.0
) -> tuple[Talk, FakeWriter, Pages]:
    w, pages = writer or FakeWriter(), Pages()
    return Talk(w, pages.reply, history=6, limit_s=limit_s, log=log), w, pages


async def test_an_ask_answers_its_page_only() -> None:
    talk, _, pages = make()
    assert talk.on_message(1, ask(7))
    await settle(talk)
    assert pages.sent == [
        (1, {"t": "answer", "id": 7, "program": "FORWARD 20\n", "say": "I'll drive 20 cm."})
    ]


async def test_a_second_ask_while_one_waits_is_refused() -> None:
    w = FakeWriter()
    w.gate = asyncio.Event()
    talk, _, pages = make(w)
    talk.on_message(1, ask(1))
    await asyncio.sleep(0)
    talk.on_message(1, ask(2))
    assert pages.last(1) == {"t": "ask_failed", "id": 2, "why": "still thinking"}
    talk.on_message(2, ask(3))  # another page asks at the same time: fine
    w.gate.set()
    await settle(talk)
    assert {p for p, m in pages.sent if m["t"] == "answer"} == {1, 2}


async def test_the_time_limit_answers_ask_failed() -> None:
    w = FakeWriter()
    w.gate = asyncio.Event()  # never set
    talk, _, pages = make(w, limit_s=0.05)
    talk.on_message(1, ask(1))
    await asyncio.sleep(0.15)
    await settle(talk)
    assert pages.last(1) == {"t": "ask_failed", "id": 1, "why": "no answer in time"}


async def test_cannot_and_failed_go_back() -> None:
    w = FakeWriter()
    talk, _, pages = make(w)
    w.answer = Cannot("I can't climb stairs.")
    talk.on_message(1, ask(1, "climb"))
    await settle(talk)
    assert pages.last(1) == {"t": "cannot", "id": 1, "say": "I can't climb stairs."}
    w.answer = Failed("no model set up")
    talk.on_message(1, ask(2))
    await settle(talk)
    assert pages.last(1) == {"t": "ask_failed", "id": 2, "why": "no model set up"}


async def test_the_history_keeps_the_last_six_and_the_base_goes_along() -> None:
    talk, w, _ = make()
    for i in range(8):
        talk.on_message(1, ask(i, f"ask {i}"))
        await settle(talk)
    talk.on_message(1, ask(9, "faster", base="FORWARD 20\n", lib=True))
    await settle(talk)
    last = w.reqs[-1]
    assert [t.text for t in last.history] == [f"ask {i}" for i in range(2, 8)]
    assert last.base == "FORWARD 20\n" and last.lib is True


async def test_start_over_clears_the_history_and_drops_a_late_answer() -> None:
    w = FakeWriter()
    talk, _, pages = make(w)
    talk.on_message(1, ask(1, "first"))
    await settle(talk)
    w.gate = asyncio.Event()
    talk.on_message(1, ask(2, "second"))
    await asyncio.sleep(0)
    talk.on_message(1, {"t": "start_over"})
    w.gate.set()
    await settle(talk)
    assert [m["id"] for _, m in pages.sent] == [1]  # the second's answer never came back
    w.gate = None
    talk.on_message(1, ask(3, "third"))
    await settle(talk)
    assert w.reqs[-1].history == ()


async def test_a_fix_resends_the_last_request_with_the_diags_once() -> None:
    talk, w, pages = make()
    talk.on_message(1, ask(1, "go", lib=True))
    await settle(talk)
    diags = [{"line": 1, "col": 1, "code": 7001, "msg": "I don't know how to FROB."}]
    talk.on_message(1, {"t": "fix", "id": 1, "diags": diags})
    await settle(talk)
    fix = w.reqs[-1]
    assert fix.text == "go" and fix.lib is True and fix.base == "FORWARD 20\n"
    assert fix.fix is not None and fix.fix[0].code == 7001 and fix.history == ()
    assert pages.last(1)["t"] == "answer"
    talk.on_message(1, {"t": "fix", "id": 1, "diags": diags})
    assert pages.last(1) == {"t": "ask_failed", "id": 1, "why": "already fixed once"}
    talk.on_message(1, {"t": "fix", "id": 99, "diags": diags})
    assert pages.last(1) == {"t": "ask_failed", "id": 99, "why": "nothing to fix"}


async def test_a_fixed_answer_replaces_the_turn() -> None:
    talk, w, _ = make()
    talk.on_message(1, ask(1, "go"))
    await settle(talk)
    w.answer = Program("FORWARD 30\n", "Fixed.")
    talk.on_message(1, {"t": "fix", "id": 1, "diags": [{"line": 1, "col": 1, "code": 7001, "msg": "x"}]})
    await settle(talk)
    talk.on_message(1, ask(2, "again"))
    await settle(talk)
    hist = w.reqs[-1].history
    assert len(hist) == 1 and hist[0].program == "FORWARD 30\n"


async def test_a_closed_page_drops_its_conversation_and_late_answer() -> None:
    w = FakeWriter()
    w.gate = asyncio.Event()
    talk, _, pages = make(w)
    talk.on_message(1, ask(1))
    await asyncio.sleep(0)
    talk.on_message(1, {"t": "_closed"})
    w.gate.set()
    await settle(talk)
    assert pages.sent == []


@pytest.mark.parametrize(
    "msg",
    [
        ask(1, "x" * 501),
        ask(1, ""),
        ask(1, "go", base="F" * 8193),
        {"t": "fix", "id": 1, "diags": [{"line": 1, "col": 1, "code": 1, "msg": "x"}] * 21},
    ],
)
async def test_too_long_or_empty_is_refused(msg: dict[str, Any]) -> None:
    talk, w, pages = make()
    talk.on_message(1, msg)
    await settle(talk)
    assert pages.last(1)["t"] == "ask_failed" and w.reqs == []


async def test_other_messages_are_not_talks() -> None:
    talk, _, _ = make()
    assert not talk.on_message(1, {"t": "teach", "id": 1})


async def test_asks_are_recorded_without_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret-do-not-log")
    log = tmp_path / "talk.jsonl"
    talk, _, _ = make(log=log)
    talk.on_message(1, ask(1, "drive"))
    await settle(talk)
    line = json.loads(log.read_text().splitlines()[0])
    assert line["text"] == "drive" and line["kind"] == "program" and line["program"] == "FORWARD 20\n"
    assert "time_s" in line and "page" in line
    assert "sk-secret" not in log.read_text()


# ---- final review I3 / I4: one bad message or one surprise error never stops the asks


async def test_a_malformed_fix_is_refused_not_raised() -> None:
    talk, _, pages = make()
    talk.on_message(1, ask(1))
    await settle(talk)
    talk.on_message(1, {"t": "fix", "id": 1, "diags": [{"line": "x", "col": None, "code": "?", "msg": 3}]})
    assert pages.last(1) == {"t": "ask_failed", "id": 1, "why": "a bad request"}


async def test_a_lone_surrogate_is_refused_not_raised() -> None:
    talk, w, pages = make()
    talk.on_message(1, ask(1, "go", base="\ud800"))
    talk.on_message(1, ask(2, "go \ud800"))
    await settle(talk)
    assert [m["t"] for _, m in pages.sent] == ["ask_failed", "ask_failed"] and w.reqs == []


async def test_a_writer_that_raises_answers_a_bad_answer() -> None:
    class Boom:
        async def write(self, req: WriteRequest) -> WriteReply:
            raise RuntimeError("surprise")

    pages = Pages()
    talk = Talk(Boom(), pages.reply)
    talk.on_message(1, ask(1))
    await settle(talk)
    assert pages.last(1) == {"t": "ask_failed", "id": 1, "why": "a bad answer"}


async def test_the_record_is_written_off_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 2: talk.jsonl is written in a worker thread - a slow disk never holds the engine's loop."""
    import threading

    log = tmp_path / "talk.jsonl"
    threads: list[threading.Thread] = []
    real_open = Path.open

    def spy(self: Path, *a: Any, **k: Any) -> IO[Any]:
        if self == log:
            threads.append(threading.current_thread())
        return cast(IO[Any], real_open(self, *a, **k))

    monkeypatch.setattr(Path, "open", spy)
    talk, _, _ = make(log=log)
    talk.on_message(1, ask(1, "drive"))
    await settle(talk)
    for _ in range(50):  # the worker thread may finish just after the answer
        if log.exists():
            break
        await asyncio.sleep(0.01)
    assert threads and threads[0] is not threading.main_thread()
    assert json.loads(log.read_text().splitlines()[0])["text"] == "drive"


async def test_a_fix_right_after_the_answer_is_not_still_thinking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deep review 2: the page's automatic fix can come back before talk.jsonl is written; the write is not
    part of the ask, so the fix is taken."""
    import threading

    release = threading.Event()
    real = Talk._record  # pyright: ignore[reportPrivateUsage]

    def slow(self: Talk, *a: Any) -> None:
        release.wait(2.0)
        real(self, *a)

    monkeypatch.setattr(Talk, "_record", slow)
    talk, w, pages = make(log=tmp_path / "talk.jsonl")
    talk.on_message(1, ask(1, "go"))
    for _ in range(100):
        if pages.sent:
            break
        await asyncio.sleep(0.01)
    assert pages.last(1)["t"] == "answer"
    diags = [{"line": 1, "col": 1, "code": 7001, "msg": "I don't know how to FROB."}]
    talk.on_message(1, {"t": "fix", "id": 1, "diags": diags})
    assert pages.last(1).get("why") != "still thinking"
    release.set()
    await settle(talk)
    assert pages.last(1)["t"] == "answer" and w.reqs[-1].fix is not None
