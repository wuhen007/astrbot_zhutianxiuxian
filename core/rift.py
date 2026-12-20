"""裂界副本（B10）：仙界、太初星墟轮选刷新，三层远征与界源兑换。

每到 2000 世界年最多开启一处，每日全服最多开启两次，任一时刻仅有一处活动；
基础开启概率 35%，每次未开累加 15%，上限 80%；裂界持续 4 小时。玩家在裂界所在
位面、精确入口坐标首次免费进入；每处裂界后续重入需消耗巡界玉符。
"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import time
from collections.abc import Mapping
from typing import Any

from . import battle, extra_cultivation, plane
from .clock import day_key

RIFT_REFRESH_YEARS = 2_000
RIFT_DURATION_SECONDS = 4 * 3600
RIFT_BASE_CHANCE = 0.35
RIFT_PITY_STEP = 0.15
RIFT_MAX_CHANCE = 0.80
MAX_DEPTH = 3
# 兼容旧入口中的随机种子计算；它已不再决定裂界刷新周期。
WINDOW_SECONDS = RIFT_DURATION_SECONDS
PLANES = ("仙界", "太初星墟")
MAX_DAILY_OPENINGS = 2

DEFINITIONS: dict[str, list[dict]] = {
    "仙界": [
        {"name": "斩岁仙府", "location": "冥寒仙府", "x": 242, "y": 116},
        {"name": "万象丹庭", "location": "广寒界", "x": 90, "y": 745},
        {"name": "天河兵冢", "location": "永恒之花", "x": 625, "y": 720},
    ],
    "太初星墟": [
        {"name": "归零舰墓", "location": "归零舰墓", "x": 180, "y": 180},
        {"name": "太初矿心", "location": "太初矿心", "x": 500, "y": 500},
        {"name": "无光观测站", "location": "无光观测站", "x": 820, "y": 180},
    ],
}

ROUTES: dict[str, dict] = {
    "稳阵": {"base": 0.92, "penalty": 0.08, "anchor": 6, "contribution": 4,
            "loot": lambda d: 3 + d,
            "desc": "成功率较高，遇界潮时锚定度可减轻干扰"},
    "寻宝": {"base": 0.74, "penalty": 0.11, "anchor": 3, "contribution": 3,
            "loot": lambda d: 5 + d * 2,
            "desc": "收益均衡，潜行守护灵可提高本层收益"},
    "强攻": {"base": 0.60, "penalty": 0.12, "anchor": 4, "contribution": 6,
            "loot": lambda d: 8 + d * 3,
            "desc": "每层挑战守卫，胜负决定本次远征"},
}

EXCHANGES: dict[str, dict] = {
    "真我宝盒": {"cost": 10, "qty": 1},
    "超越宝盒": {"cost": 10, "qty": 1},
    "星图": {"cost": 40, "qty": 1},
    "巡界玉符": {"cost": 18, "qty": 2},
    "定神丹": {"cost": 25, "qty": 1},
    "无尽秘钥": {"cost": 50, "qty": 1},
    "无尽秘钥配方": {"cost": 100, "qty": 1},
}

EXP_PER_SOURCE = 500_000


# ---------------------------------------------------------------- 全服状态

def default_state() -> dict:
    return {
        "last_check_world_year": 0,
        "pity": {name: 0 for name in PLANES},
        "rifts": [],
        # `rift` 保留作旧存档兼容字段；新逻辑以 rifts 列表为准。
        "rift": None,
        "history": [],
        "daily_openings": {"date": "", "count": 0},
    }


def _daily_openings(state: dict, now: float) -> dict[str, Any]:
    """获取北京时间游戏日的裂界开启计数。"""
    today = day_key(float(now))
    raw = state.get("daily_openings")
    if isinstance(raw, Mapping) and str(raw.get("date") or "") == today:
        try:
            count = max(0, min(MAX_DAILY_OPENINGS, int(raw.get("count", 0) or 0)))
        except (TypeError, ValueError, OverflowError):
            count = 0
    else:
        count = 0

    # Upgrade old saves by accounting for openings made earlier today before
    # the daily counter existed. IDs deduplicate history rows and active rows.
    seen: set[str] = set()
    opened_today = 0
    history = state.get("history")
    history = history if isinstance(history, list) else []
    for row in history:
        if not isinstance(row, Mapping) or not row.get("id"):
            continue
        try:
            same_day = day_key(float(row.get("opened_at") or 0)) == today
        except (TypeError, ValueError, OverflowError):
            same_day = False
        if same_day:
            seen.add(str(row["id"]))
            opened_today += 1
    for row in _rift_rows(state):
        if not isinstance(row, Mapping) or not row.get("id"):
            continue
        try:
            same_day = day_key(float(row.get("opened_at") or 0)) == today
        except (TypeError, ValueError, OverflowError):
            same_day = False
        if same_day and str(row["id"]) not in seen:
            seen.add(str(row["id"]))
            opened_today += 1
    value = {"date": today, "count": min(MAX_DAILY_OPENINGS, max(count, opened_today))}
    state["daily_openings"] = value
    return value


def _rift_rows(state: dict) -> list[dict]:
    rows = state.get("rifts")
    if isinstance(rows, list):
        clean = [item for item in rows if isinstance(item, dict)]
    else:
        clean = []
    # 一次性迁移旧版单裂界状态。
    legacy = state.get("rift")
    if not clean and isinstance(legacy, Mapping):
        clean.append(dict(legacy))
    state["rifts"] = clean
    return clean


def active_rifts(g: Mapping | None, now: float) -> list[dict]:
    state = dict(g or {})
    return [r for r in _rift_rows(state)
            if float(r.get("expires_at", 0) or 0) > float(now)]


def _sync_legacy_rift(state: dict, now: float) -> None:
    active = active_rifts(state, now)
    state["rift"] = active[0] if active else None


def get_rift_refresh_chance(state: Mapping, plane_name: str) -> float:
    pity = state.get("pity") if isinstance(state.get("pity"), Mapping) else {}
    try:
        misses = max(0, int(pity.get(plane_name, 0) or 0))
    except (TypeError, ValueError, OverflowError):
        misses = 0
    return min(RIFT_MAX_CHANCE, RIFT_BASE_CHANCE + misses * RIFT_PITY_STEP)


def ensure(g: Mapping | None, now: float, rng: Any,
           world_year: int | None = None) -> tuple[dict, dict, bool]:
    """按世界年检查刷新，返回 (状态, 首个新裂界或当前裂界, 是否新开)。

    `world_year` 必须由时代时钟传入；缺省时只迁移/读取状态，不再按真实时间
    自动开新裂界。这样停服、重启或重复调用不会绕过世界年刷新条件。
    """
    state = dict(g or default_state())
    state.setdefault("history", [])
    raw_pity = state.get("pity")
    raw_pity = raw_pity if isinstance(raw_pity, Mapping) else {}
    state["pity"] = {name: max(0, int(raw_pity.get(name, 0) or 0))
                      for name in PLANES}
    rows = _rift_rows(state)
    daily = _daily_openings(state, now)
    opened: list[dict] = []

    if world_year is not None:
        year = max(0, int(world_year))
        boundary = year // RIFT_REFRESH_YEARS * RIFT_REFRESH_YEARS
        checked = max(0, int(state.get("last_check_world_year", 0) or 0))
        # 按跨过的 2000 年边界判定，轮询不必刚好命中整数年份。
        if boundary > 0 and boundary > checked:
            state["last_check_world_year"] = boundary
            if int(daily["count"]) < MAX_DAILY_OPENINGS and not active_rifts(state, now):
                for plane_name in PLANES:
                    if int(daily["count"]) >= MAX_DAILY_OPENINGS or opened:
                        break
                    chance = get_rift_refresh_chance(state, plane_name)
                    if rng.random() >= chance:
                        state["pity"][plane_name] += 1
                        continue
                    definitions = DEFINITIONS[plane_name]
                    definition = definitions[rng.randrange(len(definitions))]
                    rift = {
                        "id": f"rift-{boundary}-{plane_name}",
                        "plane": plane_name,
                        **definition,
                        "world_year": boundary,
                        "opened_at": float(now),
                        "expires_at": float(now + RIFT_DURATION_SECONDS),
                        "anchor": 0,
                        "contribution": {},
                        "participants": [],
                        "expeditions": {},
                    }
                    rows.append(rift)
                    opened.append(rift)
                    state["history"] = (list(state["history"]) + [{
                        "id": rift["id"], "name": rift["name"], "plane": plane_name,
                        "world_year": boundary, "opened_at": now,
                    }])[-50:]
                    state["pity"][plane_name] = 0
                    daily["count"] += 1
                    break

    state["rifts"] = rows
    _sync_legacy_rift(state, now)
    return state, (opened[0] if opened else (active_rifts(state, now) or [{}])[0]), bool(opened)


def admin_open(g: Mapping | None, now: float, rng: Any,
               plane_name: str = "") -> tuple[dict, dict | None, str]:
    """管理员手动开启指定裂界；手动活动不重置原版世界年概率。"""
    state = dict(g or default_state())
    state.setdefault("history", [])
    daily = _daily_openings(state, now)
    if int(daily["count"]) >= MAX_DAILY_OPENINGS:
        return state, None, f"裂界今日已开启 {MAX_DAILY_OPENINGS} 次（按北京时间计），明日再开启。"
    rows = _rift_rows(state)
    if plane_name and plane_name not in PLANES:
        return state, None, f"没有「{plane_name}」这个位面。可选：{'、'.join(PLANES)}。"
    if active_rifts(state, now):
        return state, None, "已有一处裂界开启中；每次只开放一处，待其结束后再开启新的裂界。"
    selected = plane_name or PLANES[int(rng.random() * len(PLANES))]
    definition = DEFINITIONS[selected][rng.randrange(len(DEFINITIONS[selected]))]
    rift = {
        "id": f"rift-manual-{day_key(float(now))}-{int(daily['count']) + 1}-{selected}",
        "plane": selected,
        **definition,
        "opened_at": float(now),
        "expires_at": float(now + RIFT_DURATION_SECONDS),
        "anchor": 0,
        "contribution": {},
        "participants": [],
        "expeditions": {},
        "manual": True,
    }
    rows.append(rift)
    state["rifts"] = rows
    state["history"] = (list(state.get("history") or []) + [{
        "id": rift["id"], "name": rift["name"], "plane": selected,
        "opened_at": float(now), "manual": True,
    }])[-50:]
    daily["count"] += 1
    _sync_legacy_rift(state, now)
    return state, rift, (f"已在{selected}开启裂界「{rift['name']}」，"
                         f"{RIFT_DURATION_SECONDS // 3600} 小时后自动消散。")


def admin_close(g: Mapping | None, now: float,
                name: str = "") -> tuple[dict, bool, str]:
    """管理员关闭指定裂界；缺省关闭当前所有活动裂界。"""
    state = dict(g or default_state())
    rows = _rift_rows(state)
    candidates = [r for r in rows if float(r.get("expires_at", 0) or 0) > now]
    if name:
        candidates = [r for r in candidates
                      if r.get("name") == name or r.get("plane") == name]
    if not candidates:
        return state, False, "当前没有匹配的开启中裂界。"
    for rift in candidates:
        rift["expires_at"] = float(now)
        state["history"] = (list(state.get("history") or []) + [{
            "id": rift.get("id"), "name": rift.get("name"),
            "plane": rift.get("plane"), "anchor": rift.get("anchor", 0),
        }])[-50:]
    state["rifts"] = rows
    _sync_legacy_rift(state, now)
    names = "、".join(str(r.get("name") or "裂界") for r in candidates)
    return state, True, f"已关闭裂界「{names}」。"


def current_rift(g: Mapping | None, now: float,
                 plane_name: str | None = None) -> dict | None:
    rows = active_rifts(g, now)
    if plane_name:
        rows = [r for r in rows if str(r.get("plane") or "") == plane_name]
    if not rows:
        return None
    # 对旧调用维持单对象返回；具体玩家操作通过 player expedition id 定位。
    return rows[0]


def find_rift(g: Mapping | None, rift_id: str) -> dict | None:
    state = dict(g or {})
    return next((r for r in _rift_rows(state) if str(r.get("id") or "") == str(rift_id)), None)


# ---------------------------------------------------------------- 玩家状态

def expedition_of(doc: Any) -> dict | None:
    exp = doc.ext.get("rift")
    return exp if isinstance(exp, dict) and exp.get("id") else None


def source_of(doc: Any) -> int:
    return int(doc.ext.get("rift_source", 0) or 0)


def sign_state(doc: Any) -> dict:
    value = doc.ext.get("rift_sign")
    if not isinstance(value, dict):
        value = {"last_date": "", "streak": 0, "total": 0}
        doc.ext["rift_sign"] = value
    return value


def sign_bonus(doc: Any) -> float:
    return min(0.07, max(0, int(sign_state(doc).get("streak", 0) or 0)) * 0.01)


def sign_in(doc: Any, now: float) -> tuple[bool, str, dict[str, int]]:
    """原版巡界签到：连签奖励巡界玉符、修为/血气与里程碑物品。"""
    today = day_key(float(now))
    yesterday = day_key(float(now) - 24 * 3600)
    legacy = doc.ext.get("巡界签到")
    state = doc.ext.get("rift_sign")
    if not isinstance(state, dict):
        state = dict(legacy) if isinstance(legacy, Mapping) else {}
    last_date = str(state.get("last_date") or state.get("lastDate") or "")
    streak = max(0, int(state.get("streak", 0) or 0))
    total = max(0, int(state.get("total", 0) or 0))
    if last_date == today:
        doc.ext["rift_sign"] = {"last_date": last_date, "streak": streak, "total": total}
        return False, "今日已经巡界签到过了。", {}

    streak = streak + 1 if last_date == yesterday else 1
    total += 1
    doc.ext["rift_sign"] = {"last_date": today, "streak": streak, "total": total}
    gain = min(streak, 7) * 300_000
    doc.exp = int(doc.exp) + gain
    doc.ext["xueqi"] = int(float(doc.ext.get("xueqi", 0) or 0)) + gain
    passes = 3 if streak % 7 == 0 else 2 if streak % 3 == 0 else 1
    rewards = {"巡界玉符": passes}
    extras: list[str] = []
    if streak % 3 == 0:
        rewards["秘境之匙"] = 1
        extras.append("秘境之匙×1")
    if total % 7 == 0:
        rewards["星图"] = 1
        extras.append("星图×1")
    remembered, _note = plane.remember(doc, "太初星墟")
    message = (
        f"【巡界签到】\n连续签到：{streak} 天｜累计：{total} 天\n"
        f"获得修为与血气各 {_format_game_number(gain)}、巡界玉符×{passes}"
        + (f"、{'、'.join(extras)}" if extras else "")
        + ("\n巡界司已将「太初星墟」坐标烙入你的星图。" if remembered else "")
        + "\n连续签到可为裂界探索提供最高 7% 成功率加成。"
    )
    return True, message, rewards


def entry_requires_pass(g: Mapping, doc: Any, now: float) -> bool:
    """同一玩家首次进入每处裂界免费；后续重入需要巡界玉符。"""
    uid = str(getattr(doc, "uid", "") or "")
    player_plane = plane.current(plane.state_of(doc))
    current = current_rift(g, now, player_plane)
    if not current:
        return False
    stored = find_rift(g, str(current.get("id") or "")) or current
    return (
        uid in (stored.get("expeditions") or {})
        or uid in (stored.get("participants") or [])
    )


def join(g: dict, doc: Any, now: float, has_pass: bool = True) -> tuple[bool, str]:
    exp = expedition_of(doc)
    if exp and exp.get("status") == "active":
        return False, "你已有一场裂界探索正在进行，请先继续探索或撤离。"
    player_plane = plane.current(plane.state_of(doc))
    rift = current_rift(g, now, player_plane)
    if not rift:
        other = current_rift(g, now)
        if other:
            return False, f"裂界位于【{other.get('plane')}】，你目前在【{player_plane}】。"
        return False, "当前没有开启中的裂界。"
    coord = plane.coord_of(plane.state_of(doc), player_plane)
    if coord != {"x": int(rift.get("x", -1)), "y": int(rift.get("y", -1))}:
        return False, (f"你尚未抵达裂界入口【{rift['location']}】"
                       f"（{rift['x']},{rift['y']}），请先移动至精确坐标。")
    uid = str(getattr(doc, "uid", "") or "")
    rows = _rift_rows(g)
    stored = find_rift(g, str(rift["id"]))
    if stored is None:
        return False, "裂界状态已变化，请重新查看后再进入。"
    expeditions = stored.setdefault("expeditions", {})
    previous = expeditions.get(uid)
    entered_before = uid in expeditions or uid in (stored.get("participants") or [])
    if isinstance(previous, Mapping) and previous.get("status") == "active":
        return False, "你在此裂界仍有未结算的远征，先继续探索或撤离。"
    if entered_before and not has_pass:
        return False, "你已免费进入过这处裂界；再次进入需消耗 1 张巡界玉符。可通过 #巡界签到 获得。"
    try:
        previous_count = max(1, int(previous.get("entry_count", 1) or 1)) \
            if isinstance(previous, Mapping) else 1
    except (TypeError, ValueError, OverflowError):
        previous_count = 1
    entry_count = previous_count + 1 if entered_before else 1

    if isinstance(previous, Mapping):
        history = stored.setdefault("expedition_history", {})
        if not isinstance(history, dict):
            history = {}
            stored["expedition_history"] = history
        player_history = history.get(uid)
        player_history = player_history if isinstance(player_history, list) else []
        history[uid] = (player_history + [dict(previous)])[-20:]
    exp = {
        "id": stored["id"], "depth": 0, "loot": 0, "contribution": 0,
        "status": "active", "started_at": float(now), "secured": 0,
        "settled": False, "entry_count": entry_count,
    }
    expeditions[uid] = dict(exp)
    participants = list(stored.get("participants") or [])
    if uid not in participants:
        participants.append(uid)
    stored["participants"] = participants
    doc.ext["rift"] = exp
    g["rifts"] = rows
    _sync_legacy_rift(g, now)
    payment_note = (
        "本次为首次免费进入。" if entry_count == 1
        else "本次重入消耗巡界玉符×1。"
    )
    return True, (f"【裂界·{stored['name']}】\n"
                  f"你抵达【{stored['plane']}·{stored['location']}】，{payment_note}界壁在身后合拢。\n"
                  f"共 {MAX_DEPTH} 层，可选 #裂界稳阵 / #裂界寻宝 / #裂界强攻；也可 #撤离裂界。")


def _realm_levels(doc: Any) -> tuple[int, int, int, int, int]:
    level = max(1, int(getattr(doc, "realm_index", 0) or 0) + 1)
    physique = max(1, int(getattr(doc, "physique_index", 0) or 0) + 1)
    try:
        mijing = extra_cultivation.level_of(doc, "mijing")
        xiangu = extra_cultivation.level_of(doc, "xiangu")
        huafen = extra_cultivation.level_of(doc, "huafen")
    except (TypeError, ValueError, KeyError):
        ext = getattr(doc, "ext", {}) or {}
        legacy = ext.get("legacy_source", {}) if isinstance(ext, Mapping) else {}
        mijing = int(legacy.get("mijinglevel_id", 1) or 1)
        xiangu = int(legacy.get("xiangulevel_id", 1) or 1)
        huafen = int(legacy.get("huafenlevel_id", 1) or 1)
    return tuple(max(1, int(v or 1)) for v in (level, physique, mijing, xiangu, huafen))


def _payout(g: dict, doc: Any, rift: Mapping, status: str) -> str:
    exp = doc.ext.get("rift")
    if not isinstance(exp, dict):
        return "本次裂界远征已经结算。"
    if exp.get("settled"):
        return str(exp.get("settlement_note") or "本次裂界远征已经结算。")
    loot = max(0, int(exp.get("loot", 0) or 0))
    secured = loot if status in ("cleared", "withdrew", "expired") else loot // 2
    anchor = min(100, max(0, int(rift.get("anchor", 0) or 0)))
    multiplier = 1 + anchor / 200
    source = int(secured * multiplier)
    level, physique, mijing, xiangu, huafen = _realm_levels(doc)
    gain = source * EXP_PER_SOURCE * level * physique * mijing * xiangu * huafen
    doc.ext["rift_source"] = source_of(doc) + source
    doc.exp = int(doc.exp) + gain
    doc.ext["xueqi"] = int(float(doc.ext.get("xueqi", 0) or 0) + gain)
    label = {"cleared": "通关", "withdrew": "撤离", "expired": "裂界闭合", "failed": "远征失败"}.get(status, status)
    note = (f"【{label}】战利品 {secured} × 锚定加成 {multiplier:.2f} → 界源 +{source}\n"
            f"修为 +{_format_game_number(gain)}｜血气 +{_format_game_number(gain)}（现有界源 {source_of(doc)}）")
    exp.update({"status": status, "settled": True, "secured": secured,
                "settled_at": time.time(), "settlement_note": note})
    stored = find_rift(g, str(exp.get("id") or ""))
    if stored is not None:
        stored_exp = (stored.get("expeditions") or {}).get(str(getattr(doc, "uid", "") or ""))
        if isinstance(stored_exp, dict):
            stored_exp.update(exp)
    doc.ext["rift_last"] = {
        "id": exp.get("id"), "name": rift.get("name"), "status": status,
        "depth": exp.get("depth", 0), "source": source, "gain": gain,
        "at": time.time(),
    }
    doc.ext["rift"] = None
    return note


def settle_if_needed(g: dict, doc: Any, now: float) -> str | None:
    """裂界到期后只结算当前玩家一次；过期撤出按原版全额保留战利品。"""
    exp = expedition_of(doc)
    if not exp or exp.get("status") != "active":
        return None
    rift = find_rift(g, str(exp.get("id") or ""))
    if rift and float(rift.get("expires_at", 0) or 0) > now:
        return None
    return _payout(g, doc, rift or {"name": exp.get("id"), "anchor": 0}, "expired")


# ---------------------------------------------------------------- 探索

def _guardian_from_stats(name: str, stats: Mapping, depth: int) -> battle.Unit:
    source = stats.get("guardian") if isinstance(stats.get("guardian"), Mapping) else stats
    profiles = (
        ("界隙·蚀骸卫", 0.70, 0.80, 0.85, 0.60, -0.20),
        ("归零·锚灵将", 1.00, 1.00, 1.05, 0.85, 0.00),
        ("太初·墟渊主", 1.35, 1.30, 1.45, 1.00, 0.30),
    )
    profile, atk_m, def_m, hp_m, crit_m, crit_delta = profiles[
        min(MAX_DEPTH - 1, max(0, depth))]
    crit_damage = source.get("crit_damage")
    try:
        crit_damage = max(1.2, float(crit_damage or 1.5) + crit_delta)
    except (TypeError, ValueError, OverflowError):
        crit_damage = max(1.2, 1.5 + crit_delta)
    return battle.Unit(
        f"{profile}·{name}", max(1, int(float(source.get("atk", 1) or 1) * atk_m)),
        max(1, int(float(source.get("defense", 1) or 1) * def_m)),
        max(1, int(float(source.get("hp", 1) or 1) * hp_m)),
        min(1.0, max(0.0, float(source.get("bao", 0.1) or 0.0) * crit_m)),
        speed=max(1, int(source.get("speed", 100) or 100)),
        crit_damage=crit_damage,
    )


def explore(g: dict, doc: Any, route_name: str, stats: Mapping, rng: Any,
            now: float) -> tuple[bool, str]:
    exp = expedition_of(doc)
    if not exp or exp.get("status") != "active":
        return False, "你不在进行中的裂界里（#裂界副本 查看，#进入裂界 加入）。"
    rift = find_rift(g, str(exp.get("id") or ""))
    if not rift:
        return False, "这处裂界记录已失效，请发送 #裂界副本 查看当前活动。"
    if float(rift.get("expires_at", 0) or 0) <= now:
        return True, _payout(g, doc, rift, "expired")
    if plane.current(plane.state_of(doc)) != str(rift.get("plane") or ""):
        return False, f"你已离开{rift.get('plane')}，返回该位面后才能继续裂界远征。"
    route = ROUTES.get(route_name)
    if not route:
        return False, "路线只有：稳阵 / 寻宝 / 强攻。"
    depth = max(0, int(exp.get("depth", 0) or 0))
    if depth >= MAX_DEPTH:
        return False, "本次远征已到底，先 #撤离裂界 结算。"
    realm = max(0, int(getattr(doc, "realm_index", 0) or 0))
    sign_bonus = min(0.07, sign_bonus_fn(doc))
    realm_bonus = min(0.15, max(0.0, (realm - 16) * 0.02))
    chance = route["base"] - depth * route["penalty"] + realm_bonus + sign_bonus
    notes: list[str] = []
    loot_scale = 1.0
    contribution_bonus = 0
    forced_fail = False

    if route_name == "强攻":
        guard = _guardian_from_stats(str(rift.get("name") or "裂界"), stats, depth)
        me = battle.Unit(str(getattr(doc, "name", "") or "道友"), int(stats["atk"]),
                         int(stats["defense"]), max(1, int(stats.get("hp_cur", stats["hp"]))),
                         float(stats.get("bao", 0) or 0),
                         speed=int(stats.get("speed", battle.speed_of(doc))),
                         crit_damage=stats.get("crit_damage"),
                         action_bar=int(stats.get("action_bar", battle.initial_action_bar(doc))))
        winner, log, hp_left, _ = battle.spar_full(me, guard, rng)
        doc.ext["hp"] = max(0, int(hp_left))
        tail = log[-1] if log else ""
        if winner != 0:
            forced_fail = True
            notes.append(f"裂界守卫击退了你的攻势{tail}")
        else:
            notes.append(f"你击破裂界守卫{tail}")
            hp_ratio = max(0.0, float(hp_left)) / max(1.0, float(stats.get("hp_cur", stats["hp"])))
            if hp_ratio >= 0.5:
                loot_scale = 1.15
                contribution_bonus = 2
                notes.append("正面击溃，战利品 ×1.15、贡献 +2")
            else:
                loot_scale = 0.7
                contribution_bonus = 1
                notes.append("力战险胜，战利品散落大半（×0.7）、贡献 +1")
    elif route_name == "稳阵" and rng.random() < 0.35:
        anchor = max(0, int(rift.get("anchor", 0) or 0))
        relieved = anchor >= 60
        penalty = 0.2 * (0.5 if relieved else 1)
        chance -= penalty
        notes.append(f"界潮涌动，成功率 -{int(penalty * 100)}%"
                     + ("（锚定度压住了大半）" if relieved else ""))
    elif route_name == "寻宝" and rng.random() < 0.45:
        stealth = min(0.95, max(0.05, 0.5 + sign_bonus + min(0.1, max(0, realm - 16) * 0.01)))
        if rng.random() < stealth:
            loot_scale = 1.3
            notes.append(f"潜行绕过守护灵（成功率 {stealth:.0%}），本层收益 ×1.3")
        else:
            loot_scale = 0.6
            chance -= 0.1
            notes.append("破阵失手惊动守护灵，收益 ×0.6、成功率 -10%")

    chance = min(0.98, max(0.05, chance))
    success = (not forced_fail) and (rng.random() < chance or route_name == "强攻")
    if not success:
        note = _payout(g, doc, rift, "failed")
        outcome = ("战斗未能击破裂界守卫" if route_name == "强攻"
                   else f"成功率 {chance:.0%}")
        return True, (f"第 {depth + 1} 层·{route_name} 失败（{outcome}）。\n"
                      + ("\n".join(notes) + "\n" if notes else "") + note)

    gained = max(1, round(route["loot"](depth) * loot_scale))
    exp["loot"] = int(exp.get("loot", 0)) + gained
    exp["depth"] = depth + 1
    contribution = route["contribution"] + contribution_bonus
    exp["contribution"] = int(exp.get("contribution", 0)) + contribution
    rift["anchor"] = min(100, int(rift.get("anchor", 0) or 0) + route["anchor"])
    contrib = dict(rift.get("contribution") or {})
    uid = str(getattr(doc, "uid", "") or "")
    contrib[uid] = int(contrib.get(uid, 0)) + contribution
    rift["contribution"] = contrib
    saved_exp = (rift.get("expeditions") or {}).get(uid)
    if isinstance(saved_exp, dict):
        saved_exp.update(exp)

    body = (f"第 {depth + 1} 层·{route_name} 成功（成功率 {chance:.0%}），战利品 +{gained}。\n"
            + ("\n".join(notes) + "\n" if notes else "")
            + f"累计 {exp['loot']}｜全服锚定度 {rift['anchor']}%")
    if exp["depth"] >= MAX_DEPTH:
        return True, body + "\n" + _payout(g, doc, rift, "cleared")
    return True, body + f"\n继续：#裂界{route_name}，或换路线 / #撤离裂界"


def sign_bonus_fn(doc: Any) -> float:
    """巡界连续签到加成，最高 7%。"""
    value = doc.ext.get("rift_sign")
    if not isinstance(value, Mapping):
        return 0.0
    try:
        return min(0.07, max(0, int(value.get("streak", 0) or 0)) * 0.01)
    except (TypeError, ValueError, OverflowError):
        return 0.0


def withdraw(g: dict, doc: Any, now: float) -> tuple[bool, str]:
    exp = expedition_of(doc)
    if not exp or exp.get("status") != "active":
        return False, "你没有进行中的裂界远征。"
    rift = find_rift(g, str(exp.get("id") or "")) or {"name": exp.get("id"), "anchor": 0}
    status = "expired" if float(rift.get("expires_at", 0) or 0) <= now else "withdrew"
    return True, _payout(g, doc, rift, status)


# ---------------------------------------------------------------- 兑换

def exchange(doc: Any, name: str) -> tuple[bool, str, dict]:
    item = EXCHANGES.get(name)
    if not item:
        return False, f"可兑换：{'、'.join(EXCHANGES)}（#界源兑换 名字）", {}
    have = source_of(doc)
    if have < item["cost"]:
        return False, f"「{name}」需界源 {item['cost']}（当前 {have}）。", {}
    doc.ext["rift_source"] = have - item["cost"]
    return True, (f"【界源兑换】{name} ×{item['qty']}，界源 -{item['cost']}"
                  f"（剩余 {source_of(doc)}）"), {name: item["qty"]}


# ---------------------------------------------------------------- 文案

def fmt_left(seconds: float) -> str:
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m = rem // 60
    return f"{h} 小时 {m} 分" if h else f"{m} 分"


def status_text(g: Mapping, doc: Any, now: float) -> str:
    state = dict(g or {})
    daily = _daily_openings(state, now)
    active = active_rifts(g, now)
    lines = ["--- 裂界副本 ---"]
    if not active:
        lines.append("当前暂无开启中的裂界；每到 2000 世界年最多开启 1 处，全服每天最多开启 2 次。")
    else:
        for rift in active:
            lines += [
                f"裂界：{rift['name']}（{rift['plane']}）",
                f"入口：{rift['location']}（{rift['x']}, {rift['y']}）",
                f"剩余：{fmt_left(float(rift['expires_at']) - now)}｜全服锚定度：{int(rift.get('anchor', 0))}%",
                f"参与者：{len(rift.get('participants') or [])} 人",
            ]
    lines.append(f"今日裂界开启：{int(daily['count'])}/{MAX_DAILY_OPENINGS}（北京时间）")
    lines.append("下次开启概率：" + "｜".join(
        f"{name} {get_rift_refresh_chance(g, name):.0%}" for name in PLANES))
    exp = expedition_of(doc)
    if exp and exp.get("status") == "active":
        rift = find_rift(g, str(exp.get("id") or ""))
        lines.append(f"你的远征：{rift.get('name', '裂界') if rift else '裂界'} · 第 {int(exp.get('depth', 0))}/{MAX_DEPTH} 层｜战利品 {int(exp.get('loot', 0))}")
    else:
        last = doc.ext.get("rift_last")
        if isinstance(last, Mapping):
            lines.append(f"上次：{last.get('name')}·{last.get('status')}，界源 +{last.get('source')}")
        else:
            lines.append("你的远征：未进入（抵达对应入口坐标后 #进入裂界）")
    lines.append(f"界源：{source_of(doc)}")
    lines.append("路线：" + "｜".join(f"{k}（{v['desc']}）" for k, v in ROUTES.items()))
    lines.append("兑换：#界源兑换 名字（" + "、".join(f"{k} {v['cost']}" for k, v in EXCHANGES.items()) + "）")
    lines.append("入界：每处首次免费；已进入过的裂界再次进入需消耗巡界玉符×1。")
    return "\n".join(lines)
