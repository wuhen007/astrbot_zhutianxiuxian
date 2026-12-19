"""Run the complete pytest suite in a bounded number of local workers.

The CI workflow runs one shard per hosted runner. This local orchestrator keeps
the same disjoint shard plan while limiting concurrent Python processes to
avoid memory exhaustion on development machines.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

from run_pytest_shard import build_shards


ROOT = Path(__file__).resolve().parents[1]


def _start_shard(index: int, shard_count: int) -> subprocess.Popen:
    print(f"Starting pytest shard {index + 1}/{shard_count}", flush=True)
    return subprocess.Popen(
        [
            sys.executable,
            "tests/run_pytest_shard.py",
            "--shards",
            str(shard_count),
            "--shard-index",
            str(index),
        ],
        cwd=ROOT,
    )


def _stop_children(children: dict[int, subprocess.Popen]) -> None:
    for child in children.values():
        if child.poll() is None:
            child.terminate()
    deadline = time.monotonic() + 5
    for child in children.values():
        if child.poll() is None:
            try:
                child.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shards", type=int, default=8)
    parser.add_argument(
        "--jobs",
        type=int,
        default=2,
        help="maximum concurrent pytest processes (default: 2)",
    )
    args = parser.parse_args()
    if args.shards < 1:
        parser.error("--shards must be at least 1")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")

    try:
        shards = build_shards(args.shards)
    except (OSError, SyntaxError, RuntimeError, ValueError) as exc:
        print(f"Unable to plan pytest shards: {exc}", file=sys.stderr)
        return 2
    if any(not shard for shard in shards):
        parser.error("--shards cannot exceed the number of discovered test modules")

    worker_count = min(args.jobs, args.shards)
    print(
        f"Running {args.shards} pytest shards with at most {worker_count} local workers",
        flush=True,
    )
    pending = iter(range(args.shards))
    children: dict[int, subprocess.Popen] = {}
    failures: list[int] = []
    try:
        while True:
            while len(children) < worker_count:
                try:
                    index = next(pending)
                except StopIteration:
                    break
                try:
                    children[index] = _start_shard(index, args.shards)
                except OSError as exc:
                    print(f"Unable to start pytest shard {index + 1}: {exc}", file=sys.stderr)
                    failures.append(index)

            if not children:
                break
            finished = []
            for index, child in children.items():
                code = child.poll()
                if code is None:
                    continue
                print(f"Finished pytest shard {index + 1}/{args.shards}: exit {code}",
                      flush=True)
                if code:
                    failures.append(index)
                finished.append(index)
            for index in finished:
                children.pop(index)
            if not children and not failures:
                # Refill slots on the next loop until every shard has run.
                continue
            if not children and failures:
                break
            time.sleep(0.1)
    except KeyboardInterrupt:
        print("Interrupted; stopping active pytest shards.", file=sys.stderr, flush=True)
        _stop_children(children)
        return 130
    except BaseException:
        _stop_children(children)
        raise

    if failures:
        print(
            "Failed pytest shards: " + ", ".join(str(index + 1) for index in sorted(failures)),
            file=sys.stderr,
        )
        return 1
    print("All pytest shards passed.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
