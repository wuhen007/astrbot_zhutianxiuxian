"""世界 Boss：轮次递进的共享实体（纯函数部分，无 IO）。

对齐原版 apps/Boss/BOSS.js 的核心规则：
- 幻影属性 = 讨伐者属性 × (0.8 + 0.6×随机)，人人打的是"自己的妖王幻影"
- 胜：对 Boss 本体伤害 = 上限×5% + Harm(攻×0.85, 幻影防)×6
- 负：上限×3% + Harm(攻×0.85, 幻影防)×4
- 参战门槛：当前血量 > 上限×10%
- 击杀者额外奖励（原版固定 100w → 这里改为奖池加成比例，可配）
轮次递进：血量/奖池 = 基数 × 1.5^(轮次-1)。
"""

from __future__ import annotations

import random
import time
from collections.abc import Mapping

from .battle import Unit, harm

BASE_HEALTH = 1_000_000
BASE_REWARD = 500_000
GROWTH = 1.5
SHADOW_RANGE = (0.8, 1.4)   # 幻影属性浮动区间（原版 0.8 + 0.6×random）
WIN_RATE, LOSE_RATE = 0.05, 0.03
WIN_MULT, LOSE_MULT = 6, 4
KILLER_BONUS = 0.10         # 击杀者额外奖励（占奖池比例）


def boss_specs(round_no: int) -> tuple[int, int]:
    """第 round_no 轮的 (血量, 奖池)。"""
    factor = GROWTH ** (round_no - 1)
    return int(BASE_HEALTH * factor), int(BASE_REWARD * factor)


def make_shadow(atk: int, defense: int, hp: int, rng: random.Random,
                speed: int = 100, crit_damage: float | None = None,
                bao: float = 0.0) -> Unit:
    """按讨伐者属性生成妖王幻影；行动速度与暴击沿用 BOSS.js 玩家快照。"""
    lo, hi = SHADOW_RANGE

    def roll(v: int) -> int:
        return max(1, int(v * (lo + (hi - lo) * rng.random())))

    return Unit("妖王幻影", roll(atk), roll(defense), roll(hp), bao=float(bao or 0),
                speed=max(1, int(speed)), crit_damage=crit_damage)


def boss_damage(won: bool, atk: int, shadow_def: int, health_max: int, rng: random.Random) -> int:
    """讨伐对 Boss 本体造成的伤害（无论幻影战胜负都有产出，对齐原版）。"""
    base = health_max * (WIN_RATE if won else LOSE_RATE)
    mult = WIN_MULT if won else LOSE_MULT
    raw = harm(atk * 0.85, shadow_def, rng)[0]
    return int(base + raw * mult)


def split_rewards(
    reward: int,
    ledger: Mapping[str, tuple[str, int]],
    killer_uid: str | None,
) -> list[tuple[str, str, int]]:
    """按贡献比例分奖池；击杀者额外 +KILLER_BONUS。返回 (uid, 名字, 灵石)。"""
    total = sum(d for _, d in ledger.values())
    if total <= 0 or not ledger:
        return []
    out: list[tuple[str, str, int]] = []
    for uid, (name, dmg) in ledger.items():
        share = int(reward * dmg / total)
        if killer_uid and uid == killer_uid:
            share += int(reward * KILLER_BONUS)
        if share > 0:
            out.append((uid, name, share))
    out.sort(key=lambda x: -x[2])
    return out


# ---- 原版共享 Boss 规则（apps/Boss/BOSS.js） ----

WORLD_LEVEL_GATE = 42
WORLD_HP_GATE = 0.10
WORLD_FIGHT_COOLDOWN = 300
WORLD_HEAL_CHANCE = 0.05
WORLD_HEAL_FRACTION = 0.20
WORLD_RESCUE_CHANCE = 0.05
WORLD_RESCUE_FRACTION = 0.15
WORLD_KILLER_BONUS = 1_000_000
WORLD_CONTRIBUTION_FLOOR = 200_000
DARK_HP_GATE = 0.10
DARK_PERSONAL_COOLDOWN = 300
DARK_MIN_SECRET_LEVEL = 12
DARK_STATUS_REWARD = 30_000_000
DARK_REWARD_SMALL_POPULATION = 15_000_000
DARK_REWARD_LARGE_POPULATION = 30_000_000
DARK_WIN_PROGRESS = 20
DARK_LOSS_PROGRESS = 1
DARK_EMPOWERED_WIN_PROGRESS = 40
DARK_EMPOWERED_LOSS_PROGRESS = 2
DARK_SUPREME_ORBS = (3.2, 3.4, 3.1, 3.3, 3.5, 3.4)
DARK_SUPREME_FACTORS = (
    (3.6, 4.2, 4.8),
    (4.5, 5.2, 5.8),
    (3.8, 4.1, 4.6),
    (3.7, 4.7, 5.1),
    (4.2, 4.3, 5.2),
    (4.0, 4.0, 4.9),
)
DARK_SUPREME_DETAILS = (
    {"id": "changsheng", "名号": "长生天尊", "title": "仙陵之主",
     "lawType": "帝道规则", "root": {"name": "长生仙体·不死药身", "type": "至尊体", "orb": 3.2},
     "techniques": ["长生天功·万古不朽", "者字秘", "长生仙光·极尽升华"],
     "quote": "「成仙路已败，唯有以万灵精血再续长生！」",
     "battle": "长生天尊离开仙陵，与荒古禁地的大成圣体在另一处战场展开帝战，长生仙光与圣体血气同时照亮黑暗宇宙。",
     "harvest": "仙陵裂开无尽生命禁区，长生天尊祭起长生剑，收割万灵精血补足衰败本源。"},
    {"id": "shihuang", "名号": "石皇", "title": "不死山之主",
     "lawType": "皇道法则", "root": {"name": "大圆满圣灵皇体", "type": "大成圣体", "orb": 3.4},
     "techniques": ["石皇经·天荒镇世", "行字秘·极尽", "者字秘"],
     "quote": "「这一世，谁敢阻我成仙！」",
     "battle": "石皇踏出不死山，天荒戟横断星河，皇道法则与各路帝兵碰撞，打爆沿途生命古星。",
     "harvest": "不死山黑雾覆盖星域，石皇以圣灵皇道锁住诸天，抽取万灵真血化作皇道本源。"},
    {"id": "lunhuizhuzhu", "名号": "轮回之主", "title": "轮回海至尊",
     "lawType": "帝道规则", "root": {"name": "九转轮回至尊体", "type": "至尊体", "orb": 3.1},
     "techniques": ["轮回古经·九世葬天", "六道轮回拳", "者字秘"],
     "quote": "「轮回不止，众生皆是我续命的薪柴。」",
     "battle": "轮回之主打开六道轮回门，帝战映照九天十地，过去与未来的残影一同出手。",
     "harvest": "轮回海化作血色漩涡，万灵精血被拖入六道，化为至尊不死物质。"},
    {"id": "shenxuzhuzhu", "名号": "神墟之主", "title": "神墟至尊",
     "lawType": "皇道法则", "root": {"name": "神墟万域古皇体", "type": "古皇体", "orb": 3.3},
     "techniques": ["神墟古经·万域放逐", "永恒的放逐", "临字秘"],
     "quote": "「神墟所至，万域皆空。」",
     "battle": "神墟之主张开古老神域，破碎世界层层叠合，帝道神光将星海打成虚无。",
     "harvest": "神墟吞没一方方位面，时空坐标被皇道法则抹除，万灵精血尽归神墟。"},
    {"id": "qitian", "名号": "弃天至尊", "title": "禁区至尊",
     "lawType": "帝道规则", "root": {"name": "弃天灭世至尊体", "type": "至尊体", "orb": 3.5},
     "techniques": ["弃天古经·灭世劫", "皆字秘", "弃天九斩"],
     "quote": "「天若不许我成仙，我便先弃了这片天！」",
     "battle": "弃天至尊斩断天心印记，极尽升华后以灭世劫贯穿宇宙边荒，帝战余波令位面壁垒崩塌。",
     "harvest": "弃天神矛钉穿星海，亿万生灵化为血雾，精血沿矛锋逆流回至尊道果。"},
    {"id": "guangan", "名号": "光暗至尊", "title": "禁区至尊",
     "lawType": "帝道规则", "root": {"name": "光暗双生至尊体", "type": "光暗皇体", "orb": 3.4},
     "techniques": ["光暗古经·两仪葬界", "维宙星灭诀", "皆字秘"],
     "quote": "「光明与黑暗，本就是同一条成仙路。」",
     "battle": "光暗至尊双手合拢，极昼与永夜化为两仪磨盘，光暗帝战同时碾碎星域与万道。",
     "harvest": "光暗两极扫过诸天，位面如纸张般被撕裂，万灵精血在永夜中汇聚。"},
)
DARK_DESTRUCTION_TARGETS = (
    ("凡间", "凡间", 1), ("仙界", "仙境", 1),
    ("下界八域", "下界八域", 1), ("太初星墟", "太初星墟", 1),
    ("遮天位面", "遮天位面", 3),
)
DARK_DESTRUCTION_PLANES = tuple(name for name, _label, _hits in DARK_DESTRUCTION_TARGETS)
DARK_REVOLT_RESCUE_EVENTS = {
    "dachengShengti": "荒古圣体尸骸睁开双眸，金色血气重燃，纵然只剩残躯，也敢向至尊挥拳。",
    "yellowEmperor": "黄帝自岁月尽头回首，轩辕帝剑横断黑暗，万古人道气运化作一线金光。",
    "holyLandWeapons": "各大圣地帝兵同时复苏，恒宇炉、虚空镜、太皇剑与吞天魔罐齐鸣，共击至尊。",
}
DARK_CULTIVATION_FALLBACK = {
    "qi": (10_000_000_000, 10_000_000_000, 20_000_000_000),
    "body": (1_600_000_000, 16_500_000_000, 33_500_000_000),
    "secret": (830_000_000, 830_000_000, 830_000_000),
    "ancient": (0, 0, 0),
}


def trimmed_population_attack(attacks, trim_above: int = 15) -> tuple[int, int]:
    """复刻 GetAverageDamage：15 人以上剔除最高两人、最低四人。"""
    values = sorted((max(0, int(value or 0)) for value in attacks), reverse=True)
    count = len(values)
    if count > trim_above:
        values = values[2:count - 4]
    return (int(sum(values) / len(values)) if values else 0, count)


def original_world_specs(average_attack: int, eligible_count: int) -> tuple[int, int]:
    """BOSS.js 开妖王：上限=(平均攻×1%)×150×人数×200，奖池 600/1200 万。"""
    count = max(0, int(eligible_count))
    if not count:
        return 0, 0
    base = max(0, int(average_attack)) * 0.01
    return int(base * 150 * count * 200), (12_000_000 if count >= 5 else 6_000_000)


def original_world_entry_allowed(realm_id: int, current_hp: int, max_hp: int,
                                  remaining_boss_health: int, maximum_boss_health: int,
                                  active: bool = True, busy: bool = False) -> tuple[bool, str]:
    """BOSS.js 参战门槛：仙界、体力高于10%、未锁且本体仍高于10%。"""
    if not active:
        return False, "妖王未开启。"
    if int(realm_id) < WORLD_LEVEL_GATE:
        return False, "尚未达到仙界，无法挑战妖王。"
    if busy:
        return False, "有人正在与妖王激战，请稍后再试。"
    if int(current_hp) <= int(max_hp) * WORLD_HP_GATE:
        return False, "气血低于 10%，请先疗伤再参战。"
    if int(remaining_boss_health) <= int(maximum_boss_health) * WORLD_HP_GATE:
        return False, "妖王已经气息奄奄，本轮不能再上前挑战。"
    return True, ""


def original_world_kill_bonus() -> int:
    """BOSS.js 讨伐者每次首杀的固定灵石奖，不计入贡献奖池。"""
    return WORLD_KILLER_BONUS


def split_original_world_rewards(reward: int, ledger: Mapping[str, tuple[str, int]],
                                 limit: int = 20) -> list[tuple[str, str, int]]:
    """BOSS.js 前 20 名按贡献分奖且最低 20 万，其余参战者各 20 万。"""
    ranked = sorted(((str(uid), str(name), max(0, int(dmg)))
                     for uid, (name, dmg) in ledger.items()), key=lambda item: -item[2])
    top = ranked[:max(0, int(limit))]
    total = sum(dmg for _, _, dmg in top)
    out = []
    for index, (uid, name, damage) in enumerate(ranked):
        share = max(WORLD_CONTRIBUTION_FLOOR,
                    int(max(0, int(reward)) * damage / total) if index < max(0, int(limit)) and total else 0)
        out.append((uid, name, share))
    return out


def original_world_aftermath(won: bool, health: int, health_max: int,
                             rng: random.Random) -> dict[str, int | str]:
    """结算 BOSS.js 的 5%妖王回春 / 5%韩立助战分支。"""
    roll = rng.random()
    if roll < WORLD_HEAL_CHANCE and won:
        return {"kind": "heal", "damage": 0, "healing": 0,
                "boss_healing": int(max(0, int(health_max)) * WORLD_HEAL_FRACTION)}
    if roll > 1 - WORLD_RESCUE_CHANCE and not won:
        damage = int(max(0, int(health)) * WORLD_RESCUE_FRACTION)
        return {"kind": "rescue", "damage": damage, "healing": -1, "boss_healing": 0}
    return {"kind": "none", "damage": 0, "healing": 0, "boss_healing": 0}


def original_boss_damage_effect(won: bool, atk: int, shadow_defense: int,
                                health_max: int, rng: random.Random) -> int:
    """BOSS.js 单场伤害，按战果使用 5%/6 倍或 3%/4 倍基数。"""
    return boss_damage(won, atk, shadow_defense, health_max, rng)


# ---- BOSS2：原版黑暗动乱六阶段规则 ----


def _level_row(rows, level_id: int, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    if not isinstance(rows, list):
        return fallback
    row = next((item for item in rows
                if isinstance(item, Mapping) and int(item.get("level_id", 0) or 0) == level_id), None)
    if not row:
        return fallback
    return tuple(max(0, int(row.get(key, 0) or 0))
                 for key in ("基础攻击", "基础防御", "基础血量"))


def original_dark_stage_specs(levels: Mapping, player_count: int,
                              average_attack: int = 0, stage: int = 0) -> dict[str, int]:
    """按 model/darkRevolt.js 逐项计算一位至尊的攻、防、血及共享血条。"""
    fallback = DARK_CULTIVATION_FALLBACK
    qi = _level_row(levels.get("Level_list"), max(
        (int(row.get("level_id", 0) or 0) for row in levels.get("Level_list", [])
         if isinstance(row, Mapping)), default=0), fallback["qi"])
    body = _level_row(levels.get("LevelMax_list"), max(
        (int(row.get("level_id", 0) or 0) for row in levels.get("LevelMax_list", [])
         if isinstance(row, Mapping)), default=0), fallback["body"])
    secret = _level_row(levels.get("Levelmijing_list"), 16, fallback["secret"])
    ancient = _level_row(levels.get("xiangujinshi_list"), 1, fallback["ancient"])
    base_totals = tuple(qi[index] + body[index] + secret[index] + ancient[index]
                        for index in range(3))
    weapon_base = tuple(secret[index] + ancient[index] for index in range(3))
    factors = DARK_SUPREME_FACTORS[max(0, min(len(DARK_SUPREME_FACTORS) - 1, int(stage)))]
    scale = 1.0 + max(0, int(stage)) * 0.04
    attribute = tuple(int((base_totals[index] * 2 + weapon_base[index] * 120
                           + 10_000_000_000_000) * factors[index] * scale)
                      for index in range(3))
    health = max(int(attribute[2] * (10 + max(1, int(player_count)) * 2)
                     + max(1, int(average_attack)) * 100), 1)
    return {"atk": attribute[0], "defense": attribute[1], "hp_max": attribute[2],
            "health": health, "health_max": health, "origin_health": health,
            "stage": max(0, min(len(DARK_SUPREME_FACTORS) - 1, int(stage)))}


def original_dark_status(levels: Mapping, player_count: int,
                         average_attack: int = 0, started_at: float = 0.0) -> dict[str, Any]:
    """BOSS2 v2 六位至尊会话快照，含运行时战斗与展示元数据。"""
    count = max(1, int(player_count))
    bosses = []
    for index in range(len(DARK_SUPREME_FACTORS)):
        spec = original_dark_stage_specs(levels, count, average_attack, index)
        detail = DARK_SUPREME_DETAILS[index]
        bosses.append({**spec, **detail, "alive": True, "defeated": False, "angry": 0,
                       "weak": 0, "ascended": False})
    reward = DARK_REWARD_SMALL_POPULATION if count < 5 else DARK_REWARD_LARGE_POPULATION
    return {"version": 2, "bosses": bosses, "phase": 0,
            "reward": reward,
            "harvested_lives": count * 10_000_000,
            "started_at": float(started_at), "killed_at": -1}


def original_dark_status_legacy_single(status: Mapping) -> dict[str, Any] | None:
    """Migrate an existing v8 one-boss activity without losing its cooldown/health."""
    old = status.get("dark_boss")
    if not isinstance(old, Mapping) or int(old.get("round", 0) or 0) < 1:
        return None
    levels: dict[str, list[dict[str, int]]] = {
        "Level_list": [{"level_id": 64, "基础攻击": 0, "基础防御": 0, "基础血量": 0}],
        "LevelMax_list": [{"level_id": 63, "基础攻击": 0, "基础防御": 0, "基础血量": 0}],
        "Levelmijing_list": [{"level_id": 16, "基础攻击": 0, "基础防御": 0, "基础血量": 0}],
        "xiangujinshi_list": [{"level_id": 1, "基础攻击": 0, "基础防御": 0, "基础血量": 0}],
    }
    migrated = original_dark_status(levels, 1, 1, float(old.get("killed_at", 0) or 0))
    migrated.update({
        "round": int(old.get("round", 1) or 1),
        "legacy_single_health": max(0, int(old.get("health", 0) or 0)),
        "legacy_single_health_max": max(1, int(old.get("health_max", 1) or 1)),
        "legacy_single_killed_at": float(old.get("killed_at", -1) or -1),
        "reward": int(old.get("reward", migrated["reward"]) or migrated["reward"]),
    })
    migrated["alive"] = bool(old.get("alive"))
    if not migrated["alive"]:
        migrated["killed_at"] = float(old.get("killed_at", -1) or -1)
    legacy_stage = original_dark_legacy_stage(migrated, old)
    if legacy_stage is None or not legacy_stage.get("alive"):
        migrated["alive"] = False
        migrated["killed_at"] = float(old.get("killed_at", -1) or -1)
    return migrated


def original_dark_legacy_stage(state: dict, legacy: Mapping) -> dict[str, Any] | None:
    """Map the retained v8 one-boss round to an active six-stage encounter."""
    phase = max(0, min(len(DARK_SUPREME_DETAILS) - 1,
                       int(legacy.get("round", 1) or 1) - 1))
    target = original_dark_stage_details(state, phase)
    if not target:
        return None
    if phase == 0:
        current = max(0, int(legacy.get("health", 0) or 0))
        old_max = max(1, int(legacy.get("health_max", 1) or 1))
        ratio = min(1.0, current / old_max)
        target["health"] = max(1, int(target["health_max"] * ratio)) if current else 0
        target["alive"] = current > 0
        target["defeated"] = current <= 0
    target["atk"] = int(legacy.get("atk", target.get("atk", 1)) or 1)
    target["defense"] = int(legacy.get("defense", target.get("defense", 1)) or 1)
    state["phase"] = phase
    return target


def original_dark_stage_details(state: Mapping, phase: int) -> dict[str, Any] | None:
    bosses = state.get("bosses") if isinstance(state.get("bosses"), list) else []
    index = int(phase)
    return bosses[index] if 0 <= index < len(bosses) and isinstance(bosses[index], dict) else None


def original_dark_survives_plane_destruction(doc: Any) -> bool:
    """Original shared realmAuthority threshold 20 across Mijing/Xiangu/flower."""
    return original_dark_authority_level(doc) >= 20


def original_dark_authority_level(doc: Any) -> int:
    """The original shared authority level used by suppression and survival."""
    from . import extra_cultivation, flower
    levels = extra_cultivation.levels_of(doc)
    xiangu_map = ((25, 24), (24, 23), (23, 22), (22, 21), (21, 20),
                  (19, 19), (17, 18), (16, 17), (15, 16), (14, 15),
                  (13, 14), (12, 13), (11, 12), (9, 11), (8, 10))
    xiangu = next((rank for required, rank in xiangu_map if levels["xiangu"] >= required), levels["xiangu"])
    flower_map = tuple(sorted(flower.AUTHORITY_MAP.items(), reverse=True))
    pollen = next((rank for required, rank in flower_map if levels["huafen"] >= required), levels["huafen"])
    return max(0, int(levels["mijing"]), int(xiangu), int(pollen))


def dark_stage_for_legacy_player(player: Mapping, status: Mapping) -> int | None:
    """Resolve a legacy v8 dark_boss record to one of the six-stage session slots."""
    bosses = status.get("bosses") if isinstance(status.get("bosses"), list) else []
    if not bosses:
        return None
    round_no = max(1, int(player.get("round", 1) or 1))
    index = min(len(bosses) - 1, round_no - 1)
    target = bosses[index]
    if not isinstance(target, dict):
        return None
    if round_no == 1 and target.get("health") and int(player.get("health", 0) or 0) > 0:
        target["health"] = min(int(target["health_max"]), max(1, int(player["health"])))
    target["atk"] = int(player.get("atk", target.get("atk", 1)) or 1)
    target["defense"] = int(player.get("defense", target.get("defense", 1)) or 1)
    status["phase"] = index
    return index


def original_dark_suppression(player: Mapping, stage: int) -> dict[str, Any]:
    """帝道规则按 BOSS2 原版秘境/仙古等级，将战斗镜像三维降至 30%。"""
    result = dict(player)
    legacy = result.get("legacy_source") if isinstance(result.get("legacy_source"), Mapping) else {}
    secret = max(1, int(result.get("mijinglevel_id", legacy.get("mijinglevel_id", 1)) or 1))
    ancient = max(1, int(result.get("xiangulevel_id", legacy.get("xiangulevel_id", 1)) or 1))
    suppressed = max(secret, ancient) < 16 and not bool(result.get("corpseRescueActive"))
    if suppressed:
        for field in ("攻击", "防御", "血量上限", "当前血量", "攻击加成", "防御加成", "生命加成"):
            if field in result:
                result[field] = max(1, int(int(result[field]) * 0.3))
    return {"player": result, "suppressed": suppressed, "reduction": 0.7 if suppressed else 0.0}


def original_dark_aftermath(state: dict, damage: int, stage: int,
                            rng: random.Random | None = None,
                            roll: float | None = None) -> dict[str, int | bool]:
    """按 BOSS2 阶段规则记伤、触发升华/重创虚弱与至尊回生。"""
    bosses = state.get("bosses") if isinstance(state.get("bosses"), list) else []
    index = max(0, min(len(bosses) - 1, int(stage))) if bosses else -1
    if index < 0:
        return {"damage": 0, "remaining": 0, "defeated": True,
                "ascended": False, "weakened": False, "restored": 0}
    target = bosses[index]
    dealt = max(0, int(damage))
    target["health"] = max(0, int(target.get("health", 0) or 0) - dealt)
    defeated = target["health"] == 0
    if defeated:
        target["alive"] = False
        target["defeated"] = True
        state["phase"] = next((i for i, boss_state in enumerate(bosses)
                               if boss_state.get("alive") and not boss_state.get("defeated")), len(bosses))
    ascended = bool(dealt >= int(target.get("origin_health", target.get("health_max", 0)) * 0.1)
                    and not target.get("ascended") and not defeated)
    if ascended:
        target["angry"] = 30
        target["ascended"] = True
    weakened = bool(not defeated and int(target["health"]) <= int(target.get("health_max", 0) * 0.25))
    if weakened:
        target["weak"] = max(int(target.get("weak", 0) or 0), 3)
    restored = 0
    random_value = float(roll) if roll is not None else (rng.random() if rng else 1.0)
    if (not defeated and dealt >= int(target.get("origin_health", target.get("health_max", 0)) * 0.15)
            and int(target.get("weak", 0) or 0) > 0 and random_value < 0.2):
        restored = min(int(target["health_max"] - target["health"]),
                       int(target["health_max"] * 0.3))
        target["health"] += restored
    return {"damage": dealt, "remaining": int(target["health"]), "defeated": defeated,
            "ascended": ascended, "weakened": weakened, "restored": restored,
            "next_phase": int(state.get("phase", len(bosses)))}


def original_dark_combat_stats(boss_state: Mapping) -> dict[str, int]:
    """将 BOSS2 狂暴/虚弱回合映射成该场交战用的攻防。"""
    angry = max(0, int(boss_state.get("angry", 0) or 0))
    weak = max(0, int(boss_state.get("weak", 0) or 0))
    attack_rate = 1.8 if angry else (0.7 if weak else 1.0)
    defense_rate = 0.7 if weak else 1.0
    return {"atk": int(int(boss_state.get("atk", 1) or 1) * attack_rate),
            "defense": int(int(boss_state.get("defense", 1) or 1) * defense_rate)}


def original_dark_turn(state: dict, stage: int, damage: int, won: bool,
                        player_hp: int, player_hp_max: int, realm_id: int,
                        rng: random.Random, corpse_rescue: bool = False) -> dict[str, Any]:
    """同一乱数串行驱动 BOSS2 单场升华、回复、救援及强敌回合递减。"""
    roll = rng.random()
    progress = original_dark_aftermath(state, damage, stage, rng, roll=roll)
    recovery = original_dark_death_events(state, stage, won, player_hp,
                                          player_hp_max, realm_id, rng, roll=roll)
    if corpse_rescue and not won and int(player_hp) <= 0:
        recovery["hp"] = max(1, int(max(1, int(player_hp_max)) * 0.18))
    bosses = state.get("bosses") if isinstance(state.get("bosses"), list) else []
    active_index = max(0, min(len(bosses) - 1, int(stage))) if bosses else -1
    if active_index >= 0 and int(recovery.get("boss_damage", 0) or 0) > 0:
        active = bosses[active_index]
        progress["remaining"] = int(active.get("health", 0) or 0)
        progress["defeated"] = bool(active.get("defeated"))
        progress["next_phase"] = int(state.get("phase", len(bosses)) or 0)
    if active_index >= 0:
        target = bosses[active_index]
        target["angry"] = max(0, int(target.get("angry", 0) or 0) - 1)
        target["weak"] = max(0, int(target.get("weak", 0) or 0) - 1)
    if int(progress.get("next_phase", len(bosses)) or 0) >= len(bosses):
        state["alive"] = False
        state["killed_at"] = time.time()
    return {"roll": roll, "progress": progress, **recovery}


def dark_destruction_due(state: Mapping, world_year: int, now: float) -> bool:
    """BOSS2 first wave after 10 seconds, then one wave per 2,000 world years."""
    if not state.get("alive"):
        return False
    destruction = state.get("destruction") if isinstance(state.get("destruction"), Mapping) else {}
    if now < float(destruction.get("next_check_at", 0) or 0):
        return False
    return int(world_year) >= int(destruction.get("next_world_year", 0) or 0)


def dark_destruction_targets(state: dict, destroyed: Mapping, world_year: int,
                             now: float, rng: random.Random) -> list[str]:
    """Apply one original BOSS2 destruction strike after 5,000 idle world years."""
    destruction = state.setdefault("destruction", {})
    protected = destruction.get("protected_planes") if isinstance(destruction.get("protected_planes"), Mapping) else {}
    counts = destruction.setdefault("damage_counts", {})
    strike = None
    for data_name, display_name, required in DARK_DESTRUCTION_TARGETS:
        if data_name in destroyed or display_name in protected or data_name in protected:
            continue
        hit = min(required, max(0, int(counts.get(display_name, 0) or 0)) + 1)
        counts[display_name] = hit
        strike = {"name": display_name, "data_name": data_name,
                  "hit": hit, "hits_to_destroy": required,
                  "fully_destroyed": hit >= required}
        break
    destruction["last_event_world_year"] = int(world_year)
    destruction["rounds"] = int(destruction.get("rounds", 0) or 0) + 1
    destruction["next_check_at"] = float(now) + 30
    destruction["next_world_year"] = int(world_year) + 5000
    state["destruction"] = destruction
    return [strike] if strike else []


def original_dark_death_events(state: dict, stage: int, won: bool, player_hp: int,
                               player_hp_max: int, realm_id: int,
                               rng: random.Random | None = None,
                               roll: float | None = None) -> dict[str, int]:
    """复刻帝战战败后同一 roll 驱动的顿悟、救命与救场伤害分支。"""
    if won or max(0, int(player_hp)) > 0:
        return {"exp": 0, "xueqi": 0, "hp": max(0, int(player_hp)), "boss_damage": 0}
    roll = float(roll) if roll is not None else (rng.random() if rng else 1.0)
    exp = 1_000_000 + max(0, int(realm_id)) * 21_000 if roll < 0.45 else 0
    hp = max(0, int(player_hp))
    if roll > 0.1 and roll < 0.35:
        heal = max(0, int(5_000 + max(0, int(player_hp_max)) * 0.2))
        if hp + heal > max(0, int(player_hp_max)):
            heal = max(0, int(player_hp_max) - hp)
        hp += heal
    assist = 0
    bosses = state.get("bosses") if isinstance(state.get("bosses"), list) else []
    index = max(0, min(len(bosses) - 1, int(stage))) if bosses else -1
    if index >= 0 and roll < 0.1:
        assist = int(max(0, int(bosses[index].get("health", 0) or 0)) * 0.25)
    elif index >= 0 and roll > 0.1 and roll < 0.3:
        assist = int(max(0, int(bosses[index].get("health", 0) or 0)) * 0.15)
    if assist:
        original_dark_aftermath(state, assist, index, rng, roll=roll)
    return {"exp": exp, "xueqi": exp, "hp": hp, "boss_damage": assist}


DARK_RANK_ITEM_COUNTS = (5, 4, 3, 2, 1)  # top 1, 2, 3, 4-5, 6-10
DARK_KILLER_ITEM_COUNT = 2


def original_item_is_permanently_nontradeable(item: Mapping[str, Any]) -> bool:
    """原版 multiplySuiyunLoot 对绑定/唯一产物不增加额外掉落倍率。"""
    name = str(item.get("name") or "")
    try:
        nontradeable = float(item.get("不可交易") or 0) > 0
        unique = float(item.get("全服唯一") or 0) > 0
    except (TypeError, ValueError, OverflowError):
        nontradeable = unique = False
    return (name in {"无上天阙枝", "岁云的残念", "岁云残念"}
            or bool(item.get("全时间线唯一")) or item.get("不可交易") is True
            or nontradeable or item.get("全服唯一") is True or unique
            or bool(item.get("大道至宝本体")) or item.get("品阶") == "先天至宝"
            or (item.get("type") == "帝兵" and bool(item.get("author_name"))))


def dark_rank_item_count(rank: int) -> int:
    rank = int(rank)
    if rank < 1 or rank > 10:
        return 0
    if rank <= 3:
        return DARK_RANK_ITEM_COUNTS[rank - 1]
    return DARK_RANK_ITEM_COUNTS[3] if rank <= 5 else DARK_RANK_ITEM_COUNTS[4]


def draw_original_dark_items(items, count: int, rng) -> list[dict[str, Any]]:
    """原版 BOSS2 从专属表无放回抽行，行内「数量」是实际发放数量。"""
    pool = [item for item in (items or ())
            if isinstance(item, Mapping) and item.get("name") and item.get("class")
            and int(item.get("数量", 0) or 0) > 0]
    return [dict(item) for item in rng.sample(pool, min(len(pool), max(0, int(count))))]


def touch_dark_battle(state: dict, world_year: int, now: float) -> None:
    """每次帝战刷新无人迎战计时，之后需再闲置 5,000 世界年才触发毁灭。"""
    destruction = state.setdefault("destruction", {})
    year = max(0, int(world_year))
    destruction["last_battle_world_year"] = year
    destruction["next_world_year"] = year + 5_000
    destruction["next_check_at"] = min(
        float(destruction.get("next_check_at", now) or now), float(now))


def original_dark_rewards(reward: int, ledger: Mapping[str, tuple[str, int]],
                          limit: int = 20) -> list[tuple[str, str, int]]:
    """BOSS2 帝战排名榜奖励：前 20 按贡献计算，钳制 1,500~1,000,000。"""
    ranked = sorted(((str(uid), str(name), max(0, int(dmg)))
                     for uid, (name, dmg) in ledger.items()), key=lambda item: -item[2])
    total = sum(damage for _, _, damage in ranked)
    return [(uid, name, max(1_500, min(1_000_000,
                                      int(int(reward) * damage / total) if total else 1_500)))
            for index, (uid, name, damage) in enumerate(ranked[:max(0, int(limit))])]


# ---- 位面天骄 BOSS4：独立的胜负与共享进度口径 ----


def original_tianjiao_multiplier(name: str, player_level: int,
                                 realm_tier: str, independent_stats: bool = False) -> int | None:
    """返回旧 BOSS4 的镜像倍率；None 表示天骄此刻禁止越级挑战。"""
    if str(name) == "猪咪岁岁":
        return None if int(player_level) > 41 else 5
    if independent_stats:
        return None if realm_tier == "below" else 1
    if realm_tier == "below":
        return None
    return 5 if realm_tier == "full" else 3


def original_tianjiao_entry_allowed(name: str, player_level: int,
                                    current_hp: int, max_hp: int,
                                    realm_tier: str,
                                    independent_stats: bool = False,
                                    ideal_challenge: bool = False) -> tuple[bool, str, int]:
    """检查旧 BOSS4 的练气/血量与位面天骄境界差规则，返回对手镜像倍率。"""
    if not ideal_challenge and int(player_level) < 32:
        return False, "练气境界至少达到第 32 境才能讨伐天骄。", 0
    if not ideal_challenge and int(current_hp) <= int(max_hp) * 0.1:
        return False, "气血低于 10%，先疗伤再挑战天骄。", 0
    multiplier = original_tianjiao_multiplier(name, player_level, realm_tier,
                                               independent_stats)
    if multiplier is None and ideal_challenge:
        multiplier = 1 if independent_stats else (5 if name == "猪咪岁岁" else 3)
    if multiplier is None:
        return False, ("成仙者不得挑战低阶天骄。" if name == "猪咪岁岁"
                       else "境界不足以承受天骄本源，挑战被拒绝。"), 0
    return True, "", int(multiplier)


def original_tianjiao_progress(won: bool, empowered: bool = False) -> int:
    """按原版 sui yun 战斗倍率逐场削共享天骄血量百分比（40/2 或 20/1）。"""
    if empowered:
        return DARK_EMPOWERED_WIN_PROGRESS if won else DARK_EMPOWERED_LOSS_PROGRESS
    return DARK_WIN_PROGRESS if won else DARK_LOSS_PROGRESS


def original_tianjiao_battle_damage(won: bool, player_hp_max: int,
                                    attribute_multiplier: float = 1.0) -> int:
    """BOSS4 旧共享贡献榜按玩家血量上限计贡献；战败仅计 10%。"""
    fraction = float(attribute_multiplier) * (1.0 if won else 0.1)
    return max(0, int(max(0, int(player_hp_max)) * fraction))


def dark_specs(avg_atk: int, player_count: int) -> tuple[int, int, int, int]:
    """黑暗 Boss 数值（对齐 InitWorldBoss2）：返回 (血量, 奖池, 攻击, 防御)。

    基数 = 均伤×0.01；血量 = 基数×150×人数×200；奖池 1200 万（<5 人 600 万）；
    攻/防取基数的 2.2/1.1 倍（原版 Boss 攻防来自幻影生成，此处定标）。
    """
    base = max(1, int(avg_atk)) * 0.01
    count = max(1, int(player_count))
    health = int(base * 150 * count * 200)
    reward = 12_000_000 if count >= 5 else 6_000_000
    atk = int(base * 2.2) + 1
    defense = int(base * 1.1) + 1
    return health, reward, atk, defense


def dark_damage(won: bool, atk: int, boss_def: int, health_max: int, rng) -> int:
    """平定黑暗动乱单次伤害（对齐 WorldBossBattle）：
    胜 = 血上限×16% + Harm(攻×0.85, Boss防)×10；败 = 血上限×4% + Harm×6。
    """
    base_harm = harm(atk * 0.85, boss_def, rng)[0]
    if won:
        return int(health_max * 0.16 + base_harm * 10)
    return int(health_max * 0.04 + base_harm * 6)


def shenpo_specs(seg: int) -> tuple[int, int, int, int]:
    """锻神池 Boss 数值（对齐 pata DSC）：段数缩放。返回 (血, 攻, 防, 奖励)。"""
    s = max(0, int(seg))
    reward = min(400_000, 1200 * s)
    return 100_000 * s, 250_000 * s, 200_000 * s, reward
