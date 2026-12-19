"""Run the fast local regression and packaging gate used on every push."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
QUICK_TESTS = (
    "tests/test_ci_contracts.py",
    "tests/test_pytest_suite_runner.py",
    "tests/test_issue_4_regression.py",
    "tests/test_content_logger_policy.py",
    "tests/test_command_argument_tail.py",
    "tests/test_player_lock_pool.py",
    "tests/test_db_transaction_isolation.py",
    "tests/test_plugin_data.py",
    "tests/test_number_format.py",
    "tests/test_status_overview.py",
    "tests/test_plugin_entrypoint_smoke.py",
    "tests/test_daily_action_buttons.py",
    "tests/test_template_rendering.py",
    "tests/test_cultivation_efficiency_contracts.py",
    "tests/test_original_dungeon_battle_contracts.py",
    "tests/test_start_charge_regressions.py",
    "tests/test_author_contact_rate_limit.py",
    "tests/test_addiction_auto_settlement.py",
    "tests/test_reported_issue_fixes.py",
)


def main() -> int:
    compile_result = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", "main.py", "ui_kit.py", "core", "infra"],
        cwd=ROOT,
        check=False,
    )
    if compile_result.returncode:
        return compile_result.returncode
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *QUICK_TESTS],
        cwd=ROOT,
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
