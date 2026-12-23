"""Ask the tank on /logo (Plan T1, Tank Logo LLD §32): ask.js put into /logo, and /logo's budget raised to 38 KB
(owner 2026-12-24). Run: cd firmware/esp32 && python3 -m unittest discover -s scripts -p 'test_*.py'"""

from __future__ import annotations

import pathlib
import runpy
import unittest

PROJECT = pathlib.Path(__file__).resolve().parents[1]
_PACK = runpy.run_path(str(PROJECT / "scripts" / "pack_web.py"))


class AskPack(unittest.TestCase):
    def test_the_marker_becomes_the_script(self) -> None:
        out = _PACK["with_ask"]("<b><!--CQ:ASK--></b>", PROJECT, "/x")
        self.assertNotIn("<!--CQ:ASK-->", out)
        self.assertEqual(out.count("var Ask ="), 1)
        script = out[out.index("<script>") : out.rindex("</script>")]
        self.assertNotIn("</", script)

    def test_a_page_using_ask_without_the_marker_fails(self) -> None:
        with self.assertRaises(SystemExit):
            _PACK["with_ask"]("<script>Ask.wire({})</script>", PROJECT, "/x")

    def test_logo_carries_it_once_and_ai_not(self) -> None:
        logo = _PACK["assemble_page"](PROJECT, "/logo").decode("utf-8")
        self.assertEqual(logo.count("var Ask ="), 1)
        ai = _PACK["assemble_page"](PROJECT, "/ai").decode("utf-8")
        self.assertNotIn("var Ask =", ai)

    def test_the_logo_budget_is_38_kb(self) -> None:
        self.assertEqual(_PACK["LOGO_BUDGET"], 38 * 1024)


if __name__ == "__main__":
    unittest.main()
