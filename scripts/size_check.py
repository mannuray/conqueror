#!/usr/bin/env python3
"""Size guard (coding standard §3.1, bridge LLD R15.10): files <= 400 lines, functions <= 40 NLOC, CCN <= 10,
<= 4 parameters (design-notes §313: parameters and the Python sources added 2026-12-24).

Checks firmware/esp32/src and firmware/uno/src (generated code excluded) and the Python packages and tools (PY_DIRS,
tests and generated code excluded) with lizard; and the web pages' own files
(firmware/esp32/web/*.html, *.js, *.css - review S-W1) by lines, with their own budgets below. Exceptions live in
scripts/size_allow.txt as `path:function  # reason` or `path  # reason`; `path:function@params` allows only the
parameter count. --baseline prints today's offenders
in that format (used once to seed the list).
"""

from __future__ import annotations

import csv
import io
import pathlib
import subprocess
import sys
from dataclasses import dataclass

ROOT = pathlib.Path(__file__).resolve().parents[1]
DIRS = ["firmware/esp32/src", "firmware/uno/src"]
PY_DIRS = ["ai-engine/src", "protocol/generator", "protocol/python", "logo/generator", "tools", "scripts"]
MAX_FILE, MAX_NLOC, MAX_CCN, MAX_PARAMS = 400, 40, 10, 4
WEB_DIR = "firmware/esp32/web"
# The web files' line budgets (review S-W1, 2026-12-15): the same 400 lines as C++, and one budget per page already
# over it, set from its lines that day (in brackets) with ~5 % headroom. The policy is the page-size budgets'
# (firmware/esp32/scripts/pack_web.py): a budget is never raised to let a change in - the change pays for itself first
# (shared code instead of copies, a part moved to its own file). Only the owner raises one, for a new feature a page
# cannot fit otherwise, and the raise is written next to it with the plan and date.
WEB_BUDGETS = {
    f"{WEB_DIR}/logo.html": 780,  # [737]
    f"{WEB_DIR}/ai.html": 920,  # [873]
    f"{WEB_DIR}/basic_drive.html": 980,  # [936]
    f"{WEB_DIR}/settings.html": 1050,  # [999]
}


@dataclass(frozen=True)
class Fn:
    file: str
    name: str
    nloc: int
    ccn: int
    params: int = 0


def parse_allow(text: str) -> set[str]:
    out: set[str] = set()
    for line in text.splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry:
            out.add(entry)
    return out


def violations(fns: list[Fn], file_lines: dict[str, int], allow: set[str]) -> list[str]:
    out: list[str] = []
    for path, n in sorted(file_lines.items()):
        if n > MAX_FILE and path not in allow:
            out.append(f"{path}  {n} lines > {MAX_FILE}")
    for f in fns:
        key = f"{f.file}:{f.name}"
        if key in allow:
            continue
        if f.nloc > MAX_NLOC:
            out.append(f"{key}  nloc {f.nloc} > {MAX_NLOC}")
        if f.ccn > MAX_CCN:
            out.append(f"{key}  ccn {f.ccn} > {MAX_CCN}")
        if f.params > MAX_PARAMS and f"{key}@params" not in allow:
            out.append(f"{key}  params {f.params} > {MAX_PARAMS}")
    return out


def web_violations(file_lines: dict[str, int]) -> list[str]:
    """A web file over its budget (WEB_BUDGETS, else MAX_FILE lines)."""
    out: list[str] = []
    for path, n in sorted(file_lines.items()):
        limit = WEB_BUDGETS.get(path, MAX_FILE)
        if n > limit:
            out.append(f"{path}  {n} lines > {limit}")
    return out


def web_sources() -> dict[str, int]:
    """The web pages' own files (not web/generated, not web/test) and their lines."""
    files = sorted(p for p in (ROOT / WEB_DIR).glob("*") if p.suffix in {".html", ".js", ".css"})
    return {str(p.relative_to(ROOT)): len(p.read_text(encoding="utf-8").splitlines()) for p in files}


def sources() -> list[pathlib.Path]:
    out: list[pathlib.Path] = []
    for d in DIRS:
        for p in sorted((ROOT / d).rglob("*")):
            if p.suffix in {".cpp", ".h"} and "generated" not in p.parts:
                out.append(p)
    return out


def real_params(count: int, long_name: str) -> int:
    """lizard's parameter count without a Python method's self / cls."""
    first = long_name.partition("(")[2].strip().split(",")[0].split(":")[0].strip()
    return count - 1 if first in {"self", "cls"} else count


def py_sources() -> list[pathlib.Path]:
    """The hand-written Python: packages, generators, tools and scripts - not tests, not generated code."""
    out: list[pathlib.Path] = []
    for d in PY_DIRS:
        for p in sorted((ROOT / d).rglob("*.py")):
            skip = {"tests", "generated", ".venv", "node_modules"} & set(p.parts) or p.name.startswith("test_")
            if not skip and "generated" not in p.name:
                out.append(p)
    return out


def measure(files: list[pathlib.Path], lang: str = "cpp") -> tuple[list[Fn], dict[str, int]]:
    cmd = ["uvx", "lizard@1.24.1", "--csv", "-l", lang, *map(str, files)]
    text = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    fns: list[Fn] = []
    for row in csv.reader(io.StringIO(text)):  # NLOC,CCN,token,PARAM,length,location,file,function,long_name,start,end
        rel = str(pathlib.Path(row[6]).resolve().relative_to(ROOT))
        fns.append(Fn(file=rel, name=row[7], nloc=int(row[0]), ccn=int(row[1]), params=real_params(int(row[3]), row[8])))
    lines = {str(p.relative_to(ROOT)): len(p.read_text(encoding="utf-8").splitlines()) for p in files}
    return fns, lines


def main() -> int:
    fns, lines = measure(sources())
    py_fns, py_lines = measure(py_sources(), "python")
    fns, lines = fns + py_fns, lines | py_lines
    allow = parse_allow((ROOT / "scripts" / "size_allow.txt").read_text(encoding="utf-8"))
    if "--baseline" in sys.argv:  # today's offenders not yet allowed, in the allow list's format
        for v in violations(fns, lines, allow):
            key, what = v.split("  ")[0], v.split("  ")[1]
            print(f"{key}@params" if what.startswith("params") else key)
        return 0
    bad = violations(fns, lines, allow) + web_violations(web_sources())
    for v in bad:
        print(f"size_check: {v}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
