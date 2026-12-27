"""A sim run's results as data (Plan K6, AI engine LLD §42.2, review S2): `result.json` beside the recording -
every word's row (words the bridge ended too), the run's totals, the runner's end line (virtual time) and the
slow ticks. `compare.py` reads it; a file without totals is no result."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, cast

RESULT_FILE = "result.json"


def _totals() -> dict[str, int]:
    return {"touches": 0, "visited": 0}


def _slow() -> dict[str, float]:
    return {"count": 0, "max_ms": 0.0}


@dataclass
class SimResult:
    words: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    totals: dict[str, int] = field(default_factory=_totals)
    end: dict[str, object] | None = None
    slow_ticks: dict[str, float] = field(default_factory=_slow)

    def word(self, row: dict[str, object]) -> None:
        self.words.append(row)

    def set_totals(self, touches: int, visited: int) -> None:
        self.totals = {"touches": touches, "visited": visited}

    def write(self, folder: Path) -> None:
        """Whole or not at all: written beside, then renamed (the engine may be stopped at any moment)."""
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / (RESULT_FILE + ".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=1))
        os.replace(tmp, folder / RESULT_FILE)


def read_result(folder: Path) -> SimResult | None:
    f = folder / RESULT_FILE
    if not f.exists():
        return None
    try:
        got: dict[str, Any] = json.loads(f.read_text())
    except json.JSONDecodeError:
        return None
    totals = got.get("totals")
    if not isinstance(totals, dict):
        return None
    words = cast("list[dict[str, object]]", got.get("words") or [])
    slow = cast("dict[str, float]", got.get("slow_ticks") or {})
    return SimResult(list(words), dict(cast("dict[str, int]", totals)), got.get("end"), dict(slow))
