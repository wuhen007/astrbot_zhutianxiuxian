"""Read-only summaries of the player's optional cultivation systems.

The overview is shared by the rendered status panel and its plain-text
fallback. It deliberately reads persisted snapshots directly and avoids
state helpers that initialize, settle, or save player state.
"""
from __future__ import annotations

import copy
import math
from collections.abc import Mapping
from typing import Any, Callable

from . import fashan, inner_world, pet, xiaoshijie, yuanshen


def _number(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return parsed if math.isfinite(parsed) else default


def _integer(value: Any, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _card(key: str, title: str, *rows: tuple[str, str]) -> dict[str, Any]:
    return {
        "key": key,
        "title": title,
        "rows": [{"label": label, "value": value} for label, value in rows],
    }


def _deadline(end: Any, now: float) -> str:
    timestamp = _number(end)
    if timestamp > 10_000_000_000:
        timestamp /= 1000.0
    left = timestamp - now
    if left <= 0:
        return "待结算"
    minutes = max(1, math.ceil(left / 60.0))
    if minutes >= 60:
        hours, remainder = divmod(minutes, 60)
        return f"剩余 {hours} 小时 {remainder} 分钟" if remainder else f"剩余 {hours} 小时"
    return f"剩余 {minutes} 分钟"


def _fashan_card(doc: Any, now: float) -> dict[str, Any] | None:
    # The dedicated Fashan status command lazily settles Eternal Guard before
    # rendering. Mirror that calculation on a copy so #我 shows the same
    # elapsed-hour total without mutating the player's persisted document.
    snapshot = copy.deepcopy(doc)
    ext = getattr(snapshot, "ext", {})
    raw = ext if isinstance(ext, Mapping) else {}
    fashan.guard_tick(snapshot, now)
    raw = getattr(snapshot, "ext", {})
    raw = raw if isinstance(raw, Mapping) else {}
    state = raw.get("fashan")
    if not isinstance(state, Mapping) or not state.get("owned"):
        return None

    hp = max(0, _integer(state.get("hp")))
    hp_max = max(0, _integer(state.get("hp_max")))
    action = state.get("action")
    if isinstance(action, Mapping):
        kind = str(action.get("kind") or "行动")
        target = str(action.get("place") or action.get("plane") or "未知地点")
        count = max(1, _integer(action.get("count"), 1))
        action_text = f"{kind}·{target} ×{count}（{_deadline(action.get('end'), now)}）"
    else:
        action_text = "空闲"
    guard = raw.get("guard")
    guard_actors = guard.get("actors") if isinstance(guard, Mapping) else None
    if isinstance(guard_actors, Mapping):
        active_guard_actors = [
            actor for actor, record in guard_actors.items()
            if isinstance(record, Mapping) and not record.get("ended")
        ]
    elif isinstance(guard, Mapping) and not guard.get("ended"):
        legacy_actor = str(guard.get("actor") or "body")
        active_guard_actors = ["body" if legacy_actor == "self" else legacy_actor]
    else:
        active_guard_actors = []
    state_text = str(state.get("state") or "空闲")
    guard_rows: list[tuple[str, str]] = []
    if active_guard_actors:
        labels = "、".join("法身" if actor == "fashan" else "真身"
                          for actor in active_guard_actors)
        guard_rows.append(("永恒镇守", f"{labels}镇守中（仅击退维度灾厄时奖励纪元积累）"))
        if "fashan" in active_guard_actors:
            state_text = "镇守中"
            action_text = "永恒未知之地镇守"
    return _card(
        "fashan", "无上法身",
        ("所在位面", str(state.get("plane") or "未知")),
        ("状态", state_text),
        ("独立气血", f"{hp:,}/{hp_max:,}"),
        ("行动", action_text),
        *guard_rows,
    )


def _world_card(raw: Mapping[str, Any], now: float) -> dict[str, Any] | None:
    world = raw.get("xiaoshijie")
    if not isinstance(world, Mapping) or not world:
        return None

    level = max(1, _integer(world.get("level"), 1))
    config = xiaoshijie.WORLD_LEVELS.get(level)
    is_great_world = bool(world.get("大道界"))
    if is_great_world:
        world_type = "大道界"
        level_text = f"{level} 级"
    else:
        world_type = "小世界"
        level_text = f"{config['name']} {level} 级" if config else f"小世界 {level} 级"

    fields = world.get("fields")
    if not isinstance(fields, list):
        fields = world.get("药田") if isinstance(world.get("药田"), list) else []
    fields = [field for field in fields if isinstance(field, Mapping)]
    # advance_crops builds a new dict per field and estimates growth at `now`;
    # this private copy prevents lazy maturity display from changing the save.
    world_snapshot = dict(world)
    world_snapshot["fields"] = fields
    current_fields = xiaoshijie.advance_crops(world_snapshot, now)
    ripe = sum(1 for field in current_fields if _number(field.get("remaining")) <= 0)
    capacity = int(config["fields"]) if config else None
    fields_text = (f"{len(current_fields)}/{capacity}，成熟 {ripe}" if capacity is not None
                   else f"{len(current_fields)} 块，成熟 {ripe}")
    pets = world.get("pets")
    pet_count = sum(1 for pet in pets if isinstance(pet, Mapping)) \
        if isinstance(pets, (list, tuple)) else 0
    return _card(
        "xiaoshijie", "小世界",
        ("世界", str(world.get("name") or "无名世界")),
        ("类型 / 等级", f"{world_type} · {level_text}"),
        ("药田", fields_text),
        ("栖息地", f"{pet_count} 只仙宠"),
        ("分身挂机", "开启" if world.get("avatar") else "未开启"),
    )


def _yuanshen_card(doc: Any, now: float) -> dict[str, Any] | None:
    raw = getattr(doc, "ext", {})
    raw = raw if isinstance(raw, Mapping) else {}
    raw_state = raw.get("yuanshen")
    if not isinstance(raw_state, Mapping):
        return None
    # The status panel must remain read-only. Yuan Shen helpers normalize the
    # state and lazily recover heart on their document argument, so isolate it.
    snapshot = copy.deepcopy(doc)
    state = yuanshen.ensure(snapshot)
    level = state.get("level")
    shenyou = state.get("shenyou")
    current = yuanshen.cur_of(snapshot)
    maximum = yuanshen.max_of(snapshot)
    if level is None and not isinstance(shenyou, Mapping) and not (current or maximum):
        return None

    if level is None:
        level_text = "未凝练"
    else:
        idx = max(0, min(len(yuanshen.LEVEL_NAMES) - 1, _integer(level)))
        level_text = yuanshen.LEVEL_NAMES[idx]
    heart_current, heart_maximum = yuanshen.heart_of(snapshot, now)
    journey_text = "未神游"
    journey = yuanshen.journey(snapshot)
    if isinstance(journey, Mapping):
        place = str(journey.get("place_name") or "未知位面")
        layer = max(1, _integer(journey.get("layer"), 1))
        layer_name = str(journey.get("layer_name") or f"第 {layer} 层")
        journey_text = f"{place} · {layer_name}"
    return _card(
        "yuanshen", "元神",
        ("境界", level_text),
        ("元神", f"{current:,}/{maximum:,}"),
        ("心神", f"{heart_current}/{heart_maximum}"),
        ("神游", journey_text),
    )


def _inner_world_card(raw: Mapping[str, Any], cls_of: Callable[[str], str] | None) \
        -> dict[str, Any] | None:
    state = raw.get("inner_world")
    if not isinstance(state, Mapping):
        return None
    level = max(1, min(inner_world.LEVEL_CAP, _integer(state.get("level"), 1)))
    items = state.get("items")
    items = items if isinstance(items, Mapping) else {}
    try:
        st = {"level": level, "items": items}
        if cls_of is None:
            used_text = f"{sum(max(0, _integer(qty)) for qty in items.values())} 件物品"
        else:
            used_text = f"{inner_world.used(st, cls_of):g}/{inner_world.capacity(st)} 格"
    except Exception:
        used_text = f"{len(items)} 种物品"
    return _card(
        "inner_world", "内景地",
        ("等级", f"{level} 级"),
        ("储物", used_text),
    )


def _pet_card(raw: Mapping[str, Any], inventory: Mapping[str, Any] | None = None,
              cls_of: Callable[[str], str] | None = None) -> dict[str, Any] | None:
    active = raw.get("pet")
    active = active if isinstance(active, Mapping) and active.get("name") else None
    roster = raw.get("pet_roster")
    roster = [row for row in roster if isinstance(row, Mapping) and row.get("name")] \
        if isinstance(roster, (list, tuple)) else []
    instances = raw.get("pet_inventory")
    instances = [row for row in instances if isinstance(row, Mapping) and row.get("name")] \
        if isinstance(instances, (list, tuple)) else []
    habitat = raw.get("xiaoshijie")
    habitat = habitat if isinstance(habitat, Mapping) else {}
    residents = habitat.get("pets", habitat.get("栖息地", []))
    residents = [row for row in residents if isinstance(row, Mapping) and row.get("name")] \
        if isinstance(residents, list) else []
    inventory = inventory if isinstance(inventory, Mapping) else {}
    bag_pet_count = 0
    if callable(cls_of):
        for name, quantity in inventory.items():
            try:
                if str(cls_of(str(name)) or "") == "仙宠":
                    bag_pet_count += max(0, _integer(quantity))
            except Exception:
                continue
    if active is None and not roster and not instances and not residents and not bag_pet_count:
        return None

    rows: list[tuple[str, str]] = []
    if active is not None:
        snapshot = active.get("instance_data")
        info = dict(snapshot) if isinstance(snapshot, Mapping) else {}
        info.update(dict(active))
        quality = str(info.get("品级", info.get("quality", "仙胎")) or "仙胎")
        level = max(1, _integer(info.get("level", info.get("等级", 1)), 1))
        level_cap = max(level, _integer(info.get("等级上限", pet.GRADE_CAPS.get(quality, 100)),
                                         pet.GRADE_CAPS.get(quality, 100)))
        bonus = max(0.0, float(pet.stored_bonus(info) or 0))
        rows.append(("出战仙宠", f"{info.get('name') or active.get('name')}（{quality}）"))
        rows.append(("等级 / 修炼", f"{level}/{level_cap} · 加成 +{bonus:.1%}"))
    if roster or instances or bag_pet_count:
        rows.append(("契约与纳戒", f"{len(roster)} 只契约宠 · {len(instances)} 只独立仙宠 · 纳戒 {bag_pet_count} 只"))
    if residents:
        names = "、".join(str(row.get("name") or "仙宠") for row in residents[:3])
        if len(residents) > 3:
            names += f" 等 {len(residents)} 只"
        rows.append(("小世界寄养", names))
    return _card("pet", "仙宠", *rows)


def _proxy_card(raw: Mapping[str, Any], now: float) -> dict[str, Any] | None:
    state = raw.get("idle_proxy")
    state = state if isinstance(state, Mapping) else {}
    legacy = raw.get("legacy_source")
    legacy = legacy if isinstance(legacy, Mapping) else {}
    spirit = state.get("spirit") if isinstance(state.get("spirit"), Mapping) else {}
    deity = state.get("deity") if isinstance(state.get("deity"), Mapping) else {}

    legacy_spirit_tier = (max(1, min(9, _integer(legacy.get("灵性"), 1)))
                          if _integer(legacy.get("灵身")) else 0)
    spirit_tier = max(0, _integer(spirit.get("tier"), legacy_spirit_tier))
    deity_tier = max(0, _integer(deity.get("tier"), _integer(legacy.get("神祇"))))
    occupation = str(raw.get("occupation") or "").strip()
    if not (spirit_tier or deity_tier or occupation):
        return None

    rows: list[tuple[str, str]] = []
    if occupation:
        occupation_level = max(1, _integer(raw.get("occupation_level"), 1))
        rows.append(("职业", f"{occupation} {occupation_level} 级"))
    if spirit_tier:
        rows.append(("洞天灵身", f"{spirit_tier} 阶"))
    if deity_tier:
        rows.append(("道宫神祇", f"{deity_tier} 阶"))
    for label, holder in (("灵身代行", spirit), ("神祇代行", deity)):
        task = holder.get("task") if isinstance(holder, Mapping) else None
        if isinstance(task, Mapping):
            kind = str(task.get("kind") or "采集")
            task_names = {"herb": "采药", "mine": "采矿", "hunt": "狩猎",
                          "source": "寻源", "vein": "地脉引气", "source_vein": "寻脉定源"}
            end = task.get("ends_at")
            rows.append((label, f"{task_names.get(kind, kind)}（{_deadline(end, now)}）"
                                 if end is not None
                                 else f"{task_names.get(kind, kind)}（执行中）"))
    if not rows:
        return None
    return _card("occupation_proxy", "职业与代行", *rows)


def overview(doc: Any, now: float, *, cls_of: Callable[[str], str] | None = None,
             inventory: Mapping[str, Any] | None = None) \
        -> list[dict[str, Any]]:
    """Build cards from activated player snapshots without mutating `doc`."""
    ext = getattr(doc, "ext", {})
    ext = ext if isinstance(ext, Mapping) else {}
    stamp = _number(now)
    cards: list[dict[str, Any]] = []
    for card in (
        _fashan_card(doc, stamp),
        _world_card(ext, stamp),
        _pet_card(ext, inventory, cls_of),
        _yuanshen_card(doc, stamp),
        _inner_world_card(ext, cls_of),
        _proxy_card(ext, stamp),
    ):
        if card is not None:
            cards.append(card)
    if not cards:
        return [_card("empty", "玩法进度", ("提示", "随着境界成长，可逐步开启法身、小世界、元神等玩法。"))]
    return cards


def text_lines(cards: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...]) -> list[str]:
    """Plain-text representation of the exact cards used by `status.html`."""
    if not cards:
        return []
    result = ["--- 其他玩法 ---"]
    for card in cards:
        title = str(card.get("title") or "玩法")
        rows = card.get("rows")
        bits = [f"{row.get('label')}: {row.get('value')}"
                for row in rows or () if isinstance(row, Mapping)]
        result.append(f"{title}：" + "｜".join(bits))
    return result
