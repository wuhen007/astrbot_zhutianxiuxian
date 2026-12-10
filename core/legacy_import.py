"""只读预检与事务性导入 Yunzai 原版玩家/纳戒存档。

原版存档是按 QQ 分文件的 JSON；移植版把玩家聚合写入 SQLite、背包写入
inventory。该模块只负责边界转换，不在读取时修改源文件，也不自动覆盖已有玩家。
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections.abc import Sequence
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, Mapping

from . import custom_items
from . import xtzb
from . import gongfa_teaching
from . import ownway
from . import daotreasure
from .wenxian import EXP_PER_LEVEL, MAX_LEVEL


PLAYER_DIR_NAMES = ("xiuxian_player", "players")
NAJIE_DIR_NAMES = ("xiuxian_najie", "najie", "inventory")
EQUIPMENT_DIR_NAMES = ("xiuxian_equipment", "equipment")
SUTRA_JSON_CANDIDATES = (
    "resources/data/item/玩家自创帝经.json", "data/item/玩家自创帝经.json",
    "item/玩家自创帝经.json", "玩家自创帝经.json",
)
BATTLE_SKILL_JSON_CANDIDATES = (
    "resources/data/item/技能列表/技能列表{}.json",
    "data/item/技能列表/技能列表{}.json",
    "item/技能列表/技能列表{}.json",
    "技能列表/技能列表{}.json",
)
CUSTOM_JSON_CANDIDATES = (
    "resources/data/custom/custom.json", "data/custom/custom.json",
    "custom/custom.json", "custom.json",
)
INNATE_TREASURE_STATE_CANDIDATES = (
    "innate_treasure_state.json", "data/innate_treasure_state.json",
)
DAO_TREASURE_STATE_CANDIDATES = (
    "dao_treasure_state.json", "resources/data/dao_treasure_state.json",
    "data/dao_treasure_state.json",
)
ASSOCIATION_DIR_NAMES = ("association", "associations")
ASSOCIATION_ROLES = ("宗主", "副宗主", "长老", "内门弟子", "外门弟子")
ASSOCIATION_ROLE_LISTS = ASSOCIATION_ROLES[1:]
ASSOCIATION_ROLE_CAPS = {
    "副宗主": (1, 1, 1, 1, 2, 2, 3, 3),
    "长老": (1, 2, 3, 4, 5, 7, 8, 9),
    "内门弟子": (2, 3, 4, 5, 6, 8, 10, 12),
}


def _json(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, f"{path}: {exc}"
    if isinstance(value, dict):
        return value, None
    return None, f"{path}: 根值不是对象"


def _number(value: Any, default: int = 0) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return number


def _uid(raw: Mapping[str, Any], fallback: str) -> str:
    for key in ("uid", "id", "QQ", "qq", "user_id", "用户"):
        value = raw.get(key)
        if value is not None and str(value).strip():
            return str(value).replace("qg_", "").strip()
    return fallback.replace("qg_", "").strip()


def _association_uid(value: Any) -> str:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return ""
    return str(value).replace("qg_", "").strip()


def _association_joined_at(old_sect: Mapping[str, Any]) -> float | None:
    stamps = old_sect.get("time") or old_sect.get("加入时间")
    if not isinstance(stamps, (list, tuple)) or len(stamps) < 2:
        return None
    try:
        value = float(stamps[1])
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def normalize_association(raw: Mapping[str, Any], *, source_name: str = ""
                          ) -> tuple[dict[str, Any] | None, str | None]:
    name = str(raw.get("宗门名称") or source_name).strip()
    members = raw.get("所有成员")
    if not name or not isinstance(members, list):
        return None, f"{source_name or name or '宗门'}: 缺宗门名称或成员名册，拒绝映射"
    if source_name and name != str(source_name).strip():
        return None, f"{source_name}: 档案内宗门名称为「{name}」，与文件名不一致，拒绝映射"
    try:
        level = int(raw.get("宗门等级", 1) or 1)
        fund = int(raw.get("灵石池", 0) or 0)
    except (TypeError, ValueError, OverflowError):
        return None, f"{name}: 等级或基金不是有效整数，拒绝映射"
    if not 1 <= level <= 8 or fund < 0:
        return None, f"{name}: 原版等级/基金超出本地宗门模型范围，拒绝映射"
    member_uids = [_association_uid(uid) for uid in members]
    if not member_uids or any(not uid for uid in member_uids):
        return None, f"{name}: 成员名册含空或非法 UID，拒绝映射"
    if len(member_uids) != len(set(member_uids)):
        return None, f"{name}: 成员名册含重复 UID，拒绝映射"
    member_set = set(member_uids)
    capacity = (6, 9, 12, 15, 18, 21, 24, 27)[level - 1]
    if len(member_uids) > capacity:
        return None, f"{name}: 成员数超过 {level} 级宗门上限 {capacity}，拒绝映射"
    master = _association_uid(raw.get("宗主"))
    if not master or master not in member_set:
        return None, f"{name}: 宗主不在成员列表中，拒绝映射"
    role_uids = {"宗主": master}
    seen_roles = {master}
    for role in ASSOCIATION_ROLE_LISTS:
        values = raw.get(role)
        if not isinstance(values, list):
            return None, f"{name}: 缺少有效的「{role}」职位列表，拒绝映射"
        normalized = [_association_uid(uid) for uid in values]
        if any(not uid for uid in normalized) or len(normalized) != len(set(normalized)):
            return None, f"{name}: 「{role}」职位列表含空、非法或重复 UID，拒绝映射"
        cap = ASSOCIATION_ROLE_CAPS.get(role)
        if cap and len(normalized) > cap[level - 1]:
            return None, f"{name}: 「{role}」人数超过 {level} 级宗门职位上限 {cap[level - 1]}，拒绝映射"
        if any(uid not in member_set for uid in normalized):
            outsider = next(uid for uid in normalized if uid not in member_set)
            return None, f"{outsider}: 登记为「{role}」但不在「{name}」成员名册，拒绝映射"
        if any(uid in seen_roles for uid in normalized):
            duplicate = next(uid for uid in normalized if uid in seen_roles)
            return None, f"{duplicate}: 在「{name}」被登记到多个职位，拒绝映射"
        role_uids[role] = normalized
        seen_roles.update(normalized)
    if seen_roles != member_set:
        missing = sorted(member_set - seen_roles)
        return None, f"{missing[0]}: 在「{name}」成员名册中没有唯一职位记录，拒绝映射"

    def stamp(value: Any) -> float | None:
        if isinstance(value, (list, tuple)):
            value = value[-1] if value else None
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(result) or result <= 0:
            return None
        return result / 1000 if result > 100_000_000_000 else result

    created_at = stamp(raw.get("创立时间"))
    maintained_at = stamp(raw.get("维护时间"))
    if created_at is None or maintained_at is None:
        return None, f"{name}: 创立时间或维护时间格式无效，拒绝映射"
    power = raw.get("power")
    if isinstance(power, bool) or power not in (0, 1, "0", "1"):
        return None, f"{name}: 缺少明确凡界/仙界分区，拒绝映射"
    power = int(power)
    disciples_raw = raw.get("宗门弟子")
    if disciples_raw is not None and not isinstance(disciples_raw, list):
        return None, f"{name}: 宗门弟子不是列表，拒绝映射"
    disciples = []
    disciple_ids: set[int] = set()
    for index, entry in enumerate(disciples_raw or []):
        if not isinstance(entry, Mapping):
            return None, f"{name}: 宗门弟子[{index}]不是对象记录，拒绝映射"
        did = _number(entry.get("id"), -1)
        if did < 1 or did in disciple_ids:
            return None, f"{name}: 宗门弟子[{index}]序号缺失、无效或重复，拒绝映射"
        disciple_ids.add(did)
        disciple_name = str(entry.get("名号") or "").strip()
        root = entry.get("灵根")
        aptitude = str(entry.get("天资等级") or "").strip()
        specialty = str(entry.get("专长") or "")
        if specialty not in {"采药", "炼丹", "炼器", "阵法", "护山", "外务"}:
            return None, f"{name}: 宗门弟子包含未知专长「{specialty}」，拒绝映射"
        if not disciple_name or not isinstance(root, Mapping) or not aptitude:
            return None, f"{name}: 宗门弟子[{did}]缺少名号、灵根对象或天资，拒绝映射"
        try:
            affinity = float(entry["灵根契合度"])
            train = int(entry["培养等级"])
            loyalty = int(entry["忠诚度"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return None, f"{name}: 宗门弟子[{did}]缺少有效契合度、培养等级或忠诚度，拒绝映射"
        since = stamp(entry.get("招募时间"))
        status = entry.get("状态")
        if (not math.isfinite(affinity) or affinity <= 0 or train < 0 or loyalty < 0
                or status not in ("待命", "任职") or since is None):
            return None, f"{name}: 宗门弟子[{did}]字段超出原版档案范围，拒绝映射"
        disciples.append({"id": did, "name": disciple_name, "root": dict(root),
                          "aptitude": aptitude, "specialty": specialty,
                          "affinity": affinity, "realm": str(entry.get("境界") or "练气"),
                          "train": min(5, train), "loyalty": min(100, loyalty),
                          "status": status, "since": since})

    store = raw.get("宗门仓库", {})
    ops = raw.get("宗门运营", {})
    if not isinstance(store, Mapping) or not isinstance(ops, Mapping):
        return None, f"{name}: 宗门仓库或运营字段格式无效，拒绝映射"
    return {
        "name": name, "master_uid": master, "level": level, "fund": fund,
        "members": member_uids, "role_uids": role_uids,
        "created_at": created_at, "power": power,
        "build": max(0, _number(raw.get("宗门建设等级", 0))),
        "array_hp": max(0, _number(raw.get("大阵血量", 114514 * (10 if power else 1)))),
        "upkeep_at": maintained_at, "gate": max(0, _number(raw.get("最低加入境界", 0))),
        "beast": "" if raw.get("宗门神兽") in (None, 0, "0") else str(raw.get("宗门神兽")),
        "disciples": disciples,
        "disciple_seq": max(_number(raw.get("宗门弟子序号", 0)),
                             max((row["id"] for row in disciples), default=0)),
        "store": {key: max(0, _number(store.get(key, 0))) for key in ("药材", "丹药", "法器")},
        "reputation": max(0, _number(raw.get("宗门声望", 0))),
        "ops_at": stamp(ops.get("上次结算", 0)) or 0.0,
        "ops_streak": max(0, _number(ops.get("连续运营", 0))),
        "unmapped_fields": ["药园"] if "药园" in raw else [],
        "legacy_source": dict(raw),
    }, None


def _normalize_wenxian(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None

    claimed = sorted({
        level for value in raw.get("claimed", []) if (level := _number(value, -1)) in range(1, MAX_LEVEL + 1)
    }) if isinstance(raw.get("claimed"), list) else []
    level = max(0, _number(raw.get("level", 0)), max(claimed, default=0))
    total_exp = max(0, _number(raw.get("exp", 0)), level * EXP_PER_LEVEL)
    total_exp = min(MAX_LEVEL * EXP_PER_LEVEL, total_exp)
    level = min(MAX_LEVEL, total_exp // EXP_PER_LEVEL)
    exp = min(EXP_PER_LEVEL - 1, total_exp - level * EXP_PER_LEVEL)
    unlocked = raw.get("unlocked")
    tasks = raw.get("tasks") if isinstance(raw.get("tasks"), Mapping) else {}
    source_weekly = tasks.get("weekly") if isinstance(tasks.get("weekly"), Mapping) else {}
    source_progress = source_weekly.get("progress") if isinstance(source_weekly.get("progress"), Mapping) else {}
    weekly_progress = {
        "daily_task": _number(source_progress.get("dailyTask", 0)),
        "tianjiao": _number(source_progress.get("tianjiao", 0)),
        "stone_market": _number(source_progress.get("stoneMarket", 0)),
        "spirit_heart": _number(source_progress.get("spiritHeart", 0)),
        "dungeon": _number(source_progress.get("dungeon", 0)),
    }
    trial = raw.get("trial") if isinstance(raw.get("trial"), Mapping) else {}
    clue = raw.get("clue") or False
    return {
        "active": bool(unlocked) if isinstance(unlocked, bool) else bool(total_exp or claimed),
        "clue": clue,
        "step": 3 if trial.get("clueExplored") else 0,
        "level": level,
        "exp": exp,
        "claimed": claimed,
        "daily": {},
        "weekly": {
            "week": str(source_weekly.get("weekKey") or ""),
            "prog": weekly_progress,
            "claimed": bool(source_weekly.get("claimed")),
        },
        "trial": {
            "dailyTasks": min(7, max(0, _number(trial.get("dailyTasks", 0)))),
            "lastDailyTaskDate": str(trial.get("lastDailyTaskDate") or ""),
            "innerWorldOpened": bool(trial.get("innerWorldOpened")),
            "tianjiaoDefeated": bool(trial.get("tianjiaoDefeated")),
            "clueExplored": bool(trial.get("clueExplored")),
        },
        "pendingExp": max(0, _number(raw.get("pendingExp", 0))),
        "dungeonClueAttempts": min(30, max(0, _number(raw.get("dungeonClueAttempts", 0)))),
        "lastDungeonClueDate": str(raw.get("lastDungeonClueDate") or ""),
        "legacyTasks": dict(tasks),
    }


def normalize_player(raw: Mapping[str, Any], uid_hint: str) -> tuple[dict[str, Any], list[str]]:
    """把原版常见中文字段转换为 PlayerDoc 可保存的字典。"""
    uid = _uid(raw, uid_hint)
    # 原版 level_id/Physique_id 从 1 开始；PlayerDoc 的 index 从 0 开始。
    realm = raw.get("realm_index", raw.get("level_id", raw.get("境界等级", raw.get("境界", 1))))
    physique = raw.get("physique_index", raw.get("Physique_id", raw.get("炼体等级", raw.get("炼体境界", 1))))
    realm_index = max(0, _number(realm) - (0 if "realm_index" in raw else 1))
    physique_index = max(0, _number(physique) - (0 if "physique_index" in raw else 1))
    preserved = dict(raw)
    # 这些是 Python 现有系统已经消费的领域状态；原文档仍完整保存在 legacy_source。
    state_map = {
        "yuanshi": _number(raw.get("源石", 0)),
        "hp_current": max(0, _number(raw.get("当前血量", 0))),
        "hp_max": max(0, _number(raw.get("血量上限", 0))),
        "xueqi": max(0, _number(raw.get("血气", 0))),
        "lifespan": max(0, _number(raw.get("寿元", 0))),
        "potential": max(0, _number(raw.get("仙道潜力", 0))),
        "daoxin": max(0, _number(raw.get("道心值", raw.get("道心", 0)))),
        "modao": max(0, _number(raw.get("魔道值", 0))),
        "power_place": raw.get("power_place", 0),
        "luck": _number(raw.get("幸运", 0)),
        "speed": _number(raw.get("速度", 100)),
        "occupation": raw.get("occupation", []),
        "occupation_level": max(0, _number(raw.get("occupation_level", 0))),
        "cultivation_efficiency": float(raw.get("修炼效率提升", 0) or 0),
    }
    old_sect = raw.get("宗门")
    if isinstance(old_sect, Mapping) and old_sect.get("宗门名称"):
        state_map["sect"] = str(old_sect["宗门名称"])
        role = str(old_sect.get("职位") or "外门弟子")
        if role in ASSOCIATION_ROLES:
            state_map["sect_role"] = role
        donations = old_sect.get("lingshi_donate")
        if donations is not None:
            state_map["sect_donated_total"] = max(0, _number(donations))
        joined_at = _association_joined_at(old_sect)
        if joined_at is not None:
            state_map["sect_joined_at"] = joined_at
    inheritance = raw.get("虚天之主传承")
    if inheritance:
        state_map["虚天之主传承"] = bool(inheritance)
    innate_current = str(raw.get("当前先天至宝") or "").strip()
    dao_current = str(raw.get("当前大道至宝") or "").strip()
    current = innate_current or ("永恒仙图" if dao_current == "永恒仙图" else "")
    if current:
        state_map["xtzb"] = {"owned": [current], "current": current}
    wenxian_state = _normalize_wenxian(raw.get("问仙令"))
    if wenxian_state is not None:
        state_map["wenxian"] = wenxian_state
    if isinstance(raw.get("灵根"), Mapping):
        state_map["linggen"] = dict(raw["灵根"])
    elif isinstance(raw.get("linggen"), list) and raw["linggen"]:
        state_map["linggen_legacy"] = list(raw["linggen"])
    if isinstance(raw.get("学习的功法"), list):
        state_map["gongfa"] = list(raw["学习的功法"])
    aptitude = str(raw.get("天资等级") or "").strip()
    if aptitude:
        state_map["legacy_aptitude"] = {
            "name": aptitude, "description": str(raw.get("天资评价") or ""),
        }
    preserved.pop("ext", None)
    ext = {"legacy_source": preserved, **state_map}
    from .player import merge_legacy_proficiency
    merge_legacy_proficiency(ext)
    doc = {
        "uid": uid,
        "name": str(raw.get("name", raw.get("名号", raw.get("姓名", ""))) or ""),
        "realm_table": str(raw.get("realm_table", "Level/练气境界")),
        "realm_index": realm_index,
        "physique_index": physique_index,
        "exp": max(0, _number(raw.get("exp", raw.get("修为", 0)))),
        "stones": max(0, _number(raw.get("stones", raw.get("灵石", 0)))),
        "state": str(raw.get("state", raw.get("当前动作", raw.get("状态", "空闲"))) or "空闲"),
        "state_start": float(raw.get("state_start", raw.get("动作开始时间", 0)) or 0),
        "created_at": float(raw.get("created_at", raw.get("创建时间", 0)) or 0),
        # 原版没有一一对应的 ext 字段；完整源文档放入命名空间，避免静默丢失。
        "ext": ext,
    }
    warnings: list[str] = []
    if not doc["uid"]:
        warnings.append("缺少玩家 UID")
    if not doc["name"]:
        warnings.append(f"{uid}: 缺少名号，使用空字符串")
    if _number(realm, -1) < 0:
        warnings.append(f"{uid}: 境界无法转换，回退为 0")
    return doc, warnings


def normalize_inventory(raw: Mapping[str, Any]) -> tuple[dict[str, int], list[str]]:
    """展开原版纳戒分类数组；装备按名称聚合，数量字段兼容 num/数量/amount。"""
    out: dict[str, int] = {}
    warnings: list[str] = []
    for category, entries in raw.items():
        if category in ("灵石", "源石") or not isinstance(entries, list):
            continue
        for item in entries:
            if not isinstance(item, Mapping):
                warnings.append(f"{category}: 忽略非对象条目")
                continue
            name = str(item.get("name", item.get("名称", item.get("物品", ""))) or "").strip()
            qty = _number(item.get("num", item.get("数量", item.get("amount", 1))), 0)
            if not name:
                warnings.append(f"{category}: 忽略无名称条目")
            elif qty < 0:
                warnings.append(f"{name}: 数量为负，拒绝导入")
            elif qty:
                out[name] = out.get(name, 0) + qty
    return out, warnings


def normalize_equipment(raw: Mapping[str, Any]) -> tuple[dict[str, str], list[str]]:
    """把原版独立装备档转换为 Python `ext["equipment"]` 五槽位名称。"""
    slots = ("武器", "护具", "法宝", "帝兵", "至宝", "饰品", "帝具")
    out: dict[str, str] = {}
    warnings: list[str] = []
    for slot in slots:
        item = raw.get(slot)
        if item in (None, "", False):
            continue
        if isinstance(item, Mapping):
            name = str(item.get("先天至宝本体") or item.get("name", item.get("名称", "")) or "").strip()
        else:
            name = str(item).strip()
        if not name:
            warnings.append(f"{slot}: 装备条目没有名称")
            continue
        # Python 装备模块使用“至宝”槽；原版旧字段“饰品/帝具”保留在 legacy_source。
        target = "至宝" if slot in ("饰品", "帝具") else slot
        if target in out:
            warnings.append(f"{target}: 存在多个装备，保留 {out[target]}，忽略 {name}")
            continue
        out[target] = name
    return out, warnings


def normalize_equipment_instances(raw: Mapping[str, Any]) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    """Preserve original per-item equipment snapshots before name/quantity aggregation."""
    out: dict[str, list[dict[str, Any]]] = {}
    warnings: list[str] = []
    entries = raw.get("装备")
    if not isinstance(entries, list):
        return out, warnings
    for index, item in enumerate(entries):
        if not isinstance(item, Mapping):
            warnings.append(f"装备[{index}]: 忽略非对象条目")
            continue
        name = str(item.get("name", item.get("名称", item.get("物品", ""))) or "").strip()
        qty = _number(item.get("num", item.get("数量", item.get("amount", 1))), 0)
        if not name or qty <= 0:
            continue
        card = dict(item)
        card["name"] = name
        card["class"] = "装备"
        card["数量"] = qty
        out.setdefault(name, []).append(card)
    return out, warnings


def normalize_innate_treasure_state(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Map original owner/equipment records into the calamity Xutian-world schema."""
    world = xtzb.world_of({})
    owners = raw.get("owners") if isinstance(raw.get("owners"), Mapping) else {}
    for treasure, source in owners.items():
        if not isinstance(source, Mapping):
            continue
        owner = dict(source)
        owner["uid"] = str(owner.pop("ownerId", owner.get("uid", "")) or "")
        if "ownerName" in owner:
            owner["name"] = str(owner.pop("ownerName") or "")
        owner["at"] = _seconds(owner.pop("claimedAt", owner.get("at", 0)))
        if "previousOwnerId" in owner:
            owner["previous"] = str(owner["previousOwnerId"])
        world["owners"][str(treasure)] = owner
    equipped = raw.get("equipped") if isinstance(raw.get("equipped"), Mapping) else {}
    for treasure, source in equipped.items():
        if not isinstance(source, Mapping):
            continue
        record = dict(source)
        record["uid"] = str(record.pop("ownerId", record.get("uid", "")) or "")
        record["sect"] = str(record.pop("sectName", record.get("sect", "")) or "")
        if "equippedAt" in record:
            record["at"] = _seconds(record.pop("equippedAt"))
        world["equipped"][str(treasure)] = record
    decree = raw.get("decree")
    if isinstance(decree, Mapping):
        decree_record = dict(decree)
        for key in ("startedAt", "expiresAt"):
            decree_record.pop(key, None)
        world["decree"] = {
            **decree_record,
            "owner": str(decree.get("ownerId") or decree.get("owner") or ""),
            "started": _seconds(decree.get("startedAt", decree.get("started", 0))),
            "expires": _seconds(decree.get("expiresAt", decree.get("expires", 0))),
            "borrowed": [str(uid) for uid in
                         (decree.get("borrowedQqs", decree.get("borrowed", [])) or [])],
        }
    landscapes = raw.get("landscapeRealms")
    if isinstance(landscapes, list):
        world["landscapes"] = [
            {
                "owner": str(realm.get("ownerId") or realm.get("owner") or ""),
                "name": str(realm.get("ownerName") or realm.get("name") or ""),
                "src": str(realm.get("sourceType") or realm.get("src") or ""),
                "id": str(realm.get("id") or ""),
                "created": _seconds(realm.get("createdAt", realm.get("created", 0))),
                "expires": _seconds(realm.get("expiresAt", realm.get("expires", 0))),
                "last": _seconds(realm.get("lastSettlementAt", realm.get("last", 0))),
                "hourly": {
                    "exp": int((realm.get("hourlyReward") or {}).get("修为", 0) or 0),
                    "xueqi": int((realm.get("hourlyReward") or {}).get("血气", 0) or 0),
                    "stones": int((realm.get("hourlyReward") or {}).get("灵石", 0) or 0),
                },
                "invited": [str(uid) for uid in
                            (realm.get("invitedQqs", realm.get("invited", [])) or [])],
            }
            for realm in landscapes if isinstance(realm, Mapping)
        ]
    eternal = raw.get("eternalMap")
    if isinstance(eternal, Mapping):
        eternal_owner = str(eternal.get("ownerId") or eternal.get("owner") or "")
        eternal_record = dict(eternal)
        for key in ("startedAt", "formedAt"):
            eternal_record.pop(key, None)
        world["eternal"] = {
            **eternal_record,
            "owner": eternal_owner,
            "name": str(eternal.get("ownerName") or eternal.get("name") or ""),
            "started_at": _seconds(eternal.get("startedAt", eternal.get("started_at", 0))),
            "formed_at": _seconds(eternal.get("formedAt", eternal.get("formed_at", 0))),
            "started_world_year": int(eternal.get("startedAtWorldYear",
                                                   eternal.get("started_world_year", 0)) or 0),
            "ready_world_year": int(eternal.get("readyAtWorldYear",
                                                 eternal.get("ready_world_year", 0)) or 0),
            "formed_world_year": int(eternal.get("formedAtWorldYear",
                                                  eternal.get("formed_world_year", 0)) or 0),
        }
        if eternal_owner:
            world["owners"].setdefault("永恒仙图", {
                "uid": eternal_owner,
                "name": str(eternal.get("ownerName") or eternal_owner),
                "at": _seconds(eternal.get("formedAt", eternal.get("startedAt", 0))),
            })
            status_key = "fusedInto" if eternal.get("status") == "formed" else "gestatingInto"
            year_key = "fusedAtWorldYear" if eternal.get("status") == "formed" else "gestationStartedAtWorldYear"
            for name in xtzb.ETERNAL_COMPONENTS:
                record = world["owners"].get(name)
                if isinstance(record, dict) and record.get("uid") == eternal_owner:
                    record[status_key] = "永恒仙图"
                    record[year_key] = world["eternal"].get("started_world_year", 0)
    return world


def normalize_dao_treasure_state(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Convert the original civilization forge state into the shared dt world view."""
    project = raw.get("project") if isinstance(raw.get("project"), Mapping) else None
    treasure = raw.get("treasure") if isinstance(raw.get("treasure"), Mapping) else None
    if not treasure and project and project.get("status") == "completed":
        treasure = {
            "name": project.get("name"), "ownerId": project.get("ownerId"),
            "ownerName": project.get("ownerName"),
            "completedWorldYear": project.get("completedWorldYear"),
            "completedEpoch": project.get("completedEpoch"),
            "integrity": project.get("integrity", 100), "body": project.get("body", "完整"),
            "authorities": project.get("authorities", {}), "origin": 12,
            "lastRecoveryEpoch": project.get("completedEpoch", 1),
        }
    result = {
        "project": dict(project) if project else None,
        "treasure": None, "invites": {}, "history": [], "gongfa_registry": [],
    }
    if treasure:
        owner = str(treasure.get("ownerId") or treasure.get("owner_id") or "")
        delivery = treasure.get("delivery")
        delivered = (delivery.get("status") if isinstance(delivery, Mapping) else delivery)
        result["treasure"] = {
            "name": str(treasure.get("name") or ""),
            "owner_id": owner,
            "owner_name": str(treasure.get("ownerName") or treasure.get("owner_name") or owner),
            "completed_year": int(treasure.get("completedWorldYear", treasure.get("completed_year", 0)) or 0),
            "completed_epoch": int(treasure.get("completedEpoch", treasure.get("completed_epoch", 1)) or 1),
            "integrity": int(treasure.get("integrity", 100) or 0),
            "body": str(treasure.get("body") or "完整"),
            "authorities": dict(treasure.get("authorities") or {}),
            "origin": int(treasure.get("origin", 12) or 0),
            "last_recovery_epoch": int(treasure.get("lastRecoveryEpoch", treasure.get("last_recovery_epoch", 1)) or 1),
            "uses": dict(treasure.get("uses") or {}),
            "ultimate_technique": treasure.get("ultimateTechnique", treasure.get("ultimate_technique")),
            "dao_world": treasure.get("daoWorld", treasure.get("dao_world")),
            "delivery": "delivered" if delivered == "delivered" else "pending",
        }
        result["invites"] = dict(treasure.get("invites") or {})
    return result


def merge_dao_treasure_world(current: Mapping[str, Any] | None,
                             imported: Mapping[str, Any]) -> dict[str, Any]:
    world = dict(current) if isinstance(current, Mapping) else {}
    world.setdefault("project", None)
    world.setdefault("treasure", None)
    world.setdefault("invites", {})
    world.setdefault("history", [])
    world.setdefault("gongfa_registry", [])
    if world.get("project") is None and imported.get("project"):
        world["project"] = dict(imported["project"])
    if world.get("treasure") is None and imported.get("treasure"):
        world["treasure"] = dict(imported["treasure"])
    world["invites"] = {**dict(imported.get("invites") or {}),
                         **dict(world.get("invites") or {})}
    world["gongfa_registry"] = gongfa_teaching.merge_gongfa_rows(
        world.get("gongfa_registry"), imported.get("gongfa_registry"))
    return world


def _seconds(value: Any) -> float:
    """Original innate-state timestamps are JavaScript milliseconds; port stores seconds."""
    try:
        stamp = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return stamp / 1000.0 if stamp > 100_000_000_000 else stamp


def _record_time(record: Any, *keys: str) -> float:
    if not isinstance(record, Mapping):
        return 0.0
    values = []
    for key in keys:
        try:
            values.append(float(record.get(key, 0) or 0))
        except (TypeError, ValueError, OverflowError):
            continue
    return max(values, default=0.0)


def merge_innate_treasure_states(states: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Resolve duplicate legacy snapshots by source timestamps, keeping first on ties."""
    merged = xtzb.world_of({})
    owner_times: dict[str, float] = {}
    equipped_times: dict[str, float] = {}
    landscape_times: dict[tuple[str, str, float], float] = {}
    decree_time = eternal_time = 0.0
    for state in states:
        for name, record in (state.get("owners") or {}).items():
            if not isinstance(record, Mapping):
                continue
            key = str(name)
            stamp = _record_time(record, "at", "claimedAt", "transferredAt")
            if key not in merged["owners"] or stamp > owner_times[key]:
                merged["owners"][key] = dict(record)
                owner_times[key] = stamp
        for name, record in (state.get("equipped") or {}).items():
            if not isinstance(record, Mapping):
                continue
            key = str(name)
            stamp = _record_time(record, "at", "equippedAt")
            if key not in merged["equipped"] or stamp > equipped_times[key]:
                merged["equipped"][key] = dict(record)
                equipped_times[key] = stamp
        decree = state.get("decree")
        stamp = _record_time(decree, "started", "startedAt")
        if isinstance(decree, Mapping) and (merged.get("decree") is None or stamp > decree_time):
            merged["decree"] = dict(decree)
            decree_time = stamp
        for row in state.get("landscapes") or []:
            if not isinstance(row, Mapping):
                continue
            key = (str(row.get("id") or ""), str(row.get("owner") or ""),
                   float(row.get("created", 0) or 0))
            stamp = _record_time(row, "last", "created")
            if key not in landscape_times:
                merged["landscapes"].append(dict(row))
                landscape_times[key] = stamp
            elif stamp > landscape_times[key]:
                index = next(i for i, old in enumerate(merged["landscapes"])
                             if (str(old.get("id") or ""), str(old.get("owner") or ""),
                                 float(old.get("created", 0) or 0)) == key)
                merged["landscapes"][index] = dict(row)
                landscape_times[key] = stamp
        eternal = state.get("eternal")
        stamp = max(_record_time(eternal, "formed_at", "formedAt"),
                    _record_time(eternal, "started_at", "startedAt"))
        if isinstance(eternal, Mapping) and (merged.get("eternal") is None or stamp > eternal_time):
            merged["eternal"] = dict(eternal)
            eternal_time = stamp
        for row in state.get("board") or []:
            if row not in merged["board"]:
                merged["board"].append(row)
    merged["board"] = merged["board"][-20:]
    return merged


def merge_innate_treasure_world(current: Mapping[str, Any] | None,
                                imported: Mapping[str, Any]) -> dict[str, Any]:
    """Merge original shared state without replacing any current local ownership."""
    world = xtzb.world_of({xtzb.WORLD_KEY: dict(current or {})})
    world["owners"] = {str(name): dict(record) if isinstance(record, Mapping) else record
                       for name, record in world["owners"].items()}
    world["equipped"] = {str(name): dict(record) if isinstance(record, Mapping) else record
                         for name, record in world["equipped"].items()}
    world["landscapes"] = [dict(row) for row in world["landscapes"] if isinstance(row, Mapping)]
    world["board"] = [dict(row) if isinstance(row, Mapping) else row for row in world["board"]]
    for name, record in (imported.get("owners") or {}).items():
        world["owners"].setdefault(str(name), record)
    for name, record in (imported.get("equipped") or {}).items():
        if not isinstance(record, Mapping):
            continue
        owner = world["owners"].get(str(name))
        owner_uid = str((owner or {}).get("uid") or (owner or {}).get("ownerId") or "")
        equipped_uid = str(record.get("uid") or record.get("ownerId") or "")
        if str(name) in world["equipped"]:
            current_equipped = world["equipped"][str(name)]
            current_uid = str((current_equipped or {}).get("uid")
                              or (current_equipped or {}).get("ownerId") or "")
            if not owner_uid or current_uid != owner_uid:
                world["equipped"].pop(str(name), None)
        if (str(name) not in world["equipped"] and owner_uid
                and owner_uid == equipped_uid):
            world["equipped"][str(name)] = record
    if world.get("decree") is None and imported.get("decree"):
        world["decree"] = imported["decree"]
    landscape_indexes = {
        (str(row.get("id") or ""), str(row.get("owner") or ""),
         float(row.get("created", 0) or 0)): index
        for index, row in enumerate(world.get("landscapes", [])) if isinstance(row, Mapping)
    }
    for row in imported.get("landscapes") or []:
        if not isinstance(row, Mapping):
            continue
        key = (str(row.get("id") or ""), str(row.get("owner") or ""),
               float(row.get("created", 0) or 0))
        index = landscape_indexes.get(key)
        if index is None:
            world.setdefault("landscapes", []).append(dict(row))
            landscape_indexes[key] = len(world["landscapes"]) - 1
        elif _record_time(row, "last", "created") > _record_time(
                world["landscapes"][index], "last", "created"):
            world["landscapes"][index] = dict(row)
    if world.get("eternal") is None and imported.get("eternal"):
        world["eternal"] = imported["eternal"]
    imported_board = imported.get("board")
    if isinstance(imported_board, list):
        board = world.setdefault("board", [])
        board.extend(row for row in imported_board if row not in board)
        world["board"] = board[-20:]
    return world


def _merge_incremental_innate_state(current: Mapping[str, Any], imported: Mapping[str, Any],
                                    baseline: Mapping[str, Any], local_baseline: Mapping[str, Any],
                                    known_owner_names: set[str], migrated_at: float
                                    ) -> dict[str, Any]:
    """Apply new legacy sources without resurrecting pre-migration released owners."""
    world = xtzb.world_of({xtzb.WORLD_KEY: dict(current)})
    world["owners"] = {str(name): dict(record) if isinstance(record, Mapping) else record
                       for name, record in world["owners"].items()}
    imported_owners = imported.get("owners") if isinstance(imported.get("owners"), Mapping) else {}
    baseline_owners = baseline if isinstance(baseline, Mapping) else {}
    for name, record in imported_owners.items():
        key = str(name)
        current_owner = world["owners"].get(key)
        baseline_owner = baseline_owners.get(key)
        local_owner = local_baseline.get(key) if isinstance(local_baseline, Mapping) else None
        stamp = _record_time(record, "at", "claimedAt", "transferredAt")
        if current_owner is None:
            if key not in known_owner_names:
                world["owners"][key] = dict(record)
            continue
        if local_owner is not None and dict(current_owner) == dict(local_owner):
            continue
        if baseline_owner is None or dict(current_owner) != dict(baseline_owner):
            continue
        if stamp > _record_time(current_owner, "at", "claimedAt", "transferredAt"):
            world["owners"][key] = dict(record)
    eligible = dict(imported)
    eligible["owners"] = {
        name: record for name, record in imported_owners.items()
        if (world["owners"].get(str(name)) is not None
            and str((world["owners"].get(str(name)) or {}).get("uid")
                    or (world["owners"].get(str(name)) or {}).get("ownerId") or "")
            == str((record or {}).get("uid") or (record or {}).get("ownerId") or ""))
    }
    # Preserve current world records; additive legacy state still merges by its domain identity.
    return merge_innate_treasure_world(world, eligible)


def _migration_sources(marker: Any) -> dict[str, str]:
    if not isinstance(marker, Mapping):
        return {}
    result: dict[str, str] = {}
    rows = marker.get("sources")
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, Mapping) and row.get("source"):
                result[str(row["source"])] = str(row.get("sha256") or "")
    if not result and marker.get("source"):
        result[str(marker["source"])] = str(marker.get("sha256") or "")
    return result


async def migrate_innate_treasure_state(db: Any, source: str | Path,
                                        now: float | None = None,
                                        world_lock: Any | None = None) -> bool:
    """Backward-compatible single-file entry point for the global-state migration."""
    return await migrate_innate_treasure_states(db, [source], now, world_lock)


async def migrate_innate_treasure_states(db: Any, sources: Sequence[str | Path],
                                         now: float | None = None,
                                         world_lock: Any | None = None) -> bool:
    """Merge every distinct legacy global-state snapshot once, newest owner first."""
    payloads: dict[str, tuple[str, dict[str, Any]]] = {}
    for source in sources:
        path = Path(source).expanduser().resolve()
        key = str(path)
        if key in payloads or not path.is_file():
            continue
        payload = path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        original = json.loads(payload.decode("utf-8"))
        if not isinstance(original, dict):
            raise ValueError(f"{path}: innate_treasure_state.json 根值不是对象")
        payloads[key] = (digest, normalize_innate_treasure_state(original))
    if not payloads:
        return False
    imported = merge_innate_treasure_states([row[1] for row in payloads.values()])
    if world_lock is not None:
        async with world_lock:
            return await migrate_innate_treasure_states(db, sources, now, world_lock=None)
    async with db.calamity_lock:
        async with db.transaction(immediate=True):
            calamity = await db.get_calamity()
            markers = calamity.get("legacy_innate_state_migrations")
            markers = markers if isinstance(markers, dict) else {}
            completed = markers.get("completed")
            completed = completed if isinstance(completed, Mapping) else None
            prior_sources = _migration_sources(completed)
            changed_sources = {
                source: row[0] for source, row in payloads.items()
                if prior_sources.get(source) != row[0]
            }
            if completed and not changed_sources:
                return False
            current = xtzb.world_of(calamity)
            local_owners = {str(name): dict(record) if isinstance(record, Mapping) else record
                            for name, record in current.get("owners", {}).items()}
            if completed:
                baseline = completed.get("owners") if isinstance(completed.get("owners"), Mapping) else {}
                local_baseline = completed.get("local_owners") if isinstance(
                    completed.get("local_owners"), Mapping) else {}
                if not baseline:
                    legacy_states = []
                    for previous_source, previous_hash in prior_sources.items():
                        old_path = Path(previous_source)
                        if not old_path.is_file():
                            continue
                        old_payload = old_path.read_bytes()
                        if hashlib.sha256(old_payload).hexdigest() != previous_hash:
                            continue
                        old_raw = json.loads(old_payload.decode("utf-8"))
                        if isinstance(old_raw, dict):
                            legacy_states.append(normalize_innate_treasure_state(old_raw))
                    baseline = merge_innate_treasure_states(legacy_states).get("owners", {})
                known_owner_names = set(str(name) for name in
                                        (completed.get("owner_names") or baseline.keys()))
                imported = merge_innate_treasure_states(
                    [state for source, (_digest, state) in payloads.items()
                     if source in changed_sources])
                world = _merge_incremental_innate_state(
                    current, imported, baseline, local_baseline, known_owner_names,
                    _record_time(completed, "migrated_at"))
                source_baseline = {str(name): dict(record) if isinstance(record, Mapping) else record
                                   for name, record in baseline.items()}
                for name, record in (imported.get("owners") or {}).items():
                    if (name not in source_baseline or _record_time(
                            record, "at", "claimedAt", "transferredAt") > _record_time(
                                source_baseline[name], "at", "claimedAt", "transferredAt")):
                        source_baseline[str(name)] = dict(record)
                known_owner_names.update(str(name) for name in source_baseline)
            else:
                world = merge_innate_treasure_world(current, imported)
                source_baseline = {str(name): dict(record) if isinstance(record, Mapping) else record
                                   for name, record in (imported.get("owners") or {}).items()}
                known_owner_names = set(source_baseline)
            xtzb.set_world(calamity, world)
            migrated_at = time.time() if now is None else float(now)
            all_sources = {**prior_sources, **{str(source): row[0]
                                                for source, row in payloads.items()}}
            first_source = next(iter(all_sources), "")
            prior_owner_names = set(str(name) for name in (completed or {}).get("owner_names", []))
            imported_owner_names = set(str(name) for name in (imported.get("owners") or {}))
            local_owner_names = set(str(name) for name in (current.get("owners") or {}))
            markers["completed"] = {
                "source": first_source,
                "sha256": all_sources.get(first_source, ""),
                "sources": [{"source": source, "sha256": digest}
                            for source, digest in all_sources.items()],
                "owners": source_baseline,
                "owner_names": sorted(known_owner_names | prior_owner_names
                                      | imported_owner_names | local_owner_names),
                "local_owners": (dict((completed or {}).get("local_owners") or {}) if completed else
                                 local_owners),
                "migrated_at": migrated_at,
                "source_type": str((completed or {}).get("source_type") or "startup"),
            }
            calamity["legacy_innate_state_migrations"] = markers
            await db.save_calamity(calamity)
    return True


def _find_custom_json(root: Path) -> Path | None:
    for relative in CUSTOM_JSON_CANDIDATES:
        path = root / relative
        if path.is_file():
            return path
    return None


def _find_sutra_json(root: Path) -> Path | None:
    for relative in SUTRA_JSON_CANDIDATES:
        path = root / relative
        if path.is_file():
            return path
    return None

def _find_dir(root: Path, names: tuple[str, ...]) -> Path | None:
    for base in (root, root / "resources" / "data"):
        for name in names:
            path = base / name
            if path.is_dir():
                return path
    return None


def preflight(root: str | Path) -> dict[str, Any]:
    """扫描原版目录并返回可审阅报告；不会连接数据库或写文件。"""
    base = Path(root)
    player_dir = _find_dir(base, PLAYER_DIR_NAMES)
    najie_dir = _find_dir(base, NAJIE_DIR_NAMES)
    equipment_dir = _find_dir(base, EQUIPMENT_DIR_NAMES)
    association_dir = _find_dir(base, ASSOCIATION_DIR_NAMES)
    report: dict[str, Any] = {
        "source": str(base), "players": [], "sects": [], "errors": [], "warnings": [],
        "source_sha256": {}, "custom_equipment": None,
        "innate_treasure_state": None, "innate_treasure_state_source": None,
        "innate_treasure_state_sources": [],
        "dao_treasure_state": None, "dao_treasure_state_source": None,
        "dynamic_gongfa": [], "dynamic_battle_skills": [], "ready": False,
    }
    if not player_dir:
        report["errors"].append("找不到 xiuxian_player/players 目录")
        return report
    unmapped_sects: set[str] = set()
    failed_sect_reads: set[str] = set()
    sects_by_name: dict[str, dict[str, Any]] = {}
    if association_dir:
        for sect_path in sorted(association_dir.glob("*.json")):
            sect_raw, sect_error = _json(sect_path)
            report["source_sha256"][str(sect_path)] = hashlib.sha256(sect_path.read_bytes()).hexdigest()
            if sect_error or sect_raw is None:
                report["errors"].append(sect_error or f"{sect_path}: 无法读取宗门档案")
                failed_sect_reads.add(sect_path.stem)
                continue
            mapped, error = normalize_association(sect_raw, source_name=sect_path.stem)
            if error:
                report["errors"].append(error)
                unmapped_sects.add(sect_path.stem)
            elif mapped:
                if mapped["unmapped_fields"]:
                    report["warnings"].append(
                        f"{mapped['name']}: 原版字段「药园」已保留于 legacy_source，本移植没有对应状态模型，未恢复其作物进度。")
                if mapped["name"] in sects_by_name:
                    report["errors"].append(f"{mapped['name']}: 存在多个协会源档，无法确定宗门实体，拒绝映射")
                    continue
                sects_by_name[mapped["name"]] = mapped
                report["sects"].append(mapped)
    sect_names = {str(row["name"]) for row in report["sects"]}
    custom_path = _find_custom_json(base)
    if custom_path is not None:
        try:
            custom_raw = json.loads(custom_path.read_text(encoding="utf-8"))
            custom_rows, custom_warnings = custom_items.normalize_registry(custom_raw)
            report["custom_equipment"] = custom_rows
            report["warnings"].extend(custom_warnings)
            report["source_sha256"][str(custom_path)] = hashlib.sha256(custom_path.read_bytes()).hexdigest()
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            report["warnings"].append(f"{custom_path}: {exc}; 保留现有动态装备目录，未导入 custom.json")
    else:
        report["warnings"].append(
            "未找到原版 resources/data/custom/custom.json；玩家和纳戒仍可导入，"
            "但旧动态赋名装备不会迁入。")
    innate_states = []
    innate_sources = []
    for relative in INNATE_TREASURE_STATE_CANDIDATES:
        innate_path = base / relative
        if not innate_path.is_file():
            continue
        try:
            innate_raw, innate_error = _json(innate_path)
            if innate_error or innate_raw is None:
                report["errors"].append(innate_error or f"{innate_path}: 无法读取")
                continue
            innate_states.append(normalize_innate_treasure_state(innate_raw))
            innate_sources.append(str(innate_path.resolve()))
            report["source_sha256"][str(innate_path)] = hashlib.sha256(
                innate_path.read_bytes()).hexdigest()
        except OSError as exc:
            report["errors"].append(f"{innate_path}: {exc}")
    if innate_states:
        report["innate_treasure_state"] = merge_innate_treasure_states(innate_states)
        report["innate_treasure_state_sources"] = innate_sources
        report["innate_treasure_state_source"] = innate_sources[0]
    dao_path = next((base / relative for relative in DAO_TREASURE_STATE_CANDIDATES
                     if (base / relative).is_file()), None)
    if dao_path is not None:
        try:
            dao_raw, dao_error = _json(dao_path)
            if dao_error or dao_raw is None:
                report["errors"].append(dao_error or f"{dao_path}: 无法读取")
            else:
                report["dao_treasure_state"] = normalize_dao_treasure_state(dao_raw)
                report["dao_treasure_state_source"] = str(dao_path.resolve())
                report["source_sha256"][str(dao_path)] = hashlib.sha256(
                    dao_path.read_bytes()).hexdigest()
        except OSError as exc:
            report["errors"].append(f"{dao_path}: {exc}")
    sutra_path = _find_sutra_json(base)
    if sutra_path is not None:
        try:
            sutra_raw = json.loads(sutra_path.read_text(encoding="utf-8"))
            if isinstance(sutra_raw, list):
                report["dynamic_gongfa"] = [dict(row) for row in sutra_raw
                                             if isinstance(row, Mapping)
                                             and str(row.get("name") or "").strip()
                                             and row.get("class") == "功法"]
            else:
                report["warnings"].append(
                    f"{sutra_path}: 根值不是数组；未导入玩家自创帝经")
            report["source_sha256"][str(sutra_path)] = hashlib.sha256(
                sutra_path.read_bytes()).hexdigest()
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            report["warnings"].append(f"{sutra_path}: {exc}; 未导入玩家自创帝经")
    else:
        report["warnings"].append("未找到玩家自创帝经.json；仍可导入角色与纳戒。")
    for list_type in (1, 2, 3):
        skill_path = next((base / candidate.format(list_type)
                           for candidate in BATTLE_SKILL_JSON_CANDIDATES
                           if (base / candidate.format(list_type)).is_file()), None)
        if skill_path is None:
            continue
        try:
            skill_raw = json.loads(skill_path.read_text(encoding="utf-8"))
            if isinstance(skill_raw, list):
                report["dynamic_battle_skills"].extend(
                    {"list_type": list_type, "skill": dict(row)} for row in skill_raw
                    if isinstance(row, Mapping) and str(row.get("name") or "").strip()
                    and row.get("class") == "功法")
            else:
                report["warnings"].append(f"{skill_path}: 根值不是数组；未导入技能列表{list_type}")
            report["source_sha256"][str(skill_path)] = hashlib.sha256(skill_path.read_bytes()).hexdigest()
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            report["warnings"].append(f"{skill_path}: {exc}; 未导入技能列表{list_type}")
    files = sorted(player_dir.glob("*.json"))
    for path in files:
        raw, error = _json(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        report["source_sha256"][str(path)] = digest
        if error or raw is None:
            report["errors"].append(error or f"{path}: 无法读取")
            continue
        doc, warnings = normalize_player(raw, path.stem)
        legacy_player = doc["ext"]["legacy_source"]
        ownway_name = str(legacy_player.get("自身之道名称") or "").strip()
        ownway_type = str(legacy_player.get("自身之道类型") or "").strip()
        ownway_skill = next((entry["skill"] for entry in report["dynamic_battle_skills"]
                             if str(entry["skill"].get("name") or "") == ownway_name
                             and str(entry["skill"].get("创造者ID") or "") == doc["uid"]), None)
        if ownway_name and ownway_type:
            doc["ext"]["ownway"] = {
                "name": ownway_name, "type": ownway_type,
                "seg": max(0, _number(legacy_player.get("修炼次数", 0))),
                "cultivation_count": max(0, _number(legacy_player.get("修炼次数", 0))),
                "skill": dict(ownway_skill) if isinstance(ownway_skill, Mapping) else None,
            }
        uid = doc["uid"]
        imported_sect = doc["ext"].get("sect")
        source_sect = raw.get("宗门")
        if source_sect and not isinstance(source_sect, Mapping):
            report["errors"].append(f"{uid}: 玩家档宗门字段格式异常，拒绝导入宗门关系。")
        elif isinstance(source_sect, Mapping) and not str(source_sect.get("宗门名称") or "").strip():
            report["errors"].append(f"{uid}: 玩家档宗门字段缺少宗门名称，拒绝导入宗门关系。")
        elif isinstance(source_sect, Mapping) and _association_joined_at(source_sect) is None:
            report["errors"].append(
                f"{uid}: 玩家档宗门关系缺少有效 time/加入时间 时间戳，无法保留离宗冷却，拒绝导入关系。")
        if imported_sect and str(imported_sect) in unmapped_sects:
            report["errors"].append(f"{uid}: 所属宗门「{imported_sect}」缺少可安全映射的宗门实体，拒绝导入玩家关系。")
        if imported_sect and str(imported_sect) in failed_sect_reads:
            report["errors"].append(f"{uid}: 所属宗门「{imported_sect}」宗门源档读取失败，拒绝导入玩家关系。")
        if imported_sect and str(imported_sect) not in sect_names:
            report["errors"].append(f"{uid}: 所属宗门「{imported_sect}」没有可映射的宗门实体，拒绝导入玩家关系。")
        elif imported_sect:
            sect_row = sects_by_name[str(imported_sect)]
            legacy_player_sect = doc["ext"].get("legacy_source", {}).get("宗门")
            player_role = str(legacy_player_sect.get("职位") or "") if isinstance(legacy_player_sect, Mapping) else ""
            if uid not in sect_row["members"]:
                report["errors"].append(f"{uid}: 玩家档所属「{imported_sect}」，但不在协会成员名册，拒绝导入宗门关系。")
            elif player_role not in ASSOCIATION_ROLES:
                report["errors"].append(f"{uid}: 「{imported_sect}」玩家档缺少有效职位，拒绝导入宗门关系。")
            elif ((uid not in sect_row["role_uids"][player_role]) if player_role != "宗主"
                  else uid != sect_row["master_uid"]):
                report["errors"].append(f"{uid}: 玩家档职位「{player_role}」与「{imported_sect}」协会职位名册不一致，拒绝导入。")
        item = {"uid": uid, "player_file": str(path), "doc": doc, "inventory": {}, "warnings": warnings}
        if equipment_dir:
            path_e = equipment_dir / f"{path.stem}.json"
            if path_e.exists():
                raw_e, error_e = _json(path_e)
                report["source_sha256"][str(path_e)] = hashlib.sha256(path_e.read_bytes()).hexdigest()
                if error_e or raw_e is None:
                    item["warnings"].append(error_e or f"{path_e}: 无法读取")
                else:
                    equipment, eq_warnings = normalize_equipment(raw_e)
                    item["doc"]["ext"]["equipment"] = equipment
                    projection = {}
                    for slot in ("帝兵", "至宝", "饰品", "帝具"):
                        legacy_item = raw_e.get(slot)
                        if not isinstance(legacy_item, Mapping):
                            continue
                        treasure = str(legacy_item.get("先天至宝本体") or "").strip()
                        deadline = legacy_item.get("先天投影截止")
                        if treasure and deadline is not None:
                            deadline = float(deadline or 0)
                            projection[treasure] = deadline / 1000 if deadline > 100_000_000_000 else deadline
                    if projection:
                        treasure_state = item["doc"]["ext"].setdefault("xtzb", {})
                        treasure_state["owned"] = sorted(
                            set(treasure_state.get("owned") or []) | set(projection))
                        treasure_state["projection"] = projection
                    item["warnings"].extend(eq_warnings)
            else:
                item["warnings"].append(f"{uid}: 找不到对应装备文件")
        if najie_dir:
            path_n = najie_dir / f"{path.stem}.json"
            if path_n.exists():
                raw_n, error_n = _json(path_n)
                report["source_sha256"][str(path_n)] = hashlib.sha256(path_n.read_bytes()).hexdigest()
                if error_n or raw_n is None:
                    item["warnings"].append(error_n or f"{path_n}: 无法读取")
                else:
                    item["inventory"], inv_warnings = normalize_inventory(raw_n)
                    instances, instance_warnings = normalize_equipment_instances(raw_n)
                    if instances:
                        item["doc"]["ext"]["legacy_equipment_instances"] = instances
                    item["warnings"].extend(inv_warnings)
                    item["warnings"].extend(instance_warnings)
            else:
                item["warnings"].append(f"{uid}: 找不到对应纳戒文件")
        else:
            item["warnings"].append("找不到纳戒目录，背包将为空")
        report["players"].append(item)
        report["warnings"].extend(item["warnings"])
    uids = [item["uid"] for item in report["players"]]
    if len(uids) != len(set(uids)):
        report["errors"].append("存在重复 UID，拒绝导入")
    players_by_uid = {str(item["uid"]): item["doc"] for item in report["players"]}
    for sect_row in report["sects"]:
        for uid in sect_row["members"]:
            member_doc = players_by_uid.get(str(uid))
            if member_doc is None:
                report["errors"].append(f"{uid}: 「{sect_row['name']}」协会成员缺少对应玩家源档，拒绝映射宗门。")
            elif str((member_doc.get("ext") or {}).get("sect") or "") != str(sect_row["name"]):
                report["errors"].append(f"{uid}: 「{sect_row['name']}」协会成员的玩家档未登记同一宗门，拒绝映射宗门。")
    report["ready"] = bool(report["players"]) and not report["errors"]
    return report


async def import_report(db: Any, report: Mapping[str, Any], *, overwrite: bool = False,
                        world_lock: Any | None = None) -> dict[str, int]:
    """把已预检报告导入 SQLite；默认不覆盖现有玩家，异常整体回滚。"""
    if not report.get("ready"):
        raise ValueError("预检未通过，不能导入")
    imported = skipped = 0
    async with AsyncExitStack() as stack:
        calamity_lock = getattr(db, "calamity_lock", None)
        has_innate_state = isinstance(report.get("innate_treasure_state"), dict)
        has_dao_state = isinstance(report.get("dao_treasure_state"), dict)
        if (has_innate_state or has_dao_state) and world_lock is not None:
            await stack.enter_async_context(world_lock)
        has_dynamic_gongfa = isinstance(report.get("dynamic_gongfa"), list)
        has_dynamic_battle_skills = isinstance(report.get("dynamic_battle_skills"), list)
        if ((isinstance(report.get("custom_equipment"), list) or has_innate_state or has_dao_state
             or has_dynamic_gongfa or has_dynamic_battle_skills or report.get("sects"))
                and calamity_lock is not None):
            await stack.enter_async_context(calamity_lock)
        conn = await stack.enter_async_context(db.transaction())
        for entry in report["players"]:
            uid = str(entry["uid"])
            async with conn.execute("SELECT 1 FROM players WHERE uid = ?", (uid,)) as cur:
                exists = await cur.fetchone() is not None
            if exists and not overwrite:
                skipped += 1
                continue
            await conn.execute(
                "INSERT INTO players (uid, doc, updated_at) VALUES (?, ?, strftime('%s','now')) "
                "ON CONFLICT(uid) DO UPDATE SET doc=excluded.doc, updated_at=excluded.updated_at",
                (uid, json.dumps(entry["doc"], ensure_ascii=False)),
            )
            await conn.execute("DELETE FROM inventory WHERE uid = ?", (uid,))
            for name, qty in dict(entry.get("inventory") or {}).items():
                if int(qty) > 0:
                    await conn.execute("INSERT INTO inventory (uid, item, qty) VALUES (?, ?, ?)", (uid, name, int(qty)))
            imported += 1
        for old_sect in report.get("sects") or []:
            name = str(old_sect["name"])
            async with conn.execute("SELECT master_uid FROM sects WHERE name = ?", (name,)) as cur:
                if await cur.fetchone():
                    continue
            await db.create_sect(name, str(old_sect["master_uid"]), float(old_sect["created_at"]))
            await db.update_sect(name, int(old_sect["level"]), int(old_sect["fund"]))
            calamity = await db.get_calamity()
            deep = calamity.setdefault("sect_deep", {})
            deep[name] = {
                "place": str(old_sect["legacy_source"].get("宗门驻地") or ""),
                "build": int(old_sect["build"]), "array_hp": int(old_sect["array_hp"]),
                "upkeep_at": float(old_sect["upkeep_at"]), "gate": int(old_sect["gate"]),
                "power": int(old_sect["power"]), "beast": old_sect["beast"],
                "disciples": old_sect["disciples"], "disciple_seq": old_sect["disciple_seq"],
                "store": old_sect["store"], "reputation": old_sect["reputation"],
                "ops_at": float(old_sect["ops_at"]), "ops_streak": int(old_sect["ops_streak"]),
                "legacy_source": old_sect["legacy_source"],
            }
            await db.save_calamity(calamity)
        imported_custom = 0
        if isinstance(report.get("custom_equipment"), list):
            calamity = await db.get_calamity()
            forge = calamity.get("forge")
            if not isinstance(forge, dict):
                forge = {}
                calamity["forge"] = forge
            imported_custom = custom_items.merge_legacy_registry(forge, report["custom_equipment"])
            if imported_custom:
                await db.save_calamity(calamity)
        imported_innate = report.get("innate_treasure_state")
        if isinstance(imported_innate, dict):
            calamity = await db.get_calamity()
            current = xtzb.world_of(calamity)
            xtzb.set_world(calamity, merge_innate_treasure_world(current, imported_innate))
            source_rows = []
            source_hashes = report.get("source_sha256") or {}
            for raw_source in report.get("innate_treasure_state_sources") or [
                    report.get("innate_treasure_state_source")]:
                source = str(raw_source or "").strip()
                if not source:
                    continue
                resolved = str(Path(source).resolve())
                digest = next((str(value) for path, value in source_hashes.items()
                               if str(Path(path).resolve()) == resolved), "")
                source_rows.append({"source": resolved, "sha256": digest})
            existing_markers = calamity.get("legacy_innate_state_migrations")
            existing_markers = existing_markers if isinstance(existing_markers, dict) else {}
            prior = existing_markers.get("completed")
            prior = prior if isinstance(prior, Mapping) else {}
            prior_sources = _migration_sources(prior)
            prior_sources.update({row["source"]: row["sha256"] for row in source_rows})
            baseline = dict(prior.get("owners") or {})
            for name, record in (imported_innate.get("owners") or {}).items():
                old_record = baseline.get(str(name))
                if old_record is None or _record_time(
                        record, "at", "claimedAt", "transferredAt") > _record_time(
                            old_record, "at", "claimedAt", "transferredAt"):
                    baseline[str(name)] = dict(record) if isinstance(record, Mapping) else record
            current_owners = dict(current.get("owners") or {})
            existing_markers["completed"] = {
                "source": next(iter(prior_sources), "explicit_import"),
                "sha256": next(iter(prior_sources.values()), ""),
                "sources": [{"source": source, "sha256": digest}
                            for source, digest in prior_sources.items()],
                "owners": baseline,
                "owner_names": sorted(set(prior.get("owner_names") or [])
                                      | set(baseline) | set(current_owners)),
                "local_owners": dict(prior.get("local_owners") or current_owners),
                "migrated_at": time.time(),
                "source_type": "explicit_import",
            }
            calamity["legacy_innate_state_migrations"] = existing_markers
            await db.save_calamity(calamity)
        imported_dao = report.get("dao_treasure_state")
        if isinstance(imported_dao, dict):
            calamity = await db.get_calamity()
            dao_world = daotreasure.world_of(calamity)
            merged_dao = merge_dao_treasure_world(dao_world, imported_dao)
            daotreasure.set_world(calamity, merged_dao)
            # Keep the import snapshot for older migration tooling; runtime consumers
            # read the canonical daotreasure WORLD_KEY set above.
            legacy_world = (calamity.get("dao_treasure_state")
                            if isinstance(calamity.get("dao_treasure_state"), Mapping) else {})
            calamity["dao_treasure_state"] = merge_dao_treasure_world(
                legacy_world, imported_dao)
            markers = calamity.get("legacy_dao_treasure_state_migrations")
            markers = markers if isinstance(markers, dict) else {}
            source = str(report.get("dao_treasure_state_source") or "").strip()
            source_hashes = report.get("source_sha256") or {}
            digest = next((value for path, value in source_hashes.items()
                           if source and Path(path).resolve() == Path(source).resolve()), "")
            markers["completed"] = {
                "source": str(Path(source).resolve()) if source else "explicit_import",
                "sha256": str(digest), "migrated_at": time.time(),
                "source_type": "explicit_import",
            }
            calamity["legacy_dao_treasure_state_migrations"] = markers
            await db.save_calamity(calamity)
        imported_gongfa = 0
        if isinstance(report.get("dynamic_gongfa"), list):
            calamity = await db.get_calamity()
            imported_gongfa = gongfa_teaching.merge_dynamic_gongfa_registry(
                calamity, report["dynamic_gongfa"])
            if imported_gongfa:
                await db.save_calamity(calamity)
        imported_battle_skills = 0
        if isinstance(report.get("dynamic_battle_skills"), list):
            calamity = await db.get_calamity()
            imported_battle_skills = ownway.merge_dynamic_battle_skills(
                calamity, report["dynamic_battle_skills"])
            if imported_battle_skills:
                await db.save_calamity(calamity)
    return {"imported": imported, "skipped": skipped,
            "custom_equipment": imported_custom,
            "innate_treasure_state": int(has_innate_state),
            "dao_treasure_state": int(has_dao_state),
            "dynamic_gongfa": imported_gongfa,
            "dynamic_battle_skills": imported_battle_skills}
