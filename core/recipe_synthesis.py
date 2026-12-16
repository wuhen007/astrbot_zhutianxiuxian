"""Atomic-ready planner for the original inventory recipe list."""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
from collections.abc import Mapping
from typing import Any

from .player import PlayerDoc
from . import yuanshi, xtzb


def plan(doc: PlayerDoc, recipe: Mapping[str, Any], inventory: Mapping[str, int],
         quantity: int) -> tuple[bool, str, PlayerDoc, dict[str, int], dict[str, int]]:
    """Plan one original recipe without mutating the caller's player or inventory.

    Returns success, message, updated player, item debit, and item credit. The
    handler commits the whole plan in one database transaction.
    """
    name = str(recipe.get("name") or "").strip()
    item_class = str(recipe.get("class") or "道具").strip()
    try:
        quantity = int(quantity)
    except (TypeError, ValueError, OverflowError):
        quantity = 0
    if not name:
        return False, "合成配方无效。", doc, {}, {}
    if quantity < 1 or quantity > 9999:
        return False, "合成数量必须是 1 至 9999 的正整数。", doc, {}, {}
    required = str(recipe.get("传承要求") or "")
    if required == "虚天之主传承" and not xtzb.has_xutian_inheritance(doc):
        return False, f"你尚未获得【{required}】，无法合成{name}。", doc, {}, {}
    if required and required != "虚天之主传承" and not doc.ext.get(required):
        return False, f"你尚未获得【{required}】，无法合成{name}。", doc, {}, {}

    requested: dict[str, int] = {}
    for material in recipe.get("materials") or ():
        material_name = str(material.get("name") or "").strip()
        try:
            need = int(material.get("amount", 0) or 0) * quantity
            have = int(inventory.get(material_name, 0) or 0)
        except (TypeError, ValueError, OverflowError):
            need, have = 0, 0
        if not material_name or need <= 0:
            return False, f"【{name}】配方材料配置无效。", doc, {}, {}
        requested[material_name] = requested.get(material_name, 0) + need
    debits: dict[str, int] = {}
    for material_name, need in requested.items():
        try:
            have = int(inventory.get(material_name, 0) or 0)
        except (TypeError, ValueError, OverflowError):
            have = 0
        if have < need:
            return (False, f"材料不足：需要 {material_name} ×{need}，当前 {have}。",
                    doc, {}, {})
        debits[material_name] = need

    updated = doc.model_copy(deep=True)
    for resource, raw_cost in (recipe.get("costs") or {}).items():
        try:
            cost = int(raw_cost) * quantity
        except (TypeError, ValueError, OverflowError):
            return False, f"【{name}】资源消耗配置无效。", doc, {}, {}
        if cost < 0:
            return False, f"【{name}】资源消耗配置无效。", doc, {}, {}
        if resource == "灵石":
            balance = int(updated.stones)
            if balance < cost:
                return False, f"灵石不足：需要 {_format_game_number(cost)}，当前 {_format_game_number(balance)}。", doc, {}, {}
            updated.stones = balance - cost
        elif resource == "源石":
            wallet = yuanshi.system_of(updated)
            balance = int(wallet.get("amount", 0) or 0)
            if balance < cost:
                return False, f"源石不足：需要 {_format_game_number(cost)}，当前 {_format_game_number(balance)}。", doc, {}, {}
            wallet["amount"] = balance - cost
            updated.ext["yuanshi"] = wallet
        else:
            return False, f"暂不支持【{resource}】资源配方。", doc, {}, {}

    try:
        amount = int(recipe.get("amount", 1) or 1) * quantity
    except (TypeError, ValueError, OverflowError):
        amount = 0
    if amount < 1:
        return False, f"【{name}】配方产出配置无效。", doc, {}, {}
    credited = {name: amount}
    costs = "、".join(f"{resource} -{_format_game_number(int(value) * quantity)}"
                      for resource, value in (recipe.get("costs") or {}).items()
                      if int(value) * quantity)
    suffix = f"（{costs}）" if costs else ""
    return True, f"【合成成功】获得{name} ×{amount}{suffix}。", updated, debits, credited
