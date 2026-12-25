"""玩家文档模型与创建逻辑（纯函数，无 IO）。"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping
from datetime import date
import time
from typing import Any

from pydantic import BaseModel, Field, model_validator

DEFAULT_REALM_TABLE = "Level/练气境界"
DEFAULT_OPENING_POTENTIAL = 300


class PlayerDoc(BaseModel):
    """玩家聚合文档。后续系统（命格/纳戒/小世界…）只往 ext 里加键，不再改表。"""

    uid: str
    name: str = ""
    realm_table: str = DEFAULT_REALM_TABLE
    realm_index: int = 0
    physique_index: int = 0   # 炼体轨（0-based，对齐原版 Physique_id-1，表：Level/炼体境界）
    exp: int = 0
    stones: int = 0
    state: str = "空闲"
    state_start: float = 0.0
    created_at: float = Field(default_factory=time.time)
    ext: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def migrate_legacy_proficiency(self) -> "PlayerDoc":
        merge_legacy_proficiency(self.ext)
        return self


def _proficiency_values(raw: Any, *, cap: int | None = None) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        return {}
    values: dict[str, int] = {}
    for raw_name, raw_value in raw.items():
        name = str(raw_name).strip()
        if not name:
            continue
        try:
            value = float(raw_value)
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(value):
            continue
        amount = max(0, math.floor(value))
        values[name] = min(amount, cap) if cap is not None else amount
    return values


def _daily_state(raw: Any, *, legacy: bool) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    day = str(raw.get("日期" if legacy else "date") or "").strip()
    try:
        date.fromisoformat(day)
    except ValueError:
        return None
    gains = raw.get("收益" if legacy else "gains")
    if not isinstance(gains, Mapping):
        return None
    return {"date": day, "gains": _proficiency_values(gains, cap=20)}


def merge_legacy_proficiency(ext: dict[str, Any]) -> None:
    """Merge original proficiency into missing Python keys without replacing Python progress."""
    legacy = ext.get("legacy_source")
    if not isinstance(legacy, Mapping):
        return

    old_prof = _proficiency_values(legacy.get("功法熟练度"), cap=1000)
    current_prof = ext.get("prof")
    if old_prof:
        current_prof = dict(current_prof) if isinstance(current_prof, Mapping) else {}
        for name, value in old_prof.items():
            current_prof.setdefault(name, value)
        ext["prof"] = current_prof

    old_daily = _daily_state(legacy.get("功法熟练度每日"), legacy=True)
    if old_daily is None:
        return
    raw_current_daily = ext.get("prof_daily")
    if raw_current_daily is None:
        ext["prof_daily"] = old_daily
        return
    current_daily = _daily_state(raw_current_daily, legacy=False)
    if current_daily is None:
        return
    if current_daily["date"] == old_daily["date"]:
        raw_gains = raw_current_daily.get("gains")
        merged = dict(raw_gains)
        for name, value in old_daily["gains"].items():
            existing = merged.get(name)
            try:
                existing_number = float(existing) if existing is not None else None
            except (TypeError, ValueError, OverflowError):
                continue
            if existing_number is None or not math.isfinite(existing_number):
                merged[name] = value
            else:
                merged[name] = max(existing_number, value)
        ext["prof_daily"] = {**raw_current_daily, "gains": merged}
    elif old_daily["date"] > current_daily["date"]:
        # ISO date keys sort chronologically; the newer day's allowance is authoritative.
        ext["prof_daily"] = old_daily


def create_player(
    uid: str,
    name: str,
    level_table: list[dict],
    linggen_table: list[dict] | None = None,
    rng: random.Random | None = None,
) -> PlayerDoc:
    """创建初始玩家：从第 0 境开始，并按原版概率生成初始灵根。"""
    entry = level_table[0] if level_table else {}
    ext = {
        "base_attack": entry.get("基础攻击", 0),
        "base_defense": entry.get("基础防御", 0),
        "base_hp": entry.get("基础血量", 0),
        # Source UserStart.js initializes DEFAULT_OPENING_POTENTIAL (300).
        "potential": DEFAULT_OPENING_POTENTIAL,
        # New saves carry the source default explicitly; old imported/test
        # documents without this field retain their pre-heart behavior until
        # the shared dao-heart system initializes them.
        "daoxin": 100,
    }
    if linggen_table:
        # 延迟导入避免 player 与灵根纯函数模块之间形成导入环。
        from . import linggen

        ext["linggen"] = linggen.roll(linggen_table, rng or random.Random())
    return PlayerDoc(
        uid=uid,
        name=name,
        realm_index=0,
        stones=100,
        ext=ext,
    )


def realm_entry(doc: PlayerDoc, level_table: list[dict]) -> dict:
    """玩家当前境界条目；表越界时回退到最后一境。"""
    if not level_table:
        return {}
    i = min(max(doc.realm_index, 0), len(level_table) - 1)
    return level_table[i]


def next_realm_entry(doc: PlayerDoc, level_table: list[dict]) -> dict | None:
    i = doc.realm_index + 1
    return level_table[i] if 0 < i < len(level_table) else None
