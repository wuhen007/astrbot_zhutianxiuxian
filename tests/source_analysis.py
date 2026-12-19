"""Shared, read-only source analysis helpers for repository contract tests."""

from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def main_source() -> str:
    """Read the large plugin entrypoint once per pytest worker."""
    return (ROOT / "main.py").read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def main_ast() -> ast.Module:
    """Return one shared, read-only syntax tree per pytest worker."""
    return ast.parse(main_source(), filename=str(ROOT / "main.py"))
