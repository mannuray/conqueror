"""The Talk measuring tool (Plan T1 Task 6, AI engine LLD §34.6): requests through a writer and the tank's
checker, with a fake writer and a fake checker here - nothing billed, nothing driven."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "talk"))

import measure  # noqa: E402

from conqueror_ai.domain.talk import Cannot, Diag, Failed, Program, Usage, WriteReply, WriteRequest  # noqa: E402


class Writer:
    def __init__(self, answers: dict[str, WriteReply]) -> None:
        self.answers = answers
        self.fixes: list[WriteRequest] = []

    async def write(self, req: WriteRequest) -> WriteReply:
        if req.fix is not None:
            self.fixes.append(req)
            return Program("FORWARD 20\n", "fixed", Usage(100, 10, 0, 0))
        return self.answers[req.text]


def check(program: str, lib: bool) -> tuple[bool, list[Diag]]:
    ok = "FROB" not in program
    return ok, [] if ok else [Diag(1, 1, 7001, "I don't know how to FROB.")]


def test_the_requests_file_loads() -> None:
    reqs = measure.load_requests(measure.REQUESTS)
    assert 30 <= len(reqs) <= 40
    assert sum(r.cannot for r in reqs) >= 4
    assert any(r.sim is not None for r in reqs)
    assert any("ESCAPE" in r.must_use or "FOLLOW" in r.must_use for r in reqs)  # a game request


async def test_rows_say_clean_first_after_the_fix_words_and_cost() -> None:
    reqs = [
        measure.Request("drive", must_use=["FORWARD"]),
        measure.Request("frob", must_use=["FORWARD"]),
        measure.Request("climb", cannot=True),
        measure.Request("dance", must_not=["DANCE"]),
    ]
    w = Writer(
        {
            "drive": Program("FORWARD 10\n", "ok", Usage(1000, 100, 9000, 0)),
            "frob": Program("FROB 3\n", "?", Usage(1000, 100, 0, 0)),
            "climb": Cannot("I can't.", Usage(500, 20, 0, 0)),
            "dance": Failed("no answer"),
        }
    )
    rows = await measure.measure(reqs, w, check, model="claude-opus-5-5")
    by = {r.ask: r for r in rows}
    assert by["drive"].clean_first and by["drive"].words_ok and by["drive"].kind == "program"
    assert not by["frob"].clean_first and by["frob"].clean_after_fix and len(w.fixes) == 1
    assert by["climb"].kind == "cannot" and by["climb"].right
    assert by["dance"].kind == "failed" and not by["dance"].right
    assert by["drive"].cost_usd > 0
    table = measure.table(rows)
    for col in ("ask", "kind", "clean", "after fix", "words", "sim", "time", "tokens", "cost"):
        assert col in table
    assert "drive" in table and "| total |" in table


def test_cost_of_opus_5_5() -> None:
    # $4 / MTok in, $20 out, $0.20 cache read, $5 cache write (1.25 x in)
    assert abs(measure.cost("claude-opus-5-5", Usage(1_000_000, 0, 0, 0)) - 4.0) < 1e-9
    assert abs(measure.cost("claude-opus-5-5", Usage(0, 1_000_000, 0, 0)) - 20.0) < 1e-9
    assert abs(measure.cost("claude-opus-5-5", Usage(0, 0, 1_000_000, 0)) - 0.20) < 1e-9
    assert abs(measure.cost("claude-opus-5-5", Usage(0, 0, 0, 1_000_000)) - 5.0) < 1e-9


async def test_the_checker_runs_off_the_event_loop_and_each_row_is_handed_on() -> None:
    """Review 2026-12-24: the checker (a subprocess) and the sim block - they run in a thread; each
    row is handed to on_row as it ends, so a paid run that stops part way keeps what it measured."""
    import threading

    threads: list[bool] = []

    def where(program: str, lib: bool) -> tuple[bool, list[Diag]]:
        threads.append(threading.current_thread() is threading.main_thread())
        return check(program, lib)

    seen: list[str] = []
    reqs = [measure.Request("drive"), measure.Request("turn")]
    w = Writer({k: Program("FORWARD 10\n", "ok", Usage(1, 1, 0, 0)) for k in ("drive", "turn")})
    await measure.measure(reqs, w, where, model="claude-opus-5-5", on_row=lambda r: seen.append(r.ask))
    assert threads == [False, False]
    assert seen == ["drive", "turn"]


def test_a_checker_that_hangs_is_a_diag_and_leaves_no_file(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    files: list[str] = []

    def hang(cmd: list[str], **_: object) -> None:
        files.append(cmd[2])
        raise subprocess.TimeoutExpired(cmd, 30)

    monkeypatch.setattr(measure.subprocess, "run", hang)
    ok, diags = measure.runner_check("FORWARD 10\n", lib=False)
    assert not ok and "timed out" in diags[0].msg
    assert files and not Path(files[0]).exists()
