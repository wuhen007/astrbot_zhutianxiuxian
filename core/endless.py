"""无尽劫境 · 劫环核心（单人 Roguelike，纯函数 + 局部战斗）。

对齐原版：
- data/无尽劫境.json：6 大世界 / 57 项能力 / 20 件诸天神器 / 10 档难度（A1-A10）
- apps/EndlessRealm.js：`#开启无尽劫境` → 星图定途 → 逐层推进 → 劫后抉择（每 3 层）
  → 能力三选一 → `#无尽撤离` 结算「劫境道痕」；每 10 层 Boss，通关解锁下一档
- model/endlessStarMap.js：十行劫环星图（11 类节点 / 天象 / 契 / 灾厄 / 劫印）
- model/endlessDifficulty.js：敌方三维 = 1 + (tier-1) × (0.35 / 0.22 / 0.15)
- model/endlessCelestial.js：每日天象（能力强度 / 道痕收益 / 商店价格）

本移植（B8-1，单人劫环）：
- 每档 150 层；第 10、20…150 层为界主，第 3/6/9 层后「劫后问道」三选一
- 每层先看星图行（2-3 条路，天关单路），选定后 `#无尽下一关`
- 战斗保留闪避/减伤/反伤/斩杀/召唤/追击、连击与受击增攻、团队护盾、阶段回血、胜利攻击成长及标签协同；多成员协同/队伍投票/群怪数量仍未移植
- 命火 / 心神 / 无尽秘钥 / 组队 / 跨服 / 商店 / 道碑 / 至宝 → B8-2/B8-3
"""

from __future__ import annotations
try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
from .clock import day_key

import copy
import datetime
import math
import random
import re
import time
from collections.abc import Mapping, Sequence
from typing import Any

from .battle import Unit
from .combat import Fighter, run_1v1

MAX_LAYERS = 150
ENTRY_REALM = 15
ENTRY_ITEM = "无尽秘钥"
SWEEP_ITEM = "无尽扫荡券"
SPIRIT_HEART_COST = 30
SWEEP_MAX_LAYERS = 10
SWEEP_MAX_COUNT = 1000
SWEEP_SOURCE_GAIN_KEY = "源石收益"
SWEEP_COMMAND_RE = re.compile(
    r"^#(?:扫荡无尽劫境|使用无尽扫荡券)(?:\s*[*×]?\s*(\d+))?$"
)
ENDLESS_TOKEN = "劫境道痕"
BANK_ON_DEFEAT = 0.5
CLEAR_BONUS = 300

TIER_NAMES = [
    "本初劫境", "梦魇劫境", "天灾劫境", "灭世劫境", "纪元劫境",
    "轮回劫境", "祭道劫境", "超脱劫境", "彼岸劫境", "无量劫境",
]

TIERS = [
    {
        "tier": i + 1, "code": f"A{i + 1}", "name": name,
        "hp": 1 + i * 0.35, "atk": 1 + i * 0.22, "def": 1 + i * 0.15,
        "reward": 1 + i * 0.15,
    }
    for i, name in enumerate(TIER_NAMES)
]

PHENOMENA = [
    {"id": "sealed_treasures", "name": "黯星封宝", "tone": "danger",
     "desc": "两件无尽至宝被黯星遮蔽（至宝系统 B8-2 开放后生效）。"},
    {"id": "ability_ebb", "name": "万法低潮", "tone": "danger", "ability": 0.75,
     "desc": "本日某一标签的能力效果降低 25%。"},
    {"id": "ability_surge", "name": "诸天共鸣", "tone": "gold", "ability": 1.25,
     "desc": "本日某一标签的能力效果提高 25%。"},
    {"id": "trace_drought", "name": "道痕枯潮", "tone": "danger", "token": 0.7,
     "desc": "劫境道痕收益降低 30%。"},
    {"id": "shop_inflation", "name": "天市炽盛", "tone": "danger", "shop": 1.25,
     "desc": "无尽商店价格上涨 25%。"},
    {"id": "shop_discount", "name": "万宝潮生", "tone": "gold", "shop": 0.8,
     "desc": "无尽商店价格降低 20%。"},
    {"id": "shop_expansion", "name": "商路拓界", "tone": "jade", "shop_limit": 1.2,
     "desc": "限购商品额度 +20%（最低 +1 件）。"},
]

ABILITY_TAGS = ["爆发", "生存", "速度", "召唤", "火焰", "规则"]

NODE_LABEL = {
    "battle": "遭遇战", "elite": "精英", "boss": "界主",
    "boon": "诸天遗珍", "rest": "涅槃温泉", "treasure": "道痕矿脉",
}

NODE_REWARD = {"battle": 400, "elite": 900, "boss": 2600, "boon": 300, "rest": 200, "treasure": 800}

CHECKPOINT_CHOICES = [
    {"id": "rest", "name": "涅槃归息", "sub": "收拢残魂，重燃命火",
     "desc": "气血恢复至满。"},
    {"id": "fortune", "name": "诸天垂青", "sub": "以伤躯叩问未知机缘",
     "desc": "随机获得一件诸天神器。"},
    {"id": "ascend", "name": "道果升华", "sub": "熔炼此战，推高已有构筑",
     "desc": "随机一项已有能力 +1 级。"},
]


# ---------------------------------------------------------------- 内容索引


def index(content: Mapping) -> dict:
    abilities = {a["id"]: a for a in content.get("abilities", []) if a.get("id")}
    boons = {b["id"]: b for b in content.get("checkpointBoons", []) if b.get("id")}
    worlds = {w["id"]: w for w in content.get("worlds", []) if w.get("id")}
    return {"abilities": abilities, "boons": boons, "worlds": worlds}


def world_of(content: Mapping, world_id: str) -> dict:
    worlds = content.get("worlds") or []
    for w in worlds:
        if w.get("id") == world_id:
            return w
    return worlds[0] if worlds else {"id": "perfect", "name": "乱古界海", "rule": "",
                                     "normal": [], "elite": [], "boss": []}


def time_key(ts: float) -> str:
    return day_key(ts)


def tier_of(tier: int) -> dict:
    return TIERS[max(0, min(len(TIERS) - 1, int(tier or 1) - 1))]


def celestial_of(now: float) -> dict:
    day = int(day_key(now).replace("-", ""))
    entry = copy.deepcopy(PHENOMENA[day % len(PHENOMENA)])
    if entry.get("ability"):
        tag = ABILITY_TAGS[(day >> 4) % len(ABILITY_TAGS)]
        delta = int(round((float(entry["ability"]) - 1) * 100))
        entry["abilityTag"] = tag
        entry["desc"] = (f"所有带【{tag}】标签的能力效果与战技伤害"
                         f"{'提高' if delta > 0 else '降低'} {abs(delta)}%。")
    return entry


def highest_overall_layer(st: Mapping, doc: Any | None = None) -> int:
    state = migrate_legacy_progress(st, _legacy_source(doc)) if doc is not None else migrate_legacy_progress(st, None)
    return max(0, int(state.get("best_total_layer", 0) or 0))


def _legacy_source(doc: Any) -> Mapping | None:
    ext = doc.get("ext") if isinstance(doc, Mapping) else getattr(doc, "ext", None)
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    return legacy if isinstance(legacy, Mapping) else None


def _progress_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default


def migrate_legacy_progress(st: Mapping, legacy_source: Mapping | None,
                           *, local_best_pair: bool = False) -> dict:
    """Project original total-layer and per-tier progress into the local state."""
    state = copy.deepcopy(dict(st))
    legacy = legacy_source if isinstance(legacy_source, Mapping) else {}
    progress = legacy.get("无尽劫境进阶")
    progress = progress if isinstance(progress, Mapping) else {}
    highest = progress.get("highestLayers")
    highest = highest if isinstance(highest, Mapping) else {}
    raw_layers = state.get("best_layers")
    raw_layers = raw_layers if isinstance(raw_layers, Mapping) else {}
    existed_tier_records = bool(raw_layers)
    new_unlock = _progress_int(state.get("unlocked_tier"), 0)
    best_layers: dict[str, int] = {}
    for source in (raw_layers, highest):
        for key, raw in source.items():
            tier = _progress_int(key)
            layer = min(MAX_LAYERS, max(0, _progress_int(raw)))
            if 1 <= tier <= len(TIERS) and layer:
                best_layers[str(tier)] = max(best_layers.get(str(tier), 0), layer)
    local_clears = state.get("clears")
    local_clears = local_clears if isinstance(local_clears, (list, tuple, set)) else []
    clears = {_progress_int(tier) for tier in local_clears
              if 1 <= _progress_int(tier) <= len(TIERS)}
    for tier in clears:
        best_layers[str(tier)] = MAX_LAYERS
    old_best_tier = max(1, min(len(TIERS), _progress_int(state.get("best_tier"), 1)))
    old_best_layer = min(MAX_LAYERS, max(0, _progress_int(state.get("best_layer"))))
    if local_best_pair and not raw_layers and not state.get("best_total_layer") and old_best_layer:
        best_layers[str(old_best_tier)] = max(best_layers.get(str(old_best_tier), 0), old_best_layer)
    legacy_cleared = progress.get("clearedTiers")
    legacy_cleared = legacy_cleared if isinstance(legacy_cleared, (list, tuple, set)) else []
    clears.update(_progress_int(tier) for tier in legacy_cleared
                  if best_layers.get(str(_progress_int(tier)), 0) >= MAX_LAYERS)
    scalar = min(len(TIERS) * MAX_LAYERS, max(
        0, _progress_int(legacy.get("无尽劫境最高层")),
        _progress_int(state.get("best_total_layer")),
    ))
    if scalar:
        tier = (scalar - 1) // MAX_LAYERS + 1
        local = (scalar - 1) % MAX_LAYERS + 1
        best_layers[str(tier)] = max(best_layers.get(str(tier), 0), local)
        for prior in range(1, tier):
            best_layers[str(prior)] = MAX_LAYERS
            clears.add(prior)
        if local == MAX_LAYERS:
            clears.add(tier)
    for tier in range(1, len(TIERS) + 1):
        if best_layers.get(str(tier), 0) == MAX_LAYERS:
            clears.add(tier)
    state["best_layers"] = best_layers
    state["clears"] = sorted(clears)
    state["best_progress_migrated"] = True
    overall = max(((int(tier) - 1) * MAX_LAYERS + layer
                   for tier, layer in best_layers.items()), default=0)
    state["best_total_layer"] = overall
    state["best_tier"] = (overall - 1) // MAX_LAYERS + 1 if overall else 0
    state["best_layer"] = (overall - 1) % MAX_LAYERS + 1 if overall else 0
    source_unlock = max(_progress_int(progress.get("unlockedTier"), 1),
                        max(clears, default=0) + 1)
    if existed_tier_records:
        source_unlock = max(source_unlock, new_unlock)
    state["unlocked_tier"] = min(len(TIERS), max(1, source_unlock))
    selected = state.get("tier", 1)
    if not state.get("progress_source_imported"):
        selected = progress.get("selectedTier", selected)
    state["tier"] = min(state["unlocked_tier"], max(1, _progress_int(selected, 1)))
    state["progress_source_imported"] = True
    return normalize_legacy_titles({"ext": {"legacy_source": legacy}}, state)


def original_sweep_primary_realms(doc: Any) -> dict[str, int]:
    """Map native track levels to the four legacy fields consumed by sweep rewards."""
    ext = getattr(doc, "ext", {}) or {}
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    legacy = legacy if isinstance(legacy, Mapping) else {}
    from . import extra_cultivation
    fields = extra_cultivation.legacy_fields(doc)
    return {
        "level": max(0, int(legacy.get("level_id", int(getattr(doc, "realm_index", 0) or 0) + 1) or 0)),
        "physique": max(0, int(legacy.get("Physique_id", int(getattr(doc, "physique_index", 0) or 0) + 1) or 0)),
        "secret": max(0, int(legacy.get("mijinglevel_id") or fields["mijinglevel_id"] or 0)),
        # Native Xiangu begins at 2; the maintained original initializes this source field at 1.
        "ancient": max(0, int(legacy.get("xiangulevel_id") or max(1, fields["xiangulevel_id"] - 1) or 0)),
    }


def original_sweep_reward_fields(doc: Any, layer: int, roll_cultivation: float,
                                 roll_blood: float) -> dict[str, int]:
    """Source-equivalent per-layer reward before locally approved bonuses."""
    safe_layer = max(1, int(layer))
    stage_mult = 3 if safe_layer % 10 == 0 else 1.6 if safe_layer % 5 == 0 else 1
    realms = original_sweep_primary_realms(doc)

    def treasure(primary: int, roll: float) -> int:
        bounded = min(1.0, max(0.0, float(roll)))
        return int((2_000 + 10_000 * primary**2 * realms["secret"]
                    * realms["ancient"] * (2 + bounded)) * 10)

    return {
        "cultivation": treasure(realms["level"], roll_cultivation),
        "blood": treasure(realms["physique"], roll_blood),
        "stones": int(math.floor(30_000 * safe_layer * (1 + safe_layer * 0.03) * stage_mult + 0.5)) * 10_000,
        "source_stone": int(math.floor((1_200_000 + safe_layer * 80_000) * stage_mult / 2 + 0.5)),
        "tokens": int(math.floor((20 + safe_layer * 5) * stage_mult * 1.3 + 0.5)),
    }


def parse_sweep_count(message: str) -> int | None:
    """Parse both sweep aliases. None means malformed or outside 1..1000."""
    match = SWEEP_COMMAND_RE.fullmatch(str(message or "").strip())
    if not match:
        return None
    count = int(match.group(1) or 1)
    return count if 1 <= count <= SWEEP_MAX_COUNT else None


def can_sweep(doc: Any) -> bool:
    """Sweeping must not overlap the player's timed or instance action."""
    return str(getattr(doc, "state", "空闲") or "空闲") == "空闲"


def sweep_title_bonus(doc: Any, st: Mapping | None = None) -> float:
    current = st if isinstance(st, Mapping) else state_of(doc)
    equipped = title_of(current)
    if equipped:
        return max(0.0, float(equipped.get("marks", 0) or 0))
    legacy_name = current.get("legacy_endless_title")
    if legacy_name == "无尽劫境天尊" and "无尽劫境天尊" in set(current.get("legacy_titles") or []):
        return 0.25
    return max(0.0, float(state_of(doc).get("title_bonus_token", 0) or 0))


def sweep_rewards(doc: Any, highest_layer: int, rng: random.Random,
                  token_bonus: float = 0.0, source_bonus: float = 0.0) -> dict:
    """原版最高进度向前最多十层的单次奖励；批量次数由 sweep 逐次累加。"""
    end_layer = max(0, int(highest_layer or 0))
    start_layer = max(1, end_layer - SWEEP_MAX_LAYERS + 1)
    if not end_layer:
        return {"start_layer": 0, "end_layer": 0, "layers": 0,
                "cultivation": 0, "blood": 0, "stones": 0,
                "source_stone": 0, "tokens": 0}
    totals = {"cultivation": 0, "blood": 0, "stones": 0, "source_stone": 0, "tokens": 0}
    for layer in range(start_layer, end_layer + 1):
        base_reward = original_sweep_reward_fields(doc, layer, rng.random(), rng.random())
        totals["stones"] += base_reward["stones"]
        totals["source_stone"] += base_reward["source_stone"]
        totals["tokens"] += base_reward["tokens"]
        totals["cultivation"] += base_reward["cultivation"]
        totals["blood"] += base_reward["blood"]
    source_multiplier = max(0.0, 1.0 + float(source_bonus or 0))
    totals["source_stone"] = max(0, math.floor(totals["source_stone"] * source_multiplier))
    totals["tokens"] = math.floor(
        totals["tokens"] * (1.0 + max(0.0, float(token_bonus or 0)))
    )
    totals["tokens"] = int(totals["tokens"])
    return {"start_layer": start_layer, "end_layer": end_layer,
            "layers": end_layer - start_layer + 1, **totals}


def aggregate_sweep_rewards(doc: Any, highest_layer: int, count: int,
                             rng: random.Random, token_bonus: float = 0.0,
                             source_bonus: float = 0.0) -> dict:
    """Roll and aggregate every batch run; random cultivation/blood rewards are per run."""
    out = {"start_layer": max(1, int(highest_layer) - SWEEP_MAX_LAYERS + 1),
           "end_layer": int(highest_layer), "layers": min(int(highest_layer), SWEEP_MAX_LAYERS),
           "count": int(count), "cultivation": 0, "blood": 0,
           "stones": 0, "source_stone": 0, "tokens": 0}
    for _ in range(int(count)):
        one = sweep_rewards(doc, highest_layer, rng, token_bonus, source_bonus)
        for key in ("cultivation", "blood", "stones", "source_stone", "tokens"):
            out[key] += one[key]
    out["tokens"] = int(out["tokens"])
    out["tokens"] = int(out["tokens"])
    return out


# ---------------------------------------------------------------- 状态


def state_of(doc: Any) -> dict:
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        ext = doc if isinstance(doc, dict) else {}
    raw = ext.get("endless") if isinstance(ext.get("endless"), Mapping) else {}
    st = copy.deepcopy(dict(raw))
    old_python_state = bool(raw) and not any(key in raw for key in ("best_layers", "best_total_layer"))
    st.setdefault("active", False)
    st.setdefault("tier", 1)
    st.setdefault("layer", 0)
    st.setdefault("world", "perfect")
    st.setdefault("phase", "idle")     # idle / ready / choice / checkpoint
    st.setdefault("hp", 0)
    st.setdefault("hp_max", 0)
    st.setdefault("abilities", {})
    st.setdefault("boons", [])
    st.setdefault("choices", [])
    st.setdefault("checkpoint", [])
    st.setdefault("starmap", [])
    st.setdefault("pending_node", 0)
    st.setdefault("star_map", {})
    st.setdefault("star_selected_id", None)
    st.setdefault("marks", 0)
    st.setdefault("marks_total", 0)
    st.setdefault("marks_earned", 0)
    if not st["marks_earned"] and int(st.get("marks_total", 0) or 0) > 0:
        # 兼容 B8-1 老数据：历史道痕从钱包回填
        st["marks_earned"] = int(st.get("marks_total", 0) or 0)
    st.setdefault("title", "")
    st.setdefault("shop_day", "")
    st.setdefault("shop_counts", {})
    st.setdefault("merchant", [])
    st.setdefault("merchant_layer", 0)
    st.setdefault("weekend_week", "")
    st.setdefault("sweep_day", "")
    st.setdefault("rerolls", 0)
    st.setdefault("meta", {})
    st.setdefault("treasures", [])
    st.setdefault("best_tier", 0)
    st.setdefault("best_layer", 0)
    st.setdefault("best_layers", {})
    st.setdefault("clears", [])
    st.setdefault("best_progress_migrated", False)
    st.setdefault("revived", False)
    st.setdefault("kills", 0)
    st.setdefault("started_at", 0.0)
    st.setdefault("voucher", 0)
    st.setdefault("celestial", "")
    st.setdefault("log", [])
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    st = migrate_legacy_progress(st, legacy if isinstance(legacy, Mapping) else None,
                                 local_best_pair=old_python_state)
    return st


def save(doc: Any, st: dict) -> Any:
    d = doc.model_copy(deep=True) if hasattr(doc, "model_copy") else copy.deepcopy(doc)
    d.ext["endless"] = st
    return d


def unlocked_tier(st: Mapping) -> int:
    highest_clear = max((int(tier or 0) for tier in (st.get("clears") or [])), default=0)
    return min(len(TIERS), max(1, _progress_int(st.get("unlocked_tier"), 1), highest_clear + 1))


def set_tier(st: Mapping, tier: int) -> tuple[bool, str, dict]:
    st2 = copy.deepcopy(dict(st))
    if st2.get("active"):
        return False, "劫境之中无法调整难度，先「#无尽撤离」。", st2
    t = max(1, min(len(TIERS), int(tier or 1)))
    if t > unlocked_tier(st2):
        return False, (f"尚未解锁 {TIERS[t - 1]['code']}·{TIERS[t - 1]['name']}；"
                       f"通关上一档（第 {MAX_LAYERS} 层）后解锁。"), st2
    st2["tier"] = t
    st2["unlocked_tier"] = unlocked_tier(st2)
    return True, (f"难度已定为 {TIERS[t - 1]['code']}·{TIERS[t - 1]['name']}"
                  f"（敌方气血 ×{TIERS[t - 1]['hp']:.2f}、攻击 ×{TIERS[t - 1]['atk']:.2f}）"), st2


# ---------------------------------------------------------------- 属性与能力


def _fold_effect(eff: Mapping) -> dict:
    """拆分基础属性与原版回合触发效果。"""
    out = {"atk": 0.0, "def": 0.0, "hp": 0.0, "crit": 0.0, "regen": 0.0, "revive": 0.0}
    for key in ("attackPct", "defensePct", "hpPct", "critChance", "regenPct"):
        target = {"attackPct": "atk", "defensePct": "def", "hpPct": "hp",
                  "critChance": "crit", "regenPct": "regen"}[key]
        out[target] += float(eff.get(key, 0) or 0)
    out["revive"] = max(out["revive"], float(eff.get("revivePct", 0) or 0))
    for key in ("dodgeChance", "damageReduction", "reflectChance", "reflectPct",
                "extraActionChance", "summonPct", "executePct", "comboAttackPct",
                "takeDamageAttackPct", "onWinAttackPct", "victoryHealPct",
                "fireScalingPct", "teamShieldPct", "timeRewindChance",
                "timeRewindHealPct", "riderKickChance", "recoilReduction"):
        out[key] = float(eff.get(key, 0) or 0)
    return out


def _ghost_resonance(st: Mapping) -> dict | None:
    """原版鬼眼共鸣：需持有「鬼眼」，随鬼域层数与拼图组合升阶。"""
    abilities = st.get("abilities") or {}
    if int(abilities.get("neutral_ghost_eye", 0) or 0) <= 0:
        return None
    meta = st.get("meta") or {}
    domain = max(5, int(meta.get("ghostDomainLevel", 5) or 5))
    equipped = set(str(p) for p in (meta.get("equippedPuzzles") or []))
    all_five = {"ghost_shadow", "ghost_hand", "ghost_cleaver", "music_box", "wish_ghost"}
    if all_five <= equipped:
        if domain >= 9:
            return {"tier": 5, "name": "九层鬼域·必杀愿", "attrPct": 0.45, "mult": 3.2}
        if domain >= 8:
            return {"tier": 4, "name": "八层鬼域·规则愿", "attrPct": 0.45, "mult": 2.8}
        if domain >= 7:
            return {"tier": 3, "name": "七层鬼域·重启肢解", "attrPct": 0.45, "mult": 2.4}
    if domain >= 6 and {"ghost_shadow", "ghost_hand", "ghost_cleaver"} <= equipped:
        return {"tier": 2, "name": "六层鬼域·肢解共鸣", "attrPct": 0.25, "mult": 1.8}
    if "ghost_shadow" in equipped:
        return {"tier": 1, "name": "鬼眼·鬼影羁绊", "attrPct": 0.15, "mult": 1.35}
    return None


def run_stats(st: Mapping, base: Mapping, content: Mapping, celestial: Mapping | None = None) -> dict:
    """能力与神器加成后的本局三维。"""
    ab_idx = index(content)["abilities"]
    boon_idx = index(content)["boons"]
    mul = float((celestial or {}).get("ability", 1) or 1)
    atk = 1.0
    df = 1.0
    hp = 1.0
    crit = float(base.get("bao", 0) or 0)
    regen = 0.0
    revive = 0.0
    procs = {key: 0.0 for key in ("dodgeChance", "damageReduction", "reflectChance", "reflectPct",
                                  "extraActionChance", "summonPct", "executePct", "comboAttackPct",
                                  "takeDamageAttackPct", "onWinAttackPct", "victoryHealPct",
                                  "fireScalingPct", "teamShieldPct", "timeRewindChance",
                                  "timeRewindHealPct", "riderKickChance", "recoilReduction")}
    tag_counts: dict[str, int] = {}
    cel_tag = str((celestial or {}).get("abilityTag") or "")
    for aid, lv in (st.get("abilities") or {}).items():
        ab = ab_idx.get(aid)
        if not ab:
            continue
        for tag in (ab.get("tags") or []):
            tag_counts[str(tag)] = tag_counts.get(str(tag), 0) + max(1, int(lv or 1))
        fold = _fold_effect(ab.get("effect") or {})
        lv = max(1, int(lv or 1))
        # 原版天象只放大/削弱带有当日标签的能力
        ab_mul = mul if (mul != 1.0 and cel_tag and cel_tag in (ab.get("tags") or [])) else 1.0
        atk += fold["atk"] * lv * ab_mul
        df += fold["def"] * lv * ab_mul
        hp += fold["hp"] * lv * ab_mul
        crit += fold["crit"] * lv * ab_mul
        regen += fold["regen"] * lv * ab_mul
        revive = max(revive, fold["revive"])
        for key in procs:
            procs[key] += fold[key] * lv * ab_mul
    for bid in st.get("boons") or []:
        boon = boon_idx.get(bid)
        if not boon:
            continue
        fold = _fold_effect(boon.get("effect") or {})
        atk += fold["atk"]
        df += fold["def"]
        hp += fold["hp"]
        crit += fold["crit"]
        regen += fold["regen"]
        revive = max(revive, fold["revive"])
        for key in procs:
            procs[key] += fold[key]
    title = title_of(st)
    if title:
        atk += float(title.get("atk", 0) or 0)
        df += float(title.get("def", 0) or 0)
        hp += float(title.get("hp", 0) or 0)
    meta = st.get("meta") or {}
    if meta:
        atk += float(meta.get("atk", 1) or 1) - 1
        df += float(meta.get("def", 1) or 1) - 1
        hp += float(meta.get("hp", 1) or 1) - 1
        crit += float(meta.get("crit", 0) or 0)
        regen += float(meta.get("regen", 0) or 0)
        for key in procs:
            procs[key] += float((meta.get("procs") or {}).get(key, 0) or 0)
    # 原版厉鬼拼图增益只在持有「鬼眼」时生效
    if int((st.get("abilities") or {}).get("neutral_ghost_eye", 0) or 0) > 0:
        puzzle = st.get("puzzle_effects") or {}
        atk += float(puzzle.get("atk", 0) or 0)
        df += float(puzzle.get("def", 0) or 0)
        hp += float(puzzle.get("hp", 0) or 0)
        regen += float(puzzle.get("regen", 0) or 0)
        for key, value in (puzzle.get("procs") or {}).items():
            if key in procs:
                procs[key] += float(value or 0)
        resonance = _ghost_resonance(st)
        if resonance:
            atk += resonance["attrPct"]
            df += resonance["attrPct"]
            hp += resonance["attrPct"]
    tr = treasure_effects(st)
    atk += tr["atk"]
    df += tr["def"]
    hp += tr["hp"]
    crit += tr["crit"]
    regen += tr["regen"]
    revive = max(revive, tr["revive"])
    for key in procs:
        procs[key] += float(tr.get(key, 0) or 0)
    atk += max(0.0, float(st.get("growthAttackPct", 0) or 0))
    atk += max(0.0, procs["fireScalingPct"]) * tag_counts.get("火焰", 0)
    if tag_counts.get("火焰", 0) >= 3:
        atk += 0.08
    if tag_counts.get("速度", 0) >= 3:
        procs["dodgeChance"] += 0.04
    if tag_counts.get("生存", 0) >= 3:
        hp += 0.08
    if tag_counts.get("召唤", 0) >= 3:
        procs["summonPct"] += 0.08
    return {
        "atk": max(1, int(float(base.get("atk", 1) or 1) * atk)),
        "def": max(0, int(float(base.get("def", 0) or 0) * df)),
        "hp": max(1, int(float(base.get("hp", 1) or 1) * hp)),
        "bao": min(1.0, round(crit, 4)),
        "regen": round(regen, 4),
        "revive": round(revive, 4),
        "dodgeChance": min(0.45, max(0.0, procs["dodgeChance"])),
        "damageReduction": min(0.65, max(0.0, procs["damageReduction"])),
        "reflectChance": min(0.45, max(0.0, procs["reflectChance"])),
        "reflectPct": min(1.0, max(0.0, procs["reflectPct"])),
        "extraActionChance": min(0.55, max(0.0, procs["extraActionChance"])),
        "summonPct": max(0.0, procs["summonPct"]),
        "executePct": max(0.0, procs["executePct"]),
        "comboAttackPct": max(0.0, procs["comboAttackPct"]),
        "takeDamageAttackPct": max(0.0, procs["takeDamageAttackPct"]),
        "onWinAttackPct": max(0.0, procs["onWinAttackPct"]),
        "victoryHealPct": max(0.0, procs["victoryHealPct"]),
        "fireScalingPct": max(0.0, procs["fireScalingPct"]),
        "teamShieldPct": max(0.0, procs["teamShieldPct"]),
        "timeRewindChance": min(0.75, max(0.0, procs["timeRewindChance"])),
        "timeRewindHealPct": min(0.75, max(0.0, procs["timeRewindHealPct"])),
        "riderKickChance": min(0.6, max(0.0, procs["riderKickChance"])),
        "recoilReduction": min(0.9, max(0.0, procs["recoilReduction"])),
        "atk_mult": round(atk, 3), "def_mult": round(df, 3), "hp_mult": round(hp, 3),
    }


def endless_procs(st: Mapping, content: Mapping,
                  celestial: Mapping | None = None) -> list[dict]:
    """原版 abilityProcs：能力/遗珍的周期性追击（每 N 回合），含鬼眼共鸣与鬼柴刀。"""
    idx = index(content)
    ab_idx = idx["abilities"]
    boon_idx = idx["boons"]
    cel_tag = str((celestial or {}).get("abilityTag") or "")
    cel_mul = float((celestial or {}).get("ability", 1) or 1)
    resonance = _ghost_resonance(st)
    procs: list[dict] = []
    for aid, lv in (st.get("abilities") or {}).items():
        ab = ab_idx.get(aid)
        proc = (ab or {}).get("proc")
        if not ab or not proc:
            continue
        item = copy.deepcopy(proc)
        item["level"] = max(1, int(lv or 1))
        item["source"] = ab.get("name") or aid
        item["abilityId"] = aid
        if cel_tag and cel_tag in (ab.get("tags") or []):
            item["damagePct"] = float(item.get("damagePct", 0) or 0) * cel_mul
        if aid == "neutral_ghost_eye" and resonance:
            item["damagePct"] = float(item.get("damagePct", 0) or 0) * float(resonance["mult"])
        procs.append(item)
    for bid in st.get("boons") or []:
        boon = boon_idx.get(bid)
        proc = (boon or {}).get("proc")
        if not boon or not proc:
            continue
        item = copy.deepcopy(proc)
        item["level"] = 1
        item["source"] = boon.get("name") or bid
        item["abilityId"] = bid
        procs.append(item)
    meta = st.get("meta") or {}
    equipped = set(str(p) for p in (meta.get("equippedPuzzles") or []))
    if int((st.get("abilities") or {}).get("neutral_ghost_eye", 0) or 0) > 0 \
            and "ghost_cleaver" in equipped:
        procs.append({
            "everyRounds": 4, "damagePct": 0.82, "level": 1,
            "source": "鬼柴刀", "abilityId": "meta_ghost_cleaver",
            "label": "鬼柴刀·媒介斩击", "verb": "循着脚印斩下",
            "narration": "{member}借鬼眼锁定媒介，锈迹斑斑的柴刀隔着鬼域斩向{enemy}",
        })
    return procs


def sync_hp(st: dict, stats: Mapping) -> dict:
    """能力提升血量上限时，补足新增部分。"""
    new_max = int(stats.get("hp", 1) or 1)
    old_max = int(st.get("hp_max", 0) or 0)
    if new_max > old_max:
        st["hp"] = int(st.get("hp", 0) or 0) + (new_max - old_max)
    st["hp_max"] = new_max
    st["hp"] = max(0, min(int(st.get("hp", 0) or 0), new_max))
    return st


# ---------------------------------------------------------------- 开局


def check_entry(doc: Any) -> tuple[bool, str]:
    if int(getattr(doc, "realm_index", 0) or 0) + 1 < ENTRY_REALM:
        return False, f"无尽劫境需第 {ENTRY_REALM} 境方可入内。"
    return True, ""


def start_run(st: Mapping, doc: Any, base: Mapping, content: Mapping,
              world_id: str = "", now: float = 0.0) -> tuple[bool, str, dict]:
    st2 = copy.deepcopy(dict(st))
    if st2.get("active"):
        return False, "你已在一场劫境之中（#无尽构筑 / #无尽撤离）。", st2
    ok, msg = check_entry(doc)
    if not ok:
        return False, msg, st2
    worlds = content.get("worlds") or []
    if not worlds:
        return False, "劫境世界数据缺失。", st2
    pick = None
    if world_id:
        for w in worlds:
            if w.get("name") == world_id or w.get("id") == world_id:
                pick = w
                break
        if not pick:
            return False, f"没有「{world_id}」这个劫境世界。", st2
    else:
        pick = worlds[0]
    tier = min(unlocked_tier(st2), max(1, int(st2.get("tier", 1) or 1)))
    stats = run_stats(st2, base, content, celestial_of(now))
    # 他化自在体验卡（endlessRealm.js:346-350）：本趟开场自带 1 级他化自在法。
    opening_abilities = ({"perfect_free_transformation": 1}
                         if int(st2.get("voucher", 0) or 0) > 0 else {})
    st2.update({
        "active": True, "layer": 0, "world": pick["id"], "phase": "ready",
        "hp": int(base.get("hp", 1) or 1), "hp_max": int(base.get("hp", 1) or 1),
        "abilities": opening_abilities, "boons": [], "choices": [], "checkpoint": [],
        "marks": 0, "revived": False, "kills": 0, "started_at": float(now),
        "voucher": 0,
        "memory_entry_recorded": False,
        "growthAttackPct": 0.0,
        "double_choice_cycles": [], "double_choice_pending": False,
        "star_map": {}, "star_selected_id": None,
        "celestial": celestial_of(now)["id"], "pending_node": 0, "log": [],
        "tier": tier,
        "run_id": f"{getattr(doc, 'uid', '')}:{float(now)}:{tier}:{pick['id']}",
    })
    meta_now = meta_state_of(doc)
    meta_eff = meta_effects(meta_now, include_puzzles=False)
    st2["meta"] = meta_eff
    st2["puzzle_effects"] = meta_puzzle_effects(meta_now)
    st2["rerolls"] = int(meta_eff.get("reroll", 0) or 0)
    st2["treasures"] = equipped_treasures(treasury_of(doc))
    st2["starmap"] = make_starmap(st2, content, random.Random(f"{pick['id']}:{now}"))
    return True, (
        f"【无尽劫境·{pick['name']}】{pick.get('rule', '')}\n"
        f"难度 {TIERS[tier - 1]['code']}·{TIERS[tier - 1]['name']}｜共 {MAX_LAYERS} 层\n"
        f"本局气血 {_format_game_number(st2['hp_max'])}（独立投影之身，不影响本尊气血）\n"
        f"先看「#劫途星图」定途，再「#无尽下一关」。"
    ), st2


# ---------------------------------------------------------------- 星图


def _enemy_pool(world: Mapping, kind: str) -> list[dict]:
    key = {"battle": "normal", "elite": "elite", "boss": "boss"}.get(kind, "normal")
    return list(world.get(key) or []) or [{"name": "劫境游魂", "trait": ""}]


STAR_MAP_VERSION = 3
ROW_COUNTS = [2, 3, 3, 3, 3, 3, 3, 3, 2, 1]
STABLE_TYPES = ["conquest", "conquest", "relic", "rift", "merchant", "champion"]
RESONANT_TYPES = ["relic", "rift", "mirror", "merchant", "champion", "conquest"]
DANGER_TYPES = ["prodigy", "tide", "altar", "mirror", "nameless"]
NINTH_LAYER_TYPES = ["prodigy", "tide", "mirror", "nameless"]

STAR_CALAMITIES = [
    {"id": "empty_way", "name": "空劫迷途",
     "description": "因果被彻底掏空，本层胜利后不会显化能力选项。",
     "skipAbilityReward": True},
    {"id": "trace_leech", "name": "蚀痕寄生",
     "description": "食道虫伏在战利品中，本层劫境道痕产出降低55%。",
     "tokenMultiplier": 0.45},
    {"id": "law_burial", "name": "万法葬坑",
     "description": "最强的一部分构筑被葬法雾压制，本场随机封禁能力。",
     "sealedAbilityCount": 1},
    {"id": "blood_toll", "name": "命血路税",
     "description": "道路索取命血，全队入场额外损失18%最大生命。",
     "entryHpCostPct": 0.18},
]

NAMELESS_CALAMITIES = [
    {"id": "starving_stars", "name": "不可名状·饥饿群星",
     "description": "群星睁开并吞食现实，敌方生命提高35%、攻击提高22%，总奖励提高30%。",
     "enemyHpMultiplier": 1.35, "enemyAttackMultiplier": 1.22, "rewardMultiplier": 1.3},
    {"id": "forgotten_name", "name": "不可名状·失名之雾",
     "description": "所有称谓都在雾中腐烂，本场随机封禁两项能力，总奖励提高40%。",
     "sealedAbilityCount": 2, "rewardMultiplier": 1.4},
    {"id": "backward_gaze", "name": "不可名状·逆视之瞳",
     "description": "某种目光从未来向此刻凝视，全队献祭22%最大生命，敌方攻击提高35%，总奖励提高45%。",
     "entryHpCostPct": 0.22, "enemyAttackMultiplier": 1.35, "rewardMultiplier": 1.45},
]

STAR_GAMBITS = [
    {"id": "steady", "name": "守成之契",
     "description": "不向劫境追加筹码，本层规则保持原状。"},
    {"id": "greed", "name": "逐利之契",
     "description": "敌方全属性提高15%，本层总奖励提高25%。",
     "enemyHpMultiplier": 1.15, "enemyAttackMultiplier": 1.15,
     "enemyDefenseMultiplier": 1.15, "rewardMultiplier": 1.25},
    {"id": "blood", "name": "血筹之契",
     "description": "全队入场献祭8%最大生命，本层总奖励提高40%。",
     "entryHpCostPct": 0.08, "rewardMultiplier": 1.4},
    {"id": "shelter", "name": "避劫之契",
     "description": "敌方生命与攻击降低10%，但本层道痕产出降低25%。",
     "enemyHpMultiplier": 0.9, "enemyAttackMultiplier": 0.9, "tokenMultiplier": 0.75},
]

STAR_MERCHANT_GOODS = [
    {"id": "treasure_temper", "name": "天宝锻星砂", "basePrice": 120,
     "description": "使一件本局装配至宝提升1级，最高Lv.10。"},
    {"id": "ability_crystal", "name": "道法升华晶", "basePrice": 90,
     "description": "随机使一项未满级能力提升1级。"},
    {"id": "triple_clone", "name": "三身映照符", "basePrice": 80,
     "description": "强化他化自在法，使残缺映照开场由1尊变为3尊。"},
    {"id": "skill_replay", "name": "回响沙漏", "basePrice": 75,
     "description": "能力追击有25%概率完整重放，最多叠加至50%。"},
    {"id": "healing_elixir", "name": "涅槃仙露", "basePrice": 45,
     "description": "立即恢复50%最大生命。"},
    {"id": "attack_elixir", "name": "破境战血", "basePrice": 65,
     "description": "本局基础攻击永久提高18%。"},
]

STAR_ASSISTS = [
    {"id": "shi_hao", "name": "荒天帝投影", "skill": "他化自在·独断万古",
     "rounds": 3, "damagePct": 1.05},
    {"id": "great_sage", "name": "齐天大圣投影", "skill": "如意金箍·大闹天宫",
     "rounds": 4, "damagePct": 0.78},
    {"id": "doctor_strange", "name": "奇异博士", "skill": "镜像维度·时间回环",
     "rounds": 3, "damagePct": 0.9},
    {"id": "frieren", "name": "芙莉莲", "skill": "弑魔魔法·解析齐射",
     "rounds": 4, "damagePct": 0.72},
    {"id": "superman", "name": "超人投影", "skill": "黄太阳·热视线",
     "rounds": 3, "damagePct": 0.96},
    {"id": "saitama", "name": "埼玉投影", "skill": "认真一拳·余波",
     "rounds": 2, "damagePct": 1.35},
]

STAR_NODE_TYPES = {
    "conquest": {
        "name": "征伐劫星", "shortName": "征伐", "symbol": "战", "kind": "stable",
        "risk": "寻常", "stage": "normal", "rewardMultiplier": 1.0,
        "enemyHpMultiplier": 1.0, "enemyAttackMultiplier": 1.0,
        "enemyDefenseMultiplier": 1.0,
        "description": "正面击溃当地怪潮，风险与收获最为稳定。",
        "rewardText": "基础战利品", "seal": None},
    "prodigy": {
        "name": "天骄截杀", "shortName": "天骄", "symbol": "骄", "kind": "danger",
        "risk": "凶险", "stage": "elite", "rewardMultiplier": 1.5,
        "enemyHpMultiplier": 1.18, "enemyAttackMultiplier": 1.14,
        "enemyDefenseMultiplier": 1.1,
        "description": "截杀携带强化机制的异界天骄，争夺其大道根基。",
        "rewardText": "奖励×1.50，高阶能力倾向", "seal": "slaughter"},
    "tide": {
        "name": "诸天潮汐", "shortName": "潮汐", "symbol": "潮", "kind": "danger",
        "risk": "大凶", "stage": "normal", "rewardMultiplier": 1.8,
        "enemyHpMultiplier": 1.12, "enemyAttackMultiplier": 1.1,
        "enemyDefenseMultiplier": 1.04, "monsterCountBonus": 2,
        "description": "数轮怪潮叠成一体，中途无法脱离战场。",
        "rewardText": "奖励×1.80，怪潮额外增加2只", "seal": "slaughter"},
    "relic": {
        "name": "诸天遗府", "shortName": "遗府", "symbol": "遗", "kind": "resonant",
        "risk": "凶险", "stage": "elite", "rewardMultiplier": 1.35,
        "enemyHpMultiplier": 1.1, "enemyAttackMultiplier": 1.06,
        "enemyDefenseMultiplier": 1.08, "victoryEffect": "relic",
        "description": "古老传承仍有守护者盘踞，破阵后可参悟遗留道痕。",
        "rewardText": "奖励×1.35，随机强化一项能力", "seal": "cause"},
    "altar": {
        "name": "逆命祭坛", "shortName": "祭坛", "symbol": "祭", "kind": "danger",
        "risk": "大凶", "stage": "normal", "rewardMultiplier": 1.65,
        "enemyHpMultiplier": 1.2, "enemyAttackMultiplier": 1.17,
        "enemyDefenseMultiplier": 1.08, "entryHpCostPct": 0.1,
        "description": "以全队当前生命献祭逆命，换取更丰厚的劫境回响。",
        "rewardText": "入场损失10%最大生命，奖励×1.65", "seal": "defiance"},
    "mirror": {
        "name": "镜世残响", "shortName": "镜世", "symbol": "镜", "kind": "resonant",
        "risk": "大凶", "stage": "elite", "rewardMultiplier": 1.6,
        "enemyHpMultiplier": 1.24, "enemyAttackMultiplier": 1.18,
        "enemyDefenseMultiplier": 1.12, "victoryEffect": "mirror",
        "description": "队伍的强大构筑化为敌影，胜者可吞噬另一种可能。",
        "rewardText": "奖励×1.60，构筑成长与能力强化", "seal": "cause"},
    "rift": {
        "name": "破界裂隙", "shortName": "裂隙", "symbol": "界", "kind": "resonant",
        "risk": "凶险", "stage": "normal", "rewardMultiplier": 1.3,
        "enemyHpMultiplier": 1.16, "enemyAttackMultiplier": 1.1,
        "enemyDefenseMultiplier": 1.06,
        "description": "强行横渡世界壁垒，后续能力将受到该位面牵引。",
        "rewardText": "奖励×1.30，改变能力来源位面", "seal": "boundary"},
    "merchant": {
        "name": "界海商队", "shortName": "商队", "symbol": "商", "kind": "event",
        "risk": "机缘", "stage": "normal", "rewardMultiplier": 0.85,
        "enemyHpMultiplier": 0.82, "enemyAttackMultiplier": 0.82,
        "enemyDefenseMultiplier": 0.88,
        "description": "万界行商在战场边缘开出一次性货架；全队共享道痕，也共享每件孤品的归属。",
        "rewardText": "可用未封存道痕购买局内遗物与消耗品", "seal": None},
    "champion": {
        "name": "异界强援", "shortName": "强援", "symbol": "援", "kind": "event",
        "risk": "机缘", "stage": "normal", "rewardMultiplier": 0.95,
        "enemyHpMultiplier": 1.08, "enemyAttackMultiplier": 1.04,
        "enemyDefenseMultiplier": 1.0,
        "description": "一位异界强者响应因果，在战斗最初数回合协同出手。",
        "rewardText": "随机强者助战2至4回合", "seal": None},
    "nameless": {
        "name": "不可名状灾厄", "shortName": "灾厄", "symbol": "祸", "kind": "danger",
        "risk": "不可测", "stage": "elite", "rewardMultiplier": 1.75,
        "enemyHpMultiplier": 1.22, "enemyAttackMultiplier": 1.2,
        "enemyDefenseMultiplier": 1.12,
        "description": "情报只能确认那里存在“某物”；定途后，它才会从三种禁忌规则中显露真容。",
        "rewardText": "灾厄锁定后显形，高风险并追加高额奖励", "seal": "defiance"},
    "heaven_gate": {
        "name": "十方天关", "shortName": "天关", "symbol": "劫", "kind": "boss",
        "risk": "十死无生", "stage": "boss", "rewardMultiplier": 1.0,
        "enemyHpMultiplier": 1.0, "enemyAttackMultiplier": 1.0,
        "enemyDefenseMultiplier": 1.0,
        "description": "一轮劫环的所有因果在此汇聚，诸天Boss联军镇守前路。",
        "rewardText": "封存本轮所得，开启劫后问道", "seal": None},
}

STAR_SKIES = [
    {"id": "red_moon", "name": "赤月凌空", "omen": "杀机浸染诸界，敌人攻势更烈。",
     "enemyHpMultiplier": 1.0, "enemyAttackMultiplier": 1.12,
     "enemyDefenseMultiplier": 1.0, "rewardMultiplier": 1.15},
    {"id": "world_collapse", "name": "诸界坍缩", "omen": "世界壁垒崩落，异界生灵更为强韧。",
     "enemyHpMultiplier": 1.15, "enemyAttackMultiplier": 1.04,
     "enemyDefenseMultiplier": 1.0, "rewardMultiplier": 1.18},
    {"id": "all_laws", "name": "万法归流", "omen": "大道彼此纠缠，守关者更难被撼动。",
     "enemyHpMultiplier": 1.06, "enemyAttackMultiplier": 1.0,
     "enemyDefenseMultiplier": 1.14, "rewardMultiplier": 1.16},
    {"id": "reversed_cause", "name": "因果倒悬", "omen": "代价与收获一同膨胀，前路难以测算。",
     "enemyHpMultiplier": 1.1, "enemyAttackMultiplier": 1.09,
     "enemyDefenseMultiplier": 1.05, "rewardMultiplier": 1.25},
    {"id": "emperor_fall", "name": "帝落时代", "omen": "帝影横空，天关威压提前笼罩每一条道路。",
     "enemyHpMultiplier": 1.12, "enemyAttackMultiplier": 1.08,
     "enemyDefenseMultiplier": 1.08, "rewardMultiplier": 1.22},
]


def star_cycle(layer: int) -> int:
    return max(1, (max(1, int(layer)) - 1) // 10 + 1)


def _star_hash(text: str) -> int:
    h = 2166136261
    for ch in str(text or ""):
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def _node_type_for(rng: random.Random, row_offset: int, slot: int,
                   used: set[str]) -> str:
    if row_offset == 10:
        return "heaven_gate"
    if slot == 0 and row_offset == 1:
        return "conquest"
    if row_offset == 9:
        pool = NINTH_LAYER_TYPES
    elif slot == 0:
        pool = STABLE_TYPES
    elif slot == 1:
        pool = RESONANT_TYPES
    else:
        pool = DANGER_TYPES
    available = [t for t in pool if t not in used
                 and not (t == "merchant" and row_offset <= 2)]
    return rng.choice(available or pool)


def _merchant_for(rng: random.Random, cycle: int) -> dict:
    stock = list(STAR_MERCHANT_GOODS)
    rng.shuffle(stock)
    price_mult = 1 + max(0, int(cycle) - 1) * 0.08
    return {
        "name": rng.choice(["万宝楼·界海分号", "康斯坦丁的神秘摊位", "时空管理局流动仓"]),
        "currency": "未封存劫境道痕",
        "stock": [{**g, "price": max(1, round(g["basePrice"] * price_mult)),
                   "boughtBy": None} for g in stock[:4]],
    }


def _event_for(rng: random.Random, type_id: str, cycle: int) -> dict:
    if type_id == "merchant":
        return {"merchant": _merchant_for(rng, cycle)}
    if type_id == "champion":
        return {"assist": copy.deepcopy(rng.choice(STAR_ASSISTS))}
    return {}


def _connect_rows(rows: list[dict], rng: random.Random) -> None:
    for row_index in range(len(rows) - 1):
        current = rows[row_index]["nodes"]
        nxt = rows[row_index + 1]["nodes"]
        for index, node in enumerate(current):
            center = 0 if len(current) == 1 else round(
                index * (len(nxt) - 1) / (len(current) - 1))
            linked = {center}
            if len(nxt) > 1:
                for direction in ((-1, 1) if rng.random() < 0.5 else (1, -1)):
                    target = center + direction
                    if 0 <= target < len(nxt):
                        linked.add(target)
                        break
            node["nextNodeIds"] = [nxt[slot]["id"] for slot in linked]
        for target in nxt:
            if any(target["id"] in node["nextNodeIds"] for node in current):
                continue
            nearest = min(current, key=lambda n: abs(n["slot"] - target["slot"]))
            nearest["nextNodeIds"].append(target["id"])


def _generate_star_map(st: Mapping, content: Mapping, cycle: int,
                       rng: random.Random) -> dict:
    start_layer = (cycle - 1) * 10 + 1
    worlds = content.get("worlds") or []
    world_ids = [str(w.get("id")) for w in worlds if w.get("id")] or [str(st.get("world") or "perfect")]
    primary = world_ids[(cycle - 1) % len(world_ids)]
    world_names = {str(w.get("id")): str(w.get("name") or w.get("id")) for w in worlds}
    sky = copy.deepcopy(rng.choice(STAR_SKIES))
    rows: list[dict] = []
    for row_index, count in enumerate(ROW_COUNTS):
        offset = row_index + 1
        layer = start_layer + row_index
        used: set[str] = set()
        nodes = []
        for slot in range(count):
            type_id = _node_type_for(rng, offset, slot, used)
            used.add(type_id)
            spec = STAR_NODE_TYPES[type_id]
            if type_id in ("heaven_gate",) or slot == 0:
                world_id = primary
            elif type_id == "rift":
                others = [w for w in world_ids if w != primary]
                world_id = rng.choice(others or world_ids)
            else:
                world_id = rng.choice(world_ids)
            gambit = None if type_id == "heaven_gate" else copy.deepcopy(rng.choice(STAR_GAMBITS))
            node = {
                "id": f"c{cycle}-l{layer}-n{slot + 1}",
                "layer": layer, "slot": slot + 1, "typeId": type_id,
                "type": spec["stage"] if spec["stage"] != "normal" else "battle",
                "worldId": world_id,
                "worldName": world_names.get(world_id, world_id),
                "name": f"{world_names.get(world_id, world_id)}·{spec['name']}",
                "shortName": spec["shortName"], "symbol": spec["symbol"],
                "kind": spec["kind"], "risk": spec["risk"], "stage": spec["stage"],
                "description": spec["description"], "rewardText": spec["rewardText"],
                "gambit": gambit, "status": "future",
            }
            node.update(_event_for(rng, type_id, cycle))
            nodes.append(node)
        rows.append({"layer": layer, "offset": offset, "nodes": nodes})
    _connect_rows(rows, rng)
    return {
        "version": STAR_MAP_VERSION, "cycle": cycle, "startLayer": start_layer,
        "primaryWorldId": primary, "sky": sky, "rows": rows,
        "selectedNodeId": None, "suggestions": {}, "lastClearedWorldId": None,
        "consecutiveWorldId": None, "consecutiveWorldCount": 0,
        "seals": {"slaughter": 0, "cause": 0, "boundary": 0, "defiance": 0},
    }


def _calamity_for(st: Mapping, node: Mapping) -> dict | None:
    if node.get("typeId") == "nameless":
        rng = random.Random(f"{st.get('run_id', '')}:{_star_hash(node.get('id'))}:nameless")
        event = copy.deepcopy(rng.choice(NAMELESS_CALAMITIES))
        event["chance"] = 1
        return event
    layer = int(node.get("layer", 0) or 0)
    if node.get("stage") == "boss" or layer <= 10 or node.get("kind") == "event":
        return None
    danger_bonus = 0.1 if node.get("kind") == "danger" else 0.04 if node.get("kind") == "resonant" else 0
    delta = float((node.get("decision") or {}).get("calamityChanceDelta", 0) or 0)
    chance = min(0.82, max(0.0, (layer - 10) * 0.012 + danger_bonus + delta))
    rng = random.Random(f"{st.get('run_id', '')}:{_star_hash(node.get('id'))}:calamity")
    if rng.random() >= chance:
        return None
    event = copy.deepcopy(rng.choice(STAR_CALAMITIES))
    if event["id"] == "law_burial" and layer >= 60:
        event["sealedAbilityCount"] = 2
    event["chance"] = chance
    return event


def _decision_for(node: Mapping) -> dict:
    return {"id": "uncharted", "name": "独断未知",
            "description": "没有形成有效多数意见，因果按原始权重结算。",
            "calamityChanceDelta": 0, "rewardMultiplier": 1,
            "selectedVotes": 0, "highestVotes": 0}


def star_encounter(st: Mapping, node: Mapping) -> dict:
    spec = STAR_NODE_TYPES.get(str(node.get("typeId") or ""), STAR_NODE_TYPES["conquest"])
    sm = st.get("star_map") or {}
    sky = sm.get("sky") or {}
    calamity = node.get("calamity") or {}
    gambit = node.get("gambit") or {}
    decision = node.get("decision") or {}
    seal_total = sum(int(v or 0) for v in (sm.get("seals") or {}).values())
    boss_seal = (1 + min(0.5, seal_total * 0.04)
                 if node.get("typeId") == "heaven_gate" else 1.0)

    def num(src, key, default=1.0):
        return float(src.get(key, default) or default)

    return {
        "monsterCountBonus": int(spec.get("monsterCountBonus", 0) or 0),
        "entryHpCostPct": (float(spec.get("entryHpCostPct", 0) or 0)
                           + float(calamity.get("entryHpCostPct", 0) or 0)
                           + float(gambit.get("entryHpCostPct", 0) or 0)),
        "tokenMultiplier": num(calamity, "tokenMultiplier") * num(gambit, "tokenMultiplier"),
        "skipAbilityReward": bool(calamity.get("skipAbilityReward")),
        "sealedAbilityCount": int(calamity.get("sealedAbilityCount", 0) or 0),
        "enemyHpMultiplier": (num(spec, "enemyHpMultiplier") * num(sky, "enemyHpMultiplier")
                              * num(calamity, "enemyHpMultiplier")
                              * num(gambit, "enemyHpMultiplier") * boss_seal),
        "enemyAttackMultiplier": (num(spec, "enemyAttackMultiplier")
                                  * num(sky, "enemyAttackMultiplier")
                                  * num(calamity, "enemyAttackMultiplier")
                                  * num(gambit, "enemyAttackMultiplier") * boss_seal),
        "enemyDefenseMultiplier": (num(spec, "enemyDefenseMultiplier")
                                   * num(sky, "enemyDefenseMultiplier")
                                   * num(calamity, "enemyDefenseMultiplier")
                                   * num(gambit, "enemyDefenseMultiplier")),
        "rewardMultiplier": (num(spec, "rewardMultiplier") * num(sky, "rewardMultiplier")
                             * num(calamity, "rewardMultiplier")
                             * num(gambit, "rewardMultiplier")
                             * num(decision, "rewardMultiplier") * boss_seal),
        "victoryEffect": spec.get("victoryEffect"),
        "skyName": str(sky.get("name") or "无名劫象"),
    }


def make_starmap(st: Mapping, content: Mapping, rng: random.Random) -> list[dict]:
    layer = int(st.get("layer", 0) or 0) + 1
    cycle = star_cycle(layer)
    sm = st.get("star_map")
    if (not isinstance(sm, Mapping) or int(sm.get("cycle", 0) or 0) != cycle
            or int(sm.get("version", 0) or 0) != STAR_MAP_VERSION):
        sm = _generate_star_map(st, content, cycle, rng)
        st["star_map"] = sm
        st["star_selected_id"] = None
    row = next((r for r in sm["rows"] if int(r.get("layer", 0)) == layer), None)
    if not row:
        sm = _generate_star_map(st, content, cycle, rng)
        st["star_map"] = sm
        row = next(r for r in sm["rows"] if int(r.get("layer", 0)) == layer)
    options = [copy.deepcopy(n) for n in row["nodes"] if n.get("status") != "blocked"]
    st["starmap"] = options
    if int(st.get("pending_node", 0) or 0) > len(options):
        st["pending_node"] = 0
    return options


def map_text(st: Mapping) -> str:
    nodes = st.get("starmap") or []
    layer = int(st.get("layer", 0) or 0) + 1
    sm = st.get("star_map") or {}
    sky = sm.get("sky") or {}
    seals = sm.get("seals") or {}
    lines = [f"--- 劫途星图 · 第 {layer}/{MAX_LAYERS} 层（第 {sm.get('cycle', star_cycle(layer))} 轮）---"]
    if sky:
        lines.append(f"天象：{sky.get('name')}——{sky.get('omen')}")
    lines.append(f"劫印：杀戮 {int(seals.get('slaughter', 0) or 0)}｜因果 {int(seals.get('cause', 0) or 0)}"
                 f"｜界障 {int(seals.get('boundary', 0) or 0)}｜逆命 {int(seals.get('defiance', 0) or 0)}")
    for i, n in enumerate(nodes, 1):
        type_name = STAR_NODE_TYPES.get(str(n.get("typeId")), {}).get("shortName") or n.get("type")
        gambit = n.get("gambit") or {}
        lines.append(f"{i}. 【{type_name}·{n.get('risk', '')}】{n.get('name')}")
        if n.get("gambit"):
            lines.append(f"   契：{gambit.get('name')}——{gambit.get('description')}")
        if n.get("merchant"):
            lines.append("   货架：可用未封存道痕购买局内遗物与消耗品。")
        if n.get("assist"):
            assist = n["assist"]
            lines.append(f"   强援：{assist.get('name')}（{assist.get('skill')}，"
                         f"{assist.get('rounds')} 回合）")
        lines.append(f"   {n.get('description')}")
        lines.append(f"   收获：{n.get('rewardText')}")
    sel = int(st.get("pending_node", 0) or 0)
    if sel and sel <= len(nodes):
        lines.append(f"已选：{sel}. {nodes[sel - 1]['name']}")
    lines.append(f"定途：#星图定途 1-{len(nodes)}｜前进：#无尽下一关")
    return "\n".join(lines)


def select_node(st: Mapping, idx: int) -> tuple[bool, str, dict]:
    st2 = copy.deepcopy(dict(st))
    nodes = st2.get("starmap") or []
    if st2.get("phase") != "ready":
        return False, "现在不是定途的时候。", st2
    i = int(idx or 0)
    if i < 1 or i > len(nodes):
        return False, f"星图只有 1-{len(nodes)} 条路。", st2
    node = nodes[i - 1]
    sm = st2.get("star_map")
    if isinstance(sm, dict):
        row = next((r for r in sm.get("rows") or []
                    if int(r.get("layer", 0)) == int(node.get("layer", 0))), None)
        for entry in (row or {}).get("nodes") or []:
            if entry.get("status") == "blocked":
                continue
            entry["status"] = "selected" if entry.get("id") == node.get("id") else "bypassed"
            if entry.get("id") == node.get("id"):
                entry.setdefault("decision", _decision_for(entry))
                if "calamity" not in entry:
                    entry["calamity"] = _calamity_for(st2, entry)
                node.update({"decision": entry["decision"], "calamity": entry["calamity"]})
        sm["selectedNodeId"] = node.get("id")
        st2["star_selected_id"] = node.get("id")
    st2["pending_node"] = i
    st2["starmap"] = nodes
    return True, (f"【无尽劫境·定途】已定途：{node['name']}"
                  f"（{STAR_NODE_TYPES.get(str(node.get('typeId')), {}).get('shortName', '')}）"), st2


def complete_star_node(st: dict, layer: int, victory: bool) -> dict:
    sm = st.get("star_map")
    if not isinstance(sm, dict):
        return st
    node = None
    row = next((r for r in sm.get("rows") or [] if int(r.get("layer", 0)) == layer), None)
    for entry in (row or {}).get("nodes") or []:
        if entry.get("id") == st.get("star_selected_id") or entry.get("status") == "selected":
            node = entry
            break
    if node is None:
        return st
    node["status"] = "cleared" if victory else "failed"
    if victory:
        spec = STAR_NODE_TYPES.get(str(node.get("typeId")), {})
        seal = spec.get("seal")
        if seal:
            seals = sm.setdefault("seals", {})
            seals[seal] = int(seals.get(seal, 0) or 0) + 1
        sm["lastClearedWorldId"] = node.get("worldId")
        if sm.get("consecutiveWorldId") == node.get("worldId"):
            sm["consecutiveWorldCount"] = int(sm.get("consecutiveWorldCount", 0) or 0) + 1
        else:
            sm["consecutiveWorldId"] = node.get("worldId")
            sm["consecutiveWorldCount"] = 1
    if layer % 10 != 0:
        nxt_row = next((r for r in sm.get("rows") or []
                        if int(r.get("layer", 0)) == layer + 1), None)
        reachable = set(node.get("nextNodeIds") or [])
        for entry in (nxt_row or {}).get("nodes") or []:
            entry["status"] = "future" if entry.get("id") in reachable else "blocked"
    sm["selectedNodeId"] = None
    st["star_selected_id"] = None
    st["starmap"] = []
    st["pending_node"] = 0
    return st


# ---------------------------------------------------------------- 战斗与推进


def enemy_unit(st: Mapping, node: Mapping, stats: Mapping, content: Mapping,
               rng: random.Random) -> Unit:
    layer = int(st.get("layer", 0) or 0) + 1
    tier = tier_of(int(st.get("tier", 1) or 1))
    kind = str(node.get("type") or "battle")
    coef = {"battle": (2.0, 0.95, 0.38), "elite": (2.6, 1.00, 0.40),
            "boss": (3.6, 1.05, 0.55)}.get(kind, (2.0, 0.95, 0.38))
    grow = 1 + 0.06 * max(0, layer - 1)
    enc = star_encounter(st, node)
    hp = int(float(stats["atk"]) * coef[0] * grow * tier["hp"]
             * enc["enemyHpMultiplier"])
    atk = int(float(stats["atk"]) * coef[1] * grow * tier["atk"]
              * enc["enemyAttackMultiplier"])
    df = int(float(stats["def"]) * coef[2] * grow * tier["def"]
             * enc["enemyDefenseMultiplier"])
    trait = str(node.get("trait") or "")
    if trait == "狂暴":
        atk = int(atk * 1.08)
    elif trait == "再生":
        hp = int(hp * 1.12)
    elif trait == "破甲":
        df = int(df * 0.85)
    elif trait == "迅捷":
        atk = int(atk * 1.05)
    elif trait in ("禁疗", "封法"):
        hp = int(hp * 1.05)
    return Unit(str(node.get("name") or "劫境生灵"), max(1, atk), max(0, df), max(1, hp), 0.05,
                speed=int(node.get("speed", node.get("速度", 100))),
                crit_damage=node.get("crit_damage", node.get("暴击伤害")))


def reward_of(st: Mapping, node: Mapping, celestial: Mapping) -> int:
    layer = int(st.get("layer", 0) or 0) + 1
    tier = tier_of(int(st.get("tier", 1) or 1))
    base = NODE_REWARD.get(str(node.get("type")), 400) + layer * 80
    title = title_of(st)
    enc = star_encounter(st, node)
    return max(1, int(base * tier["reward"] * float(celestial.get("token", 1) or 1)
                      * (1 + float(title.get("marks", 0) or 0))
                      * enc["rewardMultiplier"] * enc["tokenMultiplier"]))


def resolve_node(st: Mapping, base: Mapping, content: Mapping, now: float,
                 rng: random.Random, player: Any | None = None,
                 skill_tables: Mapping[str, Any] | None = None) -> tuple[dict, dict]:
    """执行当前层。返回 (新状态, 结果 dict)。"""
    st2 = copy.deepcopy(dict(st))
    if st2.get("phase") != "ready":
        return st2, {"ok": False, "msg": "现在不能前进（先处理能力/劫后抉择）。"}
    nodes = st2.get("starmap") or []
    if not nodes:
        nodes = make_starmap(st2, content, rng)
        st2["starmap"] = nodes
    idx = int(st2.get("pending_node", 0) or 0)
    if idx < 1 or idx > len(nodes):
        idx = 1
    node = nodes[idx - 1]
    kind = str(node.get("type"))
    celestial = celestial_of(now)
    enc = star_encounter(st2, node)
    st2["star_selected_id"] = st2.get("star_selected_id") or node.get("id")
    sealed_ids: list[str] = []
    if enc["sealedAbilityCount"] > 0:
        owned = [aid for aid, lv in (st2.get("abilities") or {}).items() if int(lv or 0) > 0]
        rng.shuffle(owned)
        sealed_ids = owned[:enc["sealedAbilityCount"]]
    stat_st = copy.deepcopy(st2)
    for aid in sealed_ids:
        stat_st.get("abilities", {}).pop(aid, None)
    stats = run_stats(stat_st, base, content, celestial)
    sync_hp(st2, stats)
    layer = int(st2.get("layer", 0) or 0) + 1
    result: dict[str, Any] = {"ok": True, "node": node, "layer": layer, "win": True,
                              "battle": False, "marks": 0, "msg": "",
                              "encounter": enc}
    if enc["entryHpCostPct"] > 0 and kind in ("battle", "elite", "boss"):
        cost = int(int(stats["hp"]) * float(enc["entryHpCostPct"]))
        st2["hp"] = max(1, int(st2["hp"]) - cost)
        result["entry_cost"] = cost
    if sealed_ids:
        idx_ab = index(content)["abilities"]
        result["sealed"] = [str((idx_ab.get(aid) or {}).get("name") or aid)
                            for aid in sealed_ids]

    if kind in ("battle", "elite", "boss"):
        me = Fighter(
            "道友·劫境投影", stats["atk"], stats["def"], max(1, int(st2["hp"])),
            max(1, int(stats["hp"])), stats["bao"],
            speed=max(1, int(st2.get("speed", stats.get("speed", 100)))),
            action_bar=int(st2.get("action_bar", 0)), effects={
                "dodge_chance": stats["dodgeChance"],
                "damage_reduction": stats["damageReduction"],
                "reflect_chance": stats["reflectChance"],
                "reflect_pct": stats["reflectPct"],
                "extra_action_chance": stats["extraActionChance"],
                "summon_pct": stats["summonPct"],
                "execute_pct": stats["executePct"],
                "combo_attack_pct": stats["comboAttackPct"],
                "take_damage_attack_pct": stats["takeDamageAttackPct"],
                "team_shield_pct": stats["teamShieldPct"],
                "time_rewind_chance": stats["timeRewindChance"],
                "time_rewind_heal_pct": stats["timeRewindHealPct"],
                "rider_kick_chance": stats["riderKickChance"],
                "recoil_reduction": stats["recoilReduction"],
                "skill_replay_chance": min(0.5, max(0.0, float(
                    st2.get("skill_replay_chance", 0) or 0))),
                "endless_procs": endless_procs(stat_st, content, celestial),
            })
        me.effects["shield"] = int(round(stats["hp"] * stats["teamShieldPct"]))
        if player is not None and skill_tables:
            from .combat.loadout import equip_skill_pool
            lg = getattr(player, "ext", {}).get("linggen")
            me.tags["linggen_name"] = str(lg.get("name") or "") if isinstance(lg, Mapping) else ""
            equip_skill_pool(me, player, skill_tables)
        foe_unit = enemy_unit(st2, node, stats, content, rng)
        foe = Fighter.from_unit(foe_unit)
        won, log, hp_left, _ = run_1v1(me, foe, rng).as_tuple()
        st2["hp"] = max(0, int(hp_left))
        result["battle"] = True
        result["log"] = log
        result["enemy"] = foe.name
        if won != 0:
            if stats["revive"] > 0 and not st2.get("revived"):
                st2["revived"] = True
                st2["hp"] = max(1, int(stats["hp"] * float(stats["revive"])))
                result["msg"] = (f"你不敌{foe.name}，气血溃散——\n"
                                 f"✦ 能力「涅槃」发动，你在劫火中重塑残躯（{_format_game_number(st2['hp'])} 气血）。\n"
                                 f"本层未过，可重新定途再战。")
                st2 = complete_star_node(st2, layer, False)
                st2["starmap"] = make_starmap(st2, content, rng)
                st2["pending_node"] = 0
                return st2, result
            # 真败：结算一半道痕，结束本局
            banked = int(st2.get("marks", 0) * BANK_ON_DEFEAT)
            st2["marks_total"] = int(st2.get("marks_total", 0)) + banked
            st2["marks_earned"] = int(st2.get("marks_earned", 0)) + banked
            st2 = complete_star_node(st2, layer, False)
            st2 = _end_run(st2, victory=False)
            result["win"] = False
            result["msg"] = (f"你被{foe.name}击溃，劫境投影消散。\n"
                             f"带出劫境道痕 {_format_game_number(banked)}（战败仅保留一半）。")
            result["banked"] = banked
            return st2, result
        st2["kills"] = int(st2.get("kills", 0)) + 1
        recovery = {"battle": 0.05, "elite": 0.12, "boss": 0.08}[kind]
        recovery += stats["victoryHealPct"]
        st2["hp"] = min(int(stats["hp"]), int(st2["hp"]) + int(stats["hp"] * recovery + 0.5))
        st2["growthAttackPct"] = float(st2.get("growthAttackPct", 0) or 0) + stats["onWinAttackPct"]
        st2 = complete_star_node(st2, layer, True)
        victory_effect = enc.get("victoryEffect")
        if victory_effect and st2.get("abilities"):
            aid = rng.choice(list(st2["abilities"]))
            st2["abilities"][aid] = int(st2["abilities"][aid] or 0) + 1
            result["victory_effect"] = {"relic": "遗府参悟", "mirror": "镜世回响"}.get(
                victory_effect, victory_effect)
            result["victory_ability"] = aid
            if victory_effect == "mirror":
                st2["growthAttackPct"] = float(st2.get("growthAttackPct", 0) or 0) + 0.05

    marks = reward_of(st2, node, celestial)
    st2["marks"] = int(st2.get("marks", 0)) + marks
    result["marks"] = marks
    if kind == "rest":
        heal = int(stats["hp"] * 0.4)
        before = int(st2["hp"])
        st2["hp"] = min(int(stats["hp"]), before + heal)
        result["msg"] = f"你在涅槃温泉中调息，气血 {_format_game_number(before)} → {_format_game_number(st2['hp'])}。"
    elif kind == "boon":
        pool = [b for b in (content.get("checkpointBoons") or []) if b.get("id") not in (st2.get("boons") or [])]
        if pool:
            boon = rng.choice(pool)
            st2["boons"] = list(st2.get("boons") or []) + [boon["id"]]
            result["boon"] = boon.get("name")
            result["msg"] = f"诸天遗珍现世——你获得「{boon.get('name')}」！"
        else:
            result["msg"] = "遗珍已被你搜刮一空，只余道痕。"
    elif kind == "treasure":
        extra = int(marks * 1.5)
        st2["marks"] = int(st2["marks"]) + extra
        result["marks"] = marks + extra
        result["msg"] = f"道痕矿脉喷涌，额外采得 {_format_game_number(extra)} 道痕。"
    else:
        result["msg"] = f"你击败{result.get('enemy') or node.get('name')}，继续深入。"

    # 能力回复（每层结算）
    if stats["regen"] > 0:
        heal = int(stats["hp"] * float(stats["regen"]))
        st2["hp"] = min(int(stats["hp"]), int(st2["hp"]) + heal)

    st2["layer"] = layer
    st2["pending_node"] = 0

    if layer >= MAX_LAYERS:
        banked = int(st2.get("marks", 0)) + CLEAR_BONUS
        st2["marks_total"] = int(st2.get("marks_total", 0)) + banked
        st2["marks_earned"] = int(st2.get("marks_earned", 0)) + banked
        if int(st2.get("tier", 1)) not in (st2.get("clears") or []):
            st2["clears"] = list(st2.get("clears") or []) + [int(st2["tier"])]
        st2["unlocked_tier"] = max(
            int(st2.get("unlocked_tier", 1) or 1),
            min(len(TIERS), int(st2["tier"]) + 1),
        )
        st2["best_tier"] = max(int(st2.get("best_tier", 1)), int(st2.get("tier", 1)))
        st2["best_layer"] = MAX_LAYERS
        st2.setdefault("best_layers", {})[str(int(st2["tier"]))] = MAX_LAYERS
        st2["best_progress_migrated"] = True
        st2["best_progress_migrated"] = True
        st2["best_total_layer"] = max(int(st2.get("best_total_layer", 0) or 0),
                                       (int(st2["tier"]) - 1) * MAX_LAYERS + MAX_LAYERS)
        st2 = _end_run(st2, victory=True)
        result["win"] = True
        result["clear"] = True
        result["banked"] = banked
        result["msg"] = (f"第 {MAX_LAYERS} 层界主伏诛，本档劫境通关！\n"
                         f"带出劫境道痕 {_format_game_number(banked)}（含通关奖励 {CLEAR_BONUS}）。\n"
                         f"已解锁 {TIERS[min(len(TIERS) - 1, int(st2.get('tier', 1)))]['code']} 难度。")
        return st2, result

    if layer % 3 == 0:
        st2["phase"] = "checkpoint"
        st2["checkpoint"] = copy.deepcopy(CHECKPOINT_CHOICES)
        result["checkpoint"] = True
    elif enc["skipAbilityReward"]:
        st2["phase"] = "ready"
        st2["starmap"] = make_starmap(st2, content, rng)
        st2["pending_node"] = 0
        result["skip_ability"] = True
    else:
        st2["choices"] = ability_choices(st2, content, rng)
        st2["phase"] = "choice" if st2["choices"] else "ready"
        if st2["choices"]:
            result["choices"] = st2["choices"]
        else:
            st2["starmap"] = make_starmap(st2, content, rng)
    st2["best_layer"] = max(int(st2.get("best_layer", 0)), layer)
    st2["best_progress_migrated"] = True
    st2["best_progress_migrated"] = True
    tier_key = str(int(st2.get("tier", 1) or 1))
    st2.setdefault("best_layers", {})[tier_key] = max(
        int((st2.get("best_layers") or {}).get(tier_key, 0) or 0), layer)
    st2["best_total_layer"] = max(int(st2.get("best_total_layer", 0) or 0),
                                   (int(tier_key) - 1) * MAX_LAYERS + layer)
    return st2, result


def record_memory_entry(doc: Any, state: dict, result: Mapping[str, Any]) -> int:
    """Record source memory progress only when an Endless run clears or loses."""
    from . import memory
    if memory.stage_of(doc) <= 0:
        return 0
    cleared = bool(result.get("clear"))
    defeated = (bool(result.get("battle")) and result.get("win") is False
                and not bool(state.get("active")))
    if not (cleared or defeated):
        return 0
    run_id = str(state.get("run_id") or
                 f"{getattr(doc, 'uid', '')}:{state.get('started_at', 0)}:"
                 f"{state.get('tier', 1)}:{state.get('world', '')}")
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        return 0
    receipts = [str(value) for value in (ext.get("endless_memory_entry_receipts") or ())]
    if run_id in receipts:
        return 0
    receipts.append(run_id)
    ext["endless_memory_entry_receipts"] = receipts[-128:]
    state["memory_entry_recorded"] = True
    return memory.add_sim(doc, memory.SIM_PER_RUN)


def _end_run(st: dict, victory: bool) -> dict:
    st["active"] = False
    st["phase"] = "idle"
    st["starmap"] = []
    st["star_map"] = {}
    st["star_selected_id"] = None
    st["choices"] = []
    st["checkpoint"] = []
    st["pending_node"] = 0
    st["hp"] = 0
    st["marks"] = 0
    st["log"] = list(st.get("log") or [])[-8:]
    return st


# ---------------------------------------------------------------- 能力三选一


def _rarity_weight(rarity: str) -> float:
    return {"普通": 6.0, "稀有": 4.0, "核心": 2.5, "禁忌": 1.0}.get(rarity, 2.0)


def ability_choices(st: Mapping, content: Mapping, rng: random.Random,
                    count: int = 3) -> list[str]:
    idx = index(content)
    world = str(st.get("world") or "")
    owned = st.get("abilities") or {}
    tier = int(st.get("tier", 1) or 1)
    meta = st.get("meta") or {}
    count = max(3, int(meta.get("choice", count) or count))
    unlocks = set(meta.get("unlocks") or [])
    pool = []
    for a in idx["abilities"].values():
        if a.get("bossOnly"):
            continue
        req = a.get("requiredMetaNode")
        if req and req not in unlocks:
            continue
        if int(a.get("minDifficultyTier", 1) or 1) > tier:
            continue
        if any(int(owned.get(rid, 0) or 0) < int(need or 0)
               for rid, need in (a.get("requires") or {}).items()):
            continue
        max_lv = max(1, int(a.get("maxLevel", 3) or 3))
        if int(owned.get(a["id"], 0) or 0) >= max_lv:
            continue
        pool.append(a)
    related = [a for a in pool if a.get("world") == world]
    neutral = [a for a in pool if a.get("world") == "neutral"]
    picks: list[str] = []

    def pick_from(cands: list[dict]) -> bool:
        cands = [a for a in cands if a["id"] not in picks]
        if not cands:
            return False
        weights = [_rarity_weight(str(a.get("rarity") or ""))
                   * max(0.01, float(a.get("choiceWeight")
                                     or (0.35 if (a.get("effect") or {}).get("regenPct") else 1)))
                   for a in cands]
        aid = rng.choices(cands, weights=weights, k=1)[0]["id"]
        picks.append(aid)
        return True

    pick_from(related)
    pick_from(neutral)
    while len(picks) < count:
        if not pick_from(pool):
            break
    return picks[:count]


def pick_ability(st: Mapping, idx: int, content: Mapping) -> tuple[bool, str, dict]:
    st2 = copy.deepcopy(dict(st))
    if st2.get("phase") != "choice":
        return False, "现在没有待选的道法。", st2
    choices = st2.get("choices") or []
    i = int(idx or 0)
    if i < 1 or i > len(choices):
        return False, f"只有 1-{len(choices)} 可选。", st2
    ab_idx = index(content)["abilities"]
    aid = choices[i - 1]
    ab = ab_idx.get(aid) or {}
    cur = int((st2.get("abilities") or {}).get(aid, 0) or 0)
    max_lv = max(1, int(ab.get("maxLevel", 3) or 3))
    if cur >= max_lv:
        return False, f"「{ab.get('name')}」已至满级。", st2
    st2.setdefault("abilities", {})[aid] = cur + 1
    lv_txt = f"Lv.{cur + 1}" if cur else "Lv.1"
    msg = f"你参悟「{ab.get('name')}」{lv_txt}——{ab.get('description', '')}"
    meta = st2.get("meta") or {}
    cycle = max(0, int(st2.get("layer", 0) or 0) // 10)
    used = list(st2.get("double_choice_cycles") or [])
    pending_extra = bool(st2.pop("double_choice_pending", False))
    remaining = [choice for j, choice in enumerate(choices) if j != i - 1]
    if not pending_extra and meta.get("double") and len(choices) > 1 and cycle not in used:
        used.append(cycle)
        st2["double_choice_cycles"] = used
        st2["double_choice_pending"] = True
        st2["choices"] = remaining
        st2["phase"] = "choice"
        msg += f"\n【一念双悟】本轮尚可再择一道（余 {len(remaining)} 道）。"
        return True, msg, st2
    st2["choices"] = []
    st2["phase"] = "ready"
    st2["starmap"] = make_starmap(st2, content, random.Random(f"{aid}:{st2['layer']}"))
    st2["pending_node"] = 0
    return True, msg, st2


def reroll_choices(st: Mapping, content: Mapping, rng: random.Random) -> tuple[bool, str, dict]:
    st2 = copy.deepcopy(dict(st))
    if st2.get("phase") != "choice":
        return False, "现在没有待选的道法。", st2
    if st2.get("double_choice_pending"):
        return False, "一念双悟的追加选择不能刷新。", st2
    if int(st2.get("rerolls", 0) or 0) <= 0:
        return False, "本次劫境没有剩余的重演次数（需在万劫道碑参悟「劫机重演」）。", st2
    st2["rerolls"] = int(st2["rerolls"]) - 1
    st2["choices"] = ability_choices(st2, content, rng)
    return True, f"劫机重演！剩余重演次数 {st2['rerolls']}。", st2


# ---------------------------------------------------------------- 劫后抉择


def apply_checkpoint(st: Mapping, idx: int, content: Mapping, base: Mapping,
                     rng: random.Random, now: float) -> tuple[bool, str, dict]:
    st2 = copy.deepcopy(dict(st))
    if st2.get("phase") != "checkpoint":
        return False, "现在不是劫后抉择的时候。", st2
    i = int(idx or 0)
    opts = st2.get("checkpoint") or CHECKPOINT_CHOICES
    if i < 1 or i > len(opts):
        return False, f"只有 1-{len(opts)} 可选。", st2
    choice = opts[i - 1]
    cid = choice.get("id")
    celestial = celestial_of(now)
    if cid == "rest":
        stats = run_stats(st2, base, content, celestial)
        sync_hp(st2, stats)
        st2["hp"] = int(stats["hp"])
        msg = "【涅槃归息】劫火褪去，你的投影恢复至满血。"
    elif cid == "fortune":
        pool = [b for b in (content.get("checkpointBoons") or [])
                if b.get("id") not in (st2.get("boons") or [])]
        if pool:
            boon = rng.choice(pool)
            st2["boons"] = list(st2.get("boons") or []) + [boon["id"]]
            msg = f"【诸天垂青】一件诸天神器自虚空落下——「{boon.get('name')}」！"
        else:
            msg = "【诸天垂青】遗珍已尽，只得一缕道韵（道痕 +80）。"
            st2["marks"] = int(st2.get("marks", 0)) + 80
    else:
        owned = st2.get("abilities") or {}
        if owned:
            aid = rng.choice(list(owned.keys()))
            ab_idx = index(content)["abilities"]
            max_lv = max(1, int((ab_idx.get(aid) or {}).get("maxLevel", 3) or 3))
            if int(owned[aid]) < max_lv:
                owned[aid] = int(owned[aid]) + 1
                msg = f"【道果升华】「{(ab_idx.get(aid) or {}).get('name', aid)}」提升至 Lv.{owned[aid]}。"
            else:
                msg = "【道果升华】诸法皆满，道果化作道痕（+80）。"
                st2["marks"] = int(st2.get("marks", 0)) + 80
            st2["abilities"] = owned
        else:
            st2["choices"] = ability_choices(st2, content, rng)
            st2["phase"] = "choice"
            st2["checkpoint"] = []
            return True, "【道果升华】你尚未有道法可升，先选一门（#无尽选择 1-3）。", st2
    st2["phase"] = "ready"
    st2["checkpoint"] = []
    st2["starmap"] = make_starmap(st2, content, random.Random(f"cp:{st2['layer']}"))
    st2["pending_node"] = 0
    return True, msg, st2


# ---------------------------------------------------------------- 撤离 / 文本


def withdraw(st: Mapping, now: float) -> tuple[str, dict]:
    st2 = copy.deepcopy(dict(st))
    if not st2.get("active"):
        return "", st2
    banked = int(st2.get("marks", 0) or 0)
    st2["marks_total"] = int(st2.get("marks_total", 0)) + banked
    st2["marks_earned"] = int(st2.get("marks_earned", 0)) + banked
    st2["best_layer"] = max(int(st2.get("best_layer", 0)), int(st2.get("layer", 0)))
    st2["best_progress_migrated"] = True
    st2["best_progress_migrated"] = True
    st2["best_tier"] = max(int(st2.get("best_tier", 0)), int(st2.get("tier", 1)))
    tier_key = str(int(st2.get("tier", 1) or 1))
    st2.setdefault("best_layers", {})[tier_key] = max(
        int((st2.get("best_layers") or {}).get(tier_key, 0) or 0),
        int(st2.get("layer", 0) or 0))
    st2["best_total_layer"] = max(int(st2.get("best_total_layer", 0) or 0),
                                   (int(tier_key) - 1) * MAX_LAYERS
                                   + int(st2.get("layer", 0) or 0))
    layer = int(st2.get("layer", 0) or 0)
    st2 = _end_run(st2, victory=False)
    return (f"你自劫境中抽身而退（第 {layer} 层）。\n"
            f"带出劫境道痕 {_format_game_number(banked)}，累计 {_format_game_number(st2['marks_total'])}。"), st2


def status_text(st: Mapping, base: Mapping, content: Mapping, now: float) -> str:
    if not st.get("active"):
        tier = tier_of(int(st.get("tier", 1) or 1))
        overall = highest_overall_layer(st)
        best_tier = min(len(TIERS), (overall + MAX_LAYERS - 1) // MAX_LAYERS) if overall else 0
        best_layer = overall % MAX_LAYERS or MAX_LAYERS if overall else 0
        return (f"--- 无尽劫境 ---\n"
                f"当前难度：{tier['code']}·{tier['name']}｜最高：{f'A{best_tier} 第 {best_layer} 层' if overall else '暂无'}\n"
                f"劫境道痕：{_format_game_number(int(st.get('marks_total', 0)))}｜称号：{title_of(st).get('name') or '无'}\n"
                f"未开启：#开启无尽劫境 [世界名]｜难度：#无尽难度 A2｜天象：#今日天象")
    stats = run_stats(st, base, content, celestial_of(now))
    sync_hp(st, stats)
    world = world_of(content, str(st.get("world") or ""))
    tier = tier_of(int(st.get("tier", 1) or 1))
    layer = int(st.get("layer", 0) or 0)
    phase = {"ready": "星图待定", "choice": "道法三选一", "checkpoint": "劫后问道"}.get(
        str(st.get("phase")), str(st.get("phase")))
    lines = [
        f"--- 无尽劫境 · {world.get('name')} ---",
        f"难度：{tier['code']}·{tier['name']}｜已过 {layer}/{MAX_LAYERS} 层｜{phase}",
        f"气血：{_format_game_number(int(st.get('hp', 0)))} / {_format_game_number(int(stats['hp']))}",
        f"攻 {_format_game_number(stats['atk'])}｜防 {_format_game_number(stats['def'])}｜暴击 {stats['bao']:.0%}",
        f"道痕：{_format_game_number(int(st.get('marks', 0)))}（未带出）｜钱包 {_format_game_number(int(st.get('marks_total', 0)))}"
        f"｜称号：{title_of(st).get('name') or '无'}",
        f"道法：{len(st.get('abilities') or {})} 门｜神器：{len(st.get('boons') or [])} 件",
    ]
    if st.get("phase") == "ready":
        lines.append(f"下一步：#劫途星图 → #星图定途 N → #无尽下一关")
    elif st.get("phase") == "choice":
        lines.append("待选道法：#无尽选择 1-3")
    elif st.get("phase") == "checkpoint":
        lines.append("劫后问道：#劫后抉择 1-3")
    return "\n".join(lines)


def build_text(st: Mapping, base: Mapping, content: Mapping, now: float) -> str:
    idx = index(content)
    stats = run_stats(st, base, content, celestial_of(now))
    revive_txt = f"{stats['revive']:.0%}" if stats["revive"] else "无"
    lines = ["--- 无尽构筑 ---",
             f"攻 {_format_game_number(stats['atk'])}（×{stats['atk_mult']}）｜防 {_format_game_number(stats['def'])}（×{stats['def_mult']}）"
             f"｜血 {_format_game_number(stats['hp'])}（×{stats['hp_mult']}）｜暴击 {stats['bao']:.0%}",
             f"回血 {stats['regen']:.1%}/层｜涅槃 {revive_txt}"
             f"｜称号：{title_of(st).get('name') or '无'}"]
    abs_ = st.get("abilities") or {}
    if abs_:
        lines.append("【道法】")
        for aid, lv in sorted(abs_.items(), key=lambda kv: -int(kv[1])):
            ab = idx["abilities"].get(aid) or {}
            lines.append(f"· {ab.get('name', aid)} Lv.{lv}/{ab.get('maxLevel', 3)}"
                         f"｜{ab.get('rarity', '')}｜{ab.get('description', '')}")
    else:
        lines.append("【道法】尚无")
    boons = st.get("boons") or []
    lines.append("【诸天神器】" + ("、".join(
        (idx["boons"].get(b) or {}).get("name", b) for b in boons) if boons else "无"))
    trs = st.get("treasures") or []
    if trs:
        parts = []
        for entry in trs:
            data = TREASURE_MAP.get(str(entry.get("id")))
            if not data:
                continue
            lv = int(entry.get("lv", 1) or 1)
            parts.append(f"{data['name']} Lv.{lv}"
                         + ("（已觉醒）" if _treasure_awakened(data, st) else ""))
        lines.append("【无尽至宝】" + ("、".join(parts) if parts else "无"))
    if int(st.get("rerolls", 0) or 0) > 0:
        lines.append(f"【劫机重演】剩余 {int(st['rerolls'])} 次")
    return "\n".join(lines)


# ---------------------------------------------------------------- 万劫道碑

BASE_COSTS = [50, 100, 180, 300, 450, 650, 900, 1200, 1550, 1950]
BRANCH_COSTS = [400, 800, 1400, 2200, 3200]
BRANCH_GATES = [10, 20, 30, 40, 50]
GHOST_PUZZLE_SLOT_COST = 2500

META_NODES = [
    {"id": "attack", "name": "征伐道痕", "alias": ["攻击", "征伐"], "max": 10,
     "costs": BASE_COSTS, "gates": [], "atk": 0.05,
     "desc": "每级永久提高 5% 攻击。"},
    {"id": "hp", "name": "劫体道痕", "alias": ["生命", "劫体"], "max": 10,
     "costs": BASE_COSTS, "gates": [], "hp": 0.06,
     "desc": "每级永久提高 6% 生命。"},
    {"id": "defense", "name": "守御道痕", "alias": ["防御", "守御"], "max": 10,
     "costs": BASE_COSTS, "gates": [], "def": 0.06,
     "desc": "每级永久提高 6% 防御。"},
    {"id": "choice", "name": "衍算天机", "alias": ["四选一", "选项"], "max": 1,
     "costs": [800], "gates": [20],
     "desc": "每次能力选择由三个增加至四个。"},
    {"id": "double", "name": "一念双悟", "alias": ["双选", "多选"], "max": 1,
     "costs": [1600], "gates": [40],
     "desc": "每十层循环可额外选择一次能力。"},
    {"id": "reroll", "name": "劫机重演", "alias": ["刷新", "刷新能力", "重置能力"], "max": 1,
     "costs": [1000], "gates": [20],
     "desc": "每次进入无尽劫境，可刷新一次当前能力奖励。"},
    {"id": "three_pointed_blade", "name": "三尖两刃刀", "alias": ["显圣神兵", "三尖刀"],
     "max": 1, "costs": [5000], "gates": [450],
     "desc": "参悟后，三尖两刃刀会在A4及以上劫境进入能力池。"},
    {"id": "branch_healer", "name": "治疗师", "alias": ["治疗", "医者"], "branch": "healer",
     "max": 5, "costs": BRANCH_COSTS, "gates": BRANCH_GATES,
     "desc": "每级使全队每回合恢复 16% 最大生命。首次参悟后锁定流派。"},
    {"id": "branch_vanguard", "name": "破阵师", "alias": ["输出", "攻伐"], "branch": "vanguard",
     "max": 5, "costs": BRANCH_COSTS, "gates": BRANCH_GATES,
     "desc": "每级提高自身 16% 攻击与 8% 暴击率。首次参悟后锁定流派。"},
    {"id": "branch_guardian", "name": "守护者", "alias": ["坦克", "守护"], "branch": "guardian",
     "max": 5, "costs": BRANCH_COSTS, "gates": BRANCH_GATES,
     "desc": "每级提高自身 12% 生命、16% 防御，并为全队增加 10% 开战护盾。首次参悟后锁定流派。"},
    {"id": "ghost_domain", "name": "鬼域复苏", "alias": ["鬼域", "鬼眼"], "max": 4,
     "costs": [300, 800, 1800, 4000], "gates": [20, 40, 70, 100],
     "desc": "依次解锁六层、七层、八层、九层鬼域。"},
    {"id": "ghost_shadow", "name": "鬼影", "alias": [], "max": 1,
     "costs": [350], "gates": [20], "puzzle": True,
     "desc": "提高生命与减伤，鬼影会替本体削弱致命伤害。"},
    {"id": "ghost_hand", "name": "鬼手", "alias": ["鬼手压制"], "max": 1,
     "costs": [650], "gates": [25], "puzzle": True,
     "desc": "鬼手从鬼域中探出，每四回合压制敌方整轮攻势。"},
    {"id": "ghost_cleaver", "name": "鬼柴刀", "alias": ["柴刀"], "max": 1,
     "costs": [900], "gates": [30], "puzzle": True,
     "desc": "强化攻击与斩杀，周期性沿媒介斩击目标。"},
    {"id": "wish_ghost", "name": "许愿鬼", "alias": ["许愿"], "max": 1,
     "costs": [1200], "gates": [40], "puzzle": True,
     "desc": "以愿债换取恢复、追击与胜后疗愈。"},
    {"id": "music_box", "name": "八音盒", "alias": ["鬼八音盒"], "max": 1,
     "costs": [1400], "gates": [50], "puzzle": True,
     "desc": "循环播放灵异旋律，周期性打断敌方行动。"},
    {"id": "coffin_nail", "name": "棺材钉", "alias": ["鬼棺材钉"], "max": 1,
     "costs": [2500], "gates": [60], "puzzle": True,
     "desc": "每场Boss战可镇压一次复活，并提供护盾与防御。"},
]
META_MAP = {n["id"]: n for n in META_NODES}
GHOST_PUZZLES = [n for n in META_NODES if n.get("puzzle")]


def _meta_node(query: str) -> dict | None:
    q = str(query or "").strip()
    for n in META_NODES:
        if q.lower() == n["id"].lower() or q == n["name"] or q in (n.get("alias") or []):
            return n
    return None


def _meta_gate(node: Mapping, rank: int) -> int:
    gates = node.get("gates") or []
    return int(gates[rank]) if 0 <= rank < len(gates) else 0


def puzzle_slots_of(meta: Mapping) -> int:
    raw = int((meta or {}).get("puzzleSlots", 1) or 1)
    return max(1, min(len(GHOST_PUZZLES), raw))


def meta_state_of(doc: Any) -> dict:
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        ext = doc if isinstance(doc, dict) else {}
    raw = ext.get("endless_meta") if isinstance(ext.get("endless_meta"), Mapping) else {}
    saved_nodes = raw.get("nodes") or {}
    nodes = {}
    for n in META_NODES:
        nodes[n["id"]] = max(0, min(int(n["max"]),
                                    int(saved_nodes.get(n["id"], 0) or 0)))
    active = [n for n in META_NODES if n.get("branch") and nodes[n["id"]] > 0]
    branch = str(raw.get("branch") or "")
    if not any(n["branch"] == branch for n in active):
        branch = active[0]["branch"] if active else ""
    for n in active:
        if n["branch"] != branch:
            nodes[n["id"]] = 0
    slots = puzzle_slots_of(raw)
    equipped: list[str] = []
    puzzle_ids = {p["id"] for p in GHOST_PUZZLES}
    for pid in raw.get("equippedPuzzles") or []:
        pid = str(pid)
        if pid in puzzle_ids and pid not in equipped and nodes.get(pid, 0) > 0:
            equipped.append(pid)
    return {"nodes": nodes, "branch": branch,
            "spent": max(0, int(raw.get("spent", 0) or 0)),
            "puzzleSlots": slots, "equippedPuzzles": equipped[:slots]}


def save_meta(doc: Any, meta: dict) -> Any:
    d = doc.model_copy(deep=True) if hasattr(doc, "model_copy") else copy.deepcopy(doc)
    d.ext["endless_meta"] = meta
    return d


def meta_puzzle_effects(meta: Mapping) -> dict:
    """厉鬼拼图的增益，运行期仅在持有「鬼眼」时并入 run_stats。"""
    equipped = set(str(p) for p in ((meta or {}).get("equippedPuzzles") or []))
    return {
        "atk": 0.08 if "ghost_cleaver" in equipped else 0.0,
        "hp": 0.12 if "ghost_shadow" in equipped else 0.0,
        "def": 0.12 if "coffin_nail" in equipped else 0.0,
        "regen": (0.012 if "wish_ghost" in equipped else 0.0)
                 + (0.008 if "music_box" in equipped else 0.0),
        "procs": {
            "damageReduction": 0.06 if "ghost_shadow" in equipped else 0.0,
            "executePct": 0.06 if "ghost_cleaver" in equipped else 0.0,
            "extraActionChance": 0.05 if "wish_ghost" in equipped else 0.0,
            "victoryHealPct": 0.05 if "wish_ghost" in equipped else 0.0,
            "dodgeChance": 0.04 if "music_box" in equipped else 0.0,
            "teamShieldPct": 0.05 if "coffin_nail" in equipped else 0.0,
        },
    }


def meta_effects(meta: Mapping, include_puzzles: bool = True) -> dict:
    meta = meta or {}
    n = meta.get("nodes") or {}

    def r(k: str) -> int:
        return int(n.get(k, 0) or 0)

    equipped = set(str(p) for p in (meta.get("equippedPuzzles") or []))
    procs = {
        "damageReduction": 0.0, "executePct": 0.0, "extraActionChance": 0.0,
        "victoryHealPct": 0.0, "dodgeChance": 0.0,
        "teamShieldPct": r("branch_guardian") * 0.10,
    }
    out = {
        "atk": 1 + 0.05 * r("attack") + 0.16 * r("branch_vanguard"),
        "hp": 1 + 0.06 * r("hp") + 0.12 * r("branch_guardian"),
        "def": 1 + 0.06 * r("defense") + 0.16 * r("branch_guardian"),
        "crit": 0.08 * r("branch_vanguard"),
        "regen": 0.16 * r("branch_healer"),
        "choice": 4 if r("choice") else 3,
        "double": bool(r("double")),
        "reroll": 1 if r("reroll") else 0,
        "ghostDomainLevel": 5 + r("ghost_domain"),
        "equippedPuzzles": sorted(equipped),
        "unlocks": (["three_pointed_blade"] if r("three_pointed_blade") else []),
    }
    if include_puzzles:
        puzzle = meta_puzzle_effects(meta)
        out["atk"] += puzzle["atk"]
        out["hp"] += puzzle["hp"]
        out["def"] += puzzle["def"]
        out["regen"] += puzzle["regen"]
        for key, value in puzzle["procs"].items():
            procs[key] += value
    out["procs"] = procs
    return out


def meta_text(meta: Mapping, st: Mapping) -> str:
    n = (meta or {}).get("nodes") or {}
    layer = overall_title_layer(st)
    slots = puzzle_slots_of(meta)
    equipped = list(meta.get("equippedPuzzles") or [])
    equipped_names = [META_MAP[p]["name"] for p in equipped if p in META_MAP]
    branch_name = next((x["name"] for x in META_NODES
                        if x.get("branch") == meta.get("branch")), "")
    lines = ["--- 万劫道碑 ---",
             f"道痕钱包：{_format_game_number(int(st.get('marks_total', 0) or 0))}｜最高通过：{layer} 层",
             f"流派：{branch_name or '未定（首次参悟分支后锁定）'}",
             f"厉鬼拼图：{len(equipped)}/{slots}"
             + (f"（{'、'.join(equipped_names)}）" if equipped_names else ""),
             f"鬼域层级：第 {5 + int(n.get('ghost_domain', 0) or 0)} 层"
             "（需持有「鬼眼」能力生效）"]
    for node in META_NODES:
        rank = int(n.get(node["id"], 0) or 0)
        if rank >= int(node["max"]):
            state = "已圆满"
        else:
            gate = _meta_gate(node, rank)
            lock = "" if layer >= gate else f"🔒需最高通过 {gate} 层·"
            state = f"{lock}下一级 {_format_game_number(node['costs'][rank])} 道痕"
        tag = ""
        if node.get("branch"):
            tag = "【流派】"
        elif node.get("puzzle"):
            tag = "【拼图】"
        lines.append(f"· {tag}{node['name']} Lv.{rank}/{node['max']}｜{state}")
        lines.append(f"    {node['desc']}")
    eff = meta_effects(meta)
    lines.append(f"当前道碑加成：攻 ×{eff['atk']:.2f}｜防 ×{eff['def']:.2f}｜血 ×{eff['hp']:.2f}"
                 f"｜暴击 +{eff['crit']:.0%}｜每回合回血 {eff['regen']:.0%}"
                 f"｜开战护盾 {eff['procs']['teamShieldPct']:.0%}")
    lines.append("参悟：#参悟道碑 节点名｜重置：#重置万劫道碑")
    if GHOST_PUZZLES:
        lines.append("拼图：#装配厉鬼拼图 名称｜#卸下厉鬼拼图 名称｜"
                     "#更换厉鬼拼图 原名 新名｜#拓展拼图槽")
    return "\n".join(lines)


def upgrade_meta(meta: Mapping, st: Mapping, query: str) -> tuple[bool, str, dict, dict]:
    meta2 = copy.deepcopy(dict(meta))
    meta2.setdefault("nodes", {})
    meta2.setdefault("equippedPuzzles", [])
    meta2.setdefault("puzzleSlots", 1)
    st2 = copy.deepcopy(dict(st))
    node = _meta_node(query)
    if not node:
        return False, f"道碑上没有「{query}」。可发「#万劫道碑」查看。", meta2, st2
    nid = node["id"]
    rank = int(meta2["nodes"].get(nid, 0) or 0)
    if rank >= int(node["max"]):
        return False, f"{node['name']}已经参悟圆满。", meta2, st2
    branch = node.get("branch")
    if branch and meta2.get("branch") and meta2["branch"] != branch:
        selected = next((x["name"] for x in META_NODES if x.get("branch") == meta2["branch"]), "未知")
        return False, f"你已选择【{selected}】流派，每人只能走一个流派。", meta2, st2
    gate = _meta_gate(node, rank)
    if overall_title_layer(st2) < gate:
        return False, f"{node['name']}第{rank + 1}级需要最高通过{gate}层。", meta2, st2
    cost = int(node["costs"][rank])
    balance = int(st2.get("marks_total", 0) or 0)
    if balance < cost:
        return False, (f"参悟{node['name']}需要{_format_game_number(cost)}劫境道痕，当前{_format_game_number(balance)}。"), meta2, st2
    st2["marks_total"] = balance - cost
    meta2["nodes"][nid] = rank + 1
    meta2["spent"] = int(meta2.get("spent", 0) or 0) + cost
    if branch:
        meta2["branch"] = branch
    return True, f"参悟「{node['name']}」Lv.{rank + 1}，耗道痕 {_format_game_number(cost)}。\n{node['desc']}", meta2, st2


def toggle_puzzle(meta: Mapping, query: str) -> tuple[bool, str, dict]:
    meta2 = copy.deepcopy(dict(meta))
    meta2.setdefault("nodes", {})
    meta2["equippedPuzzles"] = list(meta2.get("equippedPuzzles") or [])
    node = _meta_node(query)
    if not node or not node.get("puzzle"):
        return False, "未找到这块厉鬼拼图。", meta2
    if not int(meta2["nodes"].get(node["id"], 0) or 0):
        return False, f"尚未参悟【{node['name']}】。", meta2
    slots = puzzle_slots_of(meta2)
    if node["id"] in meta2["equippedPuzzles"]:
        meta2["equippedPuzzles"].remove(node["id"])
        return True, f"已卸下厉鬼拼图【{node['name']}】。", meta2
    if len(meta2["equippedPuzzles"]) >= slots:
        return False, f"厉鬼拼图槽已满（{slots}/{slots}），可#拓展拼图槽。", meta2
    meta2["equippedPuzzles"].append(node["id"])
    return True, f"已装配厉鬼拼图【{node['name']}】。", meta2


def unequip_puzzle(meta: Mapping, query: str) -> tuple[bool, str, dict]:
    meta2 = copy.deepcopy(dict(meta))
    meta2["equippedPuzzles"] = list(meta2.get("equippedPuzzles") or [])
    node = _meta_node(query)
    if not node or not node.get("puzzle"):
        return False, "未找到这块厉鬼拼图。", meta2
    if node["id"] not in meta2["equippedPuzzles"]:
        return False, f"【{node['name']}】尚未装配。", meta2
    meta2["equippedPuzzles"].remove(node["id"])
    return True, f"已卸下厉鬼拼图【{node['name']}】。", meta2


def replace_puzzle(meta: Mapping, from_q: str, to_q: str) -> tuple[bool, str, dict]:
    meta2 = copy.deepcopy(dict(meta))
    meta2.setdefault("nodes", {})
    meta2["equippedPuzzles"] = list(meta2.get("equippedPuzzles") or [])
    src = _meta_node(from_q)
    dst = _meta_node(to_q)
    if not src or not src.get("puzzle") or not dst or not dst.get("puzzle"):
        return False, "未找到需要更换的厉鬼拼图。", meta2
    if src["id"] not in meta2["equippedPuzzles"]:
        return False, f"【{src['name']}】尚未装配。", meta2
    if not int(meta2["nodes"].get(dst["id"], 0) or 0):
        return False, f"尚未参悟【{dst['name']}】。", meta2
    if dst["id"] in meta2["equippedPuzzles"]:
        return False, f"【{dst['name']}】已经装配。", meta2
    meta2["equippedPuzzles"][meta2["equippedPuzzles"].index(src["id"])] = dst["id"]
    return True, f"已将【{src['name']}】更换为【{dst['name']}】。", meta2


def expand_puzzle_slots(meta: Mapping, st: Mapping) -> tuple[bool, str, dict, dict]:
    meta2 = copy.deepcopy(dict(meta))
    st2 = copy.deepcopy(dict(st))
    meta2["puzzleSlots"] = puzzle_slots_of(meta2)
    meta2.setdefault("equippedPuzzles", [])
    if meta2["puzzleSlots"] >= len(GHOST_PUZZLES):
        return False, "厉鬼拼图槽已经拓展至上限。", meta2, st2
    balance = int(st2.get("marks_total", 0) or 0)
    if balance < GHOST_PUZZLE_SLOT_COST:
        return False, (f"拓展拼图槽需要{_format_game_number(GHOST_PUZZLE_SLOT_COST)}劫境道痕，"
                       f"当前{_format_game_number(balance)}。"), meta2, st2
    meta2["puzzleSlots"] += 1
    meta2["spent"] = int(meta2.get("spent", 0) or 0) + GHOST_PUZZLE_SLOT_COST
    st2["marks_total"] = balance - GHOST_PUZZLE_SLOT_COST
    return True, (f"厉鬼拼图槽已拓展至 {meta2['puzzleSlots']}/{len(GHOST_PUZZLES)}，"
                  f"耗道痕 {_format_game_number(GHOST_PUZZLE_SLOT_COST)}。"), meta2, st2


def reset_meta(meta: Mapping, st: Mapping) -> tuple[bool, str, dict, dict]:
    """重置道碑：返还 90% 已投入道痕，清空节点、流派与拼图。"""
    refund = int(int((meta or {}).get("spent", 0) or 0) * 0.9)
    st2 = copy.deepcopy(dict(st))
    st2["marks_total"] = int(st2.get("marks_total", 0) or 0) + refund
    meta2 = {"nodes": {n["id"]: 0 for n in META_NODES}, "branch": "", "spent": 0,
             "puzzleSlots": 1, "equippedPuzzles": []}
    return True, f"万劫道碑已重置，返还道痕 {_format_game_number(refund)}（90%）。", meta2, st2


# ---------------------------------------------------------------- 无尽至宝

TREASURES = [
    {
        "id": "yoriichi", "name": "缘一的斩鬼之刀", "icon": "🗡️", "rarity": "神话",
        "base": {"atk": 0.06, "hp": 0.025, "crit": 0.03},
        "awaken": {"name": "日呼传人", "req": {"anime_sun_breath": 1, "anime_transparent_world": 1},
                   "effect": {"atk": 0.18, "hp": 0.10, "def": 0.05,
                              "comboAttackPct": 0.12, "executePct": 0.05}},
        "desc": "继国缘一遗落的日轮刀。集齐日之呼吸与通透世界后觉醒。",
    },
    {
        "id": "ninetails", "name": "九尾人柱力", "icon": "🦊", "rarity": "神话",
        "base": {"atk": 0.04, "hp": 0.06, "regen": 0.005},
        "awaken": {"name": "仙狐模式", "req": {"anime_rasengan": 1, "anime_shadow_clone": 1},
                   "effect": {"atk": 0.15, "hp": 0.15, "def": 0.05,
                              "extraActionChance": 0.10, "regen": 0.01}},
        "desc": "身负九尾查克拉的封印容器。集齐螺旋丸与影分身后觉醒。",
    },
    {
        "id": "domain", "name": "领域展开·无量空处", "icon": "🌀", "rarity": "神话",
        "base": {"atk": 0.04, "def": 0.045},
        "awaken": {"name": "无量空处", "min_abilities": 3,
                   "effect": {"atk": 0.15, "hp": 0.10, "def": 0.05,
                              "damageReduction": 0.08, "dodgeChance": 0.05}},
        "desc": "以咒力构筑生得领域。拥有 3 项能力后展开。",
    },
    {
        "id": "magical_girl", "name": "魔法少女·星光契约", "icon": "✨", "rarity": "史诗",
        "base": {"atk": 0.04, "hp": 0.04, "def": 0.015},
        "awaken": {"name": "星光魔法·完全变身", "world_count": ("anime", 2),
                   "effect": {"atk": 0.12, "hp": 0.08, "def": 0.08,
                              "teamShieldPct": 0.10, "victoryHealPct": 0.05}},
        "desc": "与星光缔结的变身契约。掌握 2 项万象番界能力后完全变身。",
    },
    {
        "id": "wushi_clock", "name": "无始钟·镇压诸天", "icon": "🔔", "rarity": "神话",
        "base": {"atk": 0.04, "hp": 0.04, "def": 0.03},
        "awaken": {"name": "无始钟鸣", "min_abilities": 3,
                   "effect": {"atk": 0.18, "def": 0.09, "rewind": 0.10,
                              "reflectChance": 0.10, "reflectPct": 0.30}},
        "desc": "无始大帝伴生古钟。拥有 3 项能力后钟鸣镇世。",
    },
    {
        "id": "hogyoku", "name": "崩玉·无限进化", "icon": "💎", "rarity": "禁忌",
        "base": {"atk": 0.06, "hp": 0.06, "def": 0.06},
        "awaken": {"name": "崩玉融合·无限进化", "req": {"anime_hogyoku": 3},
                   "effect": {"atk": 0.22, "hp": 0.20, "def": 0.18, "revive": 0.25,
                              "extraActionChance": 0.08}},
        "desc": "读取灵魂愿望并突破界限的核心。崩玉能力 3 级后融合进化。",
    },
]
TREASURE_MAP = {t["id"]: t for t in TREASURES}
TREASURE_LEVEL_CAP = 10
TREASURE_SLOT_COST = 8000
TREASURE_SLOT_MAX = 3
# 原版 endlessTreasure.js：第 25 层随机至宝；A3 起通关秘藏按难度概率追加。
TREASURE_UNLOCK_LAYER = 25
TREASURE_TIER_CHANCE = {3: 0.25, 4: 0.3, 5: 0.35, 6: 0.4,
                        7: 0.45, 8: 0.5, 9: 0.55, 10: 0.6}

PROC_KEYS = ("dodgeChance", "damageReduction", "reflectChance", "reflectPct",
             "extraActionChance", "summonPct", "executePct", "comboAttackPct",
             "takeDamageAttackPct", "onWinAttackPct", "victoryHealPct",
             "fireScalingPct", "teamShieldPct")


def treasury_of(doc: Any) -> dict:
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        ext = doc if isinstance(doc, dict) else {}
    raw = ext.get("endless_treasure") if isinstance(ext.get("endless_treasure"), Mapping) else {}
    owned = {}
    for tid, lv in (raw.get("owned") or {}).items():
        if tid in TREASURE_MAP:
            owned[tid] = max(1, min(TREASURE_LEVEL_CAP, int(lv or 1)))
    equipped = [tid for tid in (raw.get("equipped") or []) if tid in owned]
    slots = max(1, min(TREASURE_SLOT_MAX, int(raw.get("slots", 1) or 1)))
    return {"owned": owned, "equipped": equipped[:slots], "slots": slots}


def save_treasury(doc: Any, treasury: dict) -> Any:
    d = doc.model_copy(deep=True) if hasattr(doc, "model_copy") else copy.deepcopy(doc)
    d.ext["endless_treasure"] = treasury
    return d


def _treasure_awakened(data: Mapping, st: Mapping) -> bool:
    aw = data.get("awaken") or {}
    abilities = st.get("abilities") or {}
    if aw.get("req"):
        for aid, lv in (aw["req"] or {}).items():
            if int(abilities.get(aid, 0) or 0) < int(lv):
                return False
    if aw.get("min_abilities"):
        if len(abilities) < int(aw["min_abilities"]):
            return False
    if aw.get("world_count"):
        world, count = aw["world_count"]
        if sum(1 for aid in abilities if aid.startswith(str(world))) < int(count):
            return False
    return True


def treasure_effects(st: Mapping, content: Mapping | None = None) -> dict:
    out = {"atk": 0.0, "def": 0.0, "hp": 0.0, "crit": 0.0, "regen": 0.0, "revive": 0.0,
           **{key: 0.0 for key in PROC_KEYS}}
    for entry in st.get("treasures") or []:
        data = TREASURE_MAP.get(str(entry.get("id")))
        if not data:
            continue
        lv = max(1, int(entry.get("lv", 1) or 1))
        scale = 0.5 + 0.15 * lv
        for key in ("atk", "def", "hp", "crit", "regen"):
            out[key] += float((data.get("base") or {}).get(key, 0) or 0) * scale
        if _treasure_awakened(data, st):
            eff = (data.get("awaken") or {}).get("effect") or {}
            for key in ("atk", "def", "hp", "crit", "regen"):
                out[key] += float(eff.get(key, 0) or 0)
            out["revive"] = max(out["revive"], float(eff.get("revive", 0) or 0))
            for key in PROC_KEYS:
                out[key] += float(eff.get(key, 0) or 0)
    return out


def equipped_treasures(treasury: Mapping) -> list[dict]:
    owned = treasury.get("owned") or {}
    return [{"id": tid, "lv": int(owned.get(tid, 1))} for tid in (treasury.get("equipped") or [])]


def grant_random_treasure(treasury: Mapping, rng: random.Random) -> tuple[dict, dict | None]:
    """原版 grantRandomEndlessTreasure：优先未拥有随机一件，集齐后随机升级。"""
    t2 = copy.deepcopy(dict(treasury))
    owned = t2.setdefault("owned", {})
    missing = [data for data in TREASURES if data["id"] not in owned]
    pool = missing or [data for data in TREASURES
                       if int(owned.get(data["id"], 0) or 0) < TREASURE_LEVEL_CAP]
    if not pool:
        return t2, None
    data = rng.choice(pool)
    upgraded = data["id"] in owned
    level = int(owned.get(data["id"], 1) or 1) + (1 if upgraded else 0)
    owned[data["id"]] = min(TREASURE_LEVEL_CAP, max(1, level))
    return t2, {"id": data["id"], "name": data["name"],
                "upgraded": upgraded, "level": owned[data["id"]]}


def grant_tier_treasure(treasury: Mapping, tier: int,
                        rng: random.Random) -> tuple[dict, dict | None]:
    """原版通关秘藏：A3 起按难度概率抽取；移植目录无分档专属池，命中即按随机至宝规则发放。"""
    chance = TREASURE_TIER_CHANCE.get(int(tier or 0), 0.0)
    if not chance or rng.random() >= chance:
        return copy.deepcopy(dict(treasury)), None
    tres, gain = grant_random_treasure(treasury, rng)
    if gain:
        gain = {**gain, "special": True, "chance": chance}
    return tres, gain


def treasury_text(treasury: Mapping, st: Mapping) -> str:
    owned = treasury.get("owned") or {}
    equipped = treasury.get("equipped") or []
    lines = ["--- 无尽至宝 ---",
             f"槽位：{len(equipped)}/{treasury.get('slots', 1)}｜通关档数：{_clears_count(st)}",
             f"劫境道痕：{_format_game_number(int(st.get('marks_total', 0) or 0))}"]
    if not owned:
        lines.append(f"尚无至宝。单局抵达第 {TREASURE_UNLOCK_LAYER} 层会随机解锁一件；A3 起通关另有秘藏概率。")
    for data in TREASURES:
        tid = data["id"]
        lv = int(owned.get(tid, 0) or 0)
        if not lv:
            lines.append(f"🔒 {data['name']}｜单局抵达第 {TREASURE_UNLOCK_LAYER} 层后随机解锁")
            continue
        mark = "✅" if tid in equipped else "·"
        cost = 1000 + 750 * (lv - 1)
        lines.append(f"{mark} {data['icon']} {data['name']} Lv.{lv}/{TREASURE_LEVEL_CAP}"
                     f"｜升级 {_format_game_number(cost)} 道痕")
        lines.append(f"    基础：{_effect_txt(data.get('base'))}"
                     f"｜觉醒「{data['awaken']['name']}」：{_effect_txt(data['awaken'].get('effect'))}")
    lines.append("指令：#升级无尽至宝 名｜#装备无尽至宝 名｜#卸下无尽至宝 名｜#拓展无尽至宝槽")
    return "\n".join(lines)


def _effect_txt(eff: Mapping | None) -> str:
    if not eff:
        return "无"
    names = {"atk": "攻", "def": "防", "hp": "血", "crit": "暴击",
             "regen": "回血", "revive": "涅槃", "rewind": "回溯",
             "comboAttackPct": "连斩", "executePct": "斩杀",
             "extraActionChance": "追击", "damageReduction": "减伤",
             "dodgeChance": "闪避", "reflectChance": "反弹几率",
             "reflectPct": "反弹倍率", "teamShieldPct": "护盾",
             "victoryHealPct": "胜后疗愈"}
    parts = []
    for k, v in eff.items():
        if not v:
            continue
        parts.append(f"{names.get(k, k)}+{float(v):.0%}")
    return "、".join(parts) or "无"


def upgrade_treasure(treasury: Mapping, st: Mapping, name: str) -> tuple[bool, str, dict, dict]:
    t2 = copy.deepcopy(dict(treasury))
    st2 = copy.deepcopy(dict(st))
    data = next((t for t in TREASURES if t["name"] == name), None)
    if not data:
        return False, f"没有「{name}」这件至宝。", t2, st2
    lv = int((t2.get("owned") or {}).get(data["id"], 0) or 0)
    if not lv:
        return False, f"尚未拥有「{data['name']}」。", t2, st2
    if lv >= TREASURE_LEVEL_CAP:
        return False, f"「{data['name']}」已满级。", t2, st2
    cost = 1000 + 750 * (lv - 1)
    if int(st2.get("marks_total", 0) or 0) < cost:
        return False, f"道痕不足：升级需 {_format_game_number(cost)}（持有 {_format_game_number(int(st2.get('marks_total', 0) or 0))}）。", t2, st2
    st2["marks_total"] = int(st2.get("marks_total", 0) or 0) - cost
    t2["owned"][data["id"]] = lv + 1
    return True, f"「{data['name']}」升至 Lv.{lv + 1}，耗道痕 {_format_game_number(cost)}。", t2, st2


def equip_treasure(treasury: Mapping, name: str) -> tuple[bool, str, dict]:
    t2 = copy.deepcopy(dict(treasury))
    data = next((t for t in TREASURES if t["name"] == name), None)
    if not data:
        return False, f"没有「{name}」这件至宝。", t2
    if data["id"] not in (t2.get("owned") or {}):
        return False, f"尚未拥有「{data['name']}」。", t2
    if data["id"] in (t2.get("equipped") or []):
        return False, f"「{data['name']}」已在槽位中。", t2
    if len(t2.get("equipped") or []) >= int(t2.get("slots", 1) or 1):
        return False, f"至宝槽已满（{t2['slots']}/{t2['slots']}），先卸下或拓展槽位。", t2
    t2["equipped"] = list(t2.get("equipped") or []) + [data["id"]]
    return True, f"已装备「{data['name']}」（下次入境生效）。", t2


def unequip_treasure(treasury: Mapping, name: str) -> tuple[bool, str, dict]:
    t2 = copy.deepcopy(dict(treasury))
    data = next((t for t in TREASURES if t["name"] == name), None)
    if not data:
        return False, f"没有「{name}」这件至宝。", t2
    if data["id"] not in (t2.get("equipped") or []):
        return False, f"「{data['name']}」未装备。", t2
    t2["equipped"] = [x for x in t2["equipped"] if x != data["id"]]
    return True, f"已卸下「{data['name']}」。", t2


def expand_slots(treasury: Mapping, st: Mapping) -> tuple[bool, str, dict, dict]:
    t2 = copy.deepcopy(dict(treasury))
    st2 = copy.deepcopy(dict(st))
    slots = int(t2.get("slots", 1) or 1)
    if slots >= TREASURE_SLOT_MAX:
        return False, "至宝槽已至上限（3 个）。", t2, st2
    if int(st2.get("marks_total", 0) or 0) < TREASURE_SLOT_COST:
        return False, f"【无尽劫境·道痕不足】拓展槽位需 {_format_game_number(TREASURE_SLOT_COST)} 道痕（持有 {_format_game_number(int(st2.get('marks_total', 0) or 0))}）。", t2, st2
    st2["marks_total"] = int(st2.get("marks_total", 0) or 0) - TREASURE_SLOT_COST
    t2["slots"] = slots + 1
    return True, f"至宝槽拓展至 {slots + 1} 个，耗道痕 {_format_game_number(TREASURE_SLOT_COST)}。", t2, st2


# ---------------------------------------------------------------- 扫荡


def sweep(st: Mapping, highest_layer: int, doc: Any, count: int,
          rng: random.Random, *, token_bonus: float | None = None) -> tuple[bool, str, dict, dict]:
    """Build a sweep plan that mirrors the original personal resource/reward loop."""
    st2 = copy.deepcopy(dict(st))
    count = int(count or 0)
    if st2.get("active"):
        return False, "你正在无尽劫境中，需先撤离后才能扫荡。", st2, {}
    if count < 1 or count > 1000:
        return False, "扫荡次数需为 1～1000。", st2, {}
    best = max(0, int(highest_layer or 0))
    if best < 1:
        return False, "你尚无无尽劫境通关记录，无法进行扫荡。", st2, {}
    bonus = sweep_title_bonus(doc, st2) if token_bonus is None else max(0.0, float(token_bonus))
    from .mingge import signed_bonus as mingge_signed_bonus
    source_bonus = mingge_signed_bonus(doc, SWEEP_SOURCE_GAIN_KEY)
    rewards = aggregate_sweep_rewards(doc, best, count, rng, bonus, source_bonus)
    free = suiyun_stage(doc) > 0
    heart_cost = 0 if free else mingge_heart_cost(doc, SPIRIT_HEART_COST) * count
    rewards.update({"heart_cost": heart_cost, "suiyun_free": free, "count": count})
    return True, (f"扫荡完成：第 {rewards['start_layer']}～{best} 层 × {count} 次；"
                  f"消耗 {SWEEP_ITEM}×{count}、"
                  f"{'岁云免' if free else f'{ENTRY_ITEM}×{count} 与心神 {heart_cost} 点'}。"), st2, rewards


def record_sweep_memory(doc: Any, count: int) -> int:
    """Record the source's two memory-simulation points for each swept run."""
    from . import memory
    rounds = max(0, int(count or 0))
    return memory.add_sim(doc, rounds * memory.SIM_PER_RUN)


def suiyun_stage(doc: Any) -> int:
    from . import suiyun
    return int(suiyun.stage_of(doc))


def mingge_heart_cost(doc: Any, base_cost: int) -> int:
    from . import mingge
    effects = mingge.effects_of(doc)
    base = max(0, int(base_cost))
    if not base:
        return 0
    multiplier = min(3.0, max(0.0,
        1.0 - max(0.0, float(effects.get("心神消耗减少", 0) or 0))
        + max(0.0, float(effects.get("心神消耗增加", 0) or 0))))
    adjusted = base * multiplier
    return max(1, math.floor(adjusted) if multiplier <= 1 else math.ceil(adjusted))


# ---------------------------------------------------------------- 称号

TITLES = [
    {"id": "ruins", "name": "初入劫境", "need_layer": 1, "need_clears": 0,
     "atk": 0.03, "hp": 0.03, "def": 0.03, "marks": 0.0,
     "desc": "第一次自劫境中生还。"},
    {"id": "walker", "name": "劫境行者", "need_layer": 5, "need_clears": 0,
     "atk": 0.06, "hp": 0.06, "def": 0.06, "marks": 0.05,
     "desc": "在劫境中走过五层。"},
    {"id": "breaker", "name": "破界者", "need_layer": 10, "need_clears": 1,
     "atk": 0.10, "hp": 0.10, "def": 0.10, "marks": 0.10,
     "desc": "首次打穿一档劫境。"},
    {"id": "unmoved", "name": "万劫不磨", "need_layer": 10, "need_clears": 3,
     "atk": 0.15, "hp": 0.15, "def": 0.15, "marks": 0.15,
     "desc": "打穿三档劫境，道心不磨。"},
    {"id": "master", "name": "无量劫主", "need_layer": 10, "need_clears": 6,
     "atk": 0.20, "hp": 0.20, "def": 0.20, "marks": 0.20,
     "desc": "六档劫境尽数踏平。"},
    {"id": "heaven", "name": "无尽劫境天尊", "need_layer": 30, "need_clears": 0,
     "need_server_first": True,
     "atk": 0.25, "hp": 0.25, "def": 0.25, "marks": 0.25,
     "desc": "打穿第三十层且全服无尽进度排名第一，方可称尊。"},
]
TITLE_MAP = {t["name"]: t for t in TITLES}


def _clears_count(st: Mapping) -> int:
    return len([c for c in (st.get("clears") or []) if int(c or 0) > 0])


def overall_title_layer(st: Mapping) -> int:
    return max(int(st.get("best_total_layer", 0) or 0),
               max((((int(tier) - 1) * MAX_LAYERS + int(layer))
                    for tier, layer in (st.get("best_layers") or {}).items()), default=0),
               max((int(tier) * MAX_LAYERS for tier in (st.get("clears") or [])), default=0))


def normalize_legacy_titles(doc: Any, st: Mapping | None = None) -> dict:
    """Import titles granted in the original save; never synthesize the group-first title."""
    current = copy.deepcopy(dict(st)) if isinstance(st, Mapping) else state_of(doc)
    legacy = _legacy_source(doc)
    if not isinstance(legacy, Mapping):
        return current
    owned = set(str(name) for name in (current.get("legacy_titles") or []))
    source_titles = legacy.get("称号列表")
    if isinstance(source_titles, list):
        owned.update(str(name) for name in source_titles if str(name))
    endless_title = legacy.get("当前称号")
    if isinstance(endless_title, str) and endless_title and endless_title in owned:
        current["legacy_titles"] = sorted(owned)
        current["legacy_endless_title"] = endless_title
    elif owned:
        current["legacy_titles"] = sorted(owned)
    return current


def title_owned(st: Mapping, title: Mapping) -> bool:
    has_overall = bool(st.get("best_progress_migrated") or st.get("best_total_layer")
                       or st.get("legacy_titles"))
    layer = overall_title_layer(st) if has_overall else int(st.get("best_layer", 0) or 0)
    layer = max(layer, int(st.get("best_layer", 0) or 0))
    if title.get("need_server_first") and not st.get("taizun_earned"):
        return False
    return (layer >= int(title.get("need_layer", 0))
            and _clears_count(st) >= int(title.get("need_clears", 0)))


def taizun_eligible(st: Mapping, server_max_layer: int) -> bool:
    cleared = int(st.get("layer", 0) or 0)
    if cleared < 30:
        return False
    best = overall_title_layer(st)
    return best >= max(int(server_max_layer or 0), cleared)


def grant_taizun(st: Mapping, server_max_layer: int) -> tuple[bool, dict]:
    st2 = copy.deepcopy(dict(st))
    if st2.get("taizun_earned") or not taizun_eligible(st2, server_max_layer):
        return False, st2
    st2["taizun_earned"] = True
    return True, st2


def _legacy_title_record(name: str) -> dict:
    known = TITLE_MAP.get(name)
    if known:
        return {**known, "id": "legacy:taizun" if name == "无尽劫境天尊" else f"legacy:{name}",
                "source": "历史档案称号", "legacy": True}
    return {"id": f"legacy:{name}", "name": name, "atk": 0.0, "hp": 0.0, "def": 0.0,
            "marks": 0.0, "desc": "历史档案已授予的纪念称号。", "source": "历史档案称号",
            "legacy": True}


def title_of(st: Mapping) -> dict:
    name = str(st.get("title") or "")
    t = TITLE_MAP.get(name)
    if t and title_owned(st, t):
        return t
    legacy_titles = set(str(n) for n in (st.get("legacy_titles") or []))
    imported = st.get("legacy_endless_title")
    if imported in legacy_titles:
        return _legacy_title_record(str(imported))
    if name and name in legacy_titles:
        return _legacy_title_record(name)
    return {}


def owned_titles(st: Mapping) -> list[dict]:
    owned = [t for t in TITLES if title_owned(st, t)]
    legacy = set(str(name) for name in (st.get("legacy_titles") or []))
    known = {t["name"] for t in owned}
    imported = st.get("legacy_endless_title")
    if imported in legacy and imported not in known:
        owned.append(_legacy_title_record(str(imported)))
        known.add(str(imported))
    for name in sorted(legacy - known):
        owned.append(_legacy_title_record(name))
    return owned


def equip_title(st: Mapping, name: str) -> tuple[bool, str, dict]:
    st2 = copy.deepcopy(dict(st))
    name = str(name or "").strip()
    title = TITLE_MAP.get(name)
    legacy_title = name in set(str(n) for n in (st2.get("legacy_titles") or []))
    if not title and not legacy_title:
        return False, f"没有「{name}」这个称号。可发「#称号」查看。", st2
    if title and not title_owned(st2, title) and not legacy_title:
        return False, f"尚未获得称号「{title['name']}」。", st2
    record = title or _legacy_title_record(name)
    st2["title"] = record["name"]
    return True, (f"已佩戴称号「{record['name']}」：{record['desc']}\n"
                  f"加成：攻/防/血 +{record['atk']:.0%}，道痕 +{record['marks']:.0%}"), st2


def titles_text(st: Mapping) -> str:
    lines = ["--- 称号 ---"]
    cur = title_of(st)
    lines.append(f"当前佩戴：{cur.get('name') or '无'}")
    owned = {t["id"] for t in owned_titles(st)}
    for t in TITLES:
        mark = "✅" if t["id"] in owned else "🔒"
        wear = "（佩戴中）" if cur.get("id") == t["id"] else ""
        need = []
        if t.get("need_layer"):
            need.append(f"最高 {t['need_layer']} 层")
        if t.get("need_clears"):
            need.append(f"通关 {t['need_clears']} 档")
        if t.get("need_server_first"):
            need.append("全服进度第一")
        lines.append(f"{mark} {t['name']}{wear}｜{'、'.join(need)}")
        lines.append(f"    {t['desc']}（攻防血 +{t['atk']:.0%}｜道痕 +{t['marks']:.0%}）")
    legacy_owned = st.get("legacy_endless_title") in set(st.get("legacy_titles") or [])
    if legacy_owned:
        lines.append(f"🏆 {st['legacy_endless_title']}（历史档案称号）")
    lines.append("佩戴：#佩戴称号 名称")
    return "\n".join(lines)


# ---------------------------------------------------------------- 周末免费


def is_weekend(now: float) -> bool:
    return time.gmtime(now + 8 * 3600).tm_wday >= 5


def week_key(now: float) -> str:
    shanghai_date = datetime.datetime.fromtimestamp(
        now + 8 * 3600, datetime.timezone.utc).date()
    y, w, _ = shanghai_date.isocalendar()
    return f"{y}-W{w:02d}"


def weekend_available(st: Mapping, now: float) -> bool:
    return is_weekend(now) and str(st.get("weekend_week") or "") != week_key(now)


def weekend_text(st: Mapping, now: float) -> str:
    key = week_key(now)
    weekend = is_weekend(now)
    used = str(st.get("weekend_week") or "") == key
    lines = ["--- 周末免费 ---", f"今日：{'周末' if weekend else '工作日'}｜本周：{key}"]
    if not weekend:
        lines.append("周末（周六/周日）首次开启劫境免秘钥与心神。")
    elif used:
        lines.append("本周免费额度已用，下次周末再来。")
    else:
        lines.append("本周免费额度可用：开启劫境时自动免秘钥与心神。")
    return "\n".join(lines)


# ---------------------------------------------------------------- 无尽商店


def shop_products(shop_content: Mapping) -> list[dict]:
    return list(shop_content.get("products") or [])


def shop_today(st: Mapping, now: float) -> dict:
    today = time_key(now)
    counts = st.get("shop_counts") if isinstance(st.get("shop_counts"), dict) else {}
    if str(st.get("shop_day") or "") != today:
        counts = {}
    return counts


def shop_limit(product: Mapping, celestial: Mapping) -> int:
    base = int(product.get("dailyLimit", 0) or 0)
    if base <= 0:
        return 0
    rate = float(celestial.get("shop_limit", 1) or 1)
    return max(1, int(-(-base * rate // 1)))


def shop_price(product: Mapping, celestial: Mapping) -> int:
    return max(1, int(float(product.get("price", 0) or 0) * float(celestial.get("shop", 1) or 1)))


def shop_text(st: Mapping, shop_content: Mapping, celestial: Mapping, now: float) -> str:
    counts = shop_today(st, now)
    lines = ["--- 无尽商店 ---",
             f"劫境道痕：{_format_game_number(int(st.get('marks_total', 0) or 0))}｜今日：{time_key(now)}",
             f"天象：{celestial.get('name')}（价格 ×{float(celestial.get('shop', 1) or 1):.2f}）"]
    for p in shop_products(shop_content):
        pid = str(p.get("id"))
        action = str(p.get("action") or "item")
        price = shop_price(p, celestial)
        limit = shop_limit(p, celestial)
        used = int(counts.get(pid, 0) or 0)
        limit_txt = "不限购" if limit <= 0 else f"今日 {used}/{limit}"
        lock = ("" if action == "item"
                else "（购买后引动先天至宝出世）" if action == "clue"
                else "（直接入账纪元积累）" if action == "era"
                else "（暂未开放）")
        qty = int(p.get("quantity", 1) or 1)
        qty_txt = f"×{qty}" if qty > 1 else ""
        lines.append(f"· [{p.get('id')}] {p.get('name')}{qty_txt}｜{_format_game_number(price)} 道痕｜{limit_txt}{lock}")
        lines.append(f"    {p.get('description', '')}")
    lines.append("购买：#无尽购买 编号或名称[*数量]")
    return "\n".join(lines)


def buy_shop(st: Mapping, product_id: str, qty: int, now: float,
             shop_content: Mapping, celestial: Mapping,
             era_doc: Any = None, *, player_doc: Any = None,
             tianjiao_rows: Sequence[Mapping[str, Any]] | None = None,
             plane_data: Mapping[str, Any] | None = None,
             rng: Any = None) -> tuple[bool, str, dict, dict]:
    st2 = copy.deepcopy(dict(st))
    qty = max(1, int(qty or 1))
    key = str(product_id or "").strip()
    product = None
    for p in shop_products(shop_content):
        if str(p.get("id")) == key or str(p.get("name")) == key:
            product = p
            break
    if not product:
        return False, f"商店里没有「{product_id}」。", st2, {}
    action = str(product.get("action") or "item")
    if action not in ("item", "clue", "era", "tianjiao"):
        return False, f"「{product['name']}」对应系统尚未开放，暂不可购买。", st2, {}
    tianjiao_pick: Mapping[str, Any] | None = None
    tianjiao_trace: dict[str, Any] | None = None
    if action == "tianjiao":
        candidates = [row for row in (tianjiao_rows or ())
                      if isinstance(row, Mapping)
                      and str(row.get("name") or row.get("名号") or "").strip()]
        if player_doc is None:
            return False, "天骄位置天机需要玩家档案上下文，购买未扣除道痕。", st2, {}
        if not candidates:
            return False, "诸天暂无可查探的天骄踪迹，购买未扣除道痕。", st2, {}
        chooser = rng or random
        tianjiao_pick = candidates[min(len(candidates) - 1,
                                       max(0, int(chooser.random() * len(candidates))))]
        from . import tianjiao as tianjiao_mod
        tianjiao_name = str(tianjiao_pick.get("name") or tianjiao_pick.get("名号") or "")
        tianjiao_trace = tianjiao_mod.make_trace(
            tianjiao_name, chooser, float(now), tianjiao=tianjiao_pick,
            plane_data=plane_data)
    today = time_key(now)
    counts = shop_today(st2, now)
    st2["shop_day"] = today
    pid = str(product.get("id"))
    limit = shop_limit(product, celestial)
    used = int(counts.get(pid, 0) or 0)
    if limit > 0 and used + qty > limit:
        return False, f"「{product['name']}」今日限购 {limit} 件（已购 {used}）。", st2, {}
    price = shop_price(product, celestial) * qty
    if int(st2.get("marks_total", 0) or 0) < price:
        return False, (f"道痕不足：「{product['name']}」需 {_format_game_number(price)}"
                       f"（持有 {_format_game_number(int(st2.get('marks_total', 0) or 0))}）。"), st2, {}
    st2["marks_total"] = int(st2.get("marks_total", 0) or 0) - price
    counts[pid] = used + qty
    st2["shop_counts"] = counts
    grant = int(product.get("quantity", 1) or 1) * qty
    if action == "clue":
        return True, f"购入「{product['name']}」，耗道痕 {_format_game_number(price)}（余 {_format_game_number(st2['marks_total'])}）。", st2, {}
    if action == "era":
        # 原版 grantEndlessDirectReward（endlessShop.js:105）：era 商品直接入账纪元积累，不入纳戒。
        if era_doc is None:
            return False, f"「{product['name']}」对应系统尚未开放，暂不可购买。", st2, {}
        from . import fashan as fashan_mod
        gained = fashan_mod.add_era(era_doc, grant)
        extra = "" if gained == grant else f"（超出上限，实得 +{gained}）"
        return True, (f"购入「{product['name']}」×{grant}，耗道痕 {_format_game_number(price)}"
                      f"（余 {_format_game_number(st2['marks_total'])}）｜纪元积累 +{gained}{extra}"
                      f"（{fashan_mod.era_of(era_doc)}/{fashan_mod.ERA_CAP}）。"), st2, {}
    if action == "tianjiao":
        from . import tianjiao as tianjiao_mod
        tianjiao_name = str(tianjiao_pick.get("name") or tianjiao_pick.get("名号") or "")
        tianjiao_mod.set_trace(player_doc, tianjiao_name, tianjiao_trace)
        realm = str(tianjiao_pick.get("realm_name") or tianjiao_pick.get("境界") or
                    tianjiao_pick.get("realm") or "未知")
        return True, (
            "【无尽商店·购买成功】\n"
            f"天骄位置天机｜消耗道痕 {_format_game_number(price)}"
            f"（余 {_format_game_number(st2['marks_total'])}）\n"
            "【天骄位置天机·显化】\n"
            f"天机锁定：{tianjiao_name}\n当前境界：{realm}\n"
            f"当前位置：{tianjiao_mod.format_trace(tianjiao_trace)}\n"
            f"踪迹 24 小时内有效，抵达后可发送 #讨伐天骄 {tianjiao_name}"
        ), st2, {}
    return True, (f"购入「{product['name']}」×{grant}，耗道痕 {_format_game_number(price)}"
                  f"（余 {_format_game_number(st2['marks_total'])}）。"), st2, {str(product["name"]): grant}


# ---------------------------------------------------------------- 劫境商人


def refresh_merchant(st: Mapping, shop_content: Mapping, celestial: Mapping,
                     rng: random.Random) -> dict:
    """每层可遇一次行商：4 件随机商品，价格 6-9 折，用未带出的道痕支付。"""
    st2 = copy.deepcopy(dict(st))
    layer = int(st2.get("layer", 0) or 0)
    if st2.get("merchant") and int(st2.get("merchant_layer", 0) or 0) == layer:
        return st2
    pool = [p for p in shop_products(shop_content) if str(p.get("action") or "item") == "item"]
    if not pool:
        return st2
    picks = rng.sample(pool, min(4, len(pool)))
    offers = []
    for p in picks:
        disc = round(rng.uniform(0.6, 0.9), 2)
        price = max(20, int(float(p.get("price", 0) or 0) * disc
                           * float(celestial.get("shop", 1) or 1) * 0.35))
        offers.append({
            "id": p.get("id"), "name": p.get("name"), "price": price,
            "discount": disc, "qty": int(p.get("quantity", 1) or 1),
            "desc": p.get("description", ""),
        })
    st2["merchant"] = offers
    st2["merchant_layer"] = layer
    return st2


def merchant_text(st: Mapping) -> str:
    offers = st.get("merchant") or []
    if not offers:
        return "劫境行商尚未现身（先「#无尽下一关」推进一层）。"
    lines = ["--- 劫境商人 ---",
             f"可用道痕：{_format_game_number(int(st.get('marks', 0) or 0))}（未带出）"]
    for i, o in enumerate(offers, 1):
        lines.append(f"{i}. {o['name']}×{o.get('qty', 1)}｜{_format_game_number(o['price'])} 道痕"
                     f"（{o['discount'] * 10:.1f} 折）")
        lines.append(f"    {o.get('desc', '')}")
    lines.append("购买：#劫境购买 1-4（本层有效）")
    return "\n".join(lines)


def buy_merchant(st: Mapping, idx: int, celestial: Mapping) -> tuple[bool, str, dict, dict]:
    st2 = copy.deepcopy(dict(st))
    offers = list(st2.get("merchant") or [])
    i = int(idx or 0)
    if i < 1 or i > len(offers):
        return False, f"商人只有 1-{len(offers)} 件货。", st2, {}
    offer = offers[i - 1]
    price = int(offer.get("price", 0) or 0)
    if int(st2.get("marks", 0) or 0) < price:
        return False, (f"未带出的道痕不足（{_format_game_number(int(st2.get('marks', 0) or 0))}/{_format_game_number(price)}）。\n"
                       f"提示：道痕需在劫境内使用，撤离后才能进商店。"), st2, {}
    st2["marks"] = int(st2.get("marks", 0) or 0) - price
    offers.pop(i - 1)
    st2["merchant"] = offers
    grant = int(offer.get("qty", 1) or 1)
    return True, (f"购入「{offer['name']}」×{grant}，耗道痕 {_format_game_number(price)}"
                  f"（余 {_format_game_number(st2['marks'])}）。"), st2, {str(offer["name"]): grant}


# ---------------------------------------------------------------- 等级 / 排名


def rank_rows(players: Sequence[Mapping], limit: int = 10) -> list[dict]:
    rows = []
    for p in players:
        ext = p.get("ext") or {}
        st = ext.get("endless") or {}
        if not isinstance(st, Mapping):
            continue
        legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
        old_pair = bool(st) and not any(key in st for key in ("best_layers", "best_total_layer"))
        migrated = migrate_legacy_progress(st, legacy if isinstance(legacy, Mapping) else None,
                                           local_best_pair=old_pair)
        overall = highest_overall_layer(migrated)
        tier = min(len(TIERS), max(1, (overall + MAX_LAYERS - 1) // MAX_LAYERS)) if overall else 1
        layer = overall % MAX_LAYERS or MAX_LAYERS if overall else 0
        marks = int(st.get("marks_earned", st.get("marks_total", 0)) or 0)
        if layer <= 0 and marks <= 0:
            continue
        title_state = normalize_legacy_titles({"ext": ext}, migrated)
        rows.append({"name": p.get("name") or str(p.get("uid", ""))[:8],
                     "tier": tier, "layer": layer, "overall_layer": overall, "marks": marks,
                     "title": title_of(title_state).get("name", "")})
    rows.sort(key=lambda r: (-r["overall_layer"], -r["marks"], r["name"]))
    return rows[:limit]


def board_max_layer(players: Sequence[Mapping]) -> int:
    return max((rank.get("overall_layer", 0) for rank in rank_rows(players, limit=max(10, len(players)))),
               default=0)
