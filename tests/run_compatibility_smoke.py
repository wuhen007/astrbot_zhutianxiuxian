"""Run the small cross-platform packaging and plugin import smoke set."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
COMPATIBILITY_TESTS = (
    "tests/test_content_logger_policy.py",
    "tests/test_plugin_data.py",
    "tests/test_plugin_entrypoint_smoke.py",
)


def main() -> int:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *COMPATIBILITY_TESTS],
        cwd=ROOT,
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
