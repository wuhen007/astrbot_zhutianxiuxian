"""Reachable, SQLite-backed彼岸威胁 and禁宝司 event lifecycle."""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
from typing import Any, Mapping

from . import other_shore_world
from . import calamity
from . import motou

KILL_TARGET = 10
OVERLORD_HP = 1_200_000_000_000_000
OVERLORD_ATTACK = 500_000_000_000_000
OVERLORD_DEFENSE = 500_000_000_000_000
OVERLORD_REVIVE_MULTIPLIER = 1.25
OVERLORD_CLONE_MULTIPLIER = 0.67
OVERLORD_REFINEMENT_WEIGHT = 0.5
PURGE_STAGE_LOOT_RULES = {
    "event": ("彼岸威望", 3),
    "defense": ("彼岸威望", 5),
}
PURGE_INTERVAL = 5 * 60
PURGE_DEFENSE = 6


NEXT_CYCLE_DELAY = 15 * 60
VISITED_PHASES = {"visited", "anchored", "cleared"}
TREASURE_SIGNAL_LIMIT = 20
HYPERDIMENSIONAL_PRESSURE = 4


def _event(world: dict[str, Any], now: float) -> dict[str, Any]:
    event = world.get("threat")
    if isinstance(event, dict):
        _ensure_event_defaults(event)
        return event
    previous_sequence = int((event or {}).get("sequence", 0) or 0) if isinstance(event, dict) else 0
    sequence = max(previous_sequence, int(world.get("threat_sequence", 0) or 0)) + 1
    star = _choose_threat_star(world, sequence)
    if not star:
        if isinstance(event, dict):
            event["phase"] = "resolved"
            return event
        raise ValueError("彼岸星图缺少初始威胁坐标 1,-1")
    if sequence == 1:
        state = (world.get("states") or {}).get(star["id"], {})
        if state.get("phase") == "unobserved":
            state["phase"] = "sensed"
    event = {
        "event_id": f"other-shore-threat-{sequence}-{int(now)}", "sequence": sequence, "phase": "calamity",
        "star_id": str(star["id"]), "title": f"{star.get('name', '彼岸大星')}·同源灾厄潮",
        "kill_target": KILL_TARGET, "killers": {}, "defeat_ids": {}, "treasure_signals": [], "overlord": None,
        "treasure_claims": {},
        "escalation": {"era_lord": False, "hyperdimensional": False},
        "purge_siege_ack": -1,
        "decision": None, "purge": None, "updated_at": float(now),
    }
    world["threat"] = event
    world["threat_sequence"] = sequence
    world.setdefault("threat_ledger", [])
    return event


def _choose_threat_star(world: dict[str, Any], sequence: int) -> dict[str, Any] | None:
    if int(sequence) == 1:
        try:
            return other_shore_world.require_star(world, "1,-1")
        except ValueError:
            return None
    previous = str(((world.get("threat") or {}).get("star_id")) or "")
    states = world.get("states") if isinstance(world.get("states"), dict) else {}
    candidates = sorted(
        (star for star in world.get("stars", [])
         if star.get("id") != world.get("centerId")
         and states.get(str(star.get("id")), {}).get("phase") in VISITED_PHASES),
        key=lambda row: str(row.get("id")),
    )
    if not candidates:
        return None
    pool = [row for row in candidates if str(row.get("id")) != previous] or candidates
    return pool[(int(sequence) - 2) % len(pool)]


def maintain(world: dict[str, Any], now: float) -> dict[str, Any]:
    event = _event(world, now)
    _advance_purge(world, now)
    if (event.get("phase") == "resolved"
            and float(now) - float(event.get("resolved_at", now) or now) >= NEXT_CYCLE_DELAY):
        sequence = int(event.get("sequence", 0) or 0) + 1
        star = _choose_threat_star(world, sequence)
        if star:
            state = (world.get("states") or {}).get(str(star["id"]), {})
            event = {
                "event_id": f"other-shore-threat-{sequence}-{int(now)}", "sequence": sequence,
                "phase": "calamity", "star_id": str(star["id"]),
                "title": f"{star.get('name', '彼岸大星')}·同源灾厄潮",
                "kill_target": KILL_TARGET, "killers": {}, "defeat_ids": {},
                "treasure_signals": [], "treasure_claims": {}, "overlord": None, "decision": None,
                "purge": None, "escalation": {"era_lord": False, "hyperdimensional": False},
                "purge_siege_ack": -1,
                "created_at": float(now), "updated_at": float(now),
            }
            world["threat"] = event
            world["threat_sequence"] = sequence
    return event


def _ensure_event_defaults(event: dict[str, Any]) -> dict[str, Any]:
    event.setdefault("sequence", 1)
    event.setdefault("event_id", f"other-shore-threat-{event['sequence']}")
    event.setdefault("phase", "calamity")
    event.setdefault("star_id", "1,-1")
    event.setdefault("killers", {})
    event.setdefault("defeat_ids", {})
    event.setdefault("treasure_signals", [])
    event.setdefault("treasure_claims", {})
    event.setdefault("overlord", None)
    event.setdefault("purge", None)
    event.setdefault("escalation", {"era_lord": False, "hyperdimensional": False})
    event.setdefault("purge_siege_ack", -1)
    return event


def trend_rows(world: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Historical notices useful to the original group announcement surface."""
    rows = []
    for event in [*((world.get("threat_ledger") or [])),
                  *([world["threat"]] if isinstance(world.get("threat"), dict) else [])]:
        if not isinstance(event, Mapping):
            continue
        rows.append({"event_id": str(event.get("event_id") or ""),
                     "sequence": int(event.get("sequence", 0) or 0),
                     "title": str(event.get("title") or "彼岸威胁"),
                     "phase": str(event.get("phase") or "resolved"),
                     "star_id": str(event.get("star_id") or ""),
                     "resolved_at": float(event.get("resolved_at", event.get("updated_at", 0)) or 0),
                     "revived": bool((event.get("overlord") or {}).get("revived")),
                     "escalation": dict(event.get("escalation") or {})})
    return rows[-12:]


def overview(world: Mapping[str, Any], player_id: str, position: str,
             now: float) -> str:
    event = _event(dict(world), now)
    rows = trend_rows(world)
    lines = [f"【彼岸威胁总览】{event['title']}｜{event['phase']}｜事件星 {event['star_id']}"]
    lines.append(view(dict(world), player_id, position, now))
    lines.append("历次威胁：" + ("；".join(
        f"第{row['sequence']}轮 {row['phase']}@{row['star_id']}"
        + ("·魔主复生" if row["revived"] else "") for row in rows[-5:]) or "暂无记录"))
    return "\n".join(lines)


def signal_treasure(world: dict[str, Any], star_id: str, player_id: str,
                    player_name: str, treasure_name: str, now: float) -> bool:
    event = _event(world, now)
    if event.get("phase") == "resolved":
        return False
    other_shore_world.require_star(world, star_id)
    event.setdefault("treasure_signals", [])
    signals = event["treasure_signals"]
    identity = (str(star_id), str(player_id), str(treasure_name))
    if any((row.get("star_id"), row.get("player_id"), row.get("treasure_name")) == identity for row in signals):
        return False
    signals.append({"star_id": str(star_id), "player_id": str(player_id),
                    "player_name": str(player_name or player_id), "treasure_name": str(treasure_name),
                    "at": float(now)})
    if len(signals) > TREASURE_SIGNAL_LIMIT:
        del signals[:-TREASURE_SIGNAL_LIMIT]
    if event.get("purge"):
        event["purge"]["targets"] = list(signals)
        event["purge"]["reason"] = "先天至宝显化触发禁宝司清算"
    event["updated_at"] = float(now)
    return True


def calamity_variant(world: dict[str, Any], avg: Mapping[str, Any], player: Any,
                     player_id: str, now: float, rng: Any) -> dict[str, Any]:
    event = _event(world, now)
    if event.get("phase") != "calamity":
        raise ValueError("当前威胁不是同源灾厄清剿阶段")
    jitter = .95 + rng.random() * .1
    hp = max(1, int(float(avg.get("hp", 1) or 1) * jitter))
    legacy = player.ext.get("legacy_source") if isinstance(getattr(player, "ext", None), Mapping) else {}
    root = player.ext.get("linggen") if isinstance(getattr(player, "ext", None), Mapping) else None
    if not isinstance(root, Mapping):
        root = legacy.get("灵根") if isinstance(legacy, Mapping) and isinstance(legacy.get("灵根"), Mapping) else {}
    techniques = (player.ext.get("gongfa") if isinstance(getattr(player, "ext", None), Mapping) else None)
    if not isinstance(techniques, list) and isinstance(legacy, Mapping):
        techniques = legacy.get("学习的功法")
    return {
        "id": f"other-shore-calamity-{event['event_id']}-{player_id}-{int(now)}",
        "name": f"{getattr(player, 'name', '') or '无名修士'}·灾厄异相",
        "名号": f"{getattr(player, 'name', '') or '无名修士'}·灾厄异相",
        "type": "彼岸同源灾厄变异体",
        "atk": max(1, int(float(avg.get("atk", 1) or 1) * jitter)),
        "攻击": max(1, int(float(avg.get("atk", 1) or 1) * jitter)),
        "defense": max(1, int(float(avg.get("defense", 1) or 1) * jitter)),
        "防御": max(1, int(float(avg.get("defense", 1) or 1) * jitter)),
        "hp": hp, "hp_max": hp, "当前血量": hp, "血量上限": hp,
        "bao": min(.95, max(0, float(avg.get("bao", .1) or .1) * jitter)),
        "暴击率": min(.95, max(0, float(avg.get("bao", .1) or .1) * jitter)),
        "暴击伤害": float(avg.get("crit_damage", 1.5) or 1.5),
        "speed": max(1, int(float(avg.get("speed", 1) or 1) * jitter)),
        "速度": max(1, int(float(avg.get("speed", 1) or 1) * jitter)),
        "skills": tuple(techniques or ()), "学习的功法": list(techniques or ()),
        "灵根": dict(root), "法球倍率": max(0.0, float(root.get("orb", root.get("法球倍率", 0)) or 0)),
        "闪避率": float(avg.get("dodge", 0) or 0), "吸血率": float(avg.get("lifesteal", 0) or 0),
        "level_id": max(1, int(float(avg.get("level_id", 1) or 1))),
        "Physique_id": max(1, int(float(avg.get("physique_id", 1) or 1))),
        "source": "other_shore_threat",
        "event_id": event["event_id"], "sequence": int(event.get("sequence", 1)),
    }


def purge_envoy_variant(source: Mapping[str, Any], player_name: str,
                        event_id: str, player_id: str, star_id: str,
                        pressure: int, escalation: Mapping[str, Any],
                        now: float, rng: Any) -> dict[str, Any]:
    """Clone the challenged player for the original pressure/escalation envoy."""
    stage, title, attribute_mult, abilities = (
        ("hyperdimensional", "禁宝司超维清算者", 2.25,
         ("禁宝律令", "纪元统御", "超维投影", "维度封锁", "大道降阶"))
        if escalation.get("hyperdimensional") else
        ("era_lord", "禁宝司纪元主宰", 1.5,
         ("禁宝律令", "纪元统御", "古史裁定"))
        if escalation.get("era_lord") else
        ("purge", "禁宝司清剿使", 1.0, ("禁宝律令",)))
    level_pressure = max(1, min(10, int(pressure)))
    jitter = .95 + rng.random() * .1
    multiplier = (1.15 + level_pressure * .05) * attribute_mult * jitter
    attack = max(1, int(float(source.get("atk", 1) or 1) * multiplier))
    defense = max(1, int(float(source.get("defense", 1) or 1) * multiplier))
    hp = max(1, int(float(source.get("hp", 1) or 1) * multiplier))
    return {
        "id": f"other-shore-purge-{event_id}-{player_id}-{int(now)}",
        "event_id": str(event_id), "star_id": str(star_id),
        "name": f"{title}·{player_name or '无名修士'}",
        "名号": f"{title}·{player_name or '无名修士'}",
        "atk": attack, "攻击": attack,
        "defense": defense, "防御": defense,
        "hp": hp, "hp_max": hp, "当前血量": hp, "血量上限": hp,
        "bao": min(1.0, max(0.0, float(source.get("bao", 0) or 0) * multiplier)),
        "暴击率": min(1.0, max(0.0, float(source.get("bao", 0) or 0) * multiplier)),
        "暴击伤害": float(source.get("crit_damage", 1.5) or 1.5),
        "speed": max(1, int(float(source.get("speed", 1) or 1) * multiplier)),
        "速度": max(1, int(float(source.get("speed", 1) or 1) * multiplier)),
        "学习的功法": list(source.get("techniques") or []),
        "灵根": dict(source.get("linggen") or {}), "法球倍率": float(source.get("orb", 0) or 0),
        "减伤比例": float(source.get("damage_reduction", 0) or 0),
        "pressure": level_pressure, "boss": stage != "purge", "escalationStage": stage,
        "abilities": abilities, "能力标记": list(abilities),
    }


def view(world: dict[str, Any], player_id: str, position: str, now: float) -> str:
    event = _event(world, now)
    _advance_purge(world, now)
    purge = event.get("purge") or {}
    lines = [f"【彼岸威胁·{event['phase']}】{event['title']}｜事件星 {event['star_id']}"]
    if event["phase"] == "calamity":
        lines.append(f"同源灾厄镇压 {len(event['killers'])}/{event['kill_target']}；抵达事件星后发送 #讨伐彼岸灾厄。")
    elif event["phase"] == "overlord":
        overlord = event["overlord"]
        lines.append(f"彼岸魔主气血 {_format_game_number(overlord['hp'])}/{_format_game_number(overlord['hp_max'])}；抵达事件星后发送 #讨伐彼岸魔主。")
        if event.get("decision"):
            lines.append("魔主已伏诛；击杀者可发送 #斩灭彼岸魔主 或 #炼化彼岸魔主。")
    elif event["phase"] == "purge":
        lines.append(f"禁宝司清剿使位于 {purge['current_star']}；防线贡献 {purge['defense']}/{purge['defense_required']}。")
        lines.append("抵达清剿使当前大星后发送 #抗击禁宝司。")
    else:
        lines.append("本轮威胁已结束。")
    pending = next((r for r in world.get("threat_ledger", [])
                    if str(player_id) in r.get("participants", {})
                    and str(player_id) not in r.get("claims", {})), None)
    if pending:
        lines.append(f"你有第 {pending['sequence']} 轮战果可领：#领取彼岸战果")
    lines.append(f"你当前坐标 {position}。")
    return "\n".join(lines)


def record_calamity(world: dict[str, Any], player_id: str, player_name: str,
                    position: str, now: float, *, variant_id: str = "",
                    won: bool = True) -> tuple[str, int]:
    event = _event(world, now)
    if event["phase"] != "calamity":
        raise ValueError("当前彼岸威胁不是灾厄清剿阶段")
    if position != event["star_id"]:
        raise ValueError(f"需先抵达事件大星 {event['star_id']}")
    if not won:
        return "【讨伐失利】灾厄异相仍在星海游荡。", len(event["killers"])
    if player_id in event["killers"]:
        raise ValueError("你已镇压本轮同源灾厄，请等待其他修士补全十方战果")
    defeat_id = str(variant_id or f"{player_id}:{int(now)}")
    defeat_ids = event.setdefault("defeat_ids", {})
    if defeat_id in defeat_ids:
        raise ValueError("此灾厄异相已被其他修士镇压")
    event["killers"][str(player_id)] = {
        "name": str(player_name), "at": float(now), "variant_id": defeat_id}
    defeat_ids[defeat_id] = str(player_id)
    count = len(event["killers"])
    if count >= event["kill_target"]:
        event["phase"] = "overlord"
        event["overlord"] = {"hp": OVERLORD_HP, "hp_max": OVERLORD_HP,
                             "contributions": {}, "defeated": False, "revived": False,
                             "life_source": OVERLORD_HP}
    event["updated_at"] = float(now)
    return (f"【彼岸灾厄伏诛】同源灾厄进度 {count}/{event['kill_target']}。"
            + ("彼岸魔主已降临，发送 #彼岸威胁 查看坐标。" if event["phase"] == "overlord" else "")), count


def record_overlord_battle(world: dict[str, Any], player_id: str, player_name: str,
                           position: str, damage: int, won: bool,
                           now: float, *, revived: bool = False,
                           after_hp: int | None = None) -> tuple[str, bool, int]:
    event = _event(world, now)
    if event["phase"] != "overlord":
        raise ValueError("彼岸魔主尚未降临或已经伏诛")
    if position != event["star_id"]:
        raise ValueError(f"需先抵达事件大星 {event['star_id']}")
    boss = event["overlord"]
    if boss.get("defeated") or event.get("phase") != "overlord":
        raise ValueError("彼岸魔主已经伏诛")
    before = int(boss["hp"])
    revived_now = bool(revived and not boss.get("revived"))
    actual_after = (0 if won else max(0, int(after_hp) if after_hp is not None
                                        else before - max(0, int(damage))))
    if revived_now:
        new_max = int(OVERLORD_HP * OVERLORD_REVIVE_MULTIPLIER)
        # Original calculateForeignOverlordContribution counts the first body
        # plus damage to the 1.25× restored body, including a same-battle kill.
        dealt = max(0, before + new_max - actual_after)
        boss["revived"] = True
        boss["hp_max"] = new_max
        boss["hp"] = min(new_max, actual_after)
        boss["attack"] = int(OVERLORD_ATTACK * OVERLORD_REVIVE_MULTIPLIER)
        boss["defense"] = int(OVERLORD_DEFENSE * OVERLORD_REVIVE_MULTIPLIER)
        boss["life_source"] = int(OVERLORD_HP * OVERLORD_REVIVE_MULTIPLIER)
        boss["revived_at"] = float(now)
        event.setdefault("escalation", {})["hyperdimensional"] = True
    else:
        dealt = max(0, before - actual_after)
        boss["hp"] = actual_after
    row = boss["contributions"].setdefault(str(player_id), {"name": str(player_name), "damage": 0})
    row["challenges"] = int(row.get("challenges", 0) or 0) + 1
    row["last_at"] = float(now)
    row["name"] = str(player_name or player_id)
    boss["contributions"][str(player_id)] = row
    row["damage"] = int(row.get("damage", 0) or 0) + max(0, dealt)
    defeated = boss["hp"] <= 0
    if defeated:
        boss["defeated"] = True
        event["phase"] = "decision"
        event["decision"] = {"authorized_player": str(player_id), "choice": None}
        event["decision"]["opened_at"] = float(now)
    event["updated_at"] = float(now)
    status = ("彼岸魔主被镇压；击杀者可发送 #斩灭彼岸魔主 或 #炼化彼岸魔主。" if defeated else
              "彼岸魔主承受致命一击后逆命复生，气血与攻防提升 25%。" if revived_now else
              f"彼岸魔主剩余气血 {_format_game_number(boss['hp'])}/{_format_game_number(boss['hp_max'])}。")
    if not won:
        status = "你在彼岸魔主攻势下败退，" + status
    return f"【彼岸魔主交锋】有效伤害 {_format_game_number(dealt)}；{status}", defeated, dealt


def choose_fate(world: dict[str, Any], player_id: str, choice: str, now: float) -> str:
    event = _event(world, now)
    if event["phase"] != "decision" or str((event.get("decision") or {}).get("authorized_player")) != str(player_id):
        raise ValueError("只有击败彼岸魔主的修士可以决定其归宿")
    fate = "kill" if choice == "kill" else "refine"
    stars = world.get("stars", [])
    origin = "1,-3" if any(s.get("id") == "1,-3" for s in stars) else "0,0"
    target = event["star_id"]
    # Port's hex map is small; the defense route is a concrete, reachable event-star endpoint.
    route = other_shore_world.find_other_shore_shortest_path(world, origin, target) or [origin, target]
    purge = {"route": route, "route_index": 0, "current_star": route[0],
             "next_at": float(now) + PURGE_INTERVAL, "occupied": len(route) == 1,
             "defense": 0, "defense_required": PURGE_DEFENSE,
             "pressure": 0,
             "defenders": {}, "started_at": float(now)}
    if purge["occupied"]:
        purge["defense_required"] += 4
    event["decision"]["choice"] = fate
    event["phase"] = "purge"
    event["purge"] = purge
    event["updated_at"] = float(now)
    return ("已选择斩灭彼岸魔主。" if fate == "kill" else "天魔已炼化彼岸魔主本源。") + f"禁宝司已出动，当前位于 {purge['current_star']}。"


def record_purge_defense(world: dict[str, Any], player_id: str, player_name: str,
                         position: str, won: bool, now: float,
                         battle_id: str = "", *, include_receipt: bool = False
                         ) -> tuple[str, bool] | tuple[str, bool, bool]:
    _advance_purge(world, now)
    event = _event(world, now)
    if event["phase"] != "purge":
        raise ValueError("禁宝司清剿使尚未进入星图")
    purge = event["purge"]
    if position != purge["current_star"]:
        raise ValueError(f"需前往清剿使当前所在大星 {purge['current_star']}")
    action_receipts = purge.setdefault("battle_receipts", {})
    receipt_key = str(battle_id or f"purge:{event['event_id']}:{player_id}")
    if receipt_key in action_receipts:
        old = action_receipts[receipt_key]
        result = (str(old.get("message") or "本次防线交锋已经结算。"),
                  bool(old.get("resolved")))
        return (*result, False) if include_receipt else result
    if player_id in purge["defenders"]:
        raise ValueError("你已完成本轮防线贡献")
    if won:
        purge["defenders"][str(player_id)] = {"name": str(player_name), "amount": 1}
        purge["defense"] += 1
    resolved = int(purge["defense"]) >= int(purge["defense_required"])
    if resolved:
        participants = {}
        boss_max_hp = int((event.get("overlord") or {}).get("hp_max", OVERLORD_HP) or OVERLORD_HP)
        boss_max_hp = max(1, boss_max_hp)
        for uid, data in event["killers"].items():
            participants[uid] = {"name": data["name"], "score": 20, "tier": "participant",
                                 "damage": 0, "kill": 1, "purge_defense": 0}
        for uid, data in (event.get("overlord") or {}).get("contributions", {}).items():
            dmg = int(data["damage"] or 0)
            prior = participants.get(uid, {})
            kill = int(prior.get("kill", 0) or 0)
            purge_defense = max(0, int((purge.get("defenders", {}).get(uid) or {}).get("amount", 0) or 0))
            share = min(1.0, dmg / boss_max_hp)
            refinement = (OVERLORD_REFINEMENT_WEIGHT
                          if event.get("decision", {}).get("choice") == "refine"
                          and event.get("decision", {}).get("authorized_player") == uid else 0.0)
            score = round(kill * 20 + share * 100 + purge_defense * 20 + refinement * 20, 3)
            tier = "epoch" if score >= 100 else "major" if score >= 40 else "participant"
            participants[uid] = {"name": data["name"], "score": score, "tier": tier,
                                 "damage": dmg, "kill": kill, "overlord_share": share,
                                 "purge_defense": purge_defense,
                                 "refinement_weight": refinement}
        for uid, data in purge["defenders"].items():
            prior = participants.get(uid, {})
            kill = int(prior.get("kill", 0) or 0)
            dmg = int(prior.get("damage", 0) or 0)
            share = float(prior.get("overlord_share", min(1.0, dmg / boss_max_hp)))
            refinement = float(prior.get("refinement_weight", 0) or 0)
            defense = max(0, int(data.get("amount", 0) or 0))
            score = round(kill * 20 + share * 100 + defense * 20 + refinement * 20, 3)
            tier = "epoch" if score >= 100 else "major" if score >= 40 else "participant"
            participants[uid] = {**prior, "name": data["name"], "score": score,
                                 "tier": tier, "damage": dmg, "kill": kill,
                                 "overlord_share": share, "purge_defense": defense,
                                 "refinement_weight": refinement}
        ledger = world.setdefault("threat_ledger", [])
        if not any(row.get("event_id") == event["event_id"] for row in ledger):
            ledger.append({"event_id": event["event_id"], "sequence": event["sequence"],
                           "participants": participants, "claims": {}})
        event["phase"] = "resolved"
        event["resolved_at"] = float(now)
    event["updated_at"] = float(now)
    message = (f"禁宝司防线贡献 {purge['defense']}/{purge['defense_required']}。"
               + ("本轮禁宝清算已被击退，战果生成。" if resolved else ""))
    action_receipts[receipt_key] = {"player_id": str(player_id), "won": bool(won),
                                    "message": message, "resolved": bool(resolved),
                                    "at": float(now)}
    if len(action_receipts) > 256:
        for stale in list(action_receipts)[:-256]:
            action_receipts.pop(stale, None)
    result = (message, resolved)
    return (*result, bool(won)) if include_receipt else result


def reconcile_purge_siege(world: dict[str, Any], now: float) -> list[tuple[str, dict[str, Any]]]:
    """Return route-star attacks not yet committed to every player's camp."""
    event = _event(world, now)
    _advance_purge(world, now)
    purge = event.get("purge") or {}
    if event.get("phase") != "purge" or not isinstance(purge.get("route"), list):
        return []
    index = int(purge.get("route_index", 0) or 0)
    applied = int(event.get("purge_siege_ack", -1))
    rows: list[tuple[str, dict[str, Any]]] = []
    for route_index in range(applied + 1, index + 1):
        if route_index < 0 or route_index >= len(purge["route"]):
            continue
        star_id = str(purge["route"][route_index])
        pressure = max(1, int(purge.get("pressure", 1) or 1) - (index - route_index))
        rows.append((star_id, {
            "pressure": pressure,
            "defense": int(purge.get("defense", 0) or 0),
            "defenseRequirement": int(purge.get("defense_required", PURGE_DEFENSE) or PURGE_DEFENSE),
            "occupied": route_index == len(purge["route"]) - 1,
            "escalation": dict(event.get("escalation") or {}),
        }))
    return rows


def acknowledge_purge_siege(world: dict[str, Any], event_id: str,
                            through_index: int, now: float) -> int:
    """Advance the shared route ACK only after all reached-star player writes persist."""
    event = _event(world, now)
    if str(event.get("event_id")) != str(event_id):
        raise ValueError("彼岸威胁事件已变化，不能确认旧路线")
    purge = event.get("purge") or {}
    current = int(purge.get("route_index", 0) or 0)
    if int(through_index) > current:
        raise ValueError("禁宝司路线尚未推进到待确认位置")
    event["purge_siege_ack"] = max(int(event.get("purge_siege_ack", -1) or -1), int(through_index))
    event["updated_at"] = float(now)
    return event["purge_siege_ack"]


def _advance_purge(world: dict[str, Any], now: float) -> None:
    event = _event(world, now)
    purge = event.get("purge") or {}
    if event.get("phase") != "purge" or purge.get("occupied"):
        return
    next_at = float(purge.get("next_at", now + PURGE_INTERVAL) or 0)
    if float(now) < next_at:
        return
    steps = max(1, int((float(now) - next_at) // PURGE_INTERVAL) + 1)
    previous_index = int(purge.get("route_index", 0) or 0)
    purge["route_index"] = min(len(purge["route"]) - 1, previous_index + steps)
    advanced = max(0, int(purge["route_index"]) - previous_index)
    purge["pressure"] = max(1, int(purge.get("pressure", 1) or 1)) + advanced
    purge["current_star"] = purge["route"][purge["route_index"]]
    purge["next_at"] = next_at + advanced * PURGE_INTERVAL
    if purge["route_index"] >= len(purge["route"]) - 1:
        purge["occupied"] = True
        purge["status"] = "occupied"
        purge["defense_required"] += 4
        event.setdefault("escalation", {})["era_lord"] = True
        purge["arrived_at"] = purge["next_at"] - PURGE_INTERVAL
        purge["next_at"] = 0.0
    if int(purge.get("pressure", 1) or 1) >= HYPERDIMENSIONAL_PRESSURE or (event.get("overlord") or {}).get("revived"):
        event.setdefault("escalation", {})["hyperdimensional"] = True
    event["updated_at"] = float(now)


def pending_reward(world: Mapping[str, Any], player_id: str) -> tuple[str, dict[str, Any]] | None:
    for record in world.get("threat_ledger", []):
        reward = (record.get("participants") or {}).get(str(player_id))
        if reward and str(player_id) not in (record.get("claims") or {}):
            return str(record.get("event_id") or ""), dict(reward)
    return None


def apply_reward_claim(world: dict[str, Any], event_id: str, player_id: str) -> bool:
    record = next((row for row in world.get("threat_ledger", [])
                   if str(row.get("event_id") or "") == str(event_id)), None)
    if not record or str(player_id) not in (record.get("participants") or {}):
        return False
    claims = record.setdefault("claims", {})
    if str(player_id) in claims:
        return False
    claims[str(player_id)] = True
    return True


def claim_reward(world: dict[str, Any], player_id: str,
                 claimed_event_id: str = "") -> tuple[bool, str, dict[str, Any]]:
    for record in world.get("threat_ledger", []):
        if claimed_event_id and str(record.get("event_id")) != str(claimed_event_id):
            continue
        reward = (record.get("participants") or {}).get(str(player_id))
        if not reward or str(player_id) in (record.get("claims") or {}):
            continue
        record.setdefault("claims", {})[str(player_id)] = True
        grant = {"participant": {"era": 0, "prestige": 10, "fragments": 1},
                 "major": {"era": 1, "prestige": 25, "fragments": 2},
                 "epoch": {"era": 2, "prestige": 50, "fragments": 4}}
        prize = dict(grant.get(str(reward.get("tier") or "participant"), grant["participant"]))
        prize["tier"] = str(reward.get("tier") or "participant")
        return True, (f"领取第 {record['sequence']} 轮彼岸战果：纪元积累 +{prize['era']}、"
                      f"彼岸威望 +{prize['prestige']}、彼岸古史残章 +{prize['fragments']}（{prize['tier']}）。"), prize
    return False, "当前没有待领取的彼岸战果。", {}


def execute_decision(world: dict[str, Any], player_id: str, choice: str,
                     player: Any, now: float, position: str) -> str:
    event = _event(world, now)
    if event.get("phase") != "decision" or str((event.get("decision") or {}).get("authorized_player")) != str(player_id):
        raise ValueError("只有击败彼岸魔主的修士可以决定其归宿")
    if str(position) != str(event.get("star_id") or ""):
        raise ValueError(f"需先返回事件大星 {event.get('star_id')} 再裁定魔主归宿")
    if choice not in {"kill", "refine"}:
        raise ValueError("魔主归宿只能选择斩灭或炼化")
    if choice == "refine":
        from . import motou
        if not motou.is_tianmo_physique(player) or not motou.has_tianmo_technique(player):
            raise ValueError("只有掌握天魔化生功的极道天魔一脉可以炼化彼岸魔主")
        evil = motou.state_of(player)
        result = motou.apply_tianmo_calamity_refinement(
            evil, player, int((event.get("overlord") or {}).get("life_source", 1) or 1),
            weight=0.5, now=now)
        if not result.get("applied"):
            raise ValueError("当前条件无法炼化彼岸魔主")
        player.ext["evil"] = evil
        player.ext["modao"] = float(evil.get("modao", 0) or 0)
        message = (f"【天魔化生·魔主炼化】生命本源 +{result['life_source_gain']}，"
                   f"累计化生 {result['refinement_count']}；禁宝司已循因果降临。")
    else:
        message = "【斩灭魔主】违禁道果已经湮灭，禁宝司清剿舰队循因果航路闯入沧澜星图。"
    message += "\n" + choose_fate(world, player_id, choice, now)
    return message


def get_event_boss_combatant(world: dict[str, Any], now: float,
                             attack_skills: list[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    event = _event(world, now)
    if event.get("phase") != "overlord" or not isinstance(event.get("overlord"), dict):
        raise ValueError("彼岸魔主尚未降临或已经伏诛")
    boss = event["overlord"]
    revived = bool(boss.get("revived"))
    base_attack = int(boss.get("attack", OVERLORD_ATTACK if not revived else
                               int(OVERLORD_ATTACK * OVERLORD_REVIVE_MULTIPLIER)))
    base_defense = int(boss.get("defense", OVERLORD_DEFENSE if not revived else
                                int(OVERLORD_DEFENSE * OVERLORD_REVIVE_MULTIPLIER)))
    raw_hp = max(1, int(boss.get("hp", 1)))
    raw_hp_max = max(1, int(boss.get("hp_max", 1)))
    revive_skill = {
        "name": "逆命劫生经", "class": "功法", "pr": 1, "cnt": -1,
        "复活技能": 1, "恢复比例": 1, "攻击加成": 0.25,
        "防御加成": 0.25, "生命加成": 0.25,
    }
    revive_skill["msg2"] = "挣脱一切束缚，魔威更胜往昔，并在刹那间再度出手。"
    revive_payload = {
        "name": "逆命劫生经", "ratio": 1.0, "pr": 1.0,
        "msg": revive_skill["msg2"], "used": False,
        "original_transition": True, "attack_bonus": 0.25,
        "defense_bonus": 0.25, "hp_bonus": 0.25,
        "clear_control": True, "control_immunity_turns": 3,
        "immediate_action": True,
    }
    combat_attack = max(1, int(base_attack * 10))
    combat_defense = max(1, int(base_defense * 10))
    clone_hp = max(1, int(raw_hp_max * OVERLORD_CLONE_MULTIPLIER))
    clones = [
        {"name": f"彼岸灾厄魔主·化外身{label}",
         "atk": max(1, int(combat_attack * OVERLORD_CLONE_MULTIPLIER)),
         "defense": max(1, int(combat_defense * OVERLORD_CLONE_MULTIPLIER)),
         "hp": clone_hp, "hp_max": clone_hp, "speed": 1000, "bao": 1.0}
        for label in ("一", "二")
    ]
    lives = 0 if revived else 1
    return {
        "name": "彼岸灾厄魔主·超维化身" if event.get("escalation", {}).get("hyperdimensional") else "彼岸灾厄魔主",
        "atk": combat_attack, "defense": combat_defense,
        "hp": raw_hp, "hp_max": raw_hp_max,
        "revived": revived, "life_source": int(boss.get("life_source", OVERLORD_HP) or OVERLORD_HP),
        "bao": 1.0, "speed": 1000,
        "phase_revive": lives, "phase_revive_mult": OVERLORD_REVIVE_MULTIPLIER,
        "revive_skills": [revive_skill] if lives else [],
        "revive_payload": revive_payload if lives else None,
        "减伤比例": 0.7,
        "学习的功法": [name for name in (
            "灾厄祭世秘法", "魔主化外身", "魔神斩天诀", "万劫魔躯", "逆命劫生经")
            if not revived or name != "逆命劫生经"],
        "atk_skills": [dict(skill) for skill in (attack_skills or [])
                       if str(skill.get("name") or "") == "魔神斩天诀"],
        "分身": clones,
    }
