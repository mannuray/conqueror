"""Review E-B3: one ETag per asset, from its bytes.
Run: cd firmware/esp32 && python3 -m unittest discover -s scripts -p 'test_*.py'"""

from __future__ import annotations

import pathlib
import runpy
import shutil
import tempfile
import unittest

PROJECT = pathlib.Path(__file__).resolve().parents[1]
_PACK = runpy.run_path(str(PROJECT / "scripts" / "pack_web.py"))


class Etag(unittest.TestCase):
    def test_tag_is_quoted_and_follows_the_bytes(self) -> None:
        a = _PACK["etag"](b"page one")
        self.assertEqual(a, _PACK["etag"](b"page one"))
        self.assertNotEqual(a, _PACK["etag"](b"page two"))
        self.assertTrue(a.startswith('"') and a.endswith('"') and len(a) == 18)

    def test_every_asset_has_its_tag_in_the_header(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = pathlib.Path(tmp) / "p"
            shutil.copytree(PROJECT / "web", dst / "web")
            (dst / "src" / "generated").mkdir(parents=True)
            shutil.copy(PROJECT / "src" / "generated" / "help_protocol.html", dst / "src" / "generated")
            _PACK["build"](dst)
            header = (dst / "build" / "web_assets.h").read_text(encoding="utf-8")
        rows = [line for line in header.splitlines() if line.startswith('  {"/')]
        self.assertGreaterEqual(len(rows), 7)
        for row in rows:
            self.assertRegex(row, r', "\\"[0-9a-f]{16}\\""\},$')


if __name__ == "__main__":
    unittest.main()
