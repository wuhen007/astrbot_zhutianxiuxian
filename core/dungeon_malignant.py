"""Maintained-original SecretPlace malignant event, staged and side-effect free.

Source references:
- `model/dungeonMalignantEvent.js:1-10`: 40% event roll and three immunity thresholds.
- `apps/SecretPlace/SecretPlaceplusTask.js:1331-1736`: six location-specific effects.
- `SecretPlaceplusTask.js:1899-2286`: regular battle reward/win-loss branch finishes before
  malignant event handlers, so both victory and defeat settlement paths are eligible.
- `model/realmAuthority.js:244-274`: dropped realm routes revoke only a passed break-king receipt.

Caller passes a staged PlayerDoc and atomically persists it with the signed item deltas.
This helper performs no IO and never mutates the supplied inventory mapping.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

from . import extra_cultivation, lifespan, worldline, zhengdao

PLACES = frozenset({"圣崖", "北斗星紫山", "荒古禁地", "太初古矿", "石国皇都", "西陵界"})
SAINT_CLIFF_CATEGORIES = ("丹药", "道具", "盒子", "仙宠口粮", "功法", "草药", "材料")


def is_immune(doc: Any) -> bool:
    """Original `mijinglevel_id>=12 || xiangulevel_id>=11 || huafenlevel_id>=11`."""
    return (extra_cultivation.level_of(doc, "mijing") >= 12
            or extra_cultivation.level_of(doc, "xiangu") >= 11
            or extra_cultivation.level_of(doc, "huafen") >= 11)


def _randint(rng: Any, low: int, high: int) -> int:
    if high < low:
        return low
    roll = min(1.0 - 1e-15, max(0.0, float(rng.random())))
    return low + min(high - low, int(roll * (high - low + 1)))


def _sample(rng: Any, values: list[str], count: int) -> list[str]:
    """Random selection without replacement, driven only by the injected RNG."""
    pool = list(values)
    limit = min(max(0, int(count)), len(pool))
    for index in range(limit):
        picked = index + _randint(rng, 0, len(pool) - index - 1)
        pool[index], pool[picked] = pool[picked], pool[index]
    return pool[:limit]


def _quantity(raw: Any) -> int:
    if isinstance(raw, Mapping):
        raw = raw.get("qty", raw.get("数量", raw.get("amount", 0)))
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _category(name: str, raw: Any, item_lookup) -> str:
    if isinstance(raw, Mapping):
        value = str(raw.get("class") or raw.get("category") or "")
        if value:
            return value
    if item_lookup is not None:
        get_item = item_lookup.get if isinstance(item_lookup, Mapping) else item_lookup
        item = get_item(str(name)) if callable(get_item) else None
        if isinstance(item, Mapping):
            return str(item.get("class") or "")
    return ""


def inventory_entries(inventory: Mapping[str, Any], item_lookup=None
                      ) -> list[tuple[str, int, str]]:
    """Normalize source Najie category arrays and flat item snapshots.

    Source arrays define an item's category directly. The AstrBot inventory is
    flattened, so that shape gets its class from item metadata / item_lookup.
    """
    rows: list[tuple[str, int, str]] = []
    for key, raw in (inventory or {}).items():
        category = str(key)
        if isinstance(raw, (list, tuple)):
            for entry in raw:
                if not isinstance(entry, Mapping):
                    continue
                name = str(entry.get("name", entry.get("名称", "")) or "").strip()
                quantity = _quantity(entry)
                if name and quantity > 0:
                    rows.append((name, quantity, category))
            continue
        name = str(key)
        if isinstance(raw, Mapping):
            name = str(raw.get("name", raw.get("名称", name)) or name).strip()
        quantity = _quantity(raw)
        if not name or quantity <= 0:
            continue
        rows.append((name, quantity, _category(name, raw, item_lookup)))
    return rows


def _random_losses(inventory: Mapping[str, Any], item_lookup, rng: Any,
                   *, cliff: bool) -> dict[str, int]:
    by_category: dict[str, list[str]] = {}
    quantities: dict[str, int] = {}
    for name, quantity, category in inventory_entries(inventory, item_lookup):
        if category and (not cliff or category in SAINT_CLIFF_CATEGORIES):
            by_category.setdefault(category, []).append(name)
            quantities[name] = max(quantities.get(name, 0), quantity)

    if cliff:
        # Original shuffles and slices the fixed list, including empty categories.
        categories = list(SAINT_CLIFF_CATEGORIES)
        category_count = _randint(rng, 1, 4)
    else:
        categories = sorted(by_category)
        if not categories:
            return {}
        category = categories[_randint(rng, 0, len(categories) - 1)]
        names = by_category[category]
        name = names[_randint(rng, 0, len(names) - 1)]
        current = quantities.get(name, 0)
        return {name: -min(current, _randint(rng, 1, 5))} if current else {}

    losses: dict[str, int] = {}
    for category in _sample(rng, categories, category_count):
        names = by_category.get(category, [])
        if not names:
            continue
        entry_count = _randint(rng, 1, 3)
        for name in _sample(rng, names, entry_count):
            current = quantities.get(name, 0)
            if cliff:
                lost = max(1, math.floor(current * (0.1 + float(rng.random()) * 0.4)))
            else:
                lost = _randint(rng, 1, 5)
            losses[name] = losses.get(name, 0) + min(current, lost)
    return {name: -amount for name, amount in losses.items() if amount > 0}


def _legacy_wounds(doc: Any) -> int | None:
    ext = getattr(doc, "ext", {}) or {}
    source = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    if not isinstance(source, Mapping) or "道伤" not in source:
        return None
    try:
        return max(0, int(float(source.get("道伤") or 0)))
    except (TypeError, ValueError, OverflowError):
        return None


def _add_source_wounds(doc: Any, amount: int, reason: str, now: float) -> tuple[int, float]:
    """Return original integer projection and stored fractional port wound value."""
    before = _legacy_wounds(doc)
    if before is None:
        before = max(0, math.floor(zhengdao.peek(doc)))
    else:
        # Initialize/migrate the staged port state from the preserved integer only
        # when it is ahead; never rewrite legacy_source, which is an import snapshot.
        state = zhengdao.state_of(doc, now)
        if float(state.get("wounds", 0) or 0) < before:
            state["wounds"] = float(before)
            zhengdao.save(doc, state)
    actual = zhengdao.add_wounds(doc, amount, reason, now)
    return before + amount, actual


def _revoke_breakking(doc: Any, route: str, now: float) -> bool:
    """Source realmAuthority.js: delete an existing passed receipt, retain failed receipt."""
    state = worldline.state_of(doc)
    records = state.get("tribulations")
    record = records.get(route) if isinstance(records, dict) else None
    if not isinstance(record, dict) or record.get("status") != "passed":
        return False
    del records[route]
    rows = list(state.get("history") or [])
    rows.append({"type": "帝路资格", "result": "revoked", "route": route, "at": float(now)})
    state["history"] = rows[-30:]
    return True


def _lower_track(doc: Any, track: str, levels: int) -> tuple[int, int]:
    before = extra_cultivation.level_of(doc, track)
    after = max(1, before - max(0, int(levels)))
    extra_cultivation.set_level(doc, track, after)
    return before, after


def _lower_realm(doc: Any, levels: int) -> tuple[int, int]:
    """Translate source 1-based level_id to the port's 0-based realm_index."""
    before = max(1, int(doc.realm_index) + 1)
    after = max(1, before - max(0, int(levels)))
    doc.realm_index = after - 1
    return before, after


def _lower_physique(doc: Any, levels: int) -> tuple[int, int]:
    before = max(1, int(doc.physique_index) + 1)
    after = max(1, before - max(0, int(levels)))
    doc.physique_index = after - 1
    return before, after


def _damage_text(delta: Mapping[str, int]) -> str:
    return "、".join(f"{name}×{-amount}" for name, amount in delta.items() if amount < 0)


def apply_dungeon_malignant(doc: Any, place: str, now: float, rng: Any,
                            inventory: Mapping[str, Any], item_lookup=None
                            ) -> tuple[dict[str, int], list[str]]:
    """Apply one source event to staged player state; return signed item delta and notes.

    Trigger gate and per-location effects are translated from maintained Yunzai source.
    Positive deltas are the two location relic rewards; negative deltas represent lost
    inventory. The caller must commit both returned delta and mutated player together.
    """
    location = str(place or "").strip()
    if location not in PLACES or is_immune(doc):
        return {}, []
    if float(rng.random()) >= 0.4:
        return {}, []

    ext = doc.ext
    delta: dict[str, int] = {}
    notes = [f"【{location}·恶性事件】副本结算时触发凶险机缘。"]

    if location == "圣崖":
        source_wounds, stored_wounds = _add_source_wounds(
            doc, 1, "副本恶性事件·圣崖", now)
        doc.exp = max(0.0, float(doc.exp) * 0.7)
        ext["xueqi"] = max(0.0, float(ext.get("xueqi", 0) or 0) * 0.7)
        notes.append("无始帝阵反噬：修为、血气各损 30%，道伤 +1。")
        if source_wounds > 1:
            reductions = {key: _randint(rng, 1, 3) for key in (
                "realm", "physique", "mijing", "xiangu")}
        else:
            reductions = dict.fromkeys(("realm", "physique", "mijing", "xiangu"), 1)
        before_after: dict[str, tuple[int, int]] = {}
        before_after["realm"] = _lower_realm(doc, reductions["realm"])
        before_after["physique"] = _lower_physique(doc, reductions["physique"])
        before_after["mijing"] = _lower_track(doc, "mijing", reductions["mijing"])
        before_after["xiangu"] = _lower_track(doc, "xiangu", reductions["xiangu"])
        notes.append("道基崩解，境界跌落：" + "、".join(
            f"{label} {before}→{after}"
            for key, label in (("realm", "练气"), ("physique", "炼体"),
                               ("mijing", "秘境"), ("xiangu", "仙古"))
            for before, after in (before_after[key],)) + "。")
        if source_wounds != math.floor(stored_wounds):
            notes.append(f"旧版整数字段判定为道伤 {source_wounds}；移植保留小数道伤 {stored_wounds:g}。")
        for route in ("mijing", "xiangu"):
            before, after = before_after[route]
            if before > after and _revoke_breakking(doc, route, now):
                notes.append(f"{route} 路线破王成帝通过凭据已撤销。")
        delta = _random_losses(inventory, item_lookup, rng, cliff=True)
        if delta:
            notes.append("纳戒折损：" + _damage_text(delta) + "。")
        else:
            notes.append("纳戒空间震荡，但未损失符合原版分类的物品。")

    elif location == "北斗星紫山":
        ext["hp"] = max(0.0, float(ext.get(
            "hp", ext.get("hp_current", ext.get("hp_max", 0))) or 0) * 0.5)
        doc.exp = max(0.0, float(doc.exp) * 0.7)
        _add_source_wounds(doc, 2, "副本恶性事件·北斗星紫山", now)
        notes.append("帝阵绞杀：当前气血减半，修为损失 30%，道伤 +2。")

    elif location == "荒古禁地":
        before = lifespan.shouyuan_of(doc)
        lost = int(float(rng.random()) * before)
        actual = lifespan.spend(doc, lost)
        old_realm, new_realm = _lower_realm(doc, 1)
        notes.append(f"时间牢笼：寿元 -{actual}，练气境界 {old_realm}→{new_realm}。")
        if float(rng.random()) < 0.3:
            _add_source_wounds(doc, 1, "副本恶性事件·荒古禁地", now)
            notes.append("时间道则侵蚀：道伤 +1。")

    elif location == "太初古矿":
        lost_percent = 0.4 + float(rng.random()) * 0.3
        doc.exp = max(0.0, float(doc.exp) * (1 - lost_percent))
        ext["xueqi"] = max(0.0, float(ext.get("xueqi", 0) or 0) * (1 - lost_percent))
        _add_source_wounds(doc, 1, "副本恶性事件·太初古矿", now)
        notes.append(f"混沌雾气吞噬精气：修为、血气各损 {lost_percent:.0%}，道伤 +1。")
        if float(rng.random()) < 0.3:
            delta = _random_losses(inventory, item_lookup, rng, cliff=False)
            if delta:
                notes.append("遁逃时遗失：" + _damage_text(delta) + "。")

    elif location == "石国皇都":
        lost_percent = 0.3 + float(rng.random()) * 0.3
        doc.exp = max(0.0, float(doc.exp) * (1 - lost_percent))
        ext["xueqi"] = max(0.0, float(ext.get("xueqi", 0) or 0) * (1 - lost_percent))
        _add_source_wounds(doc, 1, "副本恶性事件·石国皇都", now)
        notes.append(f"皇道龙气反噬：修为、血气各损 {lost_percent:.0%}，道伤 +1。")
        if float(rng.random()) < 0.1:
            delta["万灵图残骨一"] = 1
            notes.append("混乱中夺得【万灵图残骨一】×1。")

    elif location == "西陵界":
        before_hp = max(0.0, float(
            ext.get("hp", ext.get("hp_current", ext.get("hp_max", 0))) or 0))
        loss = before_hp * (0.4 + float(rng.random()) * 0.3)
        ext["hp"] = max(0.0, before_hp - loss)
        _add_source_wounds(doc, 2, "副本恶性事件·西陵界", now)
        notes.append(f"死亡道则侵蚀：当前气血损失 {int(loss)}，道伤 +2。")
        if float(rng.random()) < 0.15:
            delta["万灵图残骨三"] = 1
            notes.append("葬土深处寻得【万灵图残骨三】×1。")

    return delta, notes
