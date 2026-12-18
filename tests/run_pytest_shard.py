"""Run a deterministic, approximately balanced shard of the pytest suite."""

from __future__ import annotations

import argparse
import ast
import math
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = ROOT / "tests"


def _test_count(path: Path) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    count = 0
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            count += node.name.startswith("test_")
        elif isinstance(node, ast.ClassDef):
            count += sum(
                isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                and member.name.startswith("test_")
                for member in node.body
            )
    return count


def _weight(path: Path) -> int:
    # Test count balances ordinary modules; source size helps avoid putting a
    # few long scenario tests together in the same shard.
    return max(1, _test_count(path), math.ceil(path.stat().st_size / 2048))


def build_shards(shard_count: int) -> list[list[tuple[Path, int]]]:
    if shard_count < 1:
        raise ValueError("shard count must be at least one")

    files = sorted(TEST_ROOT.rglob("test_*.py"), key=lambda item: item.as_posix())
    if not files:
        raise RuntimeError(f"no pytest modules found under {TEST_ROOT}")

    weights = [(path, _weight(path)) for path in files]
    shards: list[list[tuple[Path, int]]] = [[] for _ in range(shard_count)]
    totals = [0] * shard_count
    for item in sorted(weights, key=lambda pair: (-pair[1], pair[0].as_posix())):
        target = min(range(shard_count), key=lambda index: (totals[index], index))
        shards[target].append(item)
        totals[target] += item[1]
    return shards


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shards", type=int, default=8)
    parser.add_argument("--shard-index", type=int)
    parser.add_argument("--list", action="store_true", help="show the deterministic plan")
    args = parser.parse_args()

    if args.shards < 1:
        parser.error("--shards must be at least 1")
    if not args.list and args.shard_index is None:
        parser.error("--shard-index is required unless --list is used")
    if args.shard_index is not None and not 0 <= args.shard_index < args.shards:
        parser.error("--shard-index must be between 0 and --shards - 1")

    try:
        shards = build_shards(args.shards)
    except (OSError, SyntaxError, RuntimeError, ValueError) as exc:
        print(f"Unable to plan pytest shards: {exc}", file=sys.stderr)
        return 2

    if args.list:
        total_files = sum(len(shard) for shard in shards)
        print(f"{total_files} test modules across {len(shards)} shards")
        for index, shard in enumerate(shards):
            print(f"shard {index}: {len(shard)} modules, estimated weight {sum(weight for _, weight in shard)}")
        return 0

    shard = shards[args.shard_index]
    if not shard:
        print(f"shard {args.shard_index} has no test modules", file=sys.stderr)
        return 2

    paths = [str(path.relative_to(ROOT)) for path, _weight in shard]
    print(
        f"Running shard {args.shard_index + 1}/{args.shards}: "
        f"{len(paths)} modules, estimated weight {sum(weight for _, weight in shard)}",
        flush=True,
    )
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *paths], cwd=ROOT, check=False
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
