"""原版势力弟子派遣（纯逻辑）。"""

from __future__ import annotations

import copy
import math
import time
from collections.abc import Mapping, Sequence
from typing import Any

from .command_args import parse_name_quantity


DISPATCH_DUNGEON_NAMES = ("大千世界",)
MAX_COUNT = 12
ROLLS_PER_COUNT = 3
MINUTES_PER_COUNT = 90
RECEIPT_FIELD = "势力派遣结算记录"
MAX_RECEIPTS = 100
ROLL_WEIGHTS = (("three", 0.05), ("two", 0.30))
TASK_STATUSES = frozenset(("running", "ready", "claimed", "cancelled"))
INVENTORY_CATEGORIES = (
    "装备", "丹药", "道具", "功法", "草药", "材料", "食材", "盒子", "仙宠", "仙宠口粮", "宝石",
)
AUTHORIZED_POSITIONS = {
    "瑶池": frozenset(("圣女", "长老", "势力长老")),
    "瑶池圣地": frozenset(("圣女", "长老", "势力长老")),
    "摇光圣地": frozenset(("圣子", "圣女", "长老", "势力长老")),
    "剑云海": frozenset(("传人", "长老", "势力长老")),
}
WORKER_NAMES = {"瑶池": "瑶池执事弟子", "瑶池圣地": "瑶池执事弟子",
                "摇光圣地": "摇光内门弟子", "剑云海": "剑云海剑侍"}


def authority(doc: Any) -> tuple[bool, str, str, str]:
    ext = getattr(doc, "ext", {}) or {}
    faction = str(ext.get("势力") or "")
    position = str(ext.get("势力职位") or "")
    if not faction or faction == "无":
        return False, "你尚未加入任何势力，无法调遣势力弟子。", "", ""
    positions = AUTHORIZED_POSITIONS.get(faction)
    if positions is None:
        return False, f"{faction}暂未开放弟子派遣。", faction, position
    if position not in positions:
        return False, f"你当前是{faction}{position or '普通弟子'}，尚无长老级调遣权。", faction, position
    return True, "", faction, WORKER_NAMES.get(faction, f"{faction}执事弟子")


def parse_request(message: str) -> tuple[str, int] | None:
    import re
    raw = re.sub(r"^#派遣(?:势力)?弟子\s*", "", str(message or "")).strip()
    if not raw:
        return None
    try:
        return parse_name_quantity(raw, default=1, known_names=DISPATCH_DUNGEON_NAMES)
    except ValueError:
        return None


def costs_of(dungeon: Mapping[str, Any], count: int) -> dict[str, int]:
    return {"灵石": max(0, math.trunc(float(dungeon.get("Price", 0) or 0))) * ROLLS_PER_COUNT * count,
            "打工券": count, "秘境之匙": count}


def _draw_pool(dungeon: Mapping[str, Any], roll: float) -> Sequence[Mapping[str, Any]]:
    for tier, chance in ROLL_WEIGHTS:
        pool = dungeon.get(tier)
        if roll < chance and isinstance(pool, list) and pool:
            return pool
    pool = dungeon.get("one")
    if isinstance(pool, list) and pool:
        return pool
    for tier in ("two", "three"):
        pool = dungeon.get(tier)
        if isinstance(pool, list) and pool:
            return pool
    return ()


def rewards_of(dungeon: Mapping[str, Any], count: int, rng: Any) -> list[dict[str, Any]]:
    combined: dict[tuple[str, str], dict[str, Any]] = {}
    for _ in range(count * ROLLS_PER_COUNT):
        pool = _draw_pool(dungeon, float(rng.random()))
        if not pool:
            continue
        item = copy.deepcopy(dict(pool[min(len(pool) - 1, int(float(rng.random()) * len(pool))) ]))
        category, name = str(item.get("class") or ""), str(item.get("name") or "")
        if category not in INVENTORY_CATEGORIES or not name:
            continue
        row = combined.get((category, name))
        if row:
            row["count"] += 1
        else:
            combined[(category, name)] = {"name": name, "class": category,
                                          "tier": "", "count": 1, "item": item}
    return list(combined.values())


def create_task(doc: Any, dungeon: Mapping[str, Any], count: int,
                now_ms: float, rng: Any, task_id: str) -> tuple[bool, str, dict | None]:
    allowed, message, faction, worker = authority(doc)
    if not allowed:
        return False, message, None
    if not isinstance(count, int) or not 1 <= count <= MAX_COUNT:
        return False, f"派遣次数必须在1-{MAX_COUNT}之间。", None
    if str(dungeon.get("name") or "") not in DISPATCH_DUNGEON_NAMES:
        return False, f"当前只可派遣弟子前往：{'、'.join(DISPATCH_DUNGEON_NAMES)}。", None
    costs = costs_of(dungeon, count)
    duration = count * MINUTES_PER_COUNT * 60 * 1000
    return True, "", {"version": 1, "id": str(task_id), "status": "running",
                       "faction": faction, "position": str((getattr(doc, "ext", {}) or {}).get("势力职位") or ""),
                       "workerName": worker,
                       "dungeon": {"id": dungeon.get("id"), "name": dungeon.get("name")},
                       "count": count, "costs": costs,
                       "rewards": rewards_of(dungeon, count, rng),
                       "startedAt": float(now_ms), "endAt": float(now_ms) + duration}


def task_of(doc: Any) -> dict | None:
    task = (getattr(doc, "ext", {}) or {}).get("faction_dispatch")
    return dict(task) if isinstance(task, Mapping) else None


def dispatch_identity_is_current(state: Mapping, doc: Any, task: Mapping | None) -> bool:
    from . import faction

    return faction.dispatch_identity_is_current(state, doc, task)


def task_state(task: Mapping | None, now_ms: float) -> str:
    if not isinstance(task, Mapping):
        return "none"
    status = str(task.get("status") or "")
    if status not in TASK_STATUSES:
        return "none"
    if status in ("claimed", "cancelled"):
        return status
    return "ready" if float(task.get("endAt", 0) or 0) <= float(now_ms) else "running"


def task_blocks_exit(task: Mapping | None, now_ms: float) -> bool:
    return task_state(task, now_ms) in ("running", "ready")


def apply_rewards_once(inventory: Mapping[str, int], task: Mapping[str, Any],
                       receipts: Sequence[str] = ()) -> tuple[bool, dict[str, int], list[str]]:
    out = {str(k): max(0, int(v or 0)) for k, v in (inventory or {}).items()}
    receipts = [str(value) for value in receipts]
    if str(task.get("id")) in receipts:
        return True, out, receipts
    for reward in task.get("rewards") or []:
        if not isinstance(reward, Mapping):
            continue
        name, qty = str(reward.get("name") or ""), max(0, int(reward.get("count", 0) or 0))
        if name and qty:
            out[name] = out.get(name, 0) + qty
    return False, out, (receipts + [str(task.get("id"))])[-MAX_RECEIPTS:]


def format_rewards(rewards: Sequence[Mapping[str, Any]]) -> str:
    return "、".join(f"{row.get('name')}×{int(row.get('count', 0) or 0)}" for row in rewards) or "本次未带回任何道具"


def help_text(doc: Any, dungeon: Mapping[str, Any] | None) -> str:
    allowed, msg, faction, position = authority(doc)
    if not allowed:
        return msg
    if not dungeon:
        return "大千世界副本数据暂不可用。"
    cost = costs_of(dungeon, 1)
    return "\n".join(("【势力弟子派遣】", f"身份：{faction}{position}",
                      f"可派遣：{WORKER_NAMES[faction]}",
                      f"大千世界：每次{MINUTES_PER_COUNT}分钟，{cost['灵石']}灵石、1张打工券、1把秘境之匙",
                      f"最多{MAX_COUNT}次；按每次3次原版副本掉落抽取。", "",
                      "派遣：#派遣势力弟子大千世界*次数", "状态：#势力弟子状态",
                      "领取：#领取势力弟子收获", "召回：#召回势力弟子"))
