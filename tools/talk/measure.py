"""The Talk measuring tool (Spec 13 §6, AI engine LLD §34.6, Plan T1): each request of requests.yaml
through the program writer and the tank's own checker (`cq-logo-run --check`), one fix on a check error as on
the page, the engine words through the sim (`--sim`), and a table: checked clean first / after the fix, the
right words, the sim's end, the time, tokens and cost.

    cd ai-engine
    uv run python ../tools/talk/measure.py --out talk/results/DATE --billed [--sim]

The real model is called only with --billed (it costs money: the owner says when)."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import yaml

from conqueror_ai.domain.talk import Cannot, Diag, Program, ProgramWriter, Usage, WriteRequest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REQUESTS = HERE / "requests.yaml"
RUNNER = ROOT / "tools" / "sim" / "bin" / "cq-logo-run"
CHECK_LIMIT_S = 30  # one check takes well under a second; more means the runner hung
THINGS = ["ball", "car", "cup"]
# $ per million tokens: input, output, cache read, cache write (5 min, 1.25 x input) - the claude-api skill's
# cached table (2026-11); a model not listed costs 0 in the table.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}

Check = Callable[[str, bool], tuple[bool, list[Diag]]]


@dataclass(frozen=True)
class Request:
    ask: str
    must_use: list[str] = field(default_factory=lambda: list[str]())
    must_not: list[str] = field(default_factory=lambda: list[str]())
    cannot: bool = False
    lib: bool = False
    sim: dict[str, Any] | None = None


@dataclass
class Row:
    ask: str
    kind: str = "failed"  # program / cannot / failed
    clean_first: bool = False
    clean_after_fix: bool = False
    words_ok: bool = False
    sim_end: int | None = None
    sim_ok: bool | None = None
    time_s: float = 0.0
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    program: str = ""
    say: str = ""
    expect_cannot: bool = False

    @property
    def right(self) -> bool:
        if self.expect_cannot:
            return self.kind == "cannot"
        clean = self.clean_first or self.clean_after_fix
        return self.kind == "program" and clean and self.words_ok and self.sim_ok is not False


def load_requests(path: Path) -> list[Request]:
    rows = cast("list[dict[str, Any]]", yaml.safe_load(path.read_text()))
    return [
        Request(
            ask=str(r["ask"]),
            must_use=[str(w) for w in r.get("must_use", [])],
            must_not=[str(w) for w in r.get("must_not", [])],
            cannot=bool(r.get("cannot", False)),
            lib=bool(r.get("lib", False)),
            sim=cast("dict[str, Any] | None", r.get("sim")),
        )
        for r in rows
    ]


def cost(model: str, u: Usage) -> float:
    p_in, p_out, p_read, p_write = PRICES.get(model, (0.0, 0.0, 0.0, 0.0))
    fresh = u.input_tokens * p_in + u.output_tokens * p_out
    return (fresh + u.cache_read * p_read + u.cache_write * p_write) / 1e6


def _add(a: Usage, b: Usage) -> Usage:
    return Usage(
        a.input_tokens + b.input_tokens,
        a.output_tokens + b.output_tokens,
        a.cache_read + b.cache_read,
        a.cache_write + b.cache_write,
    )


def words_in(program: str) -> set[str]:
    code = "\n".join(line.split(";", 1)[0] for line in program.splitlines())
    return {w.upper() for w in re.findall(r"[A-Za-z][A-Za-z0-9?.]*", code)}


def runner_check(program: str, lib: bool) -> tuple[bool, list[Diag]]:
    """The tank's own checker (the laptop build): ok, and its diags."""
    with tempfile.NamedTemporaryFile("w", suffix=".logo", delete=False) as f:
        f.write(program)
    try:
        out = subprocess.run(
            [RUNNER, "--check", f.name, "--library", "on" if lib else "off", "--things", ",".join(THINGS)],
            capture_output=True,
            text=True,
            timeout=CHECK_LIMIT_S,
        )
    except subprocess.TimeoutExpired:
        return False, [Diag(0, 0, -1, f"the checker timed out after {CHECK_LIMIT_S} s")]
    finally:
        Path(f.name).unlink(missing_ok=True)
    try:
        reply = cast("dict[str, Any]", json.loads(out.stdout.strip().splitlines()[-1]))
    except (json.JSONDecodeError, IndexError):
        return False, [Diag(0, 0, -1, out.stderr.strip()[:200] or "no reply")]
    diags = [
        Diag(int(d.get("line", 0)), int(d.get("col", 0)), int(d.get("code", 0)), str(d.get("msg", "")))
        for d in cast("list[dict[str, Any]]", reply.get("diags", []))
        if not d.get("warning")
    ]
    return bool(reply.get("ok")), diags


async def measure(
    reqs: list[Request],
    writer: ProgramWriter,
    check: Check,
    model: str,
    sim: Callable[[Request, str], int | None] | None = None,
    on_row: Callable[[Row], None] | None = None,
) -> list[Row]:
    """Each request through the writer and the checker (and the sim). The checker and the sim block, so
    they run in a thread; on_row gets each row as it ends (review 2026-12-24: a paid run stopped part way
    keeps its rows)."""
    rows: list[Row] = []
    for r in reqs:
        row = Row(r.ask, expect_cannot=r.cannot)
        t0 = time.monotonic()
        out = await writer.write(WriteRequest(r.ask, lib=r.lib))
        if isinstance(out, (Program, Cannot)):
            row.usage = out.usage
        if isinstance(out, Program):
            row.kind, row.program, row.say = "program", out.program, out.say
            ok, diags = await asyncio.to_thread(check, out.program, r.lib)
            row.clean_first = ok
            if not ok:
                fixed = await writer.write(WriteRequest(r.ask, base=out.program, lib=r.lib, fix=tuple(diags)))
                if isinstance(fixed, Program):
                    row.usage = _add(row.usage, fixed.usage)
                    row.program = fixed.program
                    row.clean_after_fix, _ = await asyncio.to_thread(check, fixed.program, r.lib)
        elif isinstance(out, Cannot):
            row.kind, row.say = "cannot", out.say
        else:
            row.say = out.why
        row.time_s = time.monotonic() - t0
        have = words_in(row.program)
        used = all(w.upper() in have for w in r.must_use)
        row.words_ok = used and not any(w.upper() in have for w in r.must_not)
        runs = row.kind == "program" and (row.clean_first or row.clean_after_fix)
        if sim is not None and r.sim is not None and runs:
            row.sim_end = await asyncio.to_thread(sim, r, row.program)
            row.sim_ok = row.sim_end in cast("list[int]", r.sim.get("ends", [0]))
        row.cost_usd = cost(model, row.usage)
        rows.append(row)
        if on_row is not None:
            on_row(row)
    return rows


def _yes(b: bool | None) -> str:
    return "-" if b is None else "yes" if b else "NO"


def table(rows: list[Row]) -> str:
    head = "| ask | kind | clean | after fix | words | sim | right | time s | tokens in/out/cache"
    head += " | cost $ |\n"
    head += "|---|---|---|---|---|---|---|---|---|---|\n"
    body = ""
    for r in rows:
        u = r.usage
        sim = "-" if r.sim_end is None else f"{r.sim_end} {_yes(r.sim_ok)}"
        fix = "-" if r.clean_first else _yes(r.clean_after_fix)
        body += (
            f"| {r.ask} | {r.kind} | {_yes(r.clean_first)} | {fix} | {_yes(r.words_ok)} | {sim}"
            f" | {_yes(r.right)} | {r.time_s:.1f} | {u.input_tokens}/{u.output_tokens}/{u.cache_read}"
            f" | {r.cost_usd:.4f} |\n"
        )
    n = len(rows)
    right = sum(r.right for r in rows)
    clean = sum(r.clean_first for r in rows if r.kind == "program")
    progs = sum(r.kind == "program" for r in rows)
    times = sorted(r.time_s for r in rows)
    p50 = times[n // 2] if times else 0.0
    total = sum(r.cost_usd for r in rows)
    body += f"| total | {progs} programs | {clean}/{progs} first | | | | {right}/{n} | p50 {p50:.1f} | "
    body += f"| {total:.3f} |\n"
    return head + body


def sim_runner(out: Path) -> Callable[[Request, str], int | None]:
    sys.path.insert(0, str(ROOT / "tools" / "sim"))
    import compare  # pyright: ignore[reportMissingImports]

    def run(r: Request, program: str) -> int | None:
        assert r.sim is not None
        s = r.sim
        name = re.sub(r"[^a-z0-9]+", "-", r.ask.lower()).strip("-")[:40]
        case = compare.Case(name, str(s["room"]), "talk", int(s["start"]), int(s["thing"]), program,
                            float(s.get("limit_s", 120)), [int(e) for e in s.get("ends", [0])])  # fmt: skip
        row = compare.run_case(case, "off", out)
        code = row.get("code")
        return None if code is None else int(code)

    return run


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--billed", action="store_true", help="call the real model (costs money)")
    ap.add_argument("--sim", action="store_true", help="run the engine-word requests in the sim")
    ap.add_argument("--only", default=None, help="requests whose ask contains this")
    a = ap.parse_args()
    if not a.billed:
        sys.exit("measure: the real model costs money - pass --billed when the owner has said yes")
    from conqueror_ai.adapters.claude_writer import ClaudeWriter, TalkConfig
    from conqueror_ai.app.paths import TALK_CONFIG
    from conqueror_ai.app.talk_prompt import EXAMPLES, SPEC_DIR, LogoPrompt

    cfg = TalkConfig.load(TALK_CONFIG)
    writer = ClaudeWriter(cfg, LogoPrompt(SPEC_DIR, EXAMPLES, lambda: THINGS))
    reqs = [r for r in load_requests(REQUESTS) if a.only is None or a.only in r.ask]
    a.out.mkdir(parents=True, exist_ok=True)
    with (a.out / "rows.jsonl").open("w") as f:

        def keep(r: Row) -> None:
            f.write(json.dumps(r.__dict__ | {"usage": r.usage.__dict__, "right": r.right}) + "\n")
            f.flush()

        sim = sim_runner(a.out) if a.sim else None
        rows = asyncio.run(measure(reqs, writer, runner_check, cfg.model, sim, on_row=keep))
    (a.out / "table.md").write_text(f"model {cfg.model}, effort {cfg.effort}\n\n" + table(rows))
    print(table(rows))


if __name__ == "__main__":
    main()
