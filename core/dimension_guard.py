"""World-wide Eternal Unknown Land defense cycle.

Port of the original `model/dimensionGuard.js` state machine. Scheduling and
player persistence stay in `main.py`; this module owns normalized durable state
and deterministic hourly assault transitions.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from collections.abc import Mapping
from typing import Any

from .plane_travel_rules import ALL_HEAVENS

ETERNAL_GUARD_ASSAULT_MINUTE = 40
ETERNAL_GUARD_ERA_REWARD = 10
ETERNAL_GUARD_DURATION_SECONDS = 99_999 * 60

THREAT_HIGHLAND_TERROR = "highland-terror"
THREAT_DIMENSION_CALAMITY = "dimension-calamity"
DIMENSION_CALAMITY_TARGETS = tuple(sorted((*ALL_HEAVENS, "上苍之上")))

BEIJING = timezone(timedelta(hours=8))


def next_assault_slot(now: float, minute: int = ETERNAL_GUARD_ASSAULT_MINUTE) -> float:
    local = datetime.fromtimestamp(float(now), BEIJING)
    slot = local.replace(minute=int(minute), second=0, microsecond=0)
    if slot.timestamp() <= float(now):
        slot += timedelta(hours=1)
    return slot.timestamp()


def default_state() -> dict[str, Any]:
    return {
        "version": 2,
        "emperor_era_started_at": 0.0,
        "highland_destroyed": False,
        "last_tick_at": 0.0,
        "last_guarded_at": 0.0,
        "next_assault_at": 0.0,
        "assault_count": 0,
        "calamity_count": 0,
        "defense_count": 0,
        "highland_terror_count": 0,
        "dimension_calamity_count": 0,
        "last_assault_at": 0.0,
        "last_calamity_at": 0.0,
        "last_threat_type": "",
        "last_outcome": "dormant",
        "pending_guard_reward": None,
        "pending_guard_rewards": [],
    }


def ensure_state(value: Mapping | None) -> dict[str, Any]:
    state = dict(default_state())
    if isinstance(value, Mapping):
        state.update(dict(value))
        # Accept state written by the original JS DimensionGuard module.
        aliases = {
            "emperor_era_started_at": "emperorEraStartedAt",
            "highland_destroyed": "highlandDestroyed",
            "last_tick_at": "lastTickAt",
            "last_guarded_at": "lastGuardedAt",
            "next_assault_at": "nextAssaultAt",
            "assault_count": "assaultCount",
            "calamity_count": "calamityCount",
            "defense_count": "defenseCount",
            "highland_terror_count": "highlandTerrorCount",
            "dimension_calamity_count": "dimensionCalamityCount",
            "last_assault_at": "lastAssaultAt",
            "last_calamity_at": "lastCalamityAt",
            "last_threat_type": "lastThreatType",
            "last_outcome": "lastOutcome",
            "pending_guard_reward": "pendingGuardReward",
        }
        for target, source in aliases.items():
            if target not in value and source in value:
                state[target] = value[source]
    state["version"] = 2
    for key in (
        "emperor_era_started_at", "last_tick_at", "last_guarded_at",
        "next_assault_at", "last_assault_at", "last_calamity_at",
    ):
        try:
            state[key] = max(0.0, float(state.get(key, 0) or 0))
        except (TypeError, ValueError, OverflowError):
            state[key] = 0.0
    for key in (
        "assault_count", "calamity_count", "defense_count",
        "highland_terror_count", "dimension_calamity_count",
    ):
        try:
            state[key] = max(0, int(state.get(key, 0) or 0))
        except (TypeError, ValueError, OverflowError):
            state[key] = 0
    state["highland_destroyed"] = bool(state.get("highland_destroyed"))
    state["last_threat_type"] = str(state.get("last_threat_type") or "")
    state["last_outcome"] = str(state.get("last_outcome") or "dormant")
    reward = state.get("pending_guard_reward")
    state["pending_guard_reward"] = dict(reward) if isinstance(reward, Mapping) else None
    raw_rewards = state.get("pending_guard_rewards")
    rewards = [dict(row) for row in raw_rewards if isinstance(row, Mapping)] \
        if isinstance(raw_rewards, list) else []
    if isinstance(reward, Mapping):
        due_at = float(reward.get("due_at", 0) or 0)
        if due_at > 0 and not any(
                float(row.get("due_at", 0) or 0) == due_at for row in rewards):
            rewards.append(dict(reward))
    state["pending_guard_rewards"] = rewards
    state["pending_guard_reward"] = rewards[0] if rewards else None
    return state


def _threat_for(state: Mapping) -> str:
    if bool(state.get("highland_destroyed")):
        return THREAT_DIMENSION_CALAMITY
    return (THREAT_HIGHLAND_TERROR if int(state.get("assault_count", 0) or 0) % 2 == 0
            else THREAT_DIMENSION_CALAMITY)


def advance_state(value: Mapping | None, *, now: float,
                  emperor_appeared: bool, guarded: bool,
                  highland_destroyed: bool) -> tuple[dict[str, Any], dict[str, Any] | None]:
    state = ensure_state(value)
    now = float(now)
    state["last_tick_at"] = now
    state["highland_destroyed"] = bool(highland_destroyed)

    if not state["emperor_era_started_at"]:
        if not emperor_appeared:
            state["next_assault_at"] = 0.0
            state["last_outcome"] = "dormant"
            return state, None
        state["emperor_era_started_at"] = now
        state["next_assault_at"] = next_assault_slot(now)
        state["last_outcome"] = "emperor-era-started"
        return state, {"type": "emperor-era-started", "occurred_at": now}

    if guarded:
        state["last_guarded_at"] = now
    due_at = float(state.get("next_assault_at", 0) or 0)
    if due_at <= 0 or now < due_at:
        state["last_outcome"] = "guarding" if guarded else "waiting"
        return state, None

    threat = _threat_for(state)
    state["assault_count"] += 1
    state["last_assault_at"] = now
    state["last_threat_type"] = threat
    state["next_assault_at"] = next_assault_slot(now)
    if threat == THREAT_HIGHLAND_TERROR:
        state["highland_terror_count"] += 1
    else:
        state["dimension_calamity_count"] += 1

    if guarded:
        state["defense_count"] += 1
        state["last_outcome"] = "defended"
        reward = {
            "due_at": due_at,
            "player_ids": [],
        }
        rewards = list(state.get("pending_guard_rewards") or [])
        if not any(float(row.get("due_at", 0) or 0) == due_at for row in rewards
                   if isinstance(row, Mapping)):
            rewards.append(reward)
        state["pending_guard_rewards"] = rewards
        state["pending_guard_reward"] = rewards[0] if rewards else None
        return state, {
            "type": "guard-defense", "threat_type": threat,
            "due_at": due_at, "occurred_at": now,
            "count": state["defense_count"],
            "targets": DIMENSION_CALAMITY_TARGETS,
        }

    state["calamity_count"] += 1
    state["last_calamity_at"] = now
    state["last_outcome"] = threat
    return state, {
        "type": threat, "threat_type": threat,
        "due_at": due_at, "occurred_at": now,
        "count": state["calamity_count"],
        "targets": DIMENSION_CALAMITY_TARGETS,
    }


def defer_assault_after_quiet(state: dict, now: float,
                              quiet_end: float, grace_seconds: float = 600) -> bool:
    now = float(now)
    quiet_end = float(quiet_end)
    if now < quiet_end or now - quiet_end > max(0.0, float(grace_seconds)):
        return False
    next_at = float(state.get("next_assault_at", 0) or 0)
    if next_at <= 0 or next_at > now:
        return False
    state["next_assault_at"] = next_assault_slot(now)
    return True
