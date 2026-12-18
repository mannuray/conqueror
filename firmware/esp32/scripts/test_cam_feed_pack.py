"""Tests of the shared camera script put into /ai and /logo (Plan C1, Tank Logo LLD §30). Run: cd firmware/esp32 && python3 -m unittest discover -s scripts -p 'test_*.py'"""

from __future__ import annotations

import pathlib
import runpy
import unittest

PROJECT = pathlib.Path(__file__).resolve().parents[1]
_PACK = runpy.run_path(str(PROJECT / "scripts" / "pack_web.py"))


class CamFeedPack(unittest.TestCase):
    def test_the_marker_becomes_the_script(self) -> None:
        out = _PACK["with_cam_feed"]("<b><!--CQ:CAMFEED--></b>", PROJECT, "/x")
        self.assertNotIn("<!--CQ:CAMFEED-->", out)
        self.assertEqual(out.count("var CamFeed ="), 1)
        script = out[out.index("<script>") : out.rindex("</script>")]
        self.assertNotIn("</", script)

    def test_a_page_using_camfeed_without_the_marker_fails(self) -> None:
        with self.assertRaises(SystemExit):
            _PACK["with_cam_feed"]("<script>CamFeed.drawBoxes()</script>", PROJECT, "/x")

    def test_a_page_without_either_is_left_as_it_is(self) -> None:
        self.assertEqual(_PACK["with_cam_feed"]("<b></b>", PROJECT, "/x"), "<b></b>")

    def test_ai_and_logo_carry_it_once(self) -> None:
        for page in ("/ai", "/logo"):
            text = _PACK["assemble_page"](PROJECT, page).decode("utf-8")
            self.assertEqual(text.count("var CamFeed ="), 1, page)
