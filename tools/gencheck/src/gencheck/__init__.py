"""The one write / check loop of the repo's generators (review 2026-12-14 U10): protogen and logogen render their
outputs, then this writes them (UTF-8) or checks them byte for byte. Each keeps its own messages."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO


def write_or_check(
    root: Path,
    outputs: Mapping[str, str],
    *,
    write: bool,
    wrote: str,
    stale: str,
    stale_to: TextIO | None = None,
) -> int:
    """outputs: each file's path relative to root -> its text. write: write them all and print `wrote` (with {n},
    the number of files); else print `stale` (with {path}) for each missing or different file to stale_to (stdout
    when None) and give 1 if any, else 0."""
    if write:
        for rel, text in outputs.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        print(wrote.format(n=len(outputs)))
        return 0
    bad = [
        rel
        for rel, text in outputs.items()
        if not (root / rel).exists() or (root / rel).read_text(encoding="utf-8") != text
    ]
    for rel in bad:
        print(stale.format(path=rel), file=stale_to or sys.stdout)
    return 1 if bad else 0
