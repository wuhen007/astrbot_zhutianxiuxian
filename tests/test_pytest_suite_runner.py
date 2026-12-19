from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

import run_pytest_suite


class _FakeProcess:
    def __init__(self, *, finish_after=2):
        self.finish_after = finish_after
        self.poll_count = 0
        self.terminated = False
        self.killed = False

    def poll(self):
        self.poll_count += 1
        if self.terminated:
            return -15
        if self.killed:
            return -9
        return 0 if self.poll_count >= self.finish_after else None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        del timeout
        return self.poll()

    def kill(self):
        self.killed = True


class PytestSuiteRunnerTests(unittest.TestCase):
    def test_runs_all_shards_without_exceeding_worker_limit(self):
        started = []
        processes = []

        def start(index, _shard_count):
            started.append(index)
            process = _FakeProcess()
            processes.append(process)
            return process

        with patch.object(sys, "argv", ["run_pytest_suite", "--shards", "4", "--jobs", "2"]), \
                patch.object(run_pytest_suite, "_start_shard", side_effect=start), \
                patch.object(run_pytest_suite.time, "sleep", return_value=None):
            result = run_pytest_suite.main()

        self.assertEqual(result, 0)
        self.assertEqual(started, [0, 1, 2, 3])
        self.assertEqual(len(processes), 4)

    def test_keyboard_interrupt_stops_active_shards_and_skips_queued_work(self):
        started = []
        processes = []

        def start(index, _shard_count):
            started.append(index)
            process = _FakeProcess(finish_after=100)
            processes.append(process)
            return process

        with patch.object(sys, "argv", ["run_pytest_suite", "--shards", "4", "--jobs", "1"]), \
                patch.object(run_pytest_suite, "_start_shard", side_effect=start), \
                patch.object(run_pytest_suite.time, "sleep", side_effect=KeyboardInterrupt):
            result = run_pytest_suite.main()

        self.assertEqual(result, 130)
        self.assertEqual(started, [0])
        self.assertTrue(processes[0].terminated or processes[0].killed)


if __name__ == "__main__":
    unittest.main()
