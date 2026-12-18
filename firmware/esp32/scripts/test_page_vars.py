"""Each page's own script declares a name once at its top level (Plan C1 final review C1: /logo's `want` was both the
program-open token and the AI feed's word). Run: cd firmware/esp32 && python3 -m unittest discover -s scripts -p 'test_*.py'"""

from __future__ import annotations

import collections
import pathlib
import re
import unittest

WEB = pathlib.Path(__file__).resolve().parents[1] / "web"
VAR_LINE = re.compile(r"^  var (.*)$", re.MULTILINE)  # the page function's own top level (2 spaces in)
NAME = re.compile(r"(?:^|,)\s*([A-Za-z_$][\w$]*)\s*(?==|,|;)")


def top_level_names(text: str) -> list[str]:
    names: list[str] = []
    for line in VAR_LINE.findall(text):
        stmt = line.split("//")[0]
        depth, flat = 0, []
        for ch in stmt:  # commas inside (), [] or {} are not between declarations
            depth += ch in "([{"
            depth -= ch in ")]}"
            flat.append(ch if depth == 0 else " ")
        names += NAME.findall("".join(flat))
    return names


class PageVars(unittest.TestCase):
    def test_a_clash_is_found(self) -> None:
        self.assertEqual(top_level_names("  var a = 0, want = 0;\n  var want = null, b = [1, 2];\n"), ["a", "want", "want", "b"])

    def test_each_page_declares_a_name_once(self) -> None:
        for page in ("logo.html", "ai.html"):
            counts = collections.Counter(top_level_names((WEB / page).read_text(encoding="utf-8")))
            self.assertEqual([n for n, c in counts.items() if c > 1], [], page)
