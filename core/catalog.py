"""图鉴/楼类查询与物品来源（纯函数，无 IO）。

对齐原版 #丹药楼/#装备楼/#功法楼 等图鉴指令与 #哪里有 来源查询：
- 楼类 = 按表分页浏览物品（名称/类型/出售价/关键效果）。
- 来源 = 炼丹配方材料 / 商店货架 / 秘境掉落池 / 坊市可直接购买 四类渠道反查。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

PER_PAGE = 12


def _effect_brief(item: Mapping) -> str:
    """物品关键效果简述（有数值效果字段时展示）。"""
    keys = (
        ("exp", "修为"), ("xueqi", "血气"), ("HP", "血量"), ("linggen", "灵根洗炼"),
        ("HPp", "回血比例"), ("biguan", "闭关"), ("gailv", "仙缘"), ("lianshen", "炼神"),
        ("potential", "潜力"), ("heart", "心神"), ("wudao", "悟道"), ("xingyun", "幸运"),
    )
    parts = []
    for k, label in keys:
        v = item.get(k)
        if v in (None, 0, "", 0.0):
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if fv > 0:
            parts.append(f"{label}+{int(fv) if fv >= 1 else fv:g}")
    return " ".join(parts)


def catalog_page(
    items: Sequence[Mapping], page: int, per_page: int = PER_PAGE
) -> tuple[list[dict], int, int]:
    """楼类分页：返回 (当前页条目, 总页数, 修正页码)。"""
    per_page = max(1, int(per_page))
    pages = max(1, (len(items) + per_page - 1) // per_page)
    page = min(max(1, page), pages)
    start = (page - 1) * per_page
    cur = []
    for it in items[start : start + per_page]:
        if not isinstance(it, Mapping) or not it.get("name"):
            continue
        cur.append({
            "name": str(it["name"]),
            "class": str(it.get("class", "") or ""),
            "type": str(it.get("type", "") or ""),
            "price": int(it.get("出售价", 0) or 0),
            "rarity": it.get("稀有度", ""),
            "effect": _effect_brief(it),
            "desc": str(it.get("desc", "") or ""),
        })
    return cur, pages, page


def where_to_get(
    item_name: str,
    recipes: Sequence[Mapping],
    shop_names: set[str],
    drop_pool_names: set[str],
    *,
    forge_recipes: Sequence[Mapping] = (),
    extra_sources: Sequence[tuple[str, Any]] = (),
    box_rows: Sequence[Mapping] = (),
) -> list[str]:
    """反查实际接入的物品来源，并把配置了但未接通的盒子奖池单独标明。"""
    outs: list[str] = []
    def add(source: str) -> None:
        if source and source not in outs:
            outs.append(source)
    for r in recipes:
        if not isinstance(r, Mapping):
            continue
        for m in r.get("materials") or []:
            if isinstance(m, Mapping) and str(m.get("name") or "") == item_name:
                add(f"炼丹材料：「{r.get('name') or '未命名丹方'}」配方需要")
                break
    if item_name in shop_names:
        add("坊市：#商店 有售")
    if item_name in drop_pool_names:
        add("秘境探索：#秘境寻宝 随机掉落")
        add("沉迷秘境：#沉迷秘境 结算掉落")
    # 产物流：该物品是某配方产物
    for r in recipes:
        if isinstance(r, Mapping) and str(r.get("name") or "") == item_name:
            add("炼丹产物：可直接 #炼丹")
            break
    for r in forge_recipes:
        if not isinstance(r, Mapping):
            continue
        for material in r.get("materials") or []:
            if isinstance(material, Mapping) and str(material.get("name") or "") == item_name:
                add(f"锻造材料：「{r.get('name') or '未命名图纸'}」图纸需要")
                break
        if str(r.get("name") or "") == item_name:
            add("锻造产物：可查看 #锻造图纸 并使用 #锻造 制作")
    for label, rows in extra_sources:
        if _has_named_item(rows, item_name):
            add(label)
    for box in box_rows:
        if not isinstance(box, Mapping) or not isinstance(box.get("contents"), list):
            continue
        box_name = str(box.get("name") or "未命名盒子")
        for outcome in box["contents"]:
            if not isinstance(outcome, Mapping):
                continue
            items = outcome.get("items")
            if not isinstance(items, list) or not any(
                    isinstance(item, Mapping) and str(item.get("name") or "") == item_name
                    for item in items):
                continue
            try:
                rate = float(outcome.get("rate") or 0)
            except (TypeError, ValueError):
                rate = 0.0
            chance = f"，该奖项档概率约 {rate:.0%}" if rate > 0 else ""
            add(f"盒子配置奖池：「{box_name}」{chance}（当前通用开盒未接通）")
    return outs or ["暂无已知渠道：可试试 #商店 搜索或向道友收购。"]


def _has_named_item(rows: Any, item_name: str) -> bool:
    if isinstance(rows, Mapping):
        return str(rows.get("name") or "") == item_name
    if isinstance(rows, Sequence) and not isinstance(rows, (str, bytes)):
        return any(_has_named_item(row, item_name) for row in rows)
    return False
