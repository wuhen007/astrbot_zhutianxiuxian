"""1v1 回合引擎（W1-1 骨架）。

行为契约：与旧 battle.spar_full **完全等价**——同一 rng 种子、无效果时，
胜者/战报/剩余血量逐一相同（自检 16s 等价断言兜底）。在其上新增效果槽：

- stun_turns        定身 N 个己方回合（黑皇困龙阵等），跳过出手
- shield            护盾值，先于血量吸收伤害
- dmg_dealt_mult    出手伤害倍率（乘区）
- dmg_taken_mult    受击伤害倍率（乘区）
- reflect           反噬比例：受击方按造成伤害的百分比反弹给出手方
- lifesteal         汲取比例：出手方按造成伤害的百分比回血（不超上限）

技能（skills 注册表）在每次出手前触发 on_turn 钩子，可修改双方效果槽或直接写战报。
"""

from __future__ import annotations

try:
    from ...infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import random
import time
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass, field
from typing import Any

from .. import battle
from . import skills

DEFAULT_MAX_ROUNDS = battle.MAX_ROUNDS
TEAM_ACTION_LIMIT = 1000  # 保护机器人运行；阵营战到达上限时按平局保留气血


@dataclass
class Fighter:
    """战斗单位：数值来自 battle.Unit，战斗内临时状态放 effects。"""

    name: str
    atk: int
    defense: int
    hp: int
    hp_max: int
    bao: float = 0.0
    effects: dict[str, Any] = field(default_factory=dict)
    skills: tuple[str, ...] = ()
    tags: dict[str, Any] = field(default_factory=dict)   # 帝骑/宿云/黑皇等旗标（W1-4）
    speed: int = 100
    speed_boost: float = 1.0
    action_bar: int = 0
    crit_damage: float | None = None

    @classmethod
    def from_unit(cls, u: battle.Unit) -> "Fighter":
        return cls(name=u.name, atk=int(u.atk), defense=int(u.defense),
                   hp=int(u.hp), hp_max=int(u.hp), bao=float(u.bao or 0.0),
                   speed=max(1, int(u.speed or 100)), action_bar=max(0, int(u.action_bar or 0)),
                   crit_damage=u.crit_damage)

    def eff(self, key: str, default: Any = 0) -> Any:
        return self.effects.get(key, default)


@dataclass
class BattleResult:
    winner: int | None          # 0=A，1=B，None=平局或未决
    log: list[str]
    a_hp: int
    b_hp: int
    timed_out: bool = False

    def as_tuple(self) -> tuple[int | None, list[str], int, int]:
        return self.winner, self.log, self.a_hp, self.b_hp


def _try_revive(f: Fighter, hp: Any, idx: int | str, log: list[str], rng: random.Random) -> bool:
    """致死一击的复活判定（原版 performRevival：掷 pr，恢复 上限×比例，一场一次）。"""
    if f.effects.pop("_attack_no_revive", False):
        return False
    if f.tags.get("time_river_dark_triad") and not f.effects.get("triad_revived"):
        f.effects["triad_revived"] = True
        hp[idx] = f.hp_max
        f.effects["shield"] = f.hp_max // 4
        f.effects["time_river_damage_reduction"] = 0.3
        f.effects["time_river_damage_reduction_turns"] = max(
            3, int(f.eff("time_river_damage_reduction_turns")))
        log.append(f"【黑暗帝血】{f.name}满血复生，并重新凝聚护盾。")
        return True
    if f.effects.pop("revive_disabled_once", False):
        log.append(f"【生死断轮回】{f.name}此次复生结局被大道抹去。")
        return False
    if f.effects.pop("dao_treasure_revive", False):
        hp[idx] = max(1, int(f.hp_max * 0.4))
        log.append(f"【生死改写】{f.name}恢复 {hp[idx]} 点生命，越过轮回归来。")
        return True
    # 原版春秋蝉：每场一次光阴逆流，掷 timeRewindChance 成功后回满部分气血
    rewind = min(0.75, max(0.0, float(f.eff("time_rewind_chance", 0) or 0)))
    if rewind > 0 and not f.effects.get("time_rewound"):
        f.effects["time_rewound"] = True
        if rng.random() < rewind:
            heal_pct = min(0.75, max(0.0, float(f.eff("time_rewind_heal_pct", 0) or 0)))
            hp[idx] = max(1, int(round(f.hp_max * heal_pct)))
            f.hp = int(hp[idx])
            log.append(f"【春秋蝉·逆流光阴】{f.name}体内春秋蝉振翅，"
                       f"光阴逆流至致命一击发生之前！（{_format_game_number(hp[idx])} 气血）")
            return True
    rev = f.eff("revive")
    if f.eff("revive_disabled") or f.eff("sealed") or not isinstance(rev, dict) or rev.get("used"):
        return False
    pr = _gongfa_trigger_chance(f, {"name": rev.get("name"), "class": "功法",
                                   "pr": rev.get("pr")})
    if rng.random() >= pr:
        return False
    times = max(1, int(rev.get("times", 1) or 1))   # W8-B4 白云苍狗：一场三次复活
    if times > 1:
        rev["times"] = times - 1
    else:
        rev["used"] = True
    if rev.get("original_transition"):
        f.atk = max(1, int(f.atk * (1 + float(rev.get("attack_bonus", 0) or 0))))
        f.defense = max(1, int(f.defense * (1 + float(rev.get("defense_bonus", 0) or 0))))
        f.hp_max = max(1, int(f.hp_max * (1 + float(rev.get("hp_bonus", 0) or 0))))
        if rev.get("clear_control"):
            f.effects["stun_turns"] = 0
            f.effects["speed_down_pct"] = 0
        f.effects["control_immunity_turns"] = max(
            0, int(rev.get("control_immunity_turns", 0) or 0))
        f.effects["immediate_action"] = bool(rev.get("immediate_action"))
        f.effects["battle_revived"] = True
    ratio = min(float(rev.get("恢复比例上限", 0.9) or 0.9),
                max(0.05, float(rev.get("ratio", 0.7) or 0.7))
                * _gongfa_numeric_multiplier(f, {"name": rev.get("name")}))
    hp[idx] = max(1, int(f.hp_max * ratio))
    attack_bonus = max(0.0, float(rev.get("攻击加成", 0) or 0))
    defense_bonus = max(0.0, float(rev.get("防御加成", 0) or 0))
    health_bonus = max(0.0, float(rev.get("生命加成", 0) or 0))
    if attack_bonus:
        f.atk = max(1, int(f.atk * (1 + attack_bonus)))
    if defense_bonus:
        f.defense = max(1, int(f.defense * (1 + defense_bonus)))
    if health_bonus:
        f.hp_max = max(1, int(f.hp_max * (1 + health_bonus)))
        hp[idx] = max(1, int(hp[idx] * (1 + health_bonus)))
    if rev.get("解除控制"):
        f.effects["stun_turns"] = 0
        f.effects["gongfa_negative"] = None
        f.effects["speed_down_pct"] = 0.0
    immunity = max(0, int(round(float(rev.get("免控", 0) or 0))))
    if immunity:
        immune_types = rev.get("免控类型")
        f.effects["control_immunity_type"] = (
            str(rng.choice(immune_types)) if isinstance(immune_types, list) and immune_types
            else "涅槃真火护体")
        f.effects["control_immunity_turns"] = immunity
        f.effects["control_immunity_fresh"] = True
    if str(rev.get("创造者ID") or ""):
        f.effects["revive_attack_bonus"] = attack_bonus
        f.effects["revive_defense_bonus"] = defense_bonus
        f.effects["revive_health_bonus"] = health_bonus
    f.hp = int(hp[idx])
    msg = str(rev.get("msg") or "")
    name = str(rev.get("name") or "复活技")
    log.append(f"【{name}】{msg}" + (f"｜{f.name} 复活，血量 {hp[idx]}" if hp[idx] else ""))
    if attack_bonus or defense_bonus or health_bonus:
        log.append(f"复生三维成长：攻 +{attack_bonus:.1%} / 防 +{defense_bonus:.1%} / 血 +{health_bonus:.1%}。")
    if immunity:
        log.append(f"【{name}】{f.effects['control_immunity_type']}护体，免控 {immunity} 次行动。")
    return True


def _endless_proc_self_damage(proc: Mapping, f: Fighter) -> float:
    level = max(1, int(proc.get("level", 1) or 1))
    base = max(0.0, float(proc.get("selfDamagePct", 0) or 0))
    rate = max(float(proc.get("minSelfDamagePct", 0) or 0),
               base - float(proc.get("selfDamageReductionPerLevel", 0) or 0) * (level - 1))
    recoil = min(0.9, max(0.0, float(f.eff("recoil_reduction", 0) or 0)))
    return max(0.0, rate * (1 - recoil))


def _endless_hit_enemy(def_u: Fighter, hp: list[int], j: int, amount: int) -> tuple[int, int]:
    """原版 damageEnemy：无视防御，护盾先吸收，返回 (结算总量, 吸收量)。"""
    shield = int(def_u.eff("shield", 0) or 0)
    absorbed = min(shield, amount)
    if absorbed:
        def_u.effects["shield"] = shield - absorbed
    damage = min(hp[j], amount - absorbed)
    hp[j] = max(0, hp[j] - damage)
    return damage + absorbed, absorbed


def _endless_procs_tick(atk_u: Fighter, def_u: Fighter, hp: list[int], i: int, j: int,
                        round_no: int, rng: random.Random, log: list[str]) -> None:
    """原版 abilityProcs：周期性能力追击（含变体、反噬与回响沙漏重放）。"""
    procs = atk_u.eff("endless_procs") or []
    if not procs:
        return
    replay_chance = min(0.5, max(0.0, float(atk_u.eff("skill_replay_chance", 0) or 0)))
    for proc in procs:
        if hp[i] <= 0 or hp[j] <= 0:
            return
        every = max(1, int(proc.get("everyRounds", 0) or 0))
        if not every or round_no % every:
            continue
        variants = proc.get("variants") or []
        variant = rng.choice(variants) if variants else None
        label = str((variant or {}).get("label") or proc.get("label")
                    or proc.get("source") or "能力追击")
        level = max(1, int(proc.get("level", 1) or 1))
        amount = max(1, int(round(atk_u.atk * float(proc.get("damagePct", 0) or 0)
                                  * float((variant or {}).get("damageMultiplier", 1) or 1)
                                  * level)))
        dealt, absorbed = _endless_hit_enemy(def_u, hp, j, amount)
        log.append(f"第{round_no}回合：{label}追加 {dealt} 点伤害"
                   + (f"（护盾吸收 {absorbed}）" if absorbed else "")
                   + f"，{def_u.name}剩余 {_format_game_number(hp[j])}")
        if proc.get("selfDamagePct"):
            rate = _endless_proc_self_damage(proc, atk_u)
            if rate > 0:
                hurt = max(1, int(round(atk_u.hp_max * rate)))
                shield = int(atk_u.eff("shield", 0) or 0)
                soak = min(shield, hurt)
                if soak:
                    atk_u.effects["shield"] = shield - soak
                hp[i] = max(0, hp[i] - (hurt - soak))
                atk_u.hp = hp[i]
                log.append(f"{label}反噬 {hurt - soak} 点生命（当前反噬率 {rate * 100:.1f}%）。")
        if hp[i] > 0 and hp[j] > 0 and replay_chance and rng.random() < replay_chance:
            replay_dealt, replay_absorbed = _endless_hit_enemy(def_u, hp, j, amount)
            log.append(f"回响沙漏倒转，{label}重放并追加 {replay_dealt} 点伤害"
                       + (f"（护盾吸收 {replay_absorbed}）" if replay_absorbed else "") + "！")


def _apply_control(target: Fighter, name: str, message: str) -> str:
    immunity = int(target.eff("control_immunity_turns", 0) or 0)
    if immunity > 0:
        return f"【{name}】{target.name}受{target.eff('control_immunity_type', '涅槃真火护体')}庇护，免疫控制。"
    if target.eff("first_control_immunity", False):
        target.effects["first_control_immunity"] = False
        bonus = float(target.eff("dodge_after_control", 0) or 0)
        target.effects["dodge_chance_once"] = max(
            float(target.eff("dodge_chance_once", 0) or 0), bonus)
        tail = f"并获得一次 {bonus:.0%} 闪避" if bonus else ""
        return f"【{name}】{target.name} 首次免疫控制{tail}"
    target.effects["stun_turns"] = int(target.eff("stun_turns", 0) or 0) + 1
    return f"【{name}】{message}（{target.name} 被定身）"


def _gongfa_numeric_multiplier(unit: Fighter, skill: Mapping) -> float:
    name = str(skill.get("name") or "")
    prof = unit.tags.get("gongfa_prof")
    if not isinstance(prof, Mapping) or name not in prof:
        return 1.0
    try:
        from ..trib import stage_of
        return float(stage_of(float(prof.get(name, 0) or 0))[3])
    except (TypeError, ValueError):
        return 1.0


def _gongfa_combat_multiplier(unit: Fighter, skill: Mapping) -> float:
    name = str(skill.get("name") or "")
    prof = unit.tags.get("gongfa_prof")
    if not isinstance(prof, Mapping) or name not in prof:
        return 1.0
    try:
        from ..trib import stage_of
        return float(stage_of(float(prof.get(name, 0) or 0))[2])
    except (TypeError, ValueError):
        return 1.0


def _gongfa_trigger_chance(unit: Fighter, skill: Mapping) -> float:
    base = min(1.0, max(0.0, float(skill.get("pr", 0) or 0)))
    if str(skill.get("class") or "") != "功法":
        return base
    name = str(skill.get("name") or "")
    prof = unit.tags.get("gongfa_prof")
    if not isinstance(prof, Mapping) or name not in prof:
        return base
    try:
        from ..trib import stage_of
        trigger = float(stage_of(float(prof.get(name, 0) or 0))[1])
    except (TypeError, ValueError):
        trigger = 1.0
    return min(1.0, max(0.0, base * trigger))


def _gongfa_defense_multiplier(unit: Fighter, skill: Mapping) -> float:
    from . import loadout  # loadout imports engine.Fighter, so defer to break the cycle
    return loadout.defense_skill_multiplier(skill, unit.tags.get("gongfa_prof") or {})


def _gongfa_defense_pr(unit: Fighter, skill: Mapping) -> float:
    return _gongfa_trigger_chance(unit, skill)


def _bar_change(bars: Any, index: int | str, unit: Fighter, amount: int) -> int:
    if isinstance(bars, MutableMapping):
        key = _raid_key(unit, str(index))
        value = max(0, min(battle.ACTION_BAR_MAX, int(bars.get(key, 0) or 0) + int(amount)))
        bars[key] = value
        return value
    if isinstance(bars, list) and isinstance(index, int) and 0 <= index < len(bars):
        value = max(0, min(battle.ACTION_BAR_MAX, int(bars[index] or 0) + int(amount)))
        bars[index] = value
        return value
    return 0


def _dodges_next_attack(target: Fighter, rng: random.Random) -> bool:
    once = min(0.45, max(0.0, float(target.eff("dodge_chance_once", 0) or 0)))
    chance = min(0.45, max(0.0, float(target.eff("dodge_chance", 0) or 0)) + once)
    if once:
        target.effects["dodge_chance_once"] = 0.0
    return bool(chance and rng.random() < chance)


def _dao_treasure_critical(attacker: Fighter, multiplier: float, log: list[str]) -> float:
    if attacker.effects.pop("dao_treasure_crit_block_once", False) and multiplier > 1:
        multiplier = 1.0
        log.append(f"【命数否决】{attacker.name}本应降临的暴击被大道从命途中删去。")
    if attacker.effects.pop("dao_treasure_crit_once", False):
        multiplier = max(multiplier, float(attacker.tags.get("dao_treasure_crit_damage", 1.5) or 1.5))
        log.append(f"【命数既定】{attacker.name}首击必定暴击。")
    elif "dao_treasure_crit_damage" in attacker.tags:
        multiplier = max(multiplier, float(attacker.tags.get("dao_treasure_crit_damage", 1.5) or 1.5))
    return multiplier


def _dao_treasure_law_damage(attacker: Fighter, defender: Fighter, damage: int,
                             log: list[str]) -> int:
    if "dao_treasure_law_counter" not in attacker.effects:
        return damage
    counter = int(attacker.effects.get("dao_treasure_law_counter", 0) or 0) + 1
    if counter < 3:
        attacker.effects["dao_treasure_law_counter"] = counter
        log.append(f"【万法道痕】{attacker.name}已推演敌法{counter}/3。")
        return damage
    attacker.effects["dao_treasure_law_counter"] = 0
    cap = max(1, int(defender.hp_max * (0.1 if defender.tags.get("boss") else 0.3)))
    extra = max(1, min(int(max(0, damage) * 0.7), cap))
    log.append(f"【万法反演】三道法痕归一，追加 {_format_game_number(extra)} 点法则伤害。")
    return damage + extra


def _dao_treasure_domain_reduction(defender: Fighter, damage: int,
                                  log: list[str]) -> int:
    turns = int(defender.effects.get("dao_treasure_domain_turns", 0) or 0)
    reduction = float(defender.effects.get("dao_treasure_domain_reduction", 0) or 0)
    if turns <= 0 or reduction <= 0:
        return damage
    return int(damage * (1 - reduction))


def _low_hp_shield(target: Fighter, hp_before: int, damage: int) -> tuple[int, int, str]:
    ratio = max(0.0, float(target.eff("low_hp_shield_ratio", 0) or 0))
    if (ratio <= 0 or target.eff("low_hp_shield_used", False)):
        hp_after = max(0, hp_before - damage)
        return hp_after, hp_before - hp_after, ""
    threshold = min(0.95, max(0.0, float(target.eff("low_hp_shield_threshold", 0.3) or 0.3)))
    threshold_hp = max(1, int(target.hp_max * threshold))
    if hp_before <= threshold_hp or hp_before - damage > threshold_hp:
        hp_after = max(0, hp_before - damage)
        return hp_after, hp_before - hp_after, ""
    spill = max(0, damage - (hp_before - threshold_hp))
    shield = max(1, int(target.hp_max * ratio))
    absorbed = min(shield, spill)
    target.effects["shield"] = int(target.eff("shield", 0) or 0) + shield - absorbed
    target.effects["low_hp_shield_used"] = True
    hp_after = max(0, threshold_hp - (spill - absorbed))
    return hp_after, hp_before - hp_after, f"（低血护盾触发，生成 {_format_game_number(shield)}）"


# ------------------------------------------------------- 技能池结算（W1-5）

SKILL_BEILV_CAP = 50.0   # 数据异常钳制（九幽魔体 1e17 / 鹿目圆 100）


def _uses(f: Fighter) -> dict:
    return f.tags.setdefault("skill_uses", {})


def _left(f: Fighter, sk: Mapping) -> int:
    """剩余次数：cnt=-1 无限；cnt≥0 时以 tags.skill_uses 记账。"""
    cnt = int(sk.get("cnt", -1) if sk.get("cnt", -1) is not None else -1)
    if cnt < 0:
        return -1
    return int(_uses(f).get(str(sk.get("name")), cnt))


def _spend(f: Fighter, sk: Mapping) -> None:
    name = str(sk.get("name"))
    left = _left(f, sk)
    if left > 0:
        _uses(f)[name] = left - 1


def _on_round(sk: Mapping, action_index: int | None) -> bool:
    """原版 cnt 语义：指定第几回合触发（-1 = 每回合）。action_index 为空时不过滤。"""
    if action_index is None:
        return True
    raw = sk.get("cnt", -1)
    cnt = -1 if raw is None else int(raw)
    return cnt == -1 or cnt == int(action_index)


def try_heal_skills(f: Fighter, hp: list[int], idx: int, rng: random.Random,
                    log: list[str], timing: str = "行动前") -> None:
    """生机技能：按「触发时机」分流（原版 不灭经=行动前 / 者字秘=受击后）。

    无「触发时机」字段的条目按行动前处理，兼容旧数据。
    """
    for sk in f.tags.get("heal_skills") or []:
        if str(sk.get("触发时机") or "行动前") != timing:
            continue
        if _left(f, sk) == 0:
            continue
        pr = float(sk.get("pr", 0) or 0)
        if pr <= 0 or rng.random() >= pr:
            continue
        ratio = min(1.0, max(0.01, float(sk.get("回复比例", 0) or 0)))
        gained = max(1, int(f.hp_max * ratio))
        if hp[idx] >= f.hp_max:
            continue
        before = hp[idx]
        hp[idx] = min(f.hp_max, hp[idx] + gained)
        _spend(f, sk)
        log.append(f"【{sk.get('name')}】{sk.get('msg1', '')}"
                   f"｜{f.name} 回复 {_format_game_number(hp[idx] - before)}，血量 {hp[idx]}")


def roll_attack_skills(
    atk_u: Fighter, def_u: Fighter, dmg: int, rng: random.Random,
    *, triggered: list[Mapping] | None = None, action_index: int | None = None,
    type_gain: dict[str, int] | None = None,
    action_bars: Any = None, attacker_index: int | str | None = None,
    defender_index: int | str | None = None,
) -> tuple[int, list[str]]:
    """出手攻击技能：池内逐条判定，同击最多 3 条（原版 count==3 中断）。

    触发条件对齐原版：cnt 为「第几回合」（-1 每回合）+ 掷 pr。
    命中 → 伤害 ×beilv + other（法球不吃倍率）、控制=1 → 定身、增量按攻击类型入桶。
    """
    extra: list[str] = []
    pool = atk_u.tags.get("atk_skills") or []
    triggered_owners = (atk_u.tags.setdefault("raid_triggered_gongfa", set())
                        if atk_u.tags.get("raid_is_player") else None)
    learned = set(atk_u.tags.get("raid_learned_gongfa") or ())
    shared_roll = rng.random() if pool else None
    counter_shown = False
    hits = 0
    for sk in pool:
        if hits >= 3:
            break
        if not _on_round(sk, action_index) or _left(atk_u, sk) == 0:
            continue
        pr = _gongfa_trigger_chance(atk_u, sk)
        if pr <= 0 or (shared_roll if shared_roll is not None else rng.random()) >= pr:
            continue
        from .time_river import countered_skill
        if countered_skill(atk_u, sk):
            if not counter_shown:
                extra.append(f"【时间长河反制】{atk_u.name}的{sk['name']}被截断。")
                counter_shown = True
            continue
        raw_b = sk.get("beilv")
        beilv = (1.0 if raw_b is None else float(raw_b)) * _gongfa_combat_multiplier(atk_u, sk)
        beilv = min(SKILL_BEILV_CAP, max(0.1, beilv))
        before = dmg
        dmg = max(1, int(dmg * beilv + float(sk.get("other", 0) or 0)))
        if type_gain is not None:
            key = str(sk.get("攻击类型") or "神通")
            type_gain[key] = type_gain.get(key, 0) + (dmg - before)
        extra.append(f"【{sk.get('name')}】{sk.get('msg1', '')}（伤害 ×{beilv:g}）")
        if sk.get("控制") == 1:
            extra.append(_apply_control(def_u, str(sk.get("name") or "控制技能"),
                                        str(sk.get("msg2") or "")))
        if sk.get("负面效果"):
            raw_beilv = sk.get("beilv")
            skill_multiplier = 1.0 if raw_beilv is None else float(raw_beilv)
            tick_damage = max(0, int(((dmg - before) * skill_multiplier
                                      + float(sk.get("other", 0) or 0))
                                     * _gongfa_combat_multiplier(atk_u, sk)))
            if tick_damage:
                def_u.effects["gongfa_negative"] = {
                    "name": str(sk.get("负面类型") or sk.get("name") or "负面效果"),
                    "damage": tick_damage,
                    "turns": max(1, int(sk.get("负面回合", 1) or 1)),
                    "source": str(sk.get("name") or ""),
                }
        if sk.get("不可复活") == 1:
            def_u.effects["_attack_no_revive"] = True
        if action_bars is not None and attacker_index is not None:
            numeric = _gongfa_numeric_multiplier(atk_u, sk)
            boost = max(0, int(round(float(sk.get("拉条", 0) or 0) * numeric)))
            if boost:
                value = _bar_change(action_bars, attacker_index, atk_u, boost)
                extra.append(f"【{sk.get('name')}】{atk_u.name}行动条前进 {boost}。")
                if value >= battle.ACTION_BAR_MAX:
                    atk_u.effects["immediate_action"] = True
            speed = float(sk.get("速度加成", 0) or 0)
            if speed:
                if sk.get("速度加成类型") == "固定":
                    atk_u.speed = max(1, int(atk_u.speed + speed))
                else:
                    atk_u.speed_boost = max(0.05, atk_u.speed_boost + speed * numeric)
                extra.append(f"【{sk.get('name')}】{atk_u.name}速度提升 {speed:.1%}。")
        if (action_bars is not None and defender_index is not None
                and float(sk.get("推条", 0) or 0) > 0):
            push = max(0, int(round(float(sk.get("推条", 0) or 0)
                                    * _gongfa_numeric_multiplier(atk_u, sk))))
            if push:
                _bar_change(action_bars, defender_index, def_u, -push)
                extra.append(f"【{sk.get('name')}】{def_u.name}行动条后退 {push}。")
        if triggered is not None:
            triggered.append(sk)
        if atk_u.tags.get("raid_is_player") and str(sk.get("class") or "") == "功法":
            owner = str(sk.get("熟练度归属") or sk.get("name") or "").strip()
            if owner and owner in learned:
                triggered_owners.add(owner)
        hits += 1
    return dmg, extra


def type_multiplier(dmg: int, type_gain: Mapping[str, int] | None,
                    atk_u: Fighter, def_u: Fighter) -> tuple[float, list[str]]:
    """按「攻击类型」分桶求整体系数（原版类型桶）：基础伤害归神通，各自吃类型增伤/减免。

    type_dealt / type_taken 由 loadout 从遗珍等来源写入；空表时返回 1.0，不改变数值。
    """
    gain = {str(k): int(v) for k, v in (type_gain or {}).items() if v}
    if not gain:
        return 1.0, []
    dealt_by = atk_u.eff("type_dealt", {}) or {}
    taken_by = def_u.eff("type_taken", {}) or {}
    if not isinstance(dealt_by, Mapping) or not isinstance(taken_by, Mapping):
        return 1.0, []
    if not dealt_by and not taken_by:
        return 1.0, []
    base = max(1, int(dmg) - sum(gain.values()))
    buckets = {"神通": base}
    for t, v in gain.items():
        buckets[t] = buckets.get(t, 0) + v
    total = 0.0
    plain = 0
    notes: list[str] = []
    for t, val in buckets.items():
        if val <= 0:
            continue
        plain += val
        up = float(dealt_by.get(t, 0) or 0)
        down = float(taken_by.get(t, 0) or 0)
        hit = val * (1 + up) * max(0.0, 1 - down)
        total += hit
        if up or down:
            notes.append(f"【{t}】类型增伤 +{up:.0%} / 减免 -{down:.0%}")
    if plain <= 0:
        return 1.0, notes
    return max(0.0, total / plain), notes


def _apply_hit_effects(attacker, defender, hp, index, triggered, log):
    for skill in triggered:
        if skill.get("时间长河效果") == "剥落无敌气魄":
            defender.atk = max(1, defender.atk // 2)
            defender.defense = max(1, defender.defense // 2)
            defender.hp_max = max(1, defender.hp_max // 2)
            hp[index] = max(1, hp[index] // 2)
            defender.hp = hp[index]
            log.append(f"【{skill['name']}】{defender.name}的攻、防、生命上限与当前气血减半。")
        if skill.get("不可复活") == 1:
            defender.effects["revive_disabled"] = True
            log.append(f"【{skill.get('name') or '禁复生'}】{defender.name}本次战斗被封禁复活。")
        teaching = skill.get("真意传授")
        if teaching:
            used = defender.tags.setdefault("river_teaching_seen", set())
            used.add(str(skill["name"]))


def _is_dodged(doc: Fighter, rng: random.Random) -> bool:
    return _dodges_next_attack(doc, rng)


def _tick_gongfa_negative(unit: Fighter, hp: Any, index: int | str, log: list[str]) -> bool:
    negative = unit.eff("gongfa_negative")
    if not isinstance(negative, dict) or int(negative.get("turns", 0) or 0) <= 0:
        return False
    damage = max(0, int(negative.get("damage", 0) or 0))
    hp[index] = max(0, int(hp[index]) - damage)
    unit.hp = hp[index]
    negative["turns"] = max(0, int(negative.get("turns", 0) or 0) - 1)
    log.append(f"【{negative.get('name') or '负面效果'}】{unit.name}受到持续伤害 {_format_game_number(damage)}，剩余 {_format_game_number(hp[index])} 气血。")
    if not negative["turns"]:
        unit.effects.pop("gongfa_negative", None)
    return hp[index] <= 0


def _tick_action_effects(unit, hp, index, log):
    from .time_river import tick_cang_suppression
    unit.hp = hp[index]
    note = tick_cang_suppression(unit)
    if note:
        hp[index] = unit.hp
        log.append(note)
    duration = int(unit.eff("time_river_damage_reduction_turns"))
    if duration:
        unit.effects["time_river_damage_reduction_turns"] = duration - 1
        if duration == 1:
            unit.effects["time_river_damage_reduction"] = 0.0
    dao_turns = int(unit.effects.get("dao_treasure_domain_turns", 0) or 0)
    if dao_turns > 0:
        unit.effects["dao_treasure_domain_turns"] = dao_turns - 1
        if dao_turns == 1:
            unit.effects.pop("dao_treasure_domain_reduction", None)
            log.append(f"【大道界归隐】{unit.name}收束世界法则，一界镇压结束。")
def _tick_control_immunity(unit: Fighter) -> None:
    turns = max(0, int(unit.eff("control_immunity_turns", 0) or 0))
    if not turns:
        return
    unit.effects["stun_turns"] = 0
    if unit.effects.pop("control_immunity_fresh", False):
        return
    unit.effects["control_immunity_turns"] = turns - 1
    if turns == 1:
        unit.effects.pop("control_immunity_type", None)


def roll_defense_skills(
    def_u: Fighter, dealt: int, rng: random.Random, *, action_index: int | None = None,
    attacker: Fighter | None = None, hp: Any = None, attacker_index: int | str | None = None,
) -> tuple[int, list[str]]:
    """受击防御技能（原版语义）：按 优先级 升序，共享一次随机，命中一条即生效。

    beilv ≤ 1 视为减伤率（原版封顶 95%），beilv = 0 完全格挡；护盾/反弹/负面转移随该条结算。
    """
    extra: list[str] = []
    pool = def_u.tags.get("def_skills") or []
    if not pool:
        return dealt, extra
    triggered_owners = (def_u.tags.setdefault("raid_triggered_gongfa", set())
                        if def_u.tags.get("raid_is_player") else None)
    learned = set(def_u.tags.get("raid_learned_gongfa") or ())
    shared = rng.random()
    ordered = sorted(pool, key=lambda s: int(s.get("优先级", 999) or 999))
    for sk in ordered:
        if not _on_round(sk, action_index) or _left(def_u, sk) == 0:
            continue
        pr = _gongfa_defense_pr(def_u, sk)
        if pr <= 0 or shared >= pr:
            continue
        incoming = dealt
        beilv = _gongfa_defense_multiplier(def_u, sk)
        if beilv <= 0:
            dealt = 0
            extra.append(f"【{sk.get('name')}】{sk.get('msg1', '')}——完全格挡！")
        elif beilv < 1.0:
            dealt = max(1, int(dealt * max(0.05, beilv)))
            extra.append(f"【{sk.get('name')}】{sk.get('msg1', '')}（{def_u.name} 受伤 ×{max(0.05, beilv):g}）")
        else:
            extra.append(f"【{sk.get('name')}】{sk.get('msg1', '')}")
        shield_add = int(sk.get("护盾值", 0) or 0)
        if shield_add > 0:
            def_u.effects["shield"] = int(def_u.eff("shield", 0) or 0) + shield_add
        rb = min(1.0, max(0.0, float(sk.get("反弹伤害", 0) or 0)
                          * _gongfa_numeric_multiplier(def_u, sk)))
        if rb and attacker is not None and hp is not None and attacker_index is not None:
            reflected = min(max(0, int(hp[attacker_index])), int(incoming * rb))
            hp[attacker_index] = max(0, int(hp[attacker_index]) - reflected)
            attacker.hp = hp[attacker_index]
            if reflected:
                extra.append(f"【{sk.get('name')}】反弹 {_format_game_number(reflected)} 点伤害。")
        sr = float(sk.get("持续减伤", 0) or 0)
        if sr > 0 and int(sk.get("持续减伤回合", 0) or 0) > 0:
            def_u.effects["damage_reduction"] = max(
                float(def_u.eff("damage_reduction", 0) or 0), min(0.95, sr))
        _spend(def_u, sk)
        if def_u.tags.get("raid_is_player") and str(sk.get("class") or "") == "功法":
            owner = str(sk.get("熟练度归属") or sk.get("name") or "").strip()
            if owner and owner in learned:
                triggered_owners.add(owner)
        break
    return dealt, extra


def _next_action(sides: list[Fighter], bars: list[int], advance_limit: int) -> tuple[int | None, list[int]]:
    """推进原版 5000 点行动条，返回行动方和本次有效速度。"""
    for _ in range(max(1, int(advance_limit))):
        for idx, fighter in enumerate(sides):
            if fighter.effects.get("immediate_action"):
                fighter.effects["immediate_action"] = False
                speeds = [max(0, int(unit.speed * unit.speed_boost)) for unit in sides]
                return idx, speeds
        speeds = [
            int(unit.speed * unit.speed_boost *
                (1 - max(0.0, float(unit.eff("speed_down_pct", 0) or 0))))
            for unit in sides
        ]
        bars[0] += speeds[0]
        bars[1] += speeds[1]
        ready = [idx for idx, bar in enumerate(bars) if bar >= battle.ACTION_BAR_MAX]
        if len(ready) == 2:
            abs_a = bool(sides[0].tags.get("absolute_first"))
            abs_b = bool(sides[1].tags.get("absolute_first"))
            if abs_a != abs_b:
                return (0 if abs_a else 1), speeds
            return (0 if speeds[0] >= speeds[1] else 1), speeds
        if ready:
            return ready[0], speeds
    return None, [0, 0]


def run_1v1(
    a: Fighter, b: Fighter, rng: random.Random,
    max_rounds: int = DEFAULT_MAX_ROUNDS, skip_first: tuple[int, ...] = (),
    *, opening_log: Sequence[str] = (), preserve_hp_on_timeout: bool = False,
) -> BattleResult:
    """按速度行动条驱动；超限默认裁决，可选保留双方气血并返回未决。"""
    sides = [a, b]
    hp = [max(0, a.hp), max(0, b.hp)]
    if not all(hp):
        winner = 0 if hp[0] else 1 if hp[1] else None
        return BattleResult(winner, list(opening_log), hp[0], hp[1])
    bars = [max(0, int(a.action_bar)), max(0, int(b.action_bar))]
    winner: int | None = None
    skipped: set[int] = set()
    log = list(opening_log)
    rage_stacks = [0, 0]
    acts = [0, 0]
    action_limit = max(1, int(max_rounds))
    timed_out = False

    for rnd in range(1, action_limit + 1):
        for unit in sides:
            _tick_control_immunity(unit)
        i, speeds = _next_action(sides, bars, battle.ACTION_BAR_ADVANCE_LIMIT)
        if i is None:
            log.append("天地元气紊乱，强制结束战斗！")
            break
        j = 1 - i
        atk_u, def_u = sides[i], sides[j]
        bars[i] = 0
        if _tick_gongfa_negative(atk_u, hp, i, log):
            if not _try_revive(atk_u, hp, i, log, rng):
                winner = j
                break
        _tick_action_effects(atk_u, hp, i, log)
        if i in skip_first and i not in skipped:
            skipped.add(i)
            log.append(f"第{rnd}回合：{atk_u.name}被大阵困住，无法出手")
            continue
        stun = int(atk_u.eff("stun_turns", 0) or 0)
        if stun > 0:
            atk_u.effects["stun_turns"] = stun - 1
            log.append(f"第{rnd}回合：{atk_u.name}被定身，无法出手")
            continue

        acts[i] += 1
        if atk_u.eff("cang_emperor_suppression", False):
            from .time_river import tick_cang_suppression
            suppression_note = tick_cang_suppression(atk_u)
            if suppression_note:
                hp[i] = max(0, min(atk_u.hp_max, int(atk_u.hp)))
                log.append(suppression_note)
        for sid in atk_u.skills:
            spec = skills.get(sid)
            if spec and spec.on_turn:
                spec.on_turn(atk_u, def_u,
                             {"rng": rng, "round": rnd, "log": log, "hp": hp, "side": i})

        try_heal_skills(atk_u, hp, i, rng, log)
        can_bypass = any(sk.get("不可防御") for sk in atk_u.tags.get("atk_skills") or ())
        if not can_bypass and _dodges_next_attack(def_u, rng):
            log.append(f"第{rnd}回合：{def_u.name}看穿攻势，避开一击")
            continue
        pet_bonus = max(0.0, float(atk_u.eff("pet_combat_bonus", 0) or 0))
        if pet_bonus and not atk_u.tags.get("_pet_combat_bonus_used") and rng.random() < 0.35:
            atk_u.tags["_pet_combat_bonus_used"] = True
            atk_u.atk = max(1, int(atk_u.atk * (1 + pet_bonus)))
            atk_u.defense = max(1, int(atk_u.defense * (1 + pet_bonus)))
            hp[i] = min(atk_u.hp_max, int(hp[i] * (1 + pet_bonus)))
            log.append(f"仙宠【{atk_u.name}】辅佐出战，攻防与当前气血提升 {pet_bonus:.0%}。")
        take_damage_pct = max(0.0, float(atk_u.eff("take_damage_attack_pct", 0) or 0))
        combo_pct = max(0.0, float(atk_u.eff("combo_attack_pct", 0) or 0))
        rage_mult = 1 + take_damage_pct * rage_stacks[i]
        combo_mult = 1 + combo_pct * min(10, max(0, rnd - 1))
        attack = max(1, int(atk_u.atk * rage_mult * combo_mult + 0.5))
        dmg, crit = battle.attack_harm(
            max(1, attack * 0.85), max(1, def_u.defense),
            rng, atk_u.bao, atk_u.crit_damage,
        )
        rolled_mult = float(atk_u.crit_damage or 1.5) if crit else 1.0
        resolved_mult = _dao_treasure_critical(atk_u, rolled_mult, log)
        if resolved_mult != rolled_mult:
            dmg = max(0, int(dmg / rolled_mult * resolved_mult))
        crit = resolved_mult > 1
        execute = max(0.0, float(atk_u.eff("execute_pct", 0) or 0))
        if execute and hp[j] / max(1, def_u.hp_max) <= 0.15:
            dmg = int(dmg * (1 + execute))
        summon = max(0.0, float(atk_u.eff("summon_pct", 0) or 0))
        dmg += int(attack * summon)
        triggered: list[Mapping] = []
        type_gain: dict[str, int] = {}
        dmg, atk_extra = roll_attack_skills(atk_u, def_u, dmg, rng, triggered=triggered,
                                           action_index=rnd, type_gain=type_gain,
                                           action_bars=bars, attacker_index=i, defender_index=j)
        log.extend(atk_extra)
        _apply_hit_effects(atk_u, def_u, hp, j, triggered, log)
        unblockable = any(sk.get("不可防御") == 1 for sk in triggered)
        if can_bypass and not unblockable and _dodges_next_attack(def_u, rng):
            log.append(f"第{rnd}回合：{def_u.name}看穿攻势，避开一击")
            continue
        orb = float(atk_u.eff("orb", 0.0) or 0.0)
        orb_dmg = (int(atk_u.atk * orb) if orb > 0 else 0)
        orb_dmg += max(0, int(atk_u.eff("orb_damage_flat", 0) or 0))
        dealt = dmg + orb_dmg
        type_mult, type_notes = type_multiplier(dmg, type_gain, atk_u, def_u)
        if type_mult != 1.0:
            dealt = max(0, int(dealt * type_mult))
            log.extend(type_notes)
        if not unblockable:
            dealt, def_extra = roll_defense_skills(
                def_u, dealt, rng, action_index=rnd, attacker=atk_u, hp=hp, attacker_index=i)
            log.extend(def_extra)
        dealt = _dao_treasure_law_damage(atk_u, def_u, dealt, log)
        damage_mult = max(0.0, float(atk_u.eff("dmg_dealt_mult", 1.0) or 0))
        damage_mult *= max(0.0, float(def_u.eff("dmg_taken_mult", 1.0) or 0))
        if damage_mult != 1.0:
            dealt = max(0, int(dealt * damage_mult))
        reduction = min(0.65, max(0.0, float(def_u.eff("damage_reduction", 0) or 0),
                      float(def_u.eff("time_river_damage_reduction", 0) or 0)))
        if reduction:
            dealt = max(0, int(round(dealt * (1 - reduction))))
        dealt = _dao_treasure_domain_reduction(def_u, dealt, log)
        shield = int(def_u.eff("shield", 0) or 0)
        suffix = ""
        if shield > 0:
            absorbed = min(shield, dealt)
            def_u.effects["shield"] = shield - absorbed
            dealt -= absorbed
            if absorbed:
                suffix += f"（护盾吸收 {absorbed}）"
        hp[j], dealt, shield_note = _low_hp_shield(def_u, hp[j], dealt)
        suffix += shield_note
        if dealt > 0:
            rage_stacks[j] = min(10, rage_stacks[j] + 1)
        # 原版：受击后生机技能（者字秘等）按触发时机回血
        if hp[j] > 0:
            try_heal_skills(def_u, hp, j, rng, log, "受击后")
        if orb_dmg > 0:
            suffix += f"，法球 {orb_dmg}"
        line = (f"第{rnd}回合：{atk_u.name}出手，对{def_u.name}造成 {dealt} 点伤害"
                + ("（暴击！）" if crit else "") + suffix
                + f"，{def_u.name}剩余 {hp[j]}")
        reflect = float(def_u.eff("reflect", 0.0) or 0.0)
        reflect_chance = min(0.45, max(0.0, float(def_u.eff("reflect_chance", 0) or 0)))
        if reflect_chance and rng.random() < reflect_chance:
            reflect = max(reflect, min(1.0, max(0.0, float(def_u.eff("reflect_pct", 0) or 0))))
        if reflect > 0 and dealt > 0:
            back = min(int(dealt * reflect), hp[i])
            if back > 0:
                hp[i] -= back
                rage_stacks[i] = min(10, rage_stacks[i] + 1)
                line += f"，反噬 {back}"
        lifesteal = float(atk_u.eff("lifesteal", 0.0) or 0.0)
        if lifesteal > 0 and dealt > 0:
            heal = min(int(dealt * lifesteal), atk_u.hp_max - hp[i])
            if heal > 0:
                hp[i] += heal
                line += f"，汲取 {heal}"
        extra_chance = min(0.55, max(0.0, float(atk_u.eff("extra_action_chance", 0) or 0)))
        if extra_chance and hp[j] > 0 and rng.random() < extra_chance:
            extra_damage = max(1, int(dmg * 0.55))
            extra_damage = max(0, int(round(extra_damage * (1 - reduction))))
            hp[j], extra_damage, extra_shield_note = _low_hp_shield(def_u, hp[j], extra_damage)
            dealt += extra_damage
            line += f"，额外行动追击 {extra_damage}{extra_shield_note}"
        rider = min(0.6, max(0.0, float(atk_u.eff("rider_kick_chance", 0) or 0)))
        if rider and hp[j] > 0 and hp[j] / max(1, def_u.hp_max) <= 0.3 \
                and rng.random() < rider:
            def_u.effects["shield"] = 0
            hp[j] = 0
            line = (f"第{rnd}回合：{atk_u.name}发动最终骑士驾驭·Decade骑士踢，"
                    f"一击终结{def_u.name}！")
        log.append(line)
        _endless_procs_tick(atk_u, def_u, hp, i, j, acts[i], rng, log)
        if hp[j] <= 0:
            if _try_revive(def_u, hp, j, log, rng):
                continue
            winner = i
            break
        if hp[i] <= 0:
            if _try_revive(atk_u, hp, i, log, rng):
                continue
            winner = j
            break
    else:
        timed_out = True

    if winner is None and timed_out:
        if preserve_hp_on_timeout:
            log.append(
                f"战局已达{action_limit}回合上限，本次讨伐未决，双方保留当前气血。"
            )
        elif action_limit < DEFAULT_MAX_ROUNDS:
            ratio_a = hp[0] / a.hp if a.hp > 0 else 0.0
            ratio_b = hp[1] / b.hp if b.hp > 0 else 0.0
            if abs(ratio_a - ratio_b) >= 1e-9:
                winner = 0 if ratio_a > ratio_b else 1
        else:
            log.append(f"战局陷入僵持，已达{action_limit}回合上限，天道降下裁决！")
            if hp[0] > hp[1]:
                winner = 0
                hp[1] = 0
                log.append(f"{a.name}略占上风，险胜！")
            elif hp[1] > hp[0]:
                winner = 1
                hp[0] = 0
                log.append(f"{b.name}略占上风，险胜！")
            else:
                hp[0] = hp[1] = 0
                log.append("双方战至力竭，平局收场！")
    a.hp, b.hp = hp
    return BattleResult(winner, log, hp[0], hp[1], timed_out=timed_out)


@dataclass
class TeamBattleResult:
    winner: int | None
    log: list[str]
    a_hp: int
    b_hp: int
    a_survivors: list[str]
    b_survivors: list[str]
    damage_by_side: tuple[int, int] = (0, 0)
    damage_by_unit: dict[int, int] = field(default_factory=dict)
    timed_out: bool = False


def _team_strike(atk_u: Fighter, def_u: Fighter, rng: random.Random,
                 round_no: int, log: list[str], hp_table: list[int],
                 indexes: dict[int, int], rage_stacks: dict[int, int], action_index: int,
                 action_bars: list[int]) -> int:
    """zd_battle_team 命中主链：0.85 Harm、独立暴击、法球、技能和防御结算。"""
    atk_idx, def_idx = indexes[id(atk_u)], indexes[id(def_u)]
    stun = int(atk_u.eff("stun_turns", 0) or 0)
    if stun > 0:
        atk_u.effects["stun_turns"] = stun - 1
        log.append(f"第{round_no}回合：{atk_u.name}被定身，无法出手")
        return 0
    for sid in atk_u.skills:
        spec = skills.get(sid)
        if spec and spec.on_turn:
            spec.on_turn(atk_u, def_u,
                         {"rng": rng, "round": round_no, "log": log, "hp": hp_table, "side": atk_idx})
    try_heal_skills(atk_u, hp_table, atk_idx, rng, log)
    atk_u.hp = hp_table[atk_idx]
    take_damage_pct = max(0.0, float(atk_u.eff("take_damage_attack_pct", 0) or 0))
    combo_pct = max(0.0, float(atk_u.eff("combo_attack_pct", 0) or 0))
    attack = max(1, int(atk_u.atk * (1 + take_damage_pct * rage_stacks[id(atk_u)])
                        * (1 + combo_pct * min(10, max(0, round_no - 1))) + 0.5))
    crit_mult = battle.baojishanghai(
        atk_u.bao, rng, atk_u.crit_damage if atk_u.crit_damage is not None
        else min(max(0.0, atk_u.bao) + battle.CRIT_BASE, battle.CRIT_CAP))
    crit_mult = _dao_treasure_critical(atk_u, crit_mult, log)
    damage = battle.harm(max(1, attack * 0.85), max(1, def_u.defense), rng)[0]
    damage = int(damage * crit_mult)
    if hp_table[def_idx] / max(1, def_u.hp_max) <= 0.15:
        damage = int(damage * (1 + max(0.0, float(atk_u.eff("execute_pct", 0) or 0))))
    damage += max(0, int(attack * float(atk_u.eff("summon_pct", 0) or 0)))
    orb = max(0.0, float(atk_u.eff("orb", 0) or 0))
    damage += int(atk_u.atk * orb) + max(0, int(atk_u.eff("orb_damage_flat", 0) or 0))
    triggered: list[Mapping] = []
    type_gain: dict[str, int] = {}
    damage, attack_log = roll_attack_skills(atk_u, def_u, damage, rng,
                                             triggered=triggered, action_index=action_index,
                                             type_gain=type_gain,
                                             action_bars=action_bars, attacker_index=atk_idx,
                                             defender_index=def_idx)
    log.extend(attack_log)
    _apply_hit_effects(atk_u, def_u, hp_table, def_idx, triggered, log)
    type_mult, type_notes = type_multiplier(damage, type_gain, atk_u, def_u)
    if type_mult != 1.0:
        damage = max(0, int(damage * type_mult))
        log.extend(type_notes)
    if not any(sk.get("不可防御") == 1 for sk in triggered):
        if _dodges_next_attack(def_u, rng):
            log.append(f"第{round_no}回合：{def_u.name}看穿攻势，避开一击")
            return 0
        damage, defense_log = roll_defense_skills(def_u, damage, rng, action_index=action_index)
        log.extend(defense_log)
    damage = _dao_treasure_law_damage(atk_u, def_u, damage, log)
    damage_mult = max(0.0, float(atk_u.eff("dmg_dealt_mult", 1.0) or 0))
    damage_mult *= max(0.0, float(def_u.eff("dmg_taken_mult", 1.0) or 0))
    damage = max(0, int(damage * damage_mult))
    reduction = min(0.65, max(0.0, float(def_u.eff("damage_reduction", 0) or 0),
                      float(def_u.eff("time_river_damage_reduction", 0) or 0)))
    if reduction:
        damage = max(0, int(round(damage * (1 - reduction))))
    damage = _dao_treasure_domain_reduction(def_u, damage, log)
    shield = max(0, int(def_u.eff("shield", 0) or 0))
    absorbed = min(shield, damage)
    if absorbed:
        def_u.effects["shield"] = shield - absorbed
    damage -= absorbed
    hp_table[def_idx], damage, shield_note = _low_hp_shield(def_u, hp_table[def_idx], damage)
    def_u.hp = hp_table[def_idx]
    if hp_table[def_idx] > 0:
        try_heal_skills(def_u, hp_table, def_idx, rng, log, "受击后")
    if absorbed:
        log.append(f"【护盾】{def_u.name}吸收 {absorbed} 点伤害。")
    if shield_note:
        log.append(shield_note)
    if damage > 0:
        rage_stacks[id(def_u)] = min(10, rage_stacks[id(def_u)] + 1)
    log.append(f"第{round_no}回合：{atk_u.name}出手，对{def_u.name}造成 {damage} 点伤害"
               f"{'（暴击）' if crit_mult > 1 else ''}，余 {def_u.hp}")
    reflect = max(0.0, float(def_u.eff("reflect", 0) or 0))
    if reflect and damage:
        reflected = min(hp_table[atk_idx], int(damage * reflect))
        hp_table[atk_idx] -= reflected
        atk_u.hp = hp_table[atk_idx]
        if reflected:
            rage_stacks[id(atk_u)] = min(10, rage_stacks[id(atk_u)] + 1)
            log.append(f"{def_u.name}反噬 {reflected} 点伤害。")
    lifesteal = max(0.0, float(atk_u.eff("lifesteal", 0) or 0))
    if lifesteal and damage and hp_table[atk_idx] > 0:
        healed = min(int(damage * lifesteal), atk_u.hp_max - hp_table[atk_idx])
        hp_table[atk_idx] += healed
        atk_u.hp = hp_table[atk_idx]
    extra = min(0.55, max(0.0, float(atk_u.eff("extra_action_chance", 0) or 0)))
    if extra and atk_u.hp > 0 and def_u.hp > 0 and rng.random() < extra:
        follow = max(1, int(damage * 0.55))
        follow = max(0, int(round(follow * (1 - reduction))))
        hp_table[def_idx], follow, _ = _low_hp_shield(def_u, hp_table[def_idx], follow)
        def_u.hp = hp_table[def_idx]
        damage += follow
        log.append(f"{atk_u.name}额外追击 {follow}，{def_u.name}余 {def_u.hp}")
    return damage


def run_team_battle(a_team: Sequence[Fighter], b_team: Sequence[Fighter],
                    rng: random.Random, *, opening_log: Sequence[str] = ()) -> TeamBattleResult:
    """每轮仅一名就绪者行动，余下行动条累计到下一轮。"""
    a, b = list(a_team), list(b_team)
    units = a + b
    indexes = {id(unit): i for i, unit in enumerate(units)}
    bars = [max(0, int(unit.action_bar)) for unit in units]
    hp = [max(0, int(unit.hp)) for unit in units]
    rage = {id(unit): 0 for unit in units}
    damage = dict.fromkeys(indexes, 0)
    actions = [0] * len(units)
    log = list(opening_log)
    timed_out = False
    for round_no in range(1, TEAM_ACTION_LIMIT + 1):
        if not any(hp[:len(a)]) or not any(hp[len(a):]):
            break
        living = [i for i, value in enumerate(hp) if value > 0]
        ready = [i for i in living if units[i].eff("immediate_action", False)]
        for _ in range(battle.ACTION_BAR_ADVANCE_LIMIT if not ready else 0):
            for i in living:
                unit = units[i]
                speed_down = min(0.95, max(0.0, float(unit.eff("speed_down_pct"))))
                bars[i] += int(unit.speed * unit.speed_boost * (1 - speed_down))
            ready = [i for i in living if bars[i] >= battle.ACTION_BAR_MAX]
            if ready:
                break
        if not ready:
            log.append("行动条无法继续推进，双方保留气血。")
            break
        i = max(ready, key=lambda index: (bool(units[index].tags.get("absolute_first")),
                                          units[index].speed, bars[index]))
        attacker = units[i]
        if attacker.eff("immediate_action", False):
            attacker.effects["immediate_action"] = False
        else:
            bars[i] -= battle.ACTION_BAR_MAX
        if _tick_gongfa_negative(attacker, hp, i, log):
            _try_revive(attacker, hp, i, log, rng)
            attacker.hp = hp[i]
            if hp[i] <= 0:
                attacker.hp = 0
                continue
        _tick_control_immunity(attacker)
        _tick_action_effects(attacker, hp, i, log)
        foes = [j for j in living if (j < len(a)) != (i < len(a))]
        j = foes[int(rng.random() * len(foes))]
        defender = units[j]
        log.append(f"【第{round_no}回合】{attacker.name}抢占先机！")
        damage[id(attacker)] += _team_strike(attacker, defender, rng, round_no, log,
                                             hp, indexes, rage, actions[i], bars)
        actions[i] += 1
        for index in (j, i):
            unit = units[index]
            if hp[index] == 0:
                _try_revive(unit, hp, index, log, rng)
            unit.hp = hp[index]
    else:
        if any(hp[:len(a)]) and any(hp[len(a):]):
            timed_out = True
            log.append(f"战斗达到 {TEAM_ACTION_LIMIT} 次行动上限，双方保留气血。")
    a_alive = [unit for unit in a if unit.hp > 0]
    b_alive = [unit for unit in b if unit.hp > 0]
    winner = 0 if a_alive and not b_alive else 1 if b_alive and not a_alive else None
    return TeamBattleResult(winner, log, sum(hp[:len(a)]), sum(hp[len(a):]),
                            [unit.name for unit in a_alive], [unit.name for unit in b_alive],
                            (sum(damage[id(unit)] for unit in a), sum(damage[id(unit)] for unit in b)),
                            damage, timed_out)


# ------------------------------------------------------- 多人团本（W8-D4）

def _advance_raid_bars(units: Sequence[Fighter], bars: dict[str, int]) -> list[Fighter]:
    """原版团本每大回合推进一次行动条，返回本拍可行动单位。"""
    for unit in units:
        key = _raid_key(unit, str(id(unit)))
        if unit.hp <= 0:
            continue
        base_speed = int(unit.tags.get("speed", unit.speed) or unit.speed or 100)
        speed_down = max(0.0, float(unit.eff("speed_down_pct", 0) or 0))
        bars[key] = bars.get(key, int(unit.action_bar or 0)) + int(
            base_speed * unit.speed_boost * (1 - speed_down))
    ready = [unit for unit in units
             if unit.hp > 0 and bars.get(_raid_key(unit, str(id(unit))), 0) >= battle.ACTION_BAR_MAX]
    ready.sort(key=lambda unit: (
        -int(bool(unit.tags.get("absolute_first"))),
        -int(unit.tags.get("speed", unit.speed) or unit.speed),
        -bars.get(_raid_key(unit, str(id(unit))), 0),
    ))
    return ready


@dataclass
class RaidResult:
    """多人对单 Boss 的回合结算结果。

    key 为 Fighter.tags['key']（玩家 uid / 'boss'），damage 只统计对 Boss 本体
    造成的伤害（不含反弹、治疗与溢出），即伤害账本口径。
    """

    win: bool
    log: list[str]
    damage: dict[str, int]
    boss_hp: int
    rounds: int
    phases: list[str]
    survivors: list[str]
    player_hp: dict[str, int]
    triggered_gongfa: dict[str, list[str]] = field(default_factory=dict)

    def top(self, limit: int = 20) -> list[tuple[str, int]]:
        return sorted(self.damage.items(), key=lambda kv: -kv[1])[:max(1, int(limit))]


def _raid_key(f: Fighter, fallback: str) -> str:
    return str(f.tags.get("key") or fallback)


_MEMORY_PATH_INELIGIBLE = frozenset({"_tahua_type", "_yiqihua_entity", "_万灵魔幡主魂",
                                     "_帝骑分身", "_圆神分身"})


def _raid_memory_eligible(unit: Fighter) -> bool:
    return (not any(unit.tags.get(key) for key in _MEMORY_PATH_INELIGIBLE)
            and not unit.tags.get("is_clone"))


def _raid_strike(
    atk_u: Fighter, def_u: Fighter, hp: dict[str, int], rng: random.Random,
    log: list[str], rnd: int, action_bars: dict[str, int] | None = None,
) -> int:
    """一次出手：复用 1v1 的技能池 / 护盾 / 反噬 / 汲取链，返回对 def 的实际伤害。

    与 run_1v1 的差别：血量表用 key 寻址（多名玩家共享一份），且不做胜负判定。
    """
    ka, kd = _raid_key(atk_u, "atk"), _raid_key(def_u, "def")
    stun = int(atk_u.eff("stun_turns", 0) or 0)
    if stun > 0:
        atk_u.effects["stun_turns"] = stun - 1
        log.append(f"第{rnd}回合：{atk_u.name}被定身，无法出手")
        return 0
    crit_mult = battle.baojishanghai(atk_u.bao, rng,
                                    atk_u.crit_damage if atk_u.crit_damage is not None
                                    else min(max(0.0, atk_u.bao) + battle.CRIT_BASE, battle.CRIT_CAP))
    crit_mult = _dao_treasure_critical(atk_u, crit_mult, log)
    base = battle.calculate_harm(
        atk_u.atk * 0.85,
        max(1, int(def_u.defense * float(def_u.eff("dmg_taken_mult", 1.0)))),
        rng,
    )
    dmg = base
    # 原版 tuanben 计算暴击标记但不把倍率乘入伤害。
    # 伤害采用 Harm(攻×0.85)、法球、攻击方防御10%附加，最后进入圣体增伤乘区。
    orb = float(atk_u.eff("orb", 0.0) or 0.0)
    orb_dmg = int(atk_u.atk * orb) if orb > 0 else 0
    orb_dmg += max(0, int(atk_u.eff("orb_damage_flat", 0) or 0))
    dmg = int((dmg + orb_dmg + int(atk_u.defense * 0.1))
              * float(atk_u.eff("dmg_dealt_mult", 1.0)))
    type_gain: dict[str, int] = {}
    triggered: list[Mapping] = []
    pre_skill = dmg
    dmg, atk_extra = roll_attack_skills(
        atk_u, def_u, dmg, rng, triggered=triggered,
        action_index=rnd, type_gain=type_gain,
        action_bars=action_bars, attacker_index=ka, defender_index=kd)
    log.extend(atk_extra)
    _apply_hit_effects(atk_u, def_u, hp, kd, triggered, log)
    unblockable = any(skill.get("不可防御") == 1 for skill in triggered)
    if not unblockable and _dodges_next_attack(def_u, rng):
        log.append(f"第{rnd}回合：{def_u.name}看穿攻势，避开一击")
        atk_u.hp = hp[ka]
        def_u.hp = hp[kd]
        return 0
    type_mult, type_notes = type_multiplier(pre_skill, type_gain, atk_u, def_u)
    if type_mult != 1.0:
        dmg = max(0, int(dmg * type_mult))
        log.extend(type_notes)
    dealt = dmg
    if not unblockable:
        dealt, def_extra = roll_defense_skills(def_u, dealt, rng, action_index=rnd)
        log.extend(def_extra)
    reduction = min(0.65, max(0.0, float(def_u.eff("damage_reduction", 0) or 0),
                      float(def_u.eff("time_river_damage_reduction", 0) or 0)))
    if reduction:
        dealt = max(0, int(round(dealt * (1 - reduction))))
    suffix = ""
    shield = int(def_u.eff("shield", 0) or 0)
    if shield > 0:
        absorbed = min(shield, dealt)
        def_u.effects["shield"] = shield - absorbed
        dealt -= absorbed
        if absorbed:
            suffix += f"（护盾吸收 {absorbed}）"
    hp[kd], dealt, shield_note = _low_hp_shield(def_u, hp[kd], dealt)
    suffix += shield_note
    if orb_dmg > 0:
        suffix += f"，法球 {orb_dmg}"
    line = (f"第{rnd}回合：{atk_u.name}出手，对{def_u.name}造成 {dealt} 点伤害"
            + ("（暴击！）" if crit_mult > 1.0 else "") + suffix
            + f"，{def_u.name}剩余 {hp[kd]}")
    reflect = float(def_u.eff("reflect", 0.0) or 0.0)
    if reflect > 0 and dealt > 0:
        back = min(int(dealt * reflect), hp[ka])
        if back > 0:
            hp[ka] -= back
            line += f"，反噬 {back}"
    lifesteal = float(atk_u.eff("lifesteal", 0.0) or 0.0)
    if lifesteal > 0 and dealt > 0:
        heal = min(int(dealt * lifesteal), atk_u.hp_max - hp[ka])
        if heal > 0:
            hp[ka] += heal
            line += f"，汲取 {heal}"
    log.append(line)
    atk_u.hp = hp[ka]
    def_u.hp = hp[kd]
    return max(0, dealt)


def run_raid(
    players: Sequence[Fighter], boss: Fighter, rng: random.Random,
    max_rounds: int = 100,
) -> RaidResult:
    """多人对单 Boss 的回合战（W8-D4，对齐原版 tuanben.tb_battle 的语义骨架）。

    每个大回合按原版推进5000点行动条，并让全部就绪角色按超维先手、速度与行动条溢出排序出手。
    Boss 按仇恨（累计伤害）最高的存活玩家单体攻击；`boss.tags['aoe']=True`
    时每5个大回合执行全体攻击。战斗最多100个大回合并受5分钟保护。

    阶段与复活：
    - `boss.tags['phase_revive']`：Boss 首次被打空时满血复活、三维 ×mult（帝尊者字秘·极尽）
    - 玩家依次尝试记忆命途、岁云和装备生机技能；技能失败继续，普通技能成功结束窗口，者字秘可用次数耗尽后结束
    """
    units: list[Fighter] = [boss, *players]
    revive_halted: set[str] = set()
    for i, p in enumerate(players):
        p.tags.setdefault("key", f"p{i}")
        p.tags.setdefault("speed", int(p.speed or 100))
    boss.tags.setdefault("key", "boss")
    boss.tags.setdefault("speed", int(boss.speed or 100))

    keys = {_raid_key(u, f"u{i}"): u for i, u in enumerate(units)}
    hp: dict[str, int] = {k: int(u.hp) for k, u in keys.items()}
    for p in players:
        p.tags.setdefault("raid_madoka_innate", str(p.tags.get("linggen_name") or "") == "鹿目圆")
        p.tags.setdefault("raid_memory_base_attack", int(p.atk))
        p.tags.setdefault("raid_memory_base_hp", int(p.hp_max))
        revive_rows = p.tags.get("raid_revive_skills") or []
        if any(str(row.get("name") or "") == "者字秘" for row in revive_rows):
            p.tags["gongfa_prof"] = dict(p.tags.get("gongfa_prof") or {})
            p.tags["gongfa_prof"].setdefault(
                "者字秘", int((p.tags["gongfa_prof"]).get("者字秘", 0) or 0))
    damage: dict[str, int] = {_raid_key(p, f"p{i}"): 0 for i, p in enumerate(players)}
    hatred: dict[str, int] = {k: 0 for k in damage}
    raid_revive_state: dict[str, dict[str, Any]] = {}
    for i, p in enumerate(players):
        raid_revive_state[_raid_key(p, f"p{i}")] = {
            "revive_skills": {},
            "ordinary_revive_used": False,
            "skill_revive_exhausted": False,
            "suiyun_used": 0,
            "memory_guarded": False,
            "memory_revived": False,
        }
    phase_left = max(0, int(boss.tags.get("phase_revive", 0) or 0))
    phase_mult = max(1.0, float(boss.tags.get("phase_mult", 1.3) or 1.3))
    phase_name = str(boss.tags.get("phase_name") or "者字秘·极尽")
    bkey = _raid_key(boss, "boss")
    raid_bars = { _raid_key(u, f"u{i}"): max(0, int(u.action_bar or 0))
                  for i, u in enumerate(units) }

    log: list[str] = []
    phases: list[str] = []
    win = False
    rounds = 0
    round_limit = max(1, min(int(max_rounds), 100))
    started_at = time.monotonic()

    def try_player_revival(player: Fighter) -> bool:
        """Maintenance tuanben order: Memory Path, Suiyun, then equipped vitality skills."""
        pk = _raid_key(player, "player")
        state = raid_revive_state[pk]
        if hp[pk] > 0 or pk in revive_halted:
            return False
        if player.eff("revive_disabled") or player.effects.pop("_attack_no_revive", False):
            revive_halted.add(pk)
            return False

        memory_eligible = _raid_memory_eligible(player)
        if memory_eligible:
            memory_state = player.tags.setdefault("raid_memory", {"rounds": 0, "attacks": 0,
                                                                   "marks": 0, "guarded": False,
                                                                   "revived": False, "cancel_attack": False})
            memory_state.setdefault("guarded", False)
            memory_state.setdefault("revived", False)
            death_tier = int(player.tags.get("raid_memory_death_tier", 0) or 0)
            if death_tier and not memory_state["guarded"]:
                memory_state["guarded"] = True
                hp[pk] = player.hp = 1
                log.append(f"【死亡·拒绝终结】{player.name}保留最后1点生命，本场保命已消耗。")
                return True
            conflict_tier = int(player.tags.get("raid_memory_conflict_tier", 0) or 0)
            if conflict_tier and not memory_state["revived"]:
                memory_state["revived"] = True
                hp[pk] = player.hp = max(1, int(player.hp_max * 0.5))
                log.append(f"【纷争·再起】{player.name}重返争战，恢复50%生命上限，本场复活已消耗。")
                return True

        suiyun_revives = max(0, int(player.tags.get("raid_suiyun_revives", 0) or 0))
        if (player.tags.get("raid_suiyun_eligible") and suiyun_revives
                and state["suiyun_used"] < suiyun_revives):
            state["suiyun_used"] += 1
            player.atk = max(1, int(player.atk * 1.5))
            player.defense = max(1, int(player.defense * 1.5))
            player.hp_max = max(1, int(player.hp_max * 1.5))
            player.speed = max(1, int(player.speed * 1.5))
            player.tags["speed"] = player.speed
            hp[pk] = player.hp = player.hp_max
            log.append(f"【白云苍狗】{player.name}第{state['suiyun_used']}/3次重归世间，攻、防、生命上限与速度提升50%，气血回满！剩余复活{suiyun_revives - state['suiyun_used']}次。")
            return True

        for revive in player.tags.get("raid_revive_skills") or []:
            if state["skill_revive_exhausted"]:
                break
            name = str(revive.get("name") or "")
            if not name:
                continue
            if state["ordinary_revive_used"] and name != "者字秘":
                continue
            if name == "者字秘":
                mastery = float((player.tags.get("gongfa_prof") or {}).get(name, 0) or 0)
                max_revives = 2 if mastery >= 1000 else 1
                if state["revive_skills"].get(name, 0) >= max_revives:
                    continue
            chance = _gongfa_trigger_chance(player, {**revive, "pr": revive.get("pr") or 1})
            if revive.get("_trigger_suppression") and rng.random() < float(
                    revive.get("_trigger_suppression") or 0):
                chance = 0.0
            if rng.random() >= chance:
                continue

            if name == "者字秘":
                state["revive_skills"][name] = state["revive_skills"].get(name, 0) + 1
                recovery_ratio = 0.55 if state["revive_skills"][name] == 2 else 1.0
                state["skill_revive_exhausted"] = (
                    state["revive_skills"][name] >= max_revives)
            else:
                numeric = _gongfa_numeric_multiplier(player, revive)
                cap = min(1.0, max(0.0, float(
                    revive.get("恢复比例上限", 0.9)
                    if revive.get("恢复比例上限") is not None else 0.9)))
                base = min(cap, max(0.0, float(
                    revive.get("恢复比例", 0.5)
                    if revive.get("恢复比例") is not None else 0.5)))
                recovery_ratio = min(cap, base * numeric)

            revive_hp = max(0, int(player.hp_max * recovery_ratio))
            if revive_hp <= 0:
                continue
            hp[pk] = revive_hp
            attack_bonus = max(0.0, float(revive.get("攻击加成", 0) or 0))
            defense_bonus = max(0.0, float(revive.get("防御加成", 0) or 0))
            if attack_bonus:
                player.atk = max(1, int(player.atk * (1 + attack_bonus)))
            if defense_bonus:
                player.defense = max(1, int(player.defense * (1 + defense_bonus)))
            if revive.get("解除控制"):
                player.effects["stun_turns"] = 0
                player.effects["gongfa_negative"] = None
                player.effects["speed_down_pct"] = 0.0
            immunity = max(0, int(round(float(revive.get("免控", 0) or 0))))
            if immunity:
                immune_types = revive.get("免控类型")
                player.effects["control_immunity_type"] = (
                    str(rng.choice(immune_types))
                    if isinstance(immune_types, list) and immune_types else "涅槃真火护体")
                player.effects["control_immunity_turns"] = immunity
                player.effects["control_immunity_fresh"] = True

            owner = str(revive.get("熟练度归属") or name).strip()
            learned = set(player.tags.get("raid_learned_gongfa") or ())
            if owner and owner in learned:
                player.tags.setdefault("raid_triggered_gongfa", set()).add(owner)
            if name != "者字秘":
                state["ordinary_revive_used"] = True

            player.hp = hp[pk]
            log.append(f"【{name}】{player.name} {revive.get('msg2') or '生机重燃'}，恢复 {_format_game_number(hp[pk])} 点气血！")
            if attack_bonus or defense_bonus:
                log.append(f"复生三维成长：攻 +{attack_bonus:.1%} / 防 +{defense_bonus:.1%}。")
            if immunity:
                log.append(f"【{name}】{player.effects['control_immunity_type']}护体，免控 {immunity} 次行动。")
            return True

        if (not state["ordinary_revive_used"] and not state["skill_revive_exhausted"]
                and player.tags.get("raid_madoka_innate") and rng.random() < 0.95):
            original = (player.atk, player.defense, player.hp_max)
            player.atk = max(1, int(player.atk * 100))
            player.defense = max(1, int(player.defense * 100))
            player.hp_max = max(1, int(player.hp_max * 100))
            player.tags["linggen_name"] = "圆神"
            player.tags["raid_madoka_innate"] = False
            # The innate contract is a one-time revive window. Mark the
            # equipped-skill window exhausted so a later death cannot retry a
            # previously failed revive skill after the transformation.
            state["skill_revive_exhausted"] = True
            hp[pk] = player.hp = player.hp_max
            log.append(
                f"【鹿目圆·契约】{player.name}化身为「圆神」，"
                f"攻击 {_format_game_number(original[0])}→{_format_game_number(player.atk)}、防御 {_format_game_number(original[1])}→{_format_game_number(player.defense)}、"
                f"生命 {_format_game_number(original[2])}→{_format_game_number(player.hp_max)}。"
            )
            return True
        return False

    def record_memory_attack(attacker: Fighter, target: Fighter, round_no: int) -> None:
        if not _raid_memory_eligible(attacker) or hp[_raid_key(attacker, "attacker")] <= 0:
            return
        memory = attacker.tags.get("raid_memory")
        if not isinstance(memory, dict):
            memory = {"attacks": 0, "marks": 0, "cancel_attack": False}
            attacker.tags["raid_memory"] = memory
        if memory.get("last_action") == round_no:
            return
        memory["last_action"] = round_no
        memory["attacks"] += 1
        trick_tier = int(attacker.tags.get("raid_memory_trick_tier", 0) or 0)
        death_tier = int(attacker.tags.get("raid_memory_death_tier", 0) or 0)
        trick_period = {1: 6, 2: 4, 3: 2}.get(trick_tier, 0)
        if trick_period and memory["attacks"] % trick_period == 0:
            target.tags["raid_memory"] = target_memory = dict(
                target.tags.get("raid_memory") or {"attacks": 0, "marks": 0})
            target_memory["cancel_attack"] = True
            log.append(f"【诡计】{attacker.name}截断敌手能量流转，{target.name}的下一次攻击将被取消。")
        mark_period = {1: 12, 2: 8, 3: 4}.get(death_tier, 0)
        if not mark_period or memory["attacks"] % mark_period:
            return
        memory["marks"] += 1
        threshold = {1: 12, 2: 12, 3: 8}[death_tier]
        log.append(f"【死亡·灰暗】{target.name}的灰暗印记累积至{memory['marks']}/{threshold}。")
        if memory["marks"] < threshold:
            return
        memory["marks"] = 0
        if target.tags.get("raid_is_boss") or int(target.tags.get("auth21", 0) or 0) >= 16:
            damage = max(1, int(target.hp_max * 0.25))
            target_key = _raid_key(target, "target")
            hp[target_key] = max(0, hp[target_key] - damage)
            target.hp = hp[target_key]
            log.append(f"【死亡·灰暗终结】{target.name}承受生命上限25%的伤害，未触发直接处决。")
        else:
            target.effects["sealed"] = True
            hp[_raid_key(target, "target")] = 0
            target.hp = 0
            log.append(f"【死亡·灰暗终结】{target.name}的印记达到极限，生机归于沉寂。")
        if target.tags.get("raid_is_player"):
            try_player_revival(target)

    def tick_memory_round(unit: Fighter, round_no: int) -> None:
        """Apply maintained Memory Path per-round growth before action-bar progress."""
        if not _raid_memory_eligible(unit) or hp[_raid_key(unit, "unit")] <= 0:
            return
        memory = unit.tags.setdefault("raid_memory", {"rounds": 0, "attacks": 0,
                                                        "marks": 0, "cancel_attack": False})
        if memory.get("last_round") == round_no:
            return
        memory["last_round"] = round_no
        memory["rounds"] = int(memory.get("rounds", 0) or 0) + 1
        negative_tier = min(3, max(0, int(unit.tags.get("raid_memory_negative_tier", 0) or 0)))
        if negative_tier:
            attack_ratios = (0.0, 0.01, 0.02, 0.03)
            gain = int(int(unit.tags.get("raid_memory_base_attack", unit.atk) or 0)
                       * attack_ratios[negative_tier])
            unit.atk += gain
            log.append(f"【负世】{unit.name}承担万世之重，本回合攻击增加{gain}。")
        conflict_tier = min(3, max(0, int(unit.tags.get("raid_memory_conflict_tier", 0) or 0)))
        if conflict_tier and memory["rounds"] % 3 == 0:
            hp_ratios = (0.0, 0.02, 0.04, 0.08)
            gain = int(int(unit.tags.get("raid_memory_base_hp", unit.hp_max) or 0)
                       * hp_ratios[conflict_tier])
            unit.hp_max += gain
            log.append(f"【纷争】{unit.name}历经三回合争战，生命上限增加{gain}。")

    def raid_strike(attacker: Fighter, target: Fighter, round_no: int) -> int:
        memory = attacker.tags.get("raid_memory") or {}
        if memory.get("cancel_attack"):
            memory["cancel_attack"] = False
            log.append(f"【诡计】{attacker.name}本次攻击取消：在激烈的战斗之中体内能量突然停滞也不是没有可能。")
            return 0
        if attacker.tags.get("raid_is_player") and target.tags.get("raid_is_boss"):
            record_memory_attack(attacker, target, round_no)
            if hp[_raid_key(attacker, "attacker")] <= 0 or hp[_raid_key(target, "target")] <= 0:
                return 0
        dealt = _raid_strike(attacker, target, hp, rng, log, round_no, raid_bars)
        attacker.hp = hp[_raid_key(attacker, "attacker")]
        target.hp = hp[_raid_key(target, "target")]
        if dealt and hp[_raid_key(target, "target")] == 0 and target.tags.get("raid_is_player"):
            try_player_revival(target)
        if hp[_raid_key(attacker, "attacker")] == 0 and attacker.tags.get("raid_is_player"):
            try_player_revival(attacker)
        return dealt

    for rnd in range(1, round_limit + 1):
        if time.monotonic() - started_at >= 300:
            break
        rounds = rnd
        for unit in units:
            if unit.tags.get("raid_is_player") or unit.tags.get("raid_is_boss"):
                tick_memory_round(unit, rnd)
        for player in players:
            turns = max(0, int(player.eff("control_immunity_turns", 0) or 0))
            if turns:
                player.effects["control_immunity_turns"] = turns - 1
                if turns == 1:
                    player.effects.pop("control_immunity_type", None)
        ready_units = _advance_raid_bars(units, raid_bars)
        for u in ready_units:
            uk = _raid_key(u, "unit")
            raid_bars[uk] = max(0, raid_bars[uk] - battle.ACTION_BAR_MAX)
            u.action_bar = raid_bars[uk]
            if hp[uk] <= 0 or win:
                continue
            unit_is_player = bool(u.tags.get("raid_is_player"))
            if _tick_gongfa_negative(u, hp, uk, log):
                if unit_is_player:
                    try_player_revival(u)
                else:
                    win = True
                    log.append(f"{u.name}被持续伤害击溃！")
                    break
                u.hp = hp[uk]
                if hp[uk] <= 0:
                    log.append(f"{u.name}被持续伤害击溃！")
                    continue
            alive = [p for p in players if hp[_raid_key(p, "p")] > 0]
            if not alive:
                break
            if uk == bkey:
                targets = ([p for p in alive] if boss.tags.get("aoe") and rnd % 5 == 0
                           else [max(alive, key=lambda p: hatred[_raid_key(p, "p")])])
                if boss.tags.get("aoe") and rnd % 5 == 0:
                    log.append(f"第{rnd}回合：【{boss.name}】催动群体秘术，全队承压！")
                for t in targets:
                    if hp[_raid_key(t, "p")] <= 0:
                        continue
                    tkey = _raid_key(t, "p")
                    raid_strike(boss, t, rnd)
                    t.hp = hp[tkey]
            else:
                before = hp[bkey]
                dealt = raid_strike(u, boss, rnd)
                boss.hp = hp[bkey]
                got = min(dealt, before)
                damage[uk] += got
                hatred[uk] += got
                if hp[bkey] <= 0 and phase_left > 0:
                    phase_left -= 1
                    boss.atk = max(1, int(boss.atk * phase_mult))
                    boss.defense = max(1, int(boss.defense * phase_mult))
                    boss.hp_max = max(1, int(boss.hp_max * phase_mult))
                    hp[bkey] = boss.hp_max
                    boss.hp = boss.hp_max
                    phases.append(phase_name)
                    log.append(
                        f"【{phase_name}】{boss.name} 气血尽而复生，三维 ×{phase_mult:g}，"
                        f"满血 {_format_game_number(hp[bkey])}！（剩余复活 {phase_left} 次）"
                    )
                elif hp[bkey] <= 0:
                    win = True
                    break
            # 对每名团本玩家只消费维护版单一复活序列，失败后允许继续尝试后续功法。
            for p in players:
                try_player_revival(p)
        if win or all(hp[_raid_key(p, "p")] <= 0 for p in players):
            break
    if rounds >= round_limit:
        log.append(f"战斗超过{round_limit}回合，强制结束！")
    if time.monotonic() - started_at >= 300:
        log.append("战斗超时（5分钟），强制结束！")

    survivors = [_raid_key(p, "p") for p in players if hp[_raid_key(p, "p")] > 0]
    triggered_gongfa = {
        _raid_key(player, "player"): sorted({
            str(name).strip()
            for name in player.tags.get("raid_triggered_gongfa", set())
            if str(name).strip()
        })
        for player in players
    }
    log.append("--- 讨伐结束 ---")
    log.append(f"【{'玩家胜利' if win else 'BOSS胜利'}】共 {rounds} 回合，"
               f"{boss.name} 剩余气血 {_format_game_number(hp[bkey])} / {_format_game_number(boss.hp_max)}，"
               f"存活 {len(survivors)}/{len(players)} 人")
    return RaidResult(
        win=win, log=log, damage=damage, boss_hp=max(0, hp[bkey]),
        rounds=rounds, phases=phases, survivors=survivors,
        player_hp={_raid_key(p, "p"): max(0, hp[_raid_key(p, "p")]) for p in players},
        triggered_gongfa=triggered_gongfa,
    )
