from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class LegacySelfcheckTests(unittest.TestCase):
    def test_legacy_compatibility_selfcheck_passes(self):
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        result = subprocess.run(
            [sys.executable, str(ROOT / "tests" / "legacy_selfcheck.py")],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            env=environment,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            msg=f"legacy selfcheck failed\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        self.assertIn("ALL LEGACY CHECKS PASSED", result.stdout)


if __name__ == "__main__":
    unittest.main()
