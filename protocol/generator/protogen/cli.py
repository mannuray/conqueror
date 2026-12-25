"""protogen command line: write | check | diff."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from gencheck import write_or_check

from .diff import cmd_diff
from .emit_cpp import emit_cpp
from .emit_docs import emit_docs
from .emit_help import emit_help
from .emit_limits import emit_limits_cpp, emit_limits_python
from .emit_names import emit_names
from .emit_python import emit_python
from .emit_vectors import emit_vectors_cpp, emit_vectors_json
from .loader import load
from .model import ProtocolModel
from .validator import validate

OUTPUTS: dict[str, Callable[[ProtocolModel], str]] = {
    "protocol/python/conqueror_protocol/generated.py": emit_python,
    "firmware/uno/src/generated/cq_protocol.h": emit_cpp,
    "protocol/vectors/frames.json": emit_vectors_json,
    "protocol/tests/cpp/generated_vectors_test.cpp": emit_vectors_cpp,
    "docs/protocol/reference.md": emit_docs,
    "firmware/esp32/src/generated/help_protocol.html": emit_help,
    "firmware/esp32/src/generated/cq_protocol_names.h": emit_names,
    "firmware/esp32/src/generated/bridge_limits.h": emit_limits_cpp,
    "ai-engine/src/conqueror_ai/generated/bridge_limits.py": emit_limits_python,
}

DEFAULT_ROOT = Path(__file__).resolve().parents[3]


def _load_valid(root: Path) -> ProtocolModel | None:
    model = load(root / "protocol" / "defs")
    issues = validate(model)
    for issue in issues:
        print(f"protogen: {issue}", file=sys.stderr)
    return None if issues else model


def render_all(model: ProtocolModel) -> dict[str, str]:
    return {rel: emit(model) for rel, emit in OUTPUTS.items()}


def cmd_write(root: Path) -> int:
    return _write_or_check(root, write=True)


def cmd_check(root: Path) -> int:
    return _write_or_check(root, write=False)


def _write_or_check(root: Path, *, write: bool) -> int:
    model = _load_valid(root)
    if model is None:
        return 1
    return write_or_check(
        root,
        render_all(model),
        write=write,
        wrote="protogen: wrote {n} files",
        stale="protogen: stale or missing {path} (run: uv run protogen write)",
        stale_to=sys.stderr,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="protogen")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("write", help="regenerate all outputs")
    sub.add_parser("check", help="fail if outputs are stale or defs invalid")
    diff = sub.add_parser("diff", help="detect breaking changes against a git ref")
    diff.add_argument("--against", required=True)
    args = parser.parse_args(argv)
    root: Path = args.root
    if args.cmd == "write":
        return cmd_write(root)
    if args.cmd == "check":
        return cmd_check(root)
    return cmd_diff(root, args.against)


if __name__ == "__main__":
    raise SystemExit(main())
