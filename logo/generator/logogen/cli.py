"""logogen write | check (LLD §15)."""

from __future__ import annotations

import sys
from pathlib import Path

from gencheck import write_or_check

from logogen import emit, emit_wire, model

ROOT = Path(__file__).resolve().parents[3]
ESP = ROOT / "firmware" / "esp32"
OUTPUTS = {
    ESP / "src" / "logo" / "generated" / "words.h": emit.render_words_h,
    ESP / "src" / "logo" / "generated" / "library.h": emit.render_library_h,
    ESP / "web" / "generated" / "words.json": emit.render_words_json,
    ESP / "test" / "test_logo_conformance" / "cases.h": emit.render_cases_h,
    ESP / "test" / "test_logo_running" / "cases.h": emit.render_running_h,
    ROOT
    / "ai-engine"
    / "src"
    / "conqueror_ai"
    / "generated"
    / "logo_wire.py": emit_wire.render_logo_wire_py,
}
STALE = "logogen: stale {path} - run: cd logo && uv run logogen write"


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    spec = model.load(ROOT)
    texts = {str(path.relative_to(ROOT)): render(spec) for path, render in OUTPUTS.items()}
    return write_or_check(
        ROOT, texts, write=cmd == "write", wrote="logogen: wrote {n} files", stale=STALE
    )


if __name__ == "__main__":
    raise SystemExit(main())
