"""悟道与道途（W9-F2）——原版 `apps/User/wudaoRules.js`（规则核心）+
`Level.js wudao / nihuojiushi` + `wudaoTea.js` 的纯函数移植。

原版语义：
- 斩道王者后 `#悟道` 参悟当前己道节点：王者道则→圣道→圣王→大圣→准帝→
  红尘仙道→仙王道则→诸天道则；每节点 targetExp 600~76800，阶段
  初悟(0~1/6)→小成(1/6)→大成(1/2)→圆满(targetExp)。
- 每日 3 次（【大衍悟道丹】可续 1 次）；成功率 `0.7+元神超额×0.05` 封顶 0.95；
  失败按 0~100% 比例损失资源（【悟道古茶】减半、顿悟 +10pp）；顿悟
  `0.02+命格+0.1(茶)` ≤0.25，双倍收益。
- 消耗：潜力=(秘境+仙古)×100、修为=血气 2,000,000×levelSum²、
  灵石 10,000,000×levelSum、寿元 20万~12亿（按节点）。
- 收益 = base ×(1+体质/时代/天资/功法/命格/理想 0.2 加成，clamp 0.5~2.5)
  ×随机 0.9~1.1；`#悟道古茶` 消耗后下次悟道生效。

本移植（shortcut）：
- 潜力 = 100×(节点序+1)（原版按秘境+仙古等级，本移植无独立等级轨）；
  修为=血气 = 2,000×levelSum²、灵石 = 10,000×levelSum（÷1000）；
  节点寿元 200~1,200,000 年（原 20万~12亿 ÷1000），寿元不足直接拒绝。
- 元神超额 = `yuanshen.level_of(doc)` − 节点元神需求（原版为元神值档位）。
- 体质加成取六档圣体系数（+5%~+45%），功法加成取 `trib.best_stage` 数值档；
  时代/天资/理想加成暂不接入（shortcut）。
- 道伤联动：成功率 −chance_penalty、收益 ×dao_multiplier（复用 zhengdao）。
- `#悟道古茶` 折算为消耗 1 枚置一次性 buff，下次悟道结算时消耗。
"""

from __future__ import annotations
try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
from .clock import day_key

import math
import random
import time
from typing import Any, Mapping

from .wallet import authority as _authority
from .player import PlayerDoc

EXT_KEY = "wudao"

DAILY_LIMIT = 3
DAILY_EXTEND_ITEM = "大衍悟道丹"
TEA_ITEM = "悟道古茶叶"
TEA_ITEMS = (TEA_ITEM, "悟道茶叶", "悟道古茶树", "悟道古茶")
BASE_CHANCE = 0.70
CHANCE_CAP = 0.95
INSIGHT_BASE = 0.02
INSIGHT_TEA = 0.10
INSIGHT_CAP = 0.25
GAIN_CLAMP = (0.5, 2.5)

# 节点表：name, targetExp, 寿元(年,原值÷1000), 元神需求, 基础收益
DAO_NODES: tuple[dict[str, Any], ...] = (
    {"name": "王者道则", "exp": 600, "shouyuan": 200, "yuan_min": 2, "gain": 20},
    {"name": "圣道", "exp": 1200, "shouyuan": 5_000, "yuan_min": 3, "gain": 40},
    {"name": "圣王道则", "exp": 2400, "shouyuan": 10_000, "yuan_min": 4, "gain": 80},
    {"name": "大圣道则", "exp": 4800, "shouyuan": 20_000, "yuan_min": 5, "gain": 160},
    {"name": "准帝道则", "exp": 9600, "shouyuan": 150_000, "yuan_min": 6, "gain": 320},
    {"name": "红尘仙道", "exp": 19200, "shouyuan": 300_000, "yuan_min": 8, "gain": 640},
    {"name": "仙王道则", "exp": 38400, "shouyuan": 600_000, "yuan_min": 9, "gain": 1280},
    {"name": "诸天道则", "exp": 76800, "shouyuan": 1_200_000, "yuan_min": 10, "gain": 2560},
)

# Fixed 04af6a9a7ec11e700a0aedb85a5981e48826035c: apps/User/wudaoRules.js.
# IDs, thresholds, and gains are source values; resource magnitudes use the existing port scale.
XIANGU_DAO_NODES: tuple[dict[str, Any], ...] = (
    {"realm_id": 9, "key": "trueGodLaw", "name": "真神法则", "exp": 600,
     "shouyuan": 200_000, "yuan_min": 2, "gain": 20},
    {"realm_id": 10, "key": "godKingPrinciple", "name": "神王道则", "exp": 1_200,
     "shouyuan": 200_000, "yuan_min": 2, "gain": 40},
    {"realm_id": 11, "key": "heavenlyRule", "name": "天规", "exp": 2_400,
     "shouyuan": 200_000, "yuan_min": 3, "gain": 80},
    {"realm_id": 12, "key": "mysteriousVoid", "name": "玄虚", "exp": 4_800,
     "shouyuan": 200_000, "yuan_min": 4, "gain": 160},
    {"realm_id": 13, "key": "onlySelf", "name": "唯我", "exp": 9_600,
     "shouyuan": 200_000, "yuan_min": 5, "gain": 320},
    {"realm_id": 14, "key": "originReturn", "name": "归元", "exp": 19_200,
     "shouyuan": 200_000, "yuan_min": 6, "gain": 640},
    {"realm_id": 15, "key": "supreme", "name": "无上", "exp": 38_400,
     "shouyuan": 200_000, "yuan_min": 7, "gain": 1_280},
    {"realm_id": 20, "key": "emperorLightPrototype", "name": "诸天古则", "exp": 76_800,
     "shouyuan": 1_200_000_000, "yuan_min": 10, "gain": 2_560},
)

# 体质悟道加成（wudaoRules 体质表）
PHYSIQUE_BONUS: tuple[tuple[str, float], ...] = (
    ("先天混沌圣体道胎", 1.45), ("混沌体", 1.35), ("先天圣体道胎", 1.30),
    ("先天道胎", 1.25), ("大成·荒古圣体", 1.10), ("小成·荒古圣体", 1.05),
)

STAGE_NAMES = ("未悟", "初悟", "小成", "大成", "圆满")


def _defaults() -> dict[str, Any]:
    return {"exp": {}, "day": "", "count": 0, "tea": False,
            "completed": [], "last_at": 0.0}


def save(doc: Any, st: Mapping[str, Any]) -> None:
    ext = getattr(doc, "ext", None)
    if isinstance(ext, dict):
        ext[EXT_KEY] = dict(st)


def state_of(doc: Any) -> dict[str, Any]:
    ext = getattr(doc, "ext", None)
    raw = ext.get(EXT_KEY) if isinstance(ext, dict) else None
    st = _defaults()
    if isinstance(raw, dict):
        st.update(raw)
    if not isinstance(st.get("exp"), dict):
        st["exp"] = {}
    if not isinstance(st.get("completed"), list):
        st["completed"] = []
    st["count"] = int(st.get("count", 0) or 0)
    return st


def xiangu_state_of(doc: Any) -> dict[str, Any]:
    """Load independent仙古道途 progress, migrating its preserved original shape once."""
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        return {"exp": {}, "day": "", "count": 0, "last_at": 0.0}
    raw = ext.get("xiangu_dao")
    if not isinstance(raw, dict):
        legacy = ext.get("legacy_source")
        old = legacy.get("仙古道途") if isinstance(legacy, Mapping) else None
        old = old if isinstance(old, Mapping) else {}
        daily = old.get("daily") if isinstance(old.get("daily"), Mapping) else {}
        raw = {"exp": dict(old.get("stages") or {}), "day": str(daily.get("date") or ""),
               "count": daily.get("count", 0), "last_at": 0.0}
    st = dict(raw)
    if not isinstance(st.get("exp"), dict):
        st["exp"] = {}
    st["count"] = max(0, int(st.get("count", 0) or 0))
    st["completed"] = [node["key"] for node in XIANGU_DAO_NODES
                       if int(st["exp"].get(node["key"], 0) or 0) >= node["exp"]]
    ext["xiangu_dao"] = st
    return st


def selected_route(doc: Any) -> str:
    """Mirror fixed-source getRealmAuthorityPath ordering."""
    ext = getattr(doc, "ext", {}) or {}
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    chosen = str((ext.get("extra_track") or ext.get("cultivation_path")
                  or (legacy.get("额外体系") if isinstance(legacy, Mapping) else "")) or "")
    if chosen in ("mijing", "xiangu", "huafen"):
        return chosen
    from . import extra_cultivation
    levels = extra_cultivation.levels_of(doc)
    mijing = levels["mijing"]
    xiangu = extra_cultivation.authority_level(doc, "xiangu") + 1
    huafen = extra_cultivation.authority_level(doc, "huafen") + 1
    if levels["huafen"] > 1 and huafen >= max(mijing, xiangu):
        return "huafen"
    return "xiangu" if xiangu > mijing else "mijing"


def _day_key(now: float) -> str:
    return day_key(now).replace("-", "")


def _node_exp(st: Mapping[str, Any], name: str) -> int:
    return int((st.get("exp") or {}).get(name, 0) or 0)


def current_node(st: Mapping[str, Any]) -> dict[str, Any] | None:
    """当前参悟节点：第一个未圆满的。"""
    done = set(st.get("completed") or [])
    for node in DAO_NODES:
        if node["name"] not in done:
            return node
    return None


def mijing_gate_state(doc: Any, realm_id: int) -> dict[str, Any]:
    """Original Mijing route gates for thunder, Red Dust, and Immortal King stages."""
    index = {11: 0, 12: 1, 13: 2, 14: 3, 15: 4, 17: 5, 18: 6, 19: 7}.get(
        int(realm_id))
    if index is None:
        return {"ok": True, "rule": None, "exp": 0, "target": 0}
    node = DAO_NODES[index]
    state = state_of(doc)
    progress = (int(node["exp"]) if str(node["name"]) in set(state.get("completed") or [])
                else min(int(node["exp"]), max(0, _node_exp(state, str(node["name"])))) )
    return {"ok": progress >= int(node["exp"]), "rule": node,
            "exp": progress, "target": int(node["exp"])}


def free_enlightenment(doc: PlayerDoc, world: Mapping[str, Any], now: float,
                       rng: random.Random | None = None) -> str:
    """Source Bodhi effect: free guaranteed doubled progress on the selected DAO route."""
    from . import extra_cultivation, flower
    rng = rng or random.Random(f"{doc.uid}:bodhi-wudao:{int(now)}")
    route = selected_route(doc)
    if route == "xiangu":
        levels = extra_cultivation.levels_of(doc)
        level = int(levels["xiangu"])
        node = next((row for row in XIANGU_DAO_NODES if int(row["realm_id"]) == level), None)
        if node is None:
            return "仙古道途当前没有可悟道的节点。"
        st = xiangu_state_of(doc)
        exp = st.setdefault("exp", {})
        key = str(node["key"])
        progress = min(int(node["exp"]), max(0, int(exp.get(key, 0) or 0)))
        if progress >= int(node["exp"]):
            return f"【{node['name']}】已圆满，仙古道途进度未变化。"
        from .trib import best_stage
        gain = _source_free_gain(doc, node, rng, best_stage(doc)[3], world, now)
        exp[key] = min(int(node["exp"]), progress + gain)
        st["completed"] = [row["key"] for row in XIANGU_DAO_NODES
                            if int(exp.get(row["key"], 0) or 0) >= int(row["exp"])]
        doc.ext["xiangu_dao"] = st
        return f"顿悟成功：{node['name']} 仙古道途进度 +{gain}（无条件、无消耗）。"
    if route == "huafen":
        st = flower.state_of(doc)
        if st is None:
            return "尚未踏上花粉路，本次未增加花粉道途进度。"
        level = int(st.get("level", 1) or 1)
        rule = flower.DAO_RULES.get(level)
        if not rule:
            return f"花粉境「{flower.level_name(level)}」当前无可悟道节点。"
        progress, target = flower.dao_progress(st, level)
        if progress >= target:
            return f"【{rule[0]}】已圆满，花粉道途进度未变化。"
        mult = 1.0 + 0.03 * len(st.get("extremes") or [])
        mult *= _source_wudao_multiplier(doc, world, now)
        gain = max(1, int(rule[2] * rng.uniform(0.9, 1.1) * mult * 2))
        st.setdefault("dao", {})[str(level)] = min(target, progress + gain)
        flower.set_state(doc, st)
        return f"顿悟成功：{rule[0]} 花粉道韵 +{gain}（无条件、无消耗）。"
    st = state_of(doc)
    node = current_node(st)
    if node is None:
        return "八重己道尽皆圆满，己道进度未变化。"
    idx = next(i for i, row in enumerate(DAO_NODES) if row["name"] == node["name"])
    progress = min(int(node["exp"]), _node_exp(st, str(node["name"])))
    if progress >= int(node["exp"]):
        return f"【{node['name']}】已圆满，己道进度未变化。"
    from .trib import best_stage
    gain = _source_free_gain(doc, node, rng, best_stage(doc)[3], world, now)
    st["exp"][node["name"]] = min(int(node["exp"]), progress + gain)
    if st["exp"][node["name"]] >= int(node["exp"]):
        st["completed"] = list(dict.fromkeys([*(st.get("completed") or []), node["name"]]))
    save(doc, st)
    return f"顿悟成功：{node['name']} 己道进度 +{gain}（无条件、无消耗）。"


def _source_free_gain(doc: PlayerDoc, node: Mapping[str, Any], rng: random.Random,
                      technique_mult: float, world: Mapping[str, Any], now: float) -> int:
    """Mirror the ported route gain factors; enlightenment itself is guaranteed/doubled."""
    from . import era
    from .mingge import signed_bonus
    era_state = era.state_of(int(world.get("years_total", 0) or 0))
    aptitude = str((doc.ext.get("legacy_aptitude") or {}).get("name") or
                   (doc.ext.get("legacy_source") or {}).get("天资等级") or "")
    aptitude_bonus = {"无演无尽": .30, "万古无双": .25, "绝世天骄": .20,
                      "旷世奇才": .15, "天纵之资": .10, "超凡资质": .05,
                      "平庸之资": 0, "先天不足": -.10, "天弃之人": -.20,
                      "生而愚痴": -.25}.get(aptitude, 0.0)
    bonus = (_physique_mult(doc) - 1.0 + float(era_state.get("wudao_rate", 0) or 0)
             + aptitude_bonus + (max(0.0, technique_mult - 1.0))
             + max(-.5, min(1.0, signed_bonus(doc, "悟道收益"))))
    mult = max(.5, min(2.5, 1.0 + bonus)) * _source_wudao_multiplier(doc, world, now)
    try:
        from . import zhengdao
        mult *= zhengdao.effects(doc, now)["dao_multiplier"]
    except (KeyError, TypeError, ValueError):
        pass
    return max(1, int(int(node["gain"]) * mult * rng.uniform(.9, 1.1) * 2))


def _source_wudao_multiplier(doc: PlayerDoc, world: Mapping[str, Any], now: float) -> float:
    from . import xtzb
    return xtzb.wudao_mult(doc, world, now)


def stage_of(node_exp: int, target: int) -> str:
    if node_exp >= target:
        return STAGE_NAMES[4]
    ratio = node_exp / max(1, target)
    if ratio >= 0.5:
        return STAGE_NAMES[3]
    if ratio >= 1 / 6:
        return STAGE_NAMES[2]
    if ratio > 0:
        return STAGE_NAMES[1]
    return STAGE_NAMES[0]


def _level_sum(doc: Any) -> int:
    return (int(getattr(doc, "realm_index", 0) or 0)
            + int(getattr(doc, "physique_index", 0) or 0) + 2)


def _physique_mult(doc: Any) -> float:
    lg = (getattr(doc, "ext", {}) or {}).get("linggen")
    name = str(lg.get("name") or "") if isinstance(lg, dict) else ""
    for key, mult in PHYSIQUE_BONUS:
        if key in name:
            return mult
    return 1.0


def _aptitude_bonus(doc: Any) -> float:
    from .activity import aptitude_wudao_bonus
    return aptitude_wudao_bonus(doc)


def costs_of(doc: Any, node_idx: int) -> dict[str, int]:
    """单次悟道消耗。潜力/修为/血气/灵石按 levelSum；寿元按节点表。"""
    ls = _level_sum(doc)
    base_shouyuan = int(DAO_NODES[node_idx]["shouyuan"])
    try:
        from .mingge import effects_of
        effects = effects_of(doc)
        shouyuan_mult = min(3.0, max(0.0,
            1.0 - float(effects.get("悟道寿元消耗减少", 0) or 0)
            + float(effects.get("悟道寿元消耗增加", 0) or 0)))
    except (TypeError, ValueError):
        shouyuan_mult = 1.0
    return {
        "potential": 100 * (node_idx + 1),
        "exp": 2_000 * ls * ls,
        "xueqi": 2_000 * ls * ls,
        "stones": 10_000 * ls,
        "shouyuan": int(math.ceil(base_shouyuan * shouyuan_mult)),
    }


def xiangu_costs_of(doc: Any) -> dict[str, int]:
    """Fixed-source XIANGU costs with this port's established ÷1000 unit scale."""
    from . import extra_cultivation
    levels = extra_cultivation.levels_of(doc)
    level_sum = int(levels["mijing"]) + int(levels["xiangu"])
    try:
        from .mingge import effects_of
        effects = effects_of(doc)
        life_mult = min(2.0, max(0.5,
            1.0 - float(effects.get("悟道寿元消耗减少", 0) or 0)
            + float(effects.get("悟道寿元消耗增加", 0) or 0)))
    except (TypeError, ValueError):
        life_mult = 1.0
    return {
        "potential": 100 * level_sum,
        "exp": 2_000 * level_sum * level_sum,
        "xueqi": 2_000 * level_sum * level_sum,
        "shouyuan": int(math.ceil(200 * level_sum * life_mult)),
        "spirit": 10_000 * level_sum,
    }


def attempt_xiangu(doc: PlayerDoc, inv: Mapping[str, int], now: float,
                   rng: random.Random) -> tuple[bool, str, dict[str, int]]:
    """Resolve only the source XIANGU node at its current independent track level."""
    from . import extra_cultivation, lifespan, yuanshen
    level = extra_cultivation.level_of(doc, "xiangu")
    node = next((row for row in XIANGU_DAO_NODES if row["realm_id"] == level), None)
    if node is None:
        if 16 <= level < 20:
            return False, "仙道已成：当前仙古境界无悟道阶段。", {}
        return False, f"仙古境界第 {level} 境尚未开放悟道阶段。", {}

    path = xiangu_state_of(doc)
    progress = min(int(node["exp"]), max(0, int(path["exp"].get(node["key"], 0) or 0)))
    if progress >= int(node["exp"]):
        return False, (f"【{node['name']}·圆满】已臻圆满，可冲击{node['next']}；"
                       "当前法则不会在渡劫时消耗。"), {}

    ys_level = yuanshen.level_of(doc)
    current_yuanshen = int(ys_level) if ys_level is not None else -1
    if current_yuanshen < int(node["yuan_min"]):
        from .yuanshen import LEVEL_NAMES
        required = LEVEL_NAMES[int(node["yuan_min"])]
        current = "尚未凝练元神" if ys_level is None else LEVEL_NAMES[int(ys_level)]
        return False, (f"【元神境界不足·{node['name']}难悟】\n当前元神：{current}\n"
                       f"悟道要求：{required}\n请先使用 #凝练元神 提升元神境界。"), {}

    wound = 0.0
    try:
        from . import zhengdao as dz_mod
        wound = dz_mod.peek(doc)
        if wound >= 3.0:
            return False, f"身负道伤 {wound:.1f} ≥3，神识浑浊无法参悟——先祛伤。", {}
    except (AttributeError, TypeError, ValueError):
        pass

    day = _day_key(now)
    if path.get("day") != day:
        path["day"], path["count"] = day, 0
    delta: dict[str, int] = {}
    if path["count"] >= DAILY_LIMIT:
        if int((inv or {}).get(DAILY_EXTEND_ITEM, 0) or 0) < 1:
            return False, (f"今日悟道 {DAILY_LIMIT} 次已尽，神识疲惫。"
                           f"可服用【{DAILY_EXTEND_ITEM}】续 1 次。"), {}
        delta[DAILY_EXTEND_ITEM] = -1

    costs = xiangu_costs_of(doc)
    ext = getattr(doc, "ext", {})
    potential = int(float(ext.get("potential", 0) or 0))
    blood = int(float(ext.get("xueqi", 0) or 0))
    life_now = lifespan.shouyuan_of(doc)
    spirit = yuanshen.ensure(doc)
    spirit_cur = int(spirit.get("cur", 0) or 0)
    if potential < costs["potential"]:
        return False, f"仙道潜力不足：需 {_format_game_number(costs['potential'])} 点（现有 {_format_game_number(potential)}）。", {}
    if int(doc.exp) < costs["exp"] or blood < costs["xueqi"]:
        return False, (f"悟道需修为与血气各 {_format_game_number(costs['exp'])}（当前 "
                       f"{_format_game_number(int(doc.exp))} / {_format_game_number(blood)}）。"), {}
    if life_now <= costs["shouyuan"]:
        return False, (f"参悟一次需燃烧 {_format_game_number(costs['shouyuan'])} 年寿元（现有 {_format_game_number(life_now)}）——"
                       "寿元将尽，先服寿命丹。"), {}
    if spirit_cur < costs["spirit"]:
        return False, f"悟道需元神 {_format_game_number(costs['spirit'])}（当前 {_format_game_number(spirit_cur)}）。", {}

    main_state = state_of(doc)  # 古茶准备状态共用，路线进度各自独立。
    use_tea = bool(main_state.get("tea"))
    tea_item = next((name for name in TEA_ITEMS
                     if int((inv or {}).get(name, 0) or 0) > 0), "")
    if not use_tea and tea_item:
        delta[tea_item] = delta.get(tea_item, 0) - 1
        use_tea = True
    main_state["tea"] = False
    save(doc, main_state)

    chance = min(CHANCE_CAP, BASE_CHANCE + max(0, current_yuanshen - int(node["yuan_min"])) * 0.05)
    try:
        from . import zhengdao as dz_mod
        effects = dz_mod.effects(doc, now)
        chance = max(0.05, chance - effects["chance_penalty"])
        dao_mult = effects["dao_multiplier"]
    except (AttributeError, KeyError, TypeError, ValueError):
        dao_mult = 1.0
    won = rng.random() < chance
    loss_rate = 1.0 if won else int(rng.random() * 101) / 100 * (0.5 if use_tea else 1.0)
    spent = {key: int(value * loss_rate) for key, value in costs.items()}
    ext["potential"] = potential - spent["potential"]
    doc.exp = int(doc.exp) - spent["exp"]
    ext["xueqi"] = blood - spent["xueqi"]
    lifespan.spend(doc, spent["shouyuan"])
    spirit["cur"] = spirit_cur - spent["spirit"]
    yuanshen.save(doc, spirit)
    path["count"] = int(path["count"]) + 1
    path["last_at"] = now
    state_of(doc)

    if not won:
        ext["xiangu_dao"] = path
        loss_pct = loss_rate * 100
        return True, (f"【悟道·{node['name']}·失败】识海震荡，道则方聚又散。\n"
                     f"成功率：{chance:.0%}｜资源损失：{loss_pct:.1f}%"
                     f"{'（古茶护道，损失减半）' if use_tea else ''}\n"
                     f"潜力 -{_format_game_number(spent['potential'])}｜修为 -{_format_game_number(spent['exp'])}｜血气 -{_format_game_number(spent['xueqi'])}\n"
                     f"寿元 -{_format_game_number(spent['shouyuan'])} 年｜元神 -{_format_game_number(spent['spirit'])}（道途进度不变）"), delta

    try:
        from .mingge import signed_bonus
        fate_gain = signed_bonus(doc, "悟道收益")
        insight_bonus = signed_bonus(doc, "顿悟概率")
    except (TypeError, ValueError):
        fate_gain = insight_bonus = 0.0
    try:
        from . import trib
        technique_mult = float(trib.best_stage(doc)[3])
    except (AttributeError, IndexError, TypeError, ValueError):
        technique_mult = 1.0
    mult = max(GAIN_CLAMP[0], min(GAIN_CLAMP[1],
               _physique_mult(doc) * (1 + _aptitude_bonus(doc)) * technique_mult
               * dao_mult * max(0.0, 1.0 + fate_gain)))
    mult *= rng.uniform(0.9, 1.1)
    epiphany = rng.random() < min(INSIGHT_CAP, INSIGHT_BASE + INSIGHT_TEA * use_tea + insight_bonus)
    if epiphany:
        mult *= 2.0
    gain = max(1, int(node["gain"] * mult))
    path["exp"][node["key"]] = min(int(node["exp"]), progress + gain)
    if path["exp"][node["key"]] >= int(node["exp"]):
        path["completed"] = list(path.get("completed") or []) + [node["key"]]
    ext["xiangu_dao"] = path
    done = (f"\n≡ 【{node['name']}】圆满！可冲击{node['next']}。"
            if node["key"] in path["completed"] else "")
    return True, (f"【悟道 · {node['name']}】{'顿悟！道则如江河灌顶' if epiphany else '静参道则，有所精进'}"
                  f"（成功率 {chance:.0%}）\n道则进度 {path['exp'][node['key']]}/{node['exp']}"
                  f"｜收益 +{gain}{'（双倍）' if epiphany else ''}{done}\n"
                  f"潜力 -{_format_game_number(spent['potential'])}｜修为血气各 -{_format_game_number(spent['exp'])}｜"
                  f"寿元 -{_format_game_number(spent['shouyuan'])} 年｜元神 -{_format_game_number(spent['spirit'])}"), delta


def attempt(doc: PlayerDoc, inv: Mapping[str, int], now: float | None = None,
            rng: random.Random | None = None, route: str = "mijing") -> tuple[bool, str, dict[str, int]]:
    """#悟道：按选中路线参悟当前道则；Mijing behavior remains the existing port path."""
    now = time.time() if now is None else float(now)
    rng = rng or random.Random()
    if route == "xiangu":
        return attempt_xiangu(doc, inv, now, rng)
    st = state_of(doc)
    node = current_node(st)
    if node is None:
        return False, "八重己道尽皆圆满——道途已至尽头，可问 #我的道途 回顾。", {}
    idx = next(i for i, n in enumerate(DAO_NODES) if n["name"] == node["name"])

    # 门槛：斩道级权柄
    if _authority(doc) < 10:
        return False, "悟道需先历【斩道】之境（权柄 ≥10）——先 #渡斩道雷劫。", {}
    try:
        from . import zhengdao as _dz
        w = _dz.peek(doc)
        if w >= 3.0:
            return False, f"身负道伤 {w:.1f} ≥3，神识浑浊无法参悟——先祛伤。", {}
    except Exception:
        pass

    # 每日次数
    day = _day_key(now)
    if st.get("day") != day:
        st["day"] = day
        st["count"] = 0
    delta: dict[str, int] = {}
    if st["count"] >= DAILY_LIMIT:
        have = int((inv or {}).get(DAILY_EXTEND_ITEM, 0) or 0)
        if have < 1:
            return False, (f"今日悟道 {DAILY_LIMIT} 次已尽，神识疲惫。"
                           f"可服用【{DAILY_EXTEND_ITEM}】续 1 次。"), {}
        delta[DAILY_EXTEND_ITEM] = -1

    # 消耗与门槛
    c = costs_of(doc, idx)
    pot = int(float((getattr(doc, "ext", {}) or {}).get("potential", 0) or 0))
    xueqi = int(float((getattr(doc, "ext", {}) or {}).get("xueqi", 0) or 0))
    shouyuan = int(float((getattr(doc, "ext", {}) or {}).get("shouyuan", 0) or 0))
    if pot < c["potential"]:
        return False, f"仙道潜力不足：需 {c['potential']} 点（现有 {pot}）。", {}
    if int(getattr(doc, "exp", 0) or 0) < c["exp"] or xueqi < c["xueqi"]:
        return False, (f"悟道需修为与血气各 {_format_game_number(c['exp'])}（当前 "
                       f"{_format_game_number(int(getattr(doc, 'exp', 0) or 0))} / {_format_game_number(xueqi)}）。"), {}
    if int(getattr(doc, "stones", 0) or 0) < c["stones"]:
        return False, f"悟道需灵石 {_format_game_number(c['stones'])}（现有 {_format_game_number(int(getattr(doc, 'stones', 0) or 0))}）。", {}
    if shouyuan <= c["shouyuan"]:
        return False, (f"参悟一次需燃烧 {_format_game_number(c['shouyuan'])} 年寿元（现有 {_format_game_number(shouyuan)}）——"
                       "寿元将尽，先服寿命丹。"), {}

    # 古茶 buff：本次结算消耗
    use_tea = bool(st.get("tea"))
    if not use_tea:
        tea_item = next((name for name in TEA_ITEMS
                         if int((inv or {}).get(name, 0) or 0) > 0), "")
        if tea_item:
            delta[tea_item] = delta.get(tea_item, 0) - 1
            use_tea = True
    st["tea"] = False

    # 扣资源
    ext = getattr(doc, "ext", {})
    ext["potential"] = pot - c["potential"]
    from .lifespan import spend as spend_lifespan
    spend_lifespan(doc, c["shouyuan"])
    doc.exp = int(getattr(doc, "exp", 0) or 0) - c["exp"]
    ext["xueqi"] = xueqi - c["xueqi"]
    doc.stones = int(getattr(doc, "stones", 0) or 0) - c["stones"]

    # 成功率 / 收益
    chance = BASE_CHANCE
    excess = 0
    try:
        from . import yuanshen as _ys
        lv = _ys.level_of(doc)
        excess = max(0, (int(lv) if lv is not None else 0) - int(node["yuan_min"]))
    except Exception:
        pass
    chance = min(CHANCE_CAP, chance + excess * 0.05)
    try:
        from . import zhengdao as _dz
        e = _dz.effects(doc, now)
        chance = max(0.05, chance - e["chance_penalty"])
        dao_mult = e["dao_multiplier"]
    except Exception:
        dao_mult = 1.0
    try:
        from .mingge import signed_bonus as _mingge_bonus
        dao_mult *= max(0.0, 1.0 + _mingge_bonus(doc, "悟道收益"))
    except (TypeError, ValueError):
        pass
    try:
        from .plane_events import sign_bonus as _sign_bonus
        dao_mult *= 1.0 + _sign_bonus(doc, "悟道收益", now)
    except (TypeError, ValueError):
        pass
    won = rng.random() < chance
    st["count"] = int(st["count"]) + 1
    st["last_at"] = now
    if not won:
        frac = rng.random() * (0.5 if use_tea else 1.0)
        refund_exp = int(c["exp"] * (1 - frac))
        refund_stones = int(c["stones"] * (1 - frac))
        doc.exp += refund_exp
        ext["xueqi"] = xueqi - c["xueqi"] + int(c["xueqi"] * (1 - frac))
        doc.stones += refund_stones
        save(doc, st)
        return True, (f"【悟道 · {node['name']}】神游太虚，道则晦暗——参悟失败。\n"
                      f"成功率 {chance:.0%}｜损失 {frac:.0%}：修为 -{_format_game_number(c['exp'] - refund_exp)}、"
                      f"灵石 -{_format_game_number(c['stones'] - refund_stones)}（潜力与寿元不退）"
                      + ("｜古茶护道，损失减半" if use_tea else "")), delta

    try:
        from .mingge import signed_bonus as _mingge_bonus
        fate_insight = _mingge_bonus(doc, "顿悟概率")
    except (TypeError, ValueError):
        fate_insight = 0.0
    insight_p = min(INSIGHT_CAP, INSIGHT_BASE + (INSIGHT_TEA if use_tea else 0.0)
                    + fate_insight)
    epiphany = rng.random() < insight_p
    try:
        from . import trib as _tb
        prof_mult = float(_tb.best_stage(doc)[3])
    except Exception:
        prof_mult = 1.0
    mult = max(GAIN_CLAMP[0], min(GAIN_CLAMP[1],
               _physique_mult(doc) * (1 + _aptitude_bonus(doc)) * prof_mult * dao_mult)) * rng.uniform(0.9, 1.1)
    if epiphany:
        mult *= 2.0
    gain = max(1, int(node["gain"] * mult))
    cur = _node_exp(st, node["name"])
    st["exp"][node["name"]] = cur + gain
    done_msg = ""
    if st["exp"][node["name"]] >= node["exp"]:
        st["completed"] = list(st.get("completed") or []) + [node["name"]]
        done_msg = f"\n≡ 【{node['name']}】圆满！己道再进一步。"
    save(doc, st)
    head = "顿悟！道则如江河灌顶" if epiphany else "静参道则，有所精进"
    return True, (f"【悟道 · {node['name']}】{head}（成功率 {chance:.0%}）\n"
                  f"道则进度 {_node_exp(st, node['name'])}/{node['exp']}"
                  f"｜收益 +{gain}{'（双倍）' if epiphany else ''}"
                  f"｜潜力 -{c['potential']}、寿元 -{_format_game_number(c['shouyuan'])} 年{done_msg}"), delta


def tea(doc: Any, inv: Mapping[str, int]) -> tuple[bool, str, dict[str, int]]:
    """#悟道古茶：消耗原版认可的古茶物品，置下次悟道状态。"""
    st = state_of(doc)
    if st.get("tea"):
        return False, "悟道古茶之力已在体内酝酿，下次 #悟道 自动生效。", {}
    item = next((name for name in TEA_ITEMS if int((inv or {}).get(name, 0) or 0) > 0), "")
    if not item:
        return False, f"纳戒中没有悟道古茶（{ ' / '.join(TEA_ITEMS[:-1]) }）。", {}
    st["tea"] = True
    save(doc, st)
    return True, "【悟道古茶】茶汤入喉，神台清明——下次 #悟道 损失减半、顿悟 +10%。", {item: -1}


def _stage_label(st: Mapping[str, Any], node: Mapping[str, Any]) -> str:
    return stage_of(_node_exp(st, node["name"]), node["exp"])



def panel(doc: Any, now: float | None = None) -> str:
    """#我的道途: display the selected cultivation route's actual DAO state."""
    now = time.time() if now is None else float(now)
    from . import extra_cultivation
    route = extra_cultivation.active_route(doc)
    if route == "xiangu":
        level = extra_cultivation.level_of(doc, "xiangu")
        path = xiangu_state_of(doc)
        node = next((row for row in XIANGU_DAO_NODES if int(row["realm_id"]) == level), None)
        lines = ["--- 仙古今世法·悟道 ---", f"仙古境界：第 {level} 境"]
        if node is None:
            lines.append("当前仙古境界没有单独的悟道节点；后续关隘依该境专属路线推进。")
        else:
            current = min(int(node["exp"]), max(0, int(path["exp"].get(node["key"], 0) or 0)))
            costs = xiangu_costs_of(doc)
            lines.append(f"当前节点：【{node['name']}】{stage_of(current, int(node['exp']))}｜道则 {current}/{node['exp']}")
            lines.append("单次资源参考："
                         f"潜力 {costs['potential']}｜修为/血气各 {_format_game_number(costs['exp'])}｜"
                         f"寿元 {_format_game_number(costs['shouyuan'])} 年｜元神 {_format_game_number(costs['spirit'])}")
            lines.append(f"今日已悟 {path.get('count', 0)}/{DAILY_LIMIT} 次。")
        completed = [row["name"] for row in XIANGU_DAO_NODES
                     if int(path["exp"].get(row["key"], 0) or 0) >= int(row["exp"])]
        if completed:
            lines.append("已圆满：" + "、".join(completed))
        lines.append("用法：#悟道 ｜ #我的道途")
        return "\n".join(lines)
    if route == "huafen":
        from . import flower
        return flower.panel(doc, now)

    st = state_of(doc)
    node = current_node(st)
    shouyuan = int(float((getattr(doc, "ext", {}) or {}).get("shouyuan", 0) or 0))
    lines = ["--- 我的道途 ---",
             f"真实寿元：{_format_game_number(shouyuan)} 年（悟道会燃烧寿元，量入为出）"]
    if node is None:
        lines.append("八重己道尽皆圆满——红尘仙道已至尽头。")
    else:
        idx = next(i for i, n in enumerate(DAO_NODES) if n["name"] == node["name"])
        c = costs_of(doc, idx)
        cur = _node_exp(st, node["name"])
        lines.append(f"当前节点：【{node['name']}】{stage_of(cur, node['exp'])}"
                     f"｜道则 {cur}/{node['exp']}")
        lines.append(f"单次消耗：潜力 {c['potential']}｜修为血气各 {_format_game_number(c['exp'])}"
                     f"｜灵石 {_format_game_number(c['stones'])}｜寿元 {_format_game_number(c['shouyuan'])} 年")
        lines.append(f"今日已悟 {st.get('count', 0)}/{DAILY_LIMIT} 次"
                     f"｜古茶：{'已酝酿' if st.get('tea') else '未服'}")
    done = list(st.get("completed") or [])
    if done:
        lines.append("已圆满：" + "、".join(done))
    lines.append("用法：#悟道 ｜ #悟道古茶 ｜ #我的道途")
    return "\n".join(lines)
