"""原版 `model/endlessShop.js`：#万象归一 套装熔铸。

原版把每名玩家的装备存成独立物品对象，`mergeSetEquipment` 直接改写目标件的
`归一属性.百分比`。本移植的装备只存名称、属性查全局索引，因此归一记录落在
`doc.ext["equipment_fusions"][目标装备名]`，由 `fusion_card` 在属性聚合前注入。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

FUSION_ITEM = "万象归一炉"
MAX_PERCENT_EQUIPMENT_STAT = 499
EQUIPMENT_TYPES = ("武器", "护具", "法宝")

SET_PIECES = frozenset({
    "霜月剑", "霜月剑袍", "霜月之莲",
    "岁云剑", "岁云袍", "云月之莲",
    "灭仙剑", "灭仙符", "灭仙衣",
    "诛仙枪", "诛仙花", "诛仙甲",
    "光明剑", "光明符", "光明衣",
    "神月剑", "神日花", "神星甲",
    "【武祖】万仙武极天", "【神命】无法无天", "【如梦】道祖的加护",
    "【邪神】斩仙灭神剑", "【邪神】魔渊的凝视", "【邪神】冥王真祖甲",
    "【光阴】天道之剑", "【光阴】命运之心", "【光阴】主宰之甲",
    "【超维】破限剑", "【超维】多元星盘", "【超维】元初之甲",
    "仙帝器·大罗仙剑", "荒剑", "天帝鼎", "祭道甲胄", "雷池", "大罗剑胎",
    "【极道帝兵】万物母气鼎",
    "【彼岸】万古皆空·命运枪", "【彼岸】诸天命运轮", "【彼岸】万劫不坠天衣",
    "【万化】万相天魔刃", "【万化】万灵魔幡", "【万化】无相魔神袍",
    "【终焉】诸神黄昏", "【终焉】万劫归墟轮", "【终焉】神魔葬天衣",
})

STAT_FIELDS = ("atk", "def", "HP")


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _equipment_name(slot_value: Any) -> str:
    if isinstance(slot_value, Mapping):
        return str(slot_value.get("name") or "").strip()
    return str(slot_value or "").strip()


def is_fixed_stat(item: Mapping[str, Any] | None) -> bool:
    """原版 isFixedStatEquipment：任一项超过 499 即固定数值装备。"""
    if not isinstance(item, Mapping):
        return False
    if item.get("天阙创世") is True and item.get("百分比上限豁免") == "天阙创世":
        return False
    return any(_num(item.get(field)) > MAX_PERCENT_EQUIPMENT_STAT
               for field in STAT_FIELDS)


def is_canonical_daluo(item: Mapping[str, Any] | None) -> bool:
    if not isinstance(item, Mapping) or item.get("name") != "大罗剑胎":
        return False
    if int(_num(item.get("id"))) == 100054:
        return True
    return ((_num(item.get("至尊体全属性倍率")) == 7
             and _num(item.get("其他灵根全属性倍率")) == 4.5)
            or (_num(item.get("至尊体全属性倍率")) == 15
                and _num(item.get("其他灵根全属性倍率")) == 7.5))


def fusion_record(doc: Any, name: str) -> dict[str, Any] | None:
    ext = getattr(doc, "ext", None)
    records = ext.get("equipment_fusions") if isinstance(ext, dict) else None
    record = records.get(name) if isinstance(records, Mapping) else None
    return copy.deepcopy(dict(record)) if isinstance(record, Mapping) else None


def commit_record(doc: Any, record: Mapping[str, Any]) -> None:
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        return
    records = ext.setdefault("equipment_fusions", {})
    if not isinstance(records, dict):
        records = ext["equipment_fusions"] = {}
    records[str(record["目标"])] = copy.deepcopy(dict(record))


def fusion_card(doc: Any, name: str, card: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """给已归一装备注入 归一属性 / 归一来源 / 追加暴击。"""
    if not isinstance(card, Mapping):
        return card
    record = fusion_record(doc, name)
    if not record:
        return card
    merged = dict(record.get("百分比") or {})
    out = dict(card)
    out["归一属性"] = {"百分比": merged}
    out["归一来源"] = str(record.get("来源") or "")
    out["bao"] = _num(card.get("bao")) + _num(record.get("暴击"))
    return out


def _percentage_stats(card: Mapping[str, Any]) -> dict[str, float]:
    return {field: _num(card.get(field)) for field in STAT_FIELDS}


def plan_merge(doc: Any, inventory: Mapping[str, Any], slot: str,
               source_name: str, item_lookup: Any,
               fusion_item: str = FUSION_ITEM
               ) -> tuple[bool, str, dict[str, Any], dict[str, int]]:
    """校验并返回归一记录；不改装备/纳戒，由调用方在事务里扣料落档。"""
    slot = str(slot or "").strip()
    source_name = str(source_name or "").strip()
    if slot not in EQUIPMENT_TYPES:
        return False, "熔铸部位只能是武器、护具或法宝", {}, {}
    equipment = getattr(doc, "ext", {}).get("equipment") if isinstance(
        getattr(doc, "ext", None), dict) else None
    equipment = equipment if isinstance(equipment, Mapping) else {}
    target_name = _equipment_name(equipment.get(slot))
    if not target_name or target_name not in SET_PIECES:
        return False, f"当前穿戴的{slot}不是可熔铸的套装部件", {}, {}
    target = item_lookup(target_name)
    if not isinstance(target, Mapping):
        return False, f"找不到{slot}「{target_name}」的属性档案", {}, {}
    if target_name == "大罗剑胎" and not is_canonical_daluo(target):
        return False, "当前穿戴的武器不是仙古秘境产出的大罗剑胎", {}, {}
    if fusion_record(doc, target_name) or isinstance(target.get("归一属性"), Mapping):
        return False, f"当前{slot}已经完成万象归一", {}, {}
    if not is_fixed_stat(target):
        return False, "套装部件必须是数值装备", {}, {}

    source = item_lookup(source_name)
    if (not isinstance(source, Mapping) or int(_num(inventory.get(source_name))) <= 0
            or str(source.get("type") or "") != slot
            or not any(_num(source.get(field)) > 0 for field in STAT_FIELDS)
            or is_fixed_stat(source)):
        return False, f"纳戒中没有符合条件的百分比{slot}【{source_name}】", {}, {}
    if int(_num(inventory.get(fusion_item))) <= 0:
        return False, f"缺少【{fusion_item}】", {}, {}

    record = {
        "目标": target_name,
        "槽位": slot,
        "来源": source_name,
        "百分比": _percentage_stats(source),
        "暴击": _num(source.get("bao")),
    }
    return True, "", record, {source_name: 1, fusion_item: 1}


def format_rate(rate: float) -> str:
    return f"{round(float(rate or 0) * 100, 2):.2f}%"


def fusion_text(record: Mapping[str, Any]) -> str:
    merged = record.get("百分比") if isinstance(record.get("百分比"), Mapping) else {}
    return "\n".join([
        "【万象归一·熔铸成功】",
        f"{record.get('目标')}吞纳了{record.get('来源')}的道则",
        (f"归一生效词条：攻击+{format_rate(_num(merged.get('atk')))}"
         f" / 防御+{format_rate(_num(merged.get('def')))}"
         f" / 血量+{format_rate(_num(merged.get('HP')))}"
         f" / 暴击+{format_rate(_num(record.get('暴击')))}"),
        "原数值属性与套装效果完整保留。",
        (f"结算方式：单件每项百分比加成最高+{MAX_PERCENT_EQUIPMENT_STAT * 100}%"
         f"（含基础{MAX_PERCENT_EQUIPMENT_STAT + 1}倍）；普通装备与归一词条多件加算，"
         "无总上限；套装效果随后独立生效。"),
    ])
