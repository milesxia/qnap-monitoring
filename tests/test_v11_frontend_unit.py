"""Runs the frontend's pure-logic unit tests (node:test) as part of the Python suite."""
from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


@unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
class FrontendUnitTests(unittest.TestCase):
    def test_node_unit_tests_pass(self):
        files = sorted(str(path) for path in (FRONTEND / "tests").glob("*.test.mjs"))
        self.assertTrue(files, "no frontend unit tests found")
        result = subprocess.run(["node", "--test", *files], cwd=FRONTEND, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
