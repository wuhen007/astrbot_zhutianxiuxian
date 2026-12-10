"""虚天宝库：固定奖励表与可注入随机源的加权抽取。"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from typing import Any


MASTER_INHERITANCE_CHANCE = 0.001
REPEAT_CLEAR_KEY_CHANCE = 0.05
REWARDS: tuple[dict[str, Any], ...] = (
    {"name": "定神丹", "class": "丹药", "amount": 2, "weight": 3490},
    {"name": "太虚养神丹", "class": "丹药", "amount": 1, "weight": 2500},
    {"name": "七窍养神丹", "class": "丹药", "amount": 1, "weight": 1000},
    {"name": "太虚拓识丹", "class": "丹药", "amount": 1, "weight": 500},
    {"name": "虚天悟道丹", "class": "丹药", "amount": 1, "weight": 1000},
    {"name": "九灭重生经", "class": "功法", "amount": 1, "weight": 500},
    {"name": "神灵斩劫经", "class": "功法", "amount": 1, "weight": 500},
    {"name": "元神盾", "class": "功法", "amount": 1, "weight": 500},
    {"name": "虚天之主传承", "class": "道具", "amount": 1, "weight": 10},
)
TOTAL_WEIGHT = sum(int(row["weight"]) for row in REWARDS)

SMALL_WORLD_PILL_POOL: tuple[dict[str, Any], ...] = (
    {"name": "小界蕴灵丹", "weight": 70},
    {"name": "洞天造化丹", "weight": 22},
    {"name": "世界本源丹", "weight": 7},
    {"name": "鸿蒙道源丹", "weight": 1},
)
XUTIAN_SMALL_WORLD_PILL_POOL: tuple[dict[str, Any], ...] = (
    {"name": "小界蕴灵丹", "weight": 55},
    {"name": "洞天造化丹", "weight": 20},
    {"name": "世界本源丹", "weight": 6},
    {"name": "鸿蒙道源丹", "weight": 1},
    {"name": "定神丹", "weight": 14},
    {"name": "太虚养神丹", "weight": 4},
)


def pick_small_world_pill(rng: Any = None, *, xutian_alchemy: bool = False) -> str:
    """Original 100-point small-world alchemy pool, extended by virtual-boat inheritance."""
    rng = rng or random.Random()
    pool = XUTIAN_SMALL_WORLD_PILL_POOL if xutian_alchemy else SMALL_WORLD_PILL_POOL
    roll = min(max(float(rng.random()), 0.0), 1.0 - 1e-15) * 100
    for row in pool:
        roll -= int(row["weight"])
        if roll < 0:
            return str(row["name"])
    return str(pool[-1]["name"])


def pick_reward(rng: Any = None, rewards: Sequence[Mapping[str, Any]] = REWARDS) -> dict[str, Any]:
    """Select one original treasury row, preserving its class and quantity."""
    rng = rng or random.Random()
    pool = [row for row in rewards if row.get("name") and int(row.get("weight", 0) or 0) > 0]
    total = sum(int(row["weight"]) for row in pool)
    if not pool or total <= 0:
        raise ValueError("虚天宝库奖励池为空")
    roll = min(max(float(rng.random()), 0.0), 1.0 - 1e-15) * total
    for row in pool:
        roll -= int(row["weight"])
        if roll < 0:
            return dict(row)
    return dict(pool[-1])


def treasury_text(keys: int) -> str:
    rows = ["【虚天宝库】", f"虚天神钥：{max(0, int(keys))} 枚",
            f"虚天之主传承：{MASTER_INHERITANCE_CHANCE:.1%}",
            "每枚虚天神钥可开启一次，宝库奖励不会落空。", "奖励："]
    rows.extend(f"· {r['name']} ×{r['amount']}（{int(r['weight']) / TOTAL_WEIGHT:.1%}）"
                for r in REWARDS)
    rows.append("发送「#开启虚天宝库」开启宝库；获得传承后发送「#参悟虚天之主传承」。")
    return "\n".join(rows)
