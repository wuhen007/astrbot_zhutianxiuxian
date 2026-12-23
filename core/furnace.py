"""旧版生活熔炉与加工系统的纯逻辑（与炼器锻炉分离）。

原版依据：``apps/User/UserHome.js`` 的 ``#使用 熔炉``、燃料消耗及 ``#加工``
处理分支；配方结构来自 ``resources/data/item/加工列表.json``。原版熔炉状态
存于 ``player.熔炉`` / ``player.热量``，本模块返回写入 ``PlayerDoc.ext`` 的补丁，
由调用方在同一玩家事务内提交背包 delta 和状态补丁。本模块不执行 IO，也不
直接改动传入的玩家状态或背包。

原版燃料：煤炭/木炭 +9、原木 +2、木棍/羊毛/皮革/羽毛 +1、岩浆 +1000 热量。
需保留原版 ``#使用 原木`` 的实际行为：检查并消耗的是「木板」，而不是「原木」。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, TypeAlias

# Keep the living-furnace state isolated from the existing炼器锻炉 state.
EXT_KEY = "life_furnace"
FURNACE_ITEM = "熔炉"

# 命令名 -> (实际消耗物品, 热量/个, 原版物品类别)
FUEL_RULES: dict[str, tuple[str, int, str]] = {
    "煤炭": ("煤炭", 9, "材料"),
    "木炭": ("木炭", 9, "材料"),
    # 原版 UserHome.js 在 thing_name == "原木" 分支中查找和扣除「木板」。
    "原木": ("木板", 2, "材料"),
    "木棍": ("木棍", 1, "材料"),
    "羊毛": ("羊毛", 1, "食材"),
    "皮革": ("皮革", 1, "食材"),
    "羽毛": ("羽毛", 1, "食材"),
    "岩浆": ("岩浆", 1000, "材料"),
}

ActionResult: TypeAlias = tuple[bool, str, dict[str, int], dict[str, Any]]


def _count(value: Any) -> int | None:
    """严格解析非负整数；不截断小数，也不接受 bool、NaN 或负数。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value >= 0 and value.is_integer() else None
    if isinstance(value, str):
        raw = value.strip()
        if raw.isdecimal():
            try:
                return int(raw)
            except (ValueError, OverflowError):
                return None
    return None


def _quantity(value: Any) -> int | None:
    amount = _count(value)
    if amount is None or amount < 1:
        return None
    return amount


def _inventory_count(inventory: Mapping[str, Any], name: str) -> int:
    value = _count(inventory.get(name, 0))
    return value if value is not None else 0


def _state(ext: Mapping[str, Any]) -> dict[str, Any]:
    """读取新状态；兼容导入时保留在 ext / legacy_source 的原版字段。"""
    raw = ext.get(EXT_KEY)
    if isinstance(raw, Mapping):
        installed_value = raw.get("installed")
        installed = installed_value is True or _count(installed_value) == 1
        heat = _count(raw.get("heat", 0))
        return {"installed": installed, "heat": heat if heat is not None else 0}

    legacy = ext.get("legacy_source")
    legacy = legacy if isinstance(legacy, Mapping) else {}
    old_installed = ext.get("熔炉", legacy.get("熔炉", 0))
    old_heat = ext.get("热量", legacy.get("热量", 0))
    installed = old_installed is True or _count(old_installed) == 1
    heat = _count(old_heat)
    return {"installed": installed, "heat": heat if heat is not None else 0}


def _state_patch(installed: bool, heat: int) -> dict[str, Any]:
    return {EXT_KEY: {"installed": bool(installed), "heat": max(0, int(heat))}}


def place_furnace(ext: Mapping[str, Any], inventory: Mapping[str, Any]) -> ActionResult:
    """放置一座生活熔炉；成功时返回熔炉道具扣除与 ext 状态补丁。"""
    state = _state(ext)
    if state["installed"]:
        return False, "你已经放置了生活熔炉，无需重复使用。", {}, {}
    if _inventory_count(inventory, FURNACE_ITEM) < 1:
        return False, "你没有【熔炉】，无法放置。", {}, {}
    return (
        True,
        "熔炉放置成功。可使用煤炭、木炭、木板（原版命令名：原木）、木棍、羊毛、皮革、羽毛或岩浆添火。",
        {FURNACE_ITEM: -1},
        _state_patch(True, state["heat"]),
    )


def add_fuel(ext: Mapping[str, Any], inventory: Mapping[str, Any],
             fuel_name: str, quantity: Any = 1) -> ActionResult:
    """向已放置的生活熔炉投入原版燃料。调用方负责原子提交返回值。"""
    state = _state(ext)
    name = str(fuel_name or "").strip()
    if not state["installed"]:
        return False, "你还没有放置熔炉，请先使用【熔炉】道具。", {}, {}
    amount = _quantity(quantity)
    if amount is None:
        return False, "燃料数量必须是正整数。", {}, {}
    rule = FUEL_RULES.get(name)
    if rule is None:
        return False, "不支持这种燃料；可用：煤炭、木炭、原木、木棍、羊毛、皮革、羽毛、岩浆。", {}, {}
    consumed_name, heat_per_item, _item_class = rule
    available = _inventory_count(inventory, consumed_name)
    if available < amount:
        if name == "原木":
            return False, f"原版【原木】燃料分支实际消耗【木板】；你有木板 {available}，需要 {amount}。", {}, {}
        return False, f"燃料不足：{consumed_name} 现有 {available}，需要 {amount}。", {}, {}

    gained = heat_per_item * amount
    after = state["heat"] + gained
    note = ""
    if name == "原木":
        note = "（按原版行为实际消耗木板）"
    return (
        True,
        f"熔炉添火成功：消耗【{consumed_name}】×{amount}{note}，热量 +{gained}，当前热量 {after}。",
        {consumed_name: -amount},
        _state_patch(True, after),
    )


def _recipe_entries(raw_entries: Any, quantity: int, label: str
                    ) -> tuple[dict[str, int] | None, str | None]:
    if not isinstance(raw_entries, Sequence) or isinstance(raw_entries, (str, bytes)):
        return None, f"配方{label}记录格式无效。"
    totals: dict[str, int] = {}
    for row in raw_entries:
        if not isinstance(row, Mapping):
            return None, f"配方{label}记录包含无效条目。"
        name = str(row.get("name") or "").strip()
        if not name:
            return None, f"配方{label}记录缺少物品名称。"
        base = _count(row.get("amount", 0))
        constant = _count(row.get("const_amount", 0))
        if base is None or constant is None:
            return None, f"配方{label}「{name}」数量配置无效。"
        required = base * quantity + constant
        if required:
            totals[name] = totals.get(name, 0) + required
    return totals, None


def process_recipe(ext: Mapping[str, Any], inventory: Mapping[str, Any],
                   recipe: Mapping[str, Any], quantity: Any = 1) -> ActionResult:
    """按原版 ``#加工`` 配方结算。

    配方字段与 ``加工列表.json`` 一致：``name``、``热量``、``inputs``、``outputs``。
    每种物品的输入/输出数量均为 ``amount * quantity + const_amount``。库存 delta
    与热量/熔炉状态补丁一起返回，未通过全部校验时不会产生任何补丁。
    """
    state = _state(ext)
    if not state["installed"]:
        return False, "你还没有放置熔炉，无法加工。请先使用【熔炉】道具。", {}, {}
    amount = _quantity(quantity)
    if amount is None:
        return False, "加工数量必须是正整数。", {}, {}
    if not isinstance(recipe, Mapping):
        return False, "没有找到有效的加工配方。", {}, {}
    recipe_name = str(recipe.get("name") or "未知物品").strip()
    if not recipe_name:
        return False, "加工配方缺少产物名称。", {}, {}
    inputs, error = _recipe_entries(recipe.get("inputs"), amount, "输入")
    if error or inputs is None:
        return False, error or "加工配方输入记录无效。", {}, {}
    outputs, error = _recipe_entries(recipe.get("outputs"), amount, "输出")
    if error or outputs is None:
        return False, error or "加工配方输出记录无效。", {}, {}
    if not outputs:
        return False, f"【{recipe_name}】配方没有有效产物。", {}, {}

    for name, required in inputs.items():
        available = _inventory_count(inventory, name)
        if available < required:
            return False, f"材料不足：【{name}】现有 {available}，加工需要 {required}。", {}, {}

    heat_per_batch = _count(recipe.get("热量", 0))
    if heat_per_batch is None:
        return False, f"【{recipe_name}】配方热量配置无效。", {}, {}
    heat_required = heat_per_batch * amount
    if state["heat"] < heat_required:
        return False, f"热量不足：加工【{recipe_name}】×{amount}需要 {heat_required}，当前 {state['heat']}。", {}, {}

    delta: dict[str, int] = {}
    for name, required in inputs.items():
        delta[name] = delta.get(name, 0) - required
    for name, produced in outputs.items():
        delta[name] = delta.get(name, 0) + produced
    delta = {name: change for name, change in delta.items() if change}
    heat_after = state["heat"] - heat_required
    output_text = "、".join(f"{name}×{produced}" for name, produced in outputs.items())
    return (
        True,
        f"加工成功：【{recipe_name}】×{amount}，消耗热量 {heat_required}，获得 {output_text}；剩余热量 {heat_after}。",
        delta,
        _state_patch(True, heat_after),
    )


def panel(ext: Mapping[str, Any]) -> str:
    """供命令层展示生活熔炉状态。"""
    state = _state(ext)
    if not state["installed"]:
        return "【生活熔炉】尚未放置。获得【熔炉】后使用该道具即可放置。"
    return f"【生活熔炉】已放置｜热量 {state['heat']}\n燃料：煤炭/木炭 +9、岩浆 +1000、木板（原版命令名：原木）+2、木棍/羊毛/皮革/羽毛 +1。"
