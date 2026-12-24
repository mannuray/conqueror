"""Every example program in the prompt checks clean with the tank's own checker (Plan T1 Task 2): the
laptop build of the tank's runner, `cq-logo-run --check`. Skipped when it is not built
(tools/sim/build_runner.sh)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from conqueror_ai.app.talk_prompt import EXAMPLES, load_examples

RUNNER = Path(__file__).resolve().parents[2] / "tools" / "sim" / "bin" / "cq-logo-run"
THINGS = "ball,car,cup"

pytestmark = pytest.mark.skipif(not RUNNER.exists(), reason="cq-logo-run not built (build_runner.sh)")
PROGRAMS = [e for e in load_examples(EXAMPLES) if e.program is not None]


@pytest.mark.parametrize("example", PROGRAMS, ids=lambda e: e.ask[:40])
def test_every_example_program_checks_clean(example: object, tmp_path: Path) -> None:
    from conqueror_ai.app.talk_prompt import Example

    assert isinstance(example, Example) and example.program is not None
    src = tmp_path / "p.logo"
    src.write_text(example.program)
    lib = "on" if example.library else "off"
    out = subprocess.run(
        [str(RUNNER), "--check", str(src), "--library", lib, "--things", THINGS],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 0, out.stdout[:600]
