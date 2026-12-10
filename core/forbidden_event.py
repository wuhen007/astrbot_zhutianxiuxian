"""跨服违禁世界事件（单服移植，原版 apps/Special/ForbiddenWorldEvents.js）。

原版以 Redis 作为跨服共享源、本地 JSON 兜底；本移植只有单服，所以状态挂在
`calamity_state["forbidden_event"]`（与位面毁灭同库），读写由主入口在
calamity 锁内完成。此处只保留纯函数：状态归一、事件生成、TTL/剩余、
清算胜负、大道惊鸿占位、地点生成与文案。

适配说明：
- 原版 verc()/qg_ 频道映射是平台差异，跳过。
- 原版 history 带 serverId；单服省略。
- 时间统一用秒（原版 Date.now 毫秒），`get_event_remaining` 同时给出
  realSeconds / realMs，方便对齐测试与旧文案。
"""

from __future__ import annotations

import json
import math
import random
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import plane

FORBIDDEN_EVENT_KEY = "forbidden_event"
HISTORY_LIMIT = 100

FORBIDDEN_CLEANSING_REAL_TTL = 24 * 60 * 60          # 24 小时（秒）
DAO_SIGHTING_REAL_TTL = 30 * 60                       # 30 分钟（秒）
DAO_SIGHTING_WORLD_YEARS = 1000
DAO_SIGHTING_CLAIM_CHANCE = 0.005
CLEANSING_BATTLE_WIN_BASE = 0.34
CLEANSING_SEAL_SECONDS = 24 * 60 * 60

PURSUERS: tuple[dict[str, Any], ...] = (
    {"name": "多元古尊·葬世者", "title": "纪元主宰", "threat": 1.35, "law": "熄灭文明薪火"},
    {"name": "无上道君·校正天", "title": "无上强者", "threat": 1.55, "law": "截断违禁因果"},
    {"name": "道天·无名", "title": "超维强者", "threat": 1.85, "law": "抹除至宝真名"},
)

DAO_SIGHTINGS: tuple[dict[str, str], ...] = (
    {"name": "岁月天碑", "title": "时间大道显化"},
    {"name": "万因天书", "title": "因果大道显化"},
    {"name": "众生圣炉", "title": "众生大道显化"},
    {"name": "归墟道轮", "title": "终末大道显化"},
    {"name": "无界道门", "title": "空间大道显化"},
)

_PLANE_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "位面坐标.json"
_plane_data_cache: dict[str, Any] | None = None

# 原版 COORDINATE_MAPPED_LOCATIONS 顺序（frozenset 无稳定顺序，事件选点需可复现）
MAPPED_EVENT_PLANES: tuple[str, ...] = (
    "凡间", "仙界", "下界八域", "遮天位面", "九天十地", "界海",
    "太初星墟", "仙域", "小阴间", "大阴间", "阳间",
)


# ---------------------------------------------------------------- 随机数适配
def _rand(rng: Any) -> float:
    """原版测试可传 `random: () => number`；运行时传 random.Random 或 random 模块。"""
    if rng is None:
        return float(random.random())
    if callable(rng):
        try:
            return float(rng())
        except (TypeError, ValueError):
            return 0.0
    try:
        return float(rng.random())
    except (AttributeError, TypeError, ValueError):
        return 0.0


def _pick(items: list[Any], rng: Any) -> Any:
    return items[max(0, min(len(items) - 1, int(_rand(rng) * len(items))))]


def _num(value: Any) -> float:
    """原版 Number(x) || 0 的宽松语义。"""
    try:
        parsed = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return parsed if math.isfinite(parsed) else 0.0


# ---------------------------------------------------------------- 状态
def _new_state() -> dict[str, Any]:
    return {
        "version": 1,
        "active": {"cleansing": None, "daoSighting": None},
        "history": [],
        "lastAutoSpawnAt": 0.0,
        "lastTickAt": 0.0,
    }


def normalize_forbidden_event_state(value: Any) -> dict[str, Any]:
    state = dict(value) if isinstance(value, Mapping) else {}
    base = _new_state()
    active = state.get("active")
    active = dict(active) if isinstance(active, Mapping) else {}
    for key in ("cleansing", "daoSighting"):
        active.setdefault(key, None)
        if active[key] is not None and not isinstance(active[key], dict):
            active[key] = None
    state["active"] = active
    history = state.get("history")
    state["history"] = list(history)[-HISTORY_LIMIT:] if isinstance(history, list) else []
    state["version"] = 1
    for key in ("lastAutoSpawnAt", "lastTickAt"):
        try:
            state[key] = max(0.0, float(state.get(key, 0) or 0))
        except (TypeError, ValueError, OverflowError):
            state[key] = 0.0
    for key, value in base.items():
        state.setdefault(key, value)
    return state


def state_of(calamity_state: dict[str, Any]) -> dict[str, Any]:
    """取（并按需初始化）`calamity_state["forbidden_event"]`；直接改 cal，调用方保存。"""
    raw = calamity_state.get(FORBIDDEN_EVENT_KEY)
    state = normalize_forbidden_event_state(raw)
    calamity_state[FORBIDDEN_EVENT_KEY] = state
    return state


def append_history(state: dict[str, Any], entry: Mapping[str, Any],
                   now: float | None = None) -> None:
    history = list(state.get("history") or [])
    item = dict(entry)
    item["at"] = float(time.time() if now is None else now)
    history.append(item)
    state["history"] = history[-HISTORY_LIMIT:]


def get_active(state: Mapping[str, Any], key: str, world_year: int | None = None,
               now: float | None = None) -> dict[str, Any] | None:
    event = (state.get("active") or {}).get(key)
    if not isinstance(event, dict):
        return None
    return event if get_event_remaining(event, world_year, now)["active"] else None


def expire_stale(state: dict[str, Any], world_year: int | None,
                 now: float | None = None) -> bool:
    """原版 loadState：把已过期事件置 expired 并清空 active。"""
    changed = False
    for key in ("cleansing", "daoSighting"):
        event = (state.get("active") or {}).get(key)
        if isinstance(event, dict) and not get_event_remaining(event, world_year, now)["active"]:
            event["status"] = "expired"
            append_history(state, {"type": f"{key}-expired", "eventId": event.get("id")}, now)
            state["active"][key] = None
            changed = True
    return changed


# ---------------------------------------------------------------- 事件生成
def _event_id(prefix: str, now: float, rng: Any) -> str:
    return f"{prefix}-{int(now * 1000)}-{int(_rand(rng) * 1_000_000)}"


def create_forbidden_cleansing_event(
    treasure_name: str | None = None,
    owner_id: Any = None,
    owner_name: str = "无名持宝者",
    plane_name: str = "",
    coordinate: Mapping[str, Any] | None = None,
    world_year: int = 0,
    now: float | None = None,
    pursuer: Mapping[str, Any] | None = None,
    rng: Any = None,
    **options: Any,
) -> dict[str, Any]:
    """原版 createForbiddenCleansingEvent；treasureName/ownerId 为必填。"""
    # 兼容原版命名参数，也允许整体传入一个 options 映射
    if isinstance(treasure_name, Mapping):
        options = {**treasure_name, **options}
        treasure_name = None
    treasure_name = treasure_name or options.get("treasureName")
    owner_id = owner_id if owner_id is not None else options.get("ownerId")
    owner_name = options.get("ownerName", owner_name)
    plane_name = options.get("plane", plane_name)
    coordinate = options.get("coordinate", coordinate)
    world_year = options.get("worldYear", world_year)
    if now is None:
        now = time.time()
    now = float(now)
    if not treasure_name or owner_id in (None, ""):
        raise ValueError("违禁品清算目标不完整")
    selected = dict(pursuer) if isinstance(pursuer, Mapping) else dict(_pick(list(PURSUERS), rng))
    return {
        "id": _event_id("cleansing", now, rng),
        "type": "forbidden-cleansing",
        "status": "active",
        "phase": "截杀降临",
        "createdAt": now,
        "expiresAt": now + FORBIDDEN_CLEANSING_REAL_TTL,
        "createdWorldYear": int(_num(world_year)),
        "target": {
            "treasureName": str(treasure_name),
            "ownerId": str(owner_id),
            "ownerName": str(owner_name),
            "plane": str(plane_name or ""),
            "coordinate": dict(coordinate) if isinstance(coordinate, Mapping) else None,
        },
        "pursuer": selected,
        "participants": {},
        "outcome": None,
    }


def create_dao_sighting_event(
    location: Mapping[str, Any] | None = None,
    world_year: int = 0,
    now: float | None = None,
    treasure: Mapping[str, Any] | None = None,
    rng: Any = None,
    **options: Any,
) -> dict[str, Any]:
    if isinstance(location, Mapping) and "plane" not in location and "location" in location:
        options = {**location, **options}
        location = None
    location = options.get("location", location)
    world_year = options.get("worldYear", world_year)
    if now is None:
        now = time.time()
    now = float(now)
    if not isinstance(location, Mapping) or not location.get("plane") or not location.get("coordinate"):
        raise ValueError("大道至宝惊鸿坐标不完整")
    selected = dict(treasure) if isinstance(treasure, Mapping) else dict(_pick(list(DAO_SIGHTINGS), rng))
    year = int(_num(world_year))
    coordinate = dict(location.get("coordinate") or {})
    return {
        "id": _event_id("dao-sighting", now, rng),
        "type": "dao-treasure-sighting",
        "status": "active",
        "createdAt": now,
        "expiresAt": now + DAO_SIGHTING_REAL_TTL,
        "createdWorldYear": year,
        "expiresWorldYear": year + DAO_SIGHTING_WORLD_YEARS,
        "treasure": selected,
        "location": {
            "plane": str(location.get("plane") or ""),
            "name": str(location.get("location") or "未知古地"),
            "coordinate": coordinate,
        },
        "seekers": {},
        "claimant": None,
    }


def get_event_remaining(event: Mapping[str, Any] | None,
                        world_year: int | None = None,
                        now: float | None = None) -> dict[str, Any]:
    if not event:
        return {"active": False, "realSeconds": 0.0, "realMs": 0.0, "worldYears": None}
    now = float(time.time() if now is None else now)
    real = max(0.0, _num(event.get("expiresAt")) - now)
    expires_year = event.get("expiresWorldYear")
    if expires_year is None or world_year is None:
        years = None
    else:
        years = max(0, int(_num(expires_year) - _num(world_year)))
    active = (str(event.get("status") or "") == "active" and real > 0
              and (years is None or years > 0))
    return {"active": active, "realSeconds": real, "realMs": real * 1000, "worldYears": years}


def format_remaining_minutes(seconds: float) -> str:
    minutes = max(0, int(math.ceil(float(seconds or 0) / 60)))
    if minutes >= 60:
        return f"{minutes // 60}小时{minutes % 60}分"
    return f"{minutes}分钟"


def resolve_cleansing_outcome(rng: Any = None) -> str:
    try:
        value = float(_rand(rng))
    except (TypeError, ValueError):
        value = 0.0
    roll = min(1 - sys.float_info.epsilon, max(0.0, value))
    if roll < 0.5:
        return "sealed"
    if roll < 0.75:
        return "fled"
    if roll < 0.95:
        return "shattered"
    return "vanished"


# ---------------------------------------------------------------- 胜负
def holder_score(atk: Any, defense: Any, hp: Any, realm_authority: Any = 0) -> float:
    attack = max(1.0, _num(atk))
    guard = max(1.0, _num(defense))
    vitality = max(1.0, _num(hp))
    realm = max(1.0, _num(realm_authority))
    return (attack + guard + vitality / 5) * (1 + realm / 100)


get_holder_score = holder_score


def cleansing_win_chance(atk: Any, defense: Any, hp: Any, realm_authority: Any = 0,
                         pursuer: Mapping[str, Any] | None = None) -> float:
    holder = holder_score(atk, defense, hp, realm_authority)
    threat_mult = _num((pursuer or {}).get("threat", 1.5)) or 1.5
    threat = holder * threat_mult
    ratio = holder / max(1.0, holder + threat)
    return min(0.72, max(CLEANSING_BATTLE_WIN_BASE, ratio + 0.08))


get_cleansing_win_chance = cleansing_win_chance


# ---------------------------------------------------------------- 大道惊鸿占位
def reserve_dao_sighting_attempt(state: dict[str, Any], event_id: str, owner_id: Any,
                                 owner_name: str = "", rng: Any = None,
                                 now: float | None = None, **options: Any) -> dict[str, Any]:
    """原版 reserveDaoSightingAttempt 的单服版本：登记一次尝试并判定认主。"""
    rng = options.get("random", rng)
    now = float(time.time() if now is None else now)
    event = (state.get("active") or {}).get("daoSighting")
    if (not isinstance(event, dict) or str(event.get("id")) != str(event_id)
            or str(event.get("status")) != "active"):
        return {"ok": False, "reason": "expired"}
    seekers = event.get("seekers")
    seekers = seekers if isinstance(seekers, dict) else {}
    event["seekers"] = seekers
    uid = str(owner_id)
    if uid in seekers:
        return {"ok": False, "reason": "already-tried"}
    seekers[uid] = {"name": owner_name or uid, "at": now}
    claimed = _rand(rng) < DAO_SIGHTING_CLAIM_CHANCE
    if claimed:
        event["claimant"] = {"uid": uid, "name": owner_name or uid, "at": now}
        event["status"] = "claimed"
        state["active"]["daoSighting"] = None
        append_history(state, {"type": "dao-sighting-claimed", "eventId": event_id,
                               "ownerId": uid}, now)
    return {"ok": True, "claimed": claimed}


# ---------------------------------------------------------------- 地点
def load_plane_data() -> dict[str, Any]:
    global _plane_data_cache
    if _plane_data_cache is None:
        try:
            _plane_data_cache = json.loads(_PLANE_DATA_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _plane_data_cache = {}
    return _plane_data_cache


def get_plane_location(data: Mapping[str, Any], plane_name: str,
                       id_or_name: str) -> dict[str, Any] | None:
    for loc in plane.locations_of(data, plane_name):
        if str(loc.get("id")) == str(id_or_name) or str(loc.get("name")) == str(id_or_name):
            return loc
    return None


def random_coord_in(location: Mapping[str, Any], rng: Any = None) -> dict[str, int]:
    bounds = location.get("bounds") or {}
    x1, x2 = int(bounds["x1"]), int(bounds["x2"])
    y1, y2 = int(bounds["y1"]), int(bounds["y2"])
    return {
        "x": x1 + int(_rand(rng) * (x2 - x1 + 1)),
        "y": y1 + int(_rand(rng) * (y2 - y1 + 1)),
    }


def create_realm_event_location(plane_data: Mapping[str, Any] | None = None,
                                rng: Any = None,
                                plane_name: str | None = None,
                                location: str | None = None,
                                allow_shengxu: bool = False,
                                **options: Any) -> dict[str, Any] | None:
    """原版 createRealmEventLocation：只落在有方图、非圣墟的 site 地点内。"""
    rng = options.get("random", rng)
    allow_shengxu = bool(options.get("allowShengxu", allow_shengxu))
    plane_name = options.get("plane", plane_name)
    data = plane_data if isinstance(plane_data, Mapping) else load_plane_data()
    mapped = [name for name in MAPPED_EVENT_PLANES
              if (allow_shengxu or name not in plane.SHENGXU_PLANES)
              and plane.locations_of(data, name)]
    if not mapped:
        return None
    if plane_name in mapped:
        chosen_plane = str(plane_name)
    else:
        chosen_plane = str(_pick(mapped, rng))
    requested = get_plane_location(data, chosen_plane, location) if location else None
    candidates = plane.sites_of(data, chosen_plane)
    chosen = requested or (_pick(candidates, rng) if candidates else None)
    if not isinstance(chosen, Mapping):
        return None
    return {
        "plane": chosen_plane,
        "location": str(chosen.get("name") or ""),
        "coordinate": random_coord_in(chosen, rng),
    }


def _event_plane(event: Mapping[str, Any]) -> str:
    return str(event.get("plane") or event.get("sourcePlane") or "")


def _event_coord(event: Mapping[str, Any]) -> tuple[int | None, int | None]:
    coordinate = event.get("coordinate")
    if isinstance(coordinate, Mapping):
        x, y = coordinate.get("x"), coordinate.get("y")
    else:
        x, y = event.get("x"), event.get("y")
    if x is None or y is None:
        return None, None
    try:
        fx, fy = float(x), float(y)
    except (TypeError, ValueError):
        return None, None
    if not (math.isfinite(fx) and math.isfinite(fy)) or not (fx.is_integer() and fy.is_integer()):
        # 原版先 Number() 再 Number.isInteger()
        return None, None
    return int(fx), int(fy)


def format_realm_event_location(event: Mapping[str, Any] | None,
                                fallback: str = "未知地点") -> str:
    event = event or {}
    plane_name = _event_plane(event)
    location = str(event.get("location") or "")
    name = "·".join(part for part in (plane_name, location) if part) or fallback
    x, y = _event_coord(event)
    return f"{name}（坐标 {x},{y}）" if x is not None and y is not None else name


def format_realm_event_travel(event: Mapping[str, Any] | None) -> str:
    event = event or {}
    plane_name = _event_plane(event)
    x, y = _event_coord(event)
    if not plane_name or x is None or y is None:
        return ""
    return f"先穿梭至{plane_name}，再发送 #前往{x},{y}"


def realm_event_reach(doc: Any, event: Mapping[str, Any] | None) -> dict[str, Any]:
    """校验玩家已抵达事件位面与精确坐标。"""
    event = event or {}
    event_plane = _event_plane(event) or None
    st = plane.state_of(doc)
    current_plane = plane.current(st)
    if not event_plane or current_plane != event_plane:
        return {"ok": False, "reason": "plane", "eventPlane": event_plane,
                "currentPlane": current_plane, "currentCoordinate": None}
    x, y = _event_coord(event)
    current_coord = plane.coord_of(st, event_plane)
    if x is None or y is None:
        return {"ok": True, "reason": None, "eventPlane": event_plane,
                "currentPlane": current_plane, "currentCoordinate": current_coord}
    if not current_coord or current_coord["x"] != x or current_coord["y"] != y:
        return {"ok": False, "reason": "coordinate", "eventPlane": event_plane,
                "currentPlane": current_plane, "currentCoordinate": current_coord}
    return {"ok": True, "reason": None, "eventPlane": event_plane,
            "currentPlane": current_plane, "currentCoordinate": current_coord}


get_realm_event_reach = realm_event_reach
