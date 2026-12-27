"""The clock seam (Plan K6 Task 2, AI engine LLD §42.2): the engine reads the running event loop's clock,
which on the normal loop is time.monotonic() - so a virtual-time loop moves every timer on the sim's path."""

from __future__ import annotations

import ast
import asyncio
import time
from pathlib import Path

from conqueror_ai.adapters.clock import now_s

SRC = Path(__file__).resolve().parents[1] / "src" / "conqueror_ai"
SIM_PATH = [
    "adapters/lease_driver.py",
    "adapters/frame_pacer.py",
    "adapters/skill_link.py",
    "app/runner.py",
    "app/game_serve.py",
    "app/asker.py",
    "app/serve.py",
    "app/feed.py",
    "app/home.py",
    "app/sim_serve.py",
]


class OffsetLoop(asyncio.SelectorEventLoop):
    def time(self) -> float:
        return super().time() + 1000.0


def test_now_s_is_the_loops_time() -> None:
    async def read() -> tuple[float, float]:
        return now_s(), asyncio.get_running_loop().time()

    loop = OffsetLoop()
    try:
        got, loop_t = loop.run_until_complete(read())
    finally:
        loop.close()
    assert abs(got - loop_t) < 0.05 and got - time.monotonic() > 999.0


def test_now_s_without_a_loop_is_monotonic() -> None:
    assert abs(now_s() - time.monotonic()) < 0.05


def test_the_sim_path_has_no_direct_clock_reads() -> None:
    """A missed read would mix the real clock with the virtual one (an asker deadline that never comes)."""
    for rel in SIM_PATH:
        tree = ast.parse((SRC / rel).read_text())
        bad = [
            n.lineno
            for n in ast.walk(tree)
            if isinstance(n, ast.Attribute)
            and n.attr == "monotonic"
            and isinstance(n.value, ast.Name)
            and n.value.id == "time"
        ]
        assert not bad, f"{rel}: time.monotonic at lines {bad}"
