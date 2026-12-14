"""Every served file has a size budget (review S-W1). Run: cd firmware/esp32 && python3 -m unittest discover -s scripts
-p 'test_*.py'"""

from __future__ import annotations

import gzip
import os
import pathlib
import runpy
import shutil
import tempfile
import unittest

PROJECT = pathlib.Path(__file__).resolve().parents[1]
_PACK = runpy.run_path(str(PROJECT / "scripts" / "pack_web.py"))


class ManifestBudget(unittest.TestCase):
    def test_the_manifest_fits_today(self) -> None:
        self.assertEqual(_PACK["MANIFEST_BUDGET"], 384)
        data = (PROJECT / "web" / "manifest.webmanifest").read_bytes()
        self.assertLessEqual(len(gzip.compress(data, compresslevel=9, mtime=0)), 384)

    def test_a_manifest_over_it_fails_the_build(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            shutil.copytree(PROJECT / "web", root / "web")
            shutil.copytree(PROJECT / "src" / "generated", root / "src" / "generated")
            big = os.urandom(1024)  # does not compress
            (root / "web" / "manifest.webmanifest").write_bytes(big)
            with self.assertRaises(SystemExit) as e:
                _PACK["build"](root)
            self.assertIn("/manifest.webmanifest", str(e.exception))


if __name__ == "__main__":
    unittest.main()
