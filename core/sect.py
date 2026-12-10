"""宗门系统：创建/加入/退出/捐献/升级（纯函数，无 IO）。

原版创建门槛 level_id >= 22、1 万灵石，宗门 8 级封顶，人数上限 6 至 27。
升级费用取自宗门基金：当前等级 × 30 万灵石，仙宗另乘十。
"""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any

from .clock import day_key

CREATE_GATE = 21           # 原版 level_id >= 22；本地 realm_index 从 0 开始
CREATE_COST = 10_000       # 创建费用（灵石）
MAX_LEVEL = 8
LEVEL_COST_BASE = 300_000  # 原版 current_level × 300000，仙宗另乘十
MEMBER_LIMITS = (6, 9, 12, 15, 18, 21, 24, 27)
SECT_ROLES = ("宗主", "副宗主", "长老", "内门弟子", "外门弟子")
DEPUTY_CAPS = (1, 1, 1, 1, 2, 2, 3, 3)
ELDER_CAPS = (1, 2, 3, 4, 5, 7, 8, 9)
INNER_CAPS = (2, 3, 4, 5, 6, 8, 10, 12)
DONATION_POOL_CAPS = (2_000_000, 5_000_000, 8_000_000, 11_000_000,
                      15_000_000, 20_000_000, 25_000_000, 30_000_000)
QUIT_COOLDOWN_SECONDS = 450 * 60


def role_of(doc, sect_row: dict | None = None) -> str:
    if sect_row and str(sect_row.get("master_uid")) == str(getattr(doc, "uid", "")):
        return "宗主"
    role = str((getattr(doc, "ext", {}) or {}).get("sect_role") or "外门弟子")
    return role if role in SECT_ROLES else "外门弟子"


def can_manage_roles(actor, target, sect_row: dict, members: list,
                     target_role: str) -> tuple[bool, str]:
    if target_role not in SECT_ROLES[1:]:
        return False, f"职位仅可选：{'、'.join(SECT_ROLES[1:])}。"
    actor_role = role_of(actor, sect_row)
    if actor_role not in ("宗主", "副宗主"):
        return False, "只有宗主或副宗主可任命宗门职务。"
    current_role = role_of(target, sect_row)
    if str(getattr(actor, "uid", "")) == str(getattr(target, "uid", "")):
        return False, "不可任命自己。"
    if str((getattr(target, "ext", {}) or {}).get("sect") or "") != str(sect_row.get("name") or ""):
        return False, "只能任命本宗弟子。"
    if actor_role == "副宗主" and (current_role in ("宗主", "副宗主", "长老")
                                    or target_role in ("副宗主", "长老")):
        return False, "副宗主只能任免内门或外门弟子，干部任免请上报宗主。"
    if current_role == target_role:
        return False, f"此人已经是本宗的{target_role}。"
    caps = {"副宗主": DEPUTY_CAPS, "长老": ELDER_CAPS, "内门弟子": INNER_CAPS}
    if target_role in caps:
        cap = caps[target_role]
        limit = cap[min(max(1, int(sect_row.get("level", 1))) - 1, len(cap) - 1)]
        occupied = sum(role_of(member, sect_row) == target_role for member in members
                       if str(getattr(member, "uid", "")) != str(getattr(target, "uid", "")))
        if occupied >= limit:
            return False, f"本宗{target_role}人数已达上限（{limit}）。"
    return True, ""


def can_manage_member(actor, target, sect_row: dict) -> tuple[bool, str]:
    actor_role, target_role = role_of(actor, sect_row), role_of(target, sect_row)
    if str(getattr(actor, "uid", "")) == str(getattr(target, "uid", "")):
        return False, "不可移除自己。"
    if actor_role == "宗主":
        return True, ""
    if actor_role == "副宗主":
        if target_role == "宗主":
            return False, "副宗主不可移除宗主。"
        if target_role in ("副宗主", "长老"):
            return False, "副宗主不可移除副宗主或长老。"
        return True, ""
    if actor_role == "长老":
        if target_role in ("宗主", "副宗主", "长老"):
            return False, "长老不可移除宗主、副宗主或长老。"
        return True, ""
    return False, "只有宗主、副宗主或长老可移除弟子。"


def salary_multiplier(role: str) -> int:
    return {"宗主": 5, "副宗主": 4, "长老": 3,
            "内门弟子": 0, "外门弟子": 0}.get(str(role or ""), 0)


def salary_amount(level: int, role: str, build_level: int) -> int:
    multiplier = salary_multiplier(role)
    if multiplier <= 0:
        return 0
    return (max(0, int(level)) * 1200 * multiplier
            + max(0, int(build_level)) * 2000) // 2


def salary_claimed_today(doc, now: float) -> bool:
    ext = getattr(doc, "ext", {}) or {}
    if str(ext.get("salary_day") or "") == day_key(now):
        return True
    try:
        legacy_ts = float(ext.get("salary_ts") or 0)
    except (TypeError, ValueError, OverflowError):
        legacy_ts = 0.0
    return legacy_ts > 0 and day_key(legacy_ts) == day_key(now)


def legacy_donation_total(doc, sect_name: str) -> int:
    ext = getattr(doc, "ext", {}) or {}
    source = ext.get("legacy_source")
    old = source.get("宗门") if isinstance(source, Mapping) else None
    legacy = 0
    if isinstance(old, Mapping) and str(old.get("宗门名称") or "") == str(sect_name):
        try:
            legacy = max(0, int(old.get("lingshi_donate", 0) or 0))
        except (TypeError, ValueError, OverflowError):
            pass
    try:
        migrated = max(0, int(ext.get("sect_donated_total", 0) or 0))
    except (TypeError, ValueError, OverflowError):
        migrated = 0
    return max(legacy, migrated)


def donation_total(doc, sect_name: str, amount: int) -> int:
    ext = getattr(doc, "ext", {}) or {}
    totals = ext.get("sect_donated_totals")
    totals = totals if isinstance(totals, Mapping) else {}
    current = max(0, int(totals.get(str(sect_name), 0) or 0))
    if str(sect_name) not in totals:
        current = max(current, legacy_donation_total(doc, sect_name))
    return current + max(0, int(amount or 0))


def donation_fund_limit(level: int) -> int:
    return DONATION_POOL_CAPS[min(max(int(level), 1), len(DONATION_POOL_CAPS)) - 1]


def fund_power_multiplier(power: Any) -> int:
    return 10 if str(power) in ("1", "True", "true") else 1


def donation_limit(level: int, power: Any = 0) -> int:
    return donation_fund_limit(level) * fund_power_multiplier(power)


def power_of(state: Mapping | None) -> int | None:
    if not isinstance(state, Mapping) or state.get("power") not in (0, 1, "0", "1"):
        return None
    return int(state["power"])


def maintained_recently(state: Mapping | None, now: float) -> bool:
    if not isinstance(state, Mapping):
        return False
    try:
        stamp = float(state.get("upkeep_at") or 0)
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isfinite(stamp) or stamp <= 0:
        return False
    if stamp > 100_000_000_000:
        stamp /= 1000
    return 0 <= float(now) - stamp < 7 * 86400


def donation_rows(players: list, sect_name: str) -> list[tuple[str, int]]:
    rows = []
    for doc in players:
        ext = getattr(doc, "ext", {}) or {}
        if str(ext.get("sect") or "") != str(sect_name):
            continue
        totals = ext.get("sect_donated_totals")
        totals = totals if isinstance(totals, Mapping) else {}
        amount = (max(0, int(totals[str(sect_name)] or 0)) if str(sect_name) in totals
                  else legacy_donation_total(doc, sect_name))
        rows.append((str(getattr(doc, "name", "") or getattr(doc, "uid", "")[:8]), amount))
    return sorted(rows, key=lambda pair: (pair[1], pair[0]))


def successor(members: list, row: dict, departing_uid: str, rng) -> object | None:
    remaining = [member for member in members if str(member.uid) != str(departing_uid)]
    for role in ("副宗主", "长老", "内门弟子", "外门弟子"):
        candidates = [member for member in remaining if role_of(member, row) == role]
        if candidates:
            return rng.choice(candidates)
    return rng.choice(remaining) if remaining else None


def upgrade_fund_cost(current_level: int, power: Any = 0) -> int:
    return upgrade_cost(current_level) * fund_power_multiplier(power)


def quit_cooldown_left(doc: Any, now: float) -> float:
    ext = getattr(doc, "ext", {}) or {}
    joined_at = ext.get("sect_joined_at")
    if joined_at is None:
        legacy = ext.get("legacy_source")
        old = legacy.get("宗门") if isinstance(legacy, Mapping) else None
        if isinstance(old, Mapping) and old.get("宗门名称") == ext.get("sect"):
            stamps = old.get("time", old.get("加入时间"))
            if isinstance(stamps, (list, tuple)) and len(stamps) > 1:
                joined_at = stamps[1]
    try:
        stamp = float(joined_at or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(stamp) or stamp <= 0:
        return 0.0
    if stamp > 100_000_000_000:
        stamp /= 1000
    return max(0.0, stamp + QUIT_COOLDOWN_SECONDS - float(now))


def initial_power(realm_index: int) -> int:
    return int(int(realm_index) + 1 > 41)


def compatible_with_sect(doc: Any, power: Any) -> bool | None:
    normalized = power_of({"power": power})
    if normalized is None:
        return None
    return (int(getattr(doc, "realm_index", 0)) + 1 >= 42 if normalized
            else int(getattr(doc, "realm_index", 0)) + 1 <= 41)


def clear_membership(doc: Any) -> None:
    for key in ("sect", "sect_role", "sect_post", "sect_joined_at"):
        doc.ext.pop(key, None)


def member_limit(level: int) -> int:
    return MEMBER_LIMITS[min(max(1, int(level)), len(MEMBER_LIMITS)) - 1]


def upgrade_cost(current_level: int) -> int:
    """从 current_level 升到 current_level+1 的费用。"""
    return LEVEL_COST_BASE * max(1, int(current_level))


def can_create(doc, stones_cost: int = CREATE_COST) -> tuple[bool, str]:
    if doc.ext.get("sect"):
        return False, "道友已有宗门。"
    if doc.realm_index < CREATE_GATE:
        return False, f"修为不足：创建宗门需达到第 {CREATE_GATE + 1} 境。"
    if doc.stones < stones_cost:
        return False, f"灵石不足：创建宗门需 {stones_cost} 灵石。"
    return True, ""


def level_title(level: int) -> str:
    titles = ("不入流", "三流", "二流", "一流", "顶尖", "超凡", "绝世", "圣地", "至尊")
    return titles[min(max(level, 1), MAX_LEVEL) - 1]
