"""Wall-clock era scheduler.

The scheduler claims one current Beijing wall-clock boundary at a time. It never
replays every missed boundary after downtime and keeps scheduling state separate
from world-year gameplay state.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from collections.abc import Mapping
from typing import Any

BEIJING = timezone(timedelta(hours=8))
SCHEDULE_VERSION = 1
CLAIM_WINDOW_SECONDS = 60


def _seconds(value: Any, default: int = 3600) -> int:
    try:
        value = int(float(value))
    except (TypeError, ValueError, OverflowError):
        value = default
    return max(1, value)


def _slot(now: float, span: int) -> int:
    return int((float(now) + 8 * 3600) // span)


def _slot_start(slot: int, span: int) -> float:
    return float(int(slot) * span - 8 * 3600)


def next_wakeup(now: float, tick_seconds: int = 3600, *,
                last_slot: int | None = None, quiet_enabled: Any = False,
                quiet_start_hour: Any = 0, quiet_end_hour: Any = 8,
                quiet_utc_offset: Any = 8) -> float:
    span = _seconds(tick_seconds)
    current_slot = _slot(float(now), span)
    current_start = _slot_start(current_slot, span)
    if (last_slot is not None and current_slot > int(last_slot)
            and 0 <= float(now) - current_start < CLAIM_WINDOW_SECONDS
            and not _quiet(now, quiet_enabled, quiet_start_hour,
                           quiet_end_hour, quiet_utc_offset)):
        return float(now)
    return _slot_start(current_slot + 1, span)


def _quiet(now: float, enabled: Any, start: Any, end: Any, offset: Any) -> bool:
    if not enabled:
        return False
    try:
        start, end, offset = int(start), int(end), int(offset)
    except (TypeError, ValueError, OverflowError):
        return False
    if start == end or not (0 <= start < 24 and 0 <= end < 24):
        return False
    local = datetime.fromtimestamp(float(now), timezone(timedelta(hours=offset)))
    hour = local.hour + local.minute / 60 + local.second / 3600
    return start <= hour < end if start < end else hour >= start or hour < end


def _clean_pending(state: dict) -> None:
    push = state.get("push_state")
    if isinstance(push, dict):
        push["pending"] = []


def initialize(state: Mapping | None, now: float,
               tick_seconds: int = 3600) -> dict[str, Any]:
    result = dict(state or {})
    span = _seconds(tick_seconds)
    result.setdefault("years_total", 0)
    result["wall_schedule"] = {
        "version": SCHEDULE_VERSION,
        "span": span,
        "last_slot": _slot(now, span),
    }
    _clean_pending(result)
    result.pop("active_remainder", None)
    result.pop("active_seconds", None)
    return result


def claim(state: Mapping | None, now: float, tick_seconds: int = 3600,
          years_per_tick: int = 1000, *, quiet_enabled: Any = False,
          quiet_start_hour: Any = 0, quiet_end_hour: Any = 8,
          quiet_utc_offset: Any = 8) -> tuple[dict[str, Any], dict[str, Any]]:
    result = dict(state or {})
    try:
        years_before = int(result.get("years_total", 0) or 0)
    except (TypeError, ValueError, OverflowError):
        years_before = 0
    result["years_total"] = max(0, years_before)
    span = _seconds(tick_seconds)
    schedule = result.get("wall_schedule")
    if not isinstance(schedule, Mapping):
        result = initialize(result, now, span)
        return result, _info(result, 0, 0, years_before)
    old_span = _seconds(schedule.get("span", span))
    if old_span != span or int(schedule.get("version", 0) or 0) != SCHEDULE_VERSION:
        result = initialize(result, now, span)
        return result, _info(result, 0, 0, years_before)

    current_slot = _slot(now, span)
    last_slot = int(schedule.get("last_slot", current_slot) or current_slot)
    if current_slot <= last_slot:
        return result, _info(result, 0, 0, years_before, current_slot)
    # Consume all missed slots by anchoring to the current boundary. Only the
    # current boundary can advance gameplay, and only during its first minute.
    schedule = dict(schedule)
    schedule["last_slot"] = current_slot
    result["wall_schedule"] = schedule
    slot_start = _slot_start(current_slot, span)
    in_window = 0 <= float(now) - slot_start < CLAIM_WINDOW_SECONDS
    is_quiet = _quiet(now, quiet_enabled, quiet_start_hour,
                      quiet_end_hour, quiet_utc_offset)
    if not in_window or is_quiet:
        return result, _info(result, 0, 0, years_before, current_slot)
    try:
        step = max(1, int(years_per_tick))
    except (TypeError, ValueError, OverflowError):
        step = 1000
    result["years_total"] += step
    return result, _info(result, 1, step, years_before, current_slot)


def _info(state: Mapping, ticks: int, years: int, old_years: int,
          slot_id: int | None = None) -> dict[str, Any]:
    from .era import state_of

    new_years = int(state.get("years_total", 0) or 0)
    return {
        "ticks": int(ticks), "years": int(years),
        "old": state_of(old_years), "new": state_of(new_years),
        "changed": bool(years),
        "slot_id": slot_id if slot_id is not None
        else int((state.get("wall_schedule") or {}).get("last_slot", 0) or 0),
    }
