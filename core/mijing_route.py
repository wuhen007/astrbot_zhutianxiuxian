"""Early human-secret route advancement (source stages 1 through 9).

The full Mijing progression has several later dedicated calamity/road gates.
This module covers source route steps without using the unrelated 64-step
main-realm breakthrough API. Stage 6 (Four Extremes) remains in the host because
the source route has an asynchronous Saint-body guardian event there. The source
route has three early direct branches (苦海, 道宫, 化龙) that return before the generic
Mijing resource check and debit; only命泉、神桥、彼岸
and仙台 steps pay the Mijing exponential cost and its era / question-fortune modifiers.
"""

from __future__ import annotations

from copy import deepcopy
import math
import time
from collections.abc import Mapping
from typing import Any

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number

from . import extra_cultivation, yuanshi
from .wallet import set_xueqi, xueqi

BASE_COST = 250_000
OPENING_ITEM = "百草液"
OPENING_AMOUNT = 10
DAO_GONG_SOURCE_COST = 1_000_000
FOUR_EXTREMES_SOURCE_COST = 10_000_000
DRAGON_MARROW = "龙髓"
DRAGON_MARROW_AMOUNT = 9

FULL_SCRIPTURES = frozenset({
    "虚空经", "恒宇经", "自然大道", "妖帝古经", "无始经", "太阳真经", "太阴真经",
    "万龙古经", "乱古经", "不灭天功", "吞天魔功", "永恒终极剑道", "西皇经",
    "摇光圣典", "羽化仙经",
})
SCRIPTURES: dict[str, tuple[str, ...]] = {
    "轮海": ("道经·轮海卷", "西皇经·轮海卷", "摇光经·轮海卷"),
    "道宫": ("西皇经·道宫卷", "摇光经·道宫卷"),
    "化龙": ("太皇经·化龙卷",),
    "仙台": ("太阴真经·仙台卷", "太阳真经·仙台卷"),
}
REALM_NAMES = {
    1: "普通人", 2: "轮海秘境·苦海", 3: "轮海秘境·命泉",
    4: "轮海秘境·神桥", 5: "轮海秘境·彼岸", 6: "道宫秘境",
    7: "四极秘境", 8: "化龙秘境", 9: "仙台秘境·第一境",
    10: "仙台秘境·大能",
}


def _inventory_count(inventory: Mapping[str, Any], name: str) -> int:
    try:
        return max(0, int(inventory.get(name, 0) or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _learned(doc: Any) -> set[str]:
    ext = getattr(doc, "ext", {}) or {}
    values = ext.get("gongfa") if isinstance(ext, Mapping) else None
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    if isinstance(legacy, Mapping):
        values = list(values or []) + list(legacy.get("学习的功法") or legacy.get("功法") or [])
    return {str(value) for value in (values or []) if str(value or "").strip()}


def _required_scripture(doc: Any, realm: str) -> str:
    learned = _learned(doc)
    for name in sorted(FULL_SCRIPTURES):
        if name in learned:
            return name
    return next((name for name in SCRIPTURES.get(realm, ()) if name in learned), "")


def _fortune_cost(doc: Any, amount: int, now: float) -> int:
    ext = getattr(doc, "ext", {}) or {}
    fortune = ext.get("red_dust_fortune") if isinstance(ext, Mapping) else None
    if not isinstance(fortune, Mapping):
        legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
        fortune = legacy.get("红尘仙缘签") if isinstance(legacy, Mapping) else None
    if not isinstance(fortune, Mapping) or fortune.get("type") != "question":
        return int(amount)
    try:
        expires = float(fortune.get("expiresAt", fortune.get("expires_at", 0)) or 0)
    except (TypeError, ValueError, OverflowError):
        return int(amount)
    if expires > 1_000_000_000_000:
        expires /= 1000
    return int(math.ceil(amount * 0.8)) if expires > float(now) else int(amount)


def generic_energy_cost(doc: Any, level: int, era_cost_factor: float,
                        now: float | None = None) -> int:
    """Source Level.js #证道: ceil(250,000 × 2^Mijing level × era), then fortune."""
    now = time.time() if now is None else float(now)
    base = int(math.ceil(BASE_COST * (2 ** max(1, int(level)))
                         * max(0.1, float(era_cost_factor))))
    return _fortune_cost(doc, base, now)


def question_cost(doc: Any, amount: int, now: float | None = None) -> int:
    """Apply the source question-fortune discount to one Mijing resource cost."""
    now = time.time() if now is None else float(now)
    return _fortune_cost(doc, int(amount), now)


def breakthrough(doc: Any, inventory: Mapping[str, Any] | None = None, *,
                 era_cost_factor: float = 1.0,
                 now: float | None = None) -> tuple[bool, str, dict[str, int], Any]:
    """Attempt one Mijing progression step and return a transaction-ready copy.

    The host handles route-entry gates and the asynchronous level-7 guardian
    encounter. This pure helper covers 1→6 and 7→10; all other states return a
    source-specific gate instead of falling through to the ordinary main realm.
    """
    updated = deepcopy(doc)
    inventory = inventory or {}
    now = time.time() if now is None else float(now)
    entered, entry_msg, _ = extra_cultivation.begin_track(updated, "mijing")
    if not entered:
        return False, entry_msg, {}, doc
    level = extra_cultivation.level_of(updated, "mijing")
    if level == 6:
        return False, "【四极秘境】此阶段需要进入专属护道结算；本次未扣除资源。", {}, doc
    if level >= 10:
        return False, (f"【人体秘境·第 {level} 境】此阶段由专属劫关/证道路线承接，"
                       "当前早期冲关没有扣除资源。"), {}, doc

    delta: dict[str, int] = {}
    target = level + 1
    # Source branches 1, 5 and 7 return before the generic cost calculation.
    if level == 1:
        if _inventory_count(inventory, OPENING_ITEM) < OPENING_AMOUNT:
            return False, f"【苦海未开】需【{OPENING_ITEM}】×{OPENING_AMOUNT}，当前 {_inventory_count(inventory, OPENING_ITEM)}。", {}, doc
        scripture = _required_scripture(updated, "轮海")
        if not scripture:
            choices = (*SCRIPTURES["轮海"], *sorted(FULL_SCRIPTURES))
            return False, ("【大道未明】开辟苦海需先掌握轮海经卷或完整帝经："
                           + "、".join(choices)), {}, doc
        delta[OPENING_ITEM] = -OPENING_AMOUNT
        extra_cultivation.set_level(updated, "mijing", target)
        return (True,
                f"【人体秘境·轮海秘境·苦海】运转《{scripture}》，苦海初开；"
                f"消耗【{OPENING_ITEM}】×{OPENING_AMOUNT}。",
                delta, updated)
    else:
        scripture = ""
        source_cost = 0
        if level == 5:
            scripture = _required_scripture(updated, "道宫")
            source_cost = DAO_GONG_SOURCE_COST
        elif level == 7:
            scripture = _required_scripture(updated, "化龙")
            source_cost = 0
            if _inventory_count(inventory, DRAGON_MARROW) < DRAGON_MARROW_AMOUNT:
                return False, f"【化龙未成】需【{DRAGON_MARROW}】×{DRAGON_MARROW_AMOUNT}，当前 {_inventory_count(inventory, DRAGON_MARROW)}。", {}, doc
            delta[DRAGON_MARROW] = -DRAGON_MARROW_AMOUNT
        elif level >= 8:
            scripture = _required_scripture(updated, "仙台")

        if (level in (5, 7) or level >= 8) and not scripture:
            return False, f"【经卷未足】突破至第 {target} 境需先掌握对应秘境古经或完整帝经。", {}, doc
        if source_cost:
            source_state = yuanshi.system_of(updated)
            have = int(source_state.get("amount", 0) or 0)
            if have < source_cost:
                return False, f"【源石不足】道宫秘境突破需 {_format_game_number(source_cost)}，当前 {_format_game_number(have)}。", {}, doc
        if level in (5, 7):
            # Source-specialized Dao Palace and Dragon Transformation branches
            # consume only their own source/material requirement and return
            # before the generic Mijing resource check/debit below.
            if source_cost:
                source_state["amount"] = have - source_cost
                updated.ext["yuanshi"] = source_state
            extra_cultivation.set_level(updated, "mijing", target)
            suffix = f"；运转《{scripture}》" if scripture else ""
            if level == 5:
                source_note = f"；消耗源石 {_format_game_number(source_cost)}"
            else:
                source_note = f"；消耗【{DRAGON_MARROW}】×{DRAGON_MARROW_AMOUNT}"
            return (True,
                    f"【人体秘境·{REALM_NAMES.get(target, f'第 {target} 境')}】突破成功"
                    f"{suffix}{source_note}。",
                    delta, updated)

        generic_cost = generic_energy_cost(updated, level, era_cost_factor, now)
        if int(updated.exp or 0) < generic_cost or xueqi(updated) < generic_cost:
            return False, (f"【人体秘境·本源未足】此境突破需修为、血气各 "
                           f"{_format_game_number(generic_cost)}。"), {}, doc
        updated.exp -= generic_cost
        set_xueqi(updated, xueqi(updated) - generic_cost)
        suffix = f"；运转《{scripture}》" if scripture else ""
        message = (f"【人体秘境·{REALM_NAMES.get(target, f'第 {target} 境')}】突破成功{suffix}"
                   f"；修为、血气各 -{_format_game_number(generic_cost)}")

    extra_cultivation.set_level(updated, "mijing", target)
    return True, message, delta, updated


__all__ = ["breakthrough", "generic_energy_cost", "question_cost"]
