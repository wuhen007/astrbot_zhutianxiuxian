"""Pure rules for teaching learned gongfa between players."""

from __future__ import annotations

import math
import time
from collections.abc import Mapping, MutableMapping, Sequence
from typing import Any

from . import dao_heart, extra_cultivation

TEACH_MIN_MIJING_LEVEL = 12
TEACH_MIN_XIANGU_LEVEL = 11
TEACH_MIN_AUTHORITY_LEVEL = 12
TEACH_COUNT_THRESHOLD = 10
TEACH_COOLDOWN_HOURS = 24
DYNAMIC_GONGFA_KEY = "gongfa_registry"

GONGFA_HIERARCHY: dict[str, int] = {
    "武学": 0, "限定功法": 0,
    "修炼功法": 1, "炼器": 1, "炼丹": 1, "推演": 1, "技能": 1,
    "天魔法": 2, "命运法": 2, "天赋": 2,
    "道与法": 3, "宝术": 3, "精神法门": 3,
    "九秘": 4, "盖世杀术": 4,
    "帝经": 5, "十凶宝术": 6, "仙王法": 7, "仙帝法": 8, "神慧者": 9,
}

APTITUDE_LEVELS: dict[str, int] = {
    "生而愚痴": 0, "天弃之人": 1, "先天不足": 2, "平庸之资": 2,
    "超凡资质": 3, "天纵之资": 4, "旷世奇才": 5, "绝世天骄": 7,
    "万古无双": 8, "无演无尽": 9, "岁云": 9, "无化如是": -1,
}
APTITUDE_REQUIREMENT_NAMES: tuple[str, ...] = (
    "生而愚痴", "天弃之人", "平庸之资", "超凡资质", "天纵之资",
    "旷世奇才", "绝世天骄", "绝世天骄", "万古无双", "无演无尽",
)
FLOWER_BREATHING_METHODS = frozenset({
    "基础呼吸法", "形意呼吸法", "太极呼吸法", "大雷音呼吸法", "道引呼吸法", "盗引呼吸法",
})


def merge_gongfa_rows(*sources: Any) -> list[dict[str, Any]]:
    """合并动态功法列表，按首个有效同名定义保留来源优先级。"""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for source in sources:
        if not isinstance(source, Sequence) or isinstance(source, (str, bytes)):
            continue
        for item in source:
            if not isinstance(item, Mapping) or item.get("class") != "功法":
                continue
            row = dict(item)
            name = str(row.get("name") or "").strip()
            if not name or name in seen:
                continue
            row["name"] = name
            rows.append(row)
            seen.add(name)
    return rows


def dynamic_gongfa_index(world: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Index persistent authored techniques, preserving the first registered definition."""
    rows = world.get(DYNAMIC_GONGFA_KEY) if isinstance(world, Mapping) else None
    return {row["name"]: row for row in merge_gongfa_rows(rows)}


def cultivation_bonus(doc: Any, registry: Mapping[str, Mapping[str, Any]] | None) -> float:
    """Sum source ``修炼加成`` metadata for the techniques this player knows."""
    ext = getattr(doc, "ext", {}) or {}
    learned = ext.get("gongfa") if isinstance(ext, Mapping) else None
    if not isinstance(learned, (list, tuple, set)):
        return 0.0
    index = registry if isinstance(registry, Mapping) else {}
    total = 0.0
    for name in learned:
        if str(name) == "六相冰封":
            continue
        row = index.get(str(name))
        if not isinstance(row, Mapping):
            continue
        try:
            total += float(row.get("修炼加成") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
    return total


def merge_dynamic_gongfa_registry(world: dict[str, Any], imported: Any) -> int:
    """Import source runtime rows while preserving existing definitions on conflicts."""
    current = world.get(DYNAMIC_GONGFA_KEY)
    current_rows = merge_gongfa_rows(current)
    imported_rows = merge_gongfa_rows(imported)
    existing = {row["name"] for row in current_rows}
    world[DYNAMIC_GONGFA_KEY] = merge_gongfa_rows(current_rows, imported_rows)
    return sum(row["name"] not in existing for row in imported_rows)


def register_dynamic_gongfa(world: dict[str, Any], technique: Mapping[str, Any]) -> bool:
    """Register one new source-compatible dynamic technique if its name is unused."""
    name = str(technique.get("name") or "").strip()
    if not name or technique.get("class") != "功法":
        return False
    if name in dynamic_gongfa_index(world):
        return False
    rows = world.get(DYNAMIC_GONGFA_KEY)
    if not isinstance(rows, list):
        rows = []
        world[DYNAMIC_GONGFA_KEY] = rows
    rows.append(dict(technique))
    return True


def add_emperor_sutra(doc: Any, world: dict[str, Any], now: float | None = None) -> bool:
    """Register both Python-authored dynamic technique types into the shared index."""
    return add_authored_gongfa(doc, world, now)


def authored_gongfa_definitions(doc: Any, now: float | None = None,
                               world: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Source-shaped metadata for the two live Python creation routes."""
    from . import ownway

    now_seconds = time.time() if now is None else float(now)
    result: list[dict[str, Any]] = []
    sutra = ownway.emperor_sutra_definition(doc, now_seconds)
    if sutra:
        current = dynamic_gongfa_index(world).get(str(sutra.get("name") or ""))
        if isinstance(current, Mapping) and str(current.get("创造者ID") or "") == str(doc.uid):
            sutra = dict(current)
            for key, value in ownway.emperor_sutra_definition(doc, now_seconds).items():
                if key not in sutra or sutra[key] in (None, ""):
                    sutra[key] = value
        result.append(sutra)

    own_way = ownway.authored_own_way_definition(doc, now_seconds, world)
    if own_way:
        current = dynamic_gongfa_index(world).get(str(own_way.get("name") or ""))
        if (isinstance(current, Mapping)
                and str(current.get("创造者ID") or "") == str(doc.uid)):
            merged = dict(current)
            for key, value in own_way.items():
                if key not in merged or merged[key] in (None, ""):
                    merged[key] = value
            own_way = merged
        result.append(own_way)

    ext = getattr(doc, "ext", {}) or {}
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    legacy = legacy if isinstance(legacy, Mapping) else {}
    legacy_player = legacy.get("player") if isinstance(legacy.get("player"), Mapping) else legacy
    state = ext.get("dt") if isinstance(ext, Mapping) else None
    state = state if isinstance(state, Mapping) else {}
    legacy_dt = legacy_player.get("dt") if isinstance(legacy_player.get("dt"), Mapping) else {}
    technique = (state.get("technique") or
                 (state.get("ultimate_technique") if isinstance(state.get("ultimate_technique"), Mapping)
                  else None) or
                 legacy_dt.get("technique") or legacy_player.get("终极功法"))
    if isinstance(technique, str):
        technique = {"name": technique}
    if isinstance(technique, Mapping):
        name = str(technique.get("name") or "").strip()
        if name:
            current = dynamic_gongfa_index(world).get(name)
            if isinstance(current, Mapping) and str(current.get("创造者ID") or "") == str(doc.uid):
                result.append(dict(current))
                return result
            created = technique.get("createdAt", technique.get(
                "created_at", technique.get("创造时间戳", now_seconds * 1000)))
            try:
                created_ms = int(float(created or now_seconds * 1000))
                if created_ms < 1_000_000_000_000:
                    created_ms *= 1000
            except (TypeError, ValueError, OverflowError):
                created_ms = int(now_seconds * 1000)
            result.append({
                "id": created_ms, "name": name, "class": "功法", "type": "终极功法",
                "修炼加成": 20, "终极路线": str(technique.get("type") or technique.get("路线") or "悟道"),
                "创造者": str(legacy_player.get("名号") or getattr(doc, "name", "")
                              or getattr(doc, "uid", "")),
                "创造者ID": str(getattr(doc, "uid", "")),
                "创造时间": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(created_ms / 1000)),
                "出售价": 0, "稀有度": 10,
            })
    return result


def add_authored_gongfa(doc: Any, world: dict[str, Any], now: float | None = None) -> bool:
    """Idempotently restore catalog rows for either authored technique on a player."""
    from . import ownway

    rows = world.get(DYNAMIC_GONGFA_KEY)
    rows = rows if isinstance(rows, list) else []
    world[DYNAMIC_GONGFA_KEY] = rows
    by_name = {str(row.get("name") or ""): index for index, row in enumerate(rows)
               if isinstance(row, Mapping) and str(row.get("name") or "")}
    changed = False
    for authored in authored_gongfa_definitions(doc, now, world):
        name = str(authored["name"])
        index = by_name.get(name)
        if index is None:
            rows.append(authored)
            by_name[name] = len(rows) - 1
            changed = True
            continue
        current = rows[index]
        if not isinstance(current, Mapping) or current.get("class") != "功法":
            rows[index] = authored
            changed = True
            continue
        if str(current.get("创造者ID") or "") != str(getattr(doc, "uid", "")):
            continue
        merged = dict(current)
        for key, value in authored.items():
            if key not in merged or merged[key] in (None, ""):
                merged[key] = value
        if merged != dict(current):
            rows[index] = merged
            changed = True
    changed = ownway.add_authored_battle_skill(doc, world, now) or changed
    return changed


def authored_emperor_sutra_name(doc: Any, world: Mapping[str, Any] | None = None) -> str:
    """Resolve the one-per-player source 帝经 rule across owner and runtime catalog."""
    from . import ownway

    name = ownway.authored_sutra_name(doc)
    if name:
        return name
    row = next((entry for entry in dynamic_gongfa_index(world).values()
                if entry.get("type") == "帝经"
                and str(entry.get("创造者ID") or "") == str(getattr(doc, "uid", ""))), None)
    return str(row.get("name") or "") if isinstance(row, Mapping) else ""


def _cultivates_flower_path(doc: Any) -> bool:
    """Match original isCultivatingExtraPath('huafen') over active extra routes."""
    if doc is None:
        return False
    selected = extra_cultivation.selected_track(doc)
    if selected == "huafen" and extra_cultivation.level_of(doc, "huafen") > 1:
        return True
    levels = {track: extra_cultivation.level_of(doc, track)
              for track in extra_cultivation.TRACKS}
    xiangu_companion_mijing = (
        selected == "xiangu" and levels["xiangu"] > 1
        and levels["mijing"] <= extra_cultivation.xiangu_companion_mijing_target(doc)
    )
    active = [track for track in extra_cultivation.TRACKS
              if levels[track] > 1
              and not (track == "mijing" and xiangu_companion_mijing)]
    if selected in extra_cultivation.TRACKS:
        active.append(selected)
    return list(dict.fromkeys(active)) == ["huafen"]
FLOWER_BREATHING_METHODS = frozenset({
    "基础呼吸法", "形意呼吸法", "太极呼吸法", "大雷音呼吸法", "道引呼吸法", "盗引呼吸法",
})


def can_teach_gongfa(doc: Any) -> bool:
    """The original gate compares the mapped 1-based track authority directly."""
    return extra_cultivation.realm_authority_level(doc) >= TEACH_MIN_AUTHORITY_LEVEL


def gongfa_level(gongfa_type: str | None) -> int:
    """Return the original hierarchy level; unrecognized categories default to 8."""
    return GONGFA_HIERARCHY.get(gongfa_type or "", 8)


def aptitude_level(aptitude: str | None) -> int:
    return APTITUDE_LEVELS.get(aptitude or "平庸之资", 2)


def aptitude_requirement_name(level: int) -> str:
    index = max(0, min(len(APTITUDE_REQUIREMENT_NAMES) - 1, int(level)))
    return APTITUDE_REQUIREMENT_NAMES[index]


def base_teaching_success_rate(level: int, aptitude: str | None) -> float:
    if aptitude == "生而愚痴":
        return 0.3
    if level >= 6:
        return 0.7
    if level >= 4:
        return 0.8
    return 1.0


def teaching_success_rate(
    level: int, aptitude: str | None, chance_multiplier: float = 1.0,
) -> float:
    """Original base rate multiplied by any caller-supplied dao-heart modifier."""
    try:
        multiplier = max(0.0, float(chance_multiplier))
    except (TypeError, ValueError):
        multiplier = 1.0
    return min(1.0, max(0.0, base_teaching_success_rate(level, aptitude) * multiplier))


def learning_chance_multiplier(learner: Any, now: float) -> float:
    return dao_heart.learning_chance_multiplier(learner, now)


def learning_potential_cost(learner: Any, base_cost: Any) -> int:
    try:
        base = max(0.0, float(base_cost or 0))
    except (TypeError, ValueError):
        base = 0.0
    from . import memory
    multiplier = float(memory.effects(learner).get("learn_cost_multiplier", 1.0))
    return max(0, math.ceil(base * multiplier))


def teaching_costs(level: int, learner: Any) -> dict[str, int]:
    level = max(0, int(level))
    return {
        "potential": learning_potential_cost(learner, level + 1),
        "spirit": 100_000 * (level + 1) * (level + 1),
    }


def reserve_teaching_costs(
    state: Mapping[str, Any], level: int, learner: Any,
) -> dict[str, Any]:
    """Reserve both costs only after a successful learning roll; input remains untouched."""
    costs = teaching_costs(level, learner)
    potential = state.get("remaining_potential", 0) or 0
    spirit = state.get("remaining_spirit", 0) or 0
    if potential < costs["potential"]:
        return {**dict(state), "ok": False, "reason": "potential", "costs": costs}
    if spirit < costs["spirit"]:
        return {**dict(state), "ok": False, "reason": "spirit", "costs": costs}
    return {
        "ok": True,
        "remaining_potential": potential - costs["potential"],
        "remaining_spirit": spirit - costs["spirit"],
        "costs": costs,
    }


def teaching_cooldown_hours(teacher: Any) -> float:
    from . import memory
    multiplier = float(memory.effects(teacher).get("teach_cooldown_multiplier", 1.0))
    return TEACH_COOLDOWN_HOURS * multiplier


def teaching_count_progress(current_count: int, successful_count: int) -> dict[str, Any]:
    """Match the original 10-success threshold, including a batch that crosses it."""
    count = max(0, int(current_count)) + max(0, int(successful_count))
    triggered = count >= TEACH_COUNT_THRESHOLD
    return {"count": count, "stored_count": 0 if triggered else count,
            "cooldown_triggered": triggered}


def _root_snapshot(target: Any, target_root: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if target_root is not None:
        return target_root
    ext = getattr(target, "ext", None)
    if isinstance(ext, Mapping) and isinstance(ext.get("linggen"), Mapping):
        return ext["linggen"]
    return {}


def check_teaching_requirement(
    name: str,
    gongfa_type: str | None,
    aptitude: str | None,
    target: Any = None,
    *,
    gongfa_data: Mapping[str, Any] | None = None,
    target_root: Mapping[str, Any] | None = None,
    batch: bool = False,
    purpose: str = "learn",
) -> dict[str, Any]:
    """Check original aptitude, seal, and bloodline rules before learning or transfer.

    ``batch`` preserves the app's historical behavior between #学习 and
    #一键学习. ``purpose="transfer"`` selects the transmission consumer's
    distinct root rules and source-data ``不可外传`` gate.
    """
    # The single and batch learning sources use different JS fallback operators for
    # level 0: single uses ?? 8, batch uses || 8. Transfer's shared helper uses ?? 8.
    raw_type = gongfa_type or "修炼功法"
    source_level = GONGFA_HIERARCHY.get(raw_type, 8)
    if purpose == "learn" and raw_type in {"推演", "技能", "天赋"}:
        source_level = 8
    if purpose == "learn" and batch and raw_type == "精神法门":
        source_level = 8
    level = (source_level or 8) if batch and purpose == "learn" else source_level
    grade = aptitude or "平庸之资"
    if grade == "无化如是":
        return {"ok": False, "reason": "sealed_aptitude", "level": level}
    if purpose not in {"learn", "transfer"}:
        return {"ok": False, "reason": "unknown_purpose", "level": 0}
    if purpose == "transfer" and gongfa_data and (
            gongfa_data.get("不可外传") or gongfa_data.get("untransferable")):
        return {"ok": False, "reason": "untransferable", "level": level}
    max_level = aptitude_level(grade)

    root = _root_snapshot(target, target_root)
    root_name = str(root.get("name") or "")
    root_type = str(root.get("type") or "")
    allowed_natural = {"平庸之资", "先天不足", "天弃之人", "生而愚痴"}
    if purpose == "learn":
        if (not batch and name in FLOWER_BREATHING_METHODS
                and not _cultivates_flower_path(target)):
            return {"ok": False, "reason": "flower_path_required", "level": level}
        if grade == "生而愚痴" and raw_type not in {"武学", "修炼功法"}:
            return {"ok": False, "reason": "foolish_aptitude", "level": level}
        if name == "自然大道" and grade not in (
                allowed_natural - {"生而愚痴"} if batch else allowed_natural):
            return {"ok": False, "reason": "natural_dao_aptitude", "level": level}
        if raw_type == "神慧者" and root_type != "神慧者":
            return {"ok": False, "reason": "divine_wisdom_root", "level": level}
        if name == "无始经" and not (
            root_name in ({"先天圣体道胎", "混沌圣体道胎"} if batch
                          else {"先天圣体道胎"})
            or (not batch and root_type == "混沌圣体道胎")
        ):
            return {"ok": False, "reason": "primordial_body", "level": level}
        if name == "西皇经" and (
                (not batch and root_type not in {"道胎", "圣体道胎", "混沌圣体道胎"})
                or (batch and not (root_type in {"道胎", "圣体道胎"}
                                   or root_name == "混沌圣体道胎"))):
            return {"ok": False, "reason": "dao_embryo", "level": level}
        if name in {"妖帝古经", "万龙古经"}:
            allowed = ((root_type == "妖体" or root_name in {"小成妖体", "大成妖体"})
                       if batch else root_type in {"妖体", "小成妖体", "大成妖体"})
            if not allowed:
                return {"ok": False, "reason": "demon_body", "level": level}
        if max_level < level:
            return {
                "ok": False, "reason": "aptitude", "level": level,
                "required_level": level,
                "required_aptitude": aptitude_requirement_name(level),
            }
        return {"ok": True, "reason": "", "level": level}

    if max_level < level:
        return {
            "ok": False, "reason": "aptitude", "level": level,
            "required_level": level,
            "required_aptitude": aptitude_requirement_name(level),
        }
    if purpose == "transfer":
        if name == "自然大道" and grade not in allowed_natural:
            return {"ok": False, "reason": "natural_dao_aptitude", "level": level}
        if batch:
            if name == "愚钝真经" and grade != "生而愚痴":
                return {"ok": False, "reason": "foolish_script_aptitude", "level": level}
            if name == "混沌道经" and "混沌" not in root_type:
                return {"ok": False, "reason": "chaos_root", "level": level}
        primordial_ok = root_name in {"先天圣体道胎", "混沌圣体道胎"} or root_type in {
            "先天圣体道胎", "混沌圣体道胎"}
        dao_embryo_ok = root_type in {"道胎", "圣体道胎", "混沌圣体道胎"}
        demon_ok = root_type in {"妖体", "小成妖体", "大成妖体"}
        if name == "无始经" and not primordial_ok:
            return {"ok": False, "reason": "primordial_body", "level": level}
        if name == "西皇经" and not dao_embryo_ok:
            return {"ok": False, "reason": "dao_embryo", "level": level}
        if name in {"妖帝古经", "万龙古经"} and not demon_ok:
            return {"ok": False, "reason": "demon_body", "level": level}
        return {"ok": True, "reason": "", "level": level}

    return {"ok": True, "reason": "", "level": level}


def split_known_gongfa(
    teacher_gongfa: Sequence[str] | None,
    learner_gongfa: Sequence[str] | None,
) -> tuple[list[str], list[str]]:
    """Deduplicate the teacher's list in source order and separate learner duplicates."""
    learner_known = set(learner_gongfa or ())
    seen: set[str] = set()
    pending: list[str] = []
    already_known: list[str] = []
    for name in teacher_gongfa or ():
        if name in seen:
            continue
        seen.add(name)
        (already_known if name in learner_known else pending).append(name)
    return pending, already_known


def evaluate_teaching_attempt(
    name: str,
    gongfa_type: str | None,
    learner: Any,
    target_aptitude: str | None,
    remaining_potential: float,
    remaining_spirit: float,
    random_roll: float,
    *,
    gongfa_data: Mapping[str, Any] | None = None,
    target_root: Mapping[str, Any] | None = None,
    chance_multiplier: float = 1.0,
    batch: bool = False,
) -> dict[str, Any]:
    """Evaluate one item; chance failures and unaffordable attempts spend nothing."""
    requirement = check_teaching_requirement(
        name, gongfa_type, target_aptitude,
        target=learner, gongfa_data=gongfa_data, target_root=target_root,
        batch=batch, purpose="transfer",
    )
    level = int(requirement["level"])
    costs = teaching_costs(level, learner)
    unchanged = {
        "remaining_potential": remaining_potential,
        "remaining_spirit": remaining_spirit,
    }
    if not requirement["ok"]:
        return {**requirement, "success_rate": 0.0, "costs": costs, **unchanged}

    rate = teaching_success_rate(level, target_aptitude, chance_multiplier)
    if random_roll > rate:
        return {"ok": False, "reason": "chance", "level": level,
                "success_rate": rate, "costs": costs, **unchanged}
    reserved = reserve_teaching_costs(
        {"remaining_potential": remaining_potential, "remaining_spirit": remaining_spirit},
        level, learner,
    )
    if not reserved["ok"]:
        return {**reserved, "level": level, "success_rate": rate, **unchanged}
    return {**reserved, "reason": "", "level": level, "success_rate": rate}


def apply_teaching_result(
    target: Any,
    gongfa_names: Sequence[str],
    remaining_potential: float,
) -> Any:
    """Copy learned names to the receiver; the teacher's learned list is unchanged."""
    ext = getattr(target, "ext", None)
    if not isinstance(ext, MutableMapping):
        raise TypeError("target must expose a mutable ext mapping")
    learned = ext.get("gongfa")
    if not isinstance(learned, list):
        learned = []
        ext["gongfa"] = learned
    for name in gongfa_names:
        if name not in learned:
            learned.append(name)
    ext["potential"] = remaining_potential
    return target
