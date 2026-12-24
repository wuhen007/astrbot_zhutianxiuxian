"""Configurable daily quiet window for scheduled world activity."""

from __future__ import annotations

from datetime import date, datetime, time as day_time, timedelta, timezone
from typing import Any


def is_quiet(now: float, enabled: Any, start_hour: Any, end_hour: Any,
             utc_offset: Any = 8) -> bool:
    if not enabled:
        return False
    try:
        start, end, offset = int(start_hour), int(end_hour), int(utc_offset)
    except (TypeError, ValueError):
        return False
    if not (0 <= start < 24 and 0 <= end < 24 and -12 <= offset <= 14) or start == end:
        return False
    local = datetime.fromtimestamp(float(now), timezone(timedelta(hours=offset))).time()
    hour = local.hour + local.minute / 60 + local.second / 3600
    return start <= hour < end if start < end else hour >= start or hour < end


def _normalized_config(enabled: Any, start_hour: Any, end_hour: Any,
                       utc_offset: Any) -> tuple[int, int, timezone] | None:
    if not enabled:
        return None
    try:
        start, end, offset = int(start_hour), int(end_hour), int(utc_offset)
    except (TypeError, ValueError, OverflowError):
        return None
    if (not 0 <= start < 24 or not 0 <= end < 24
            or not -12 <= offset <= 14 or start == end):
        return None
    return start, end, timezone(timedelta(hours=offset))


def _window_for_day(day: date, start_hour: int, end_hour: int,
                    tz: timezone) -> tuple[float, float]:
    start = datetime.combine(day, day_time(start_hour), tzinfo=tz).timestamp()
    end_day = day if start_hour < end_hour else day + timedelta(days=1)
    end = datetime.combine(end_day, day_time(end_hour), tzinfo=tz).timestamp()
    return start, end


def quiet_window_at(now: float, enabled: Any, start_hour: Any,
                    end_hour: Any, utc_offset: Any = 8
                    ) -> tuple[float, float] | None:
    """Return the current quiet interval as ``(start, end)`` timestamps.

    Intervals are half-open: the window includes its start and excludes its end,
    so a configured 00:00–08:00 quiet period resumes at exactly 08:00.
    """
    config = _normalized_config(enabled, start_hour, end_hour, utc_offset)
    if config is None:
        return None
    start, end, tz = config
    now = float(now)
    local_day = datetime.fromtimestamp(now, tz).date()
    for day in (local_day - timedelta(days=1), local_day):
        window = _window_for_day(day, start, end, tz)
        if window[0] <= now < window[1]:
            return window
    return None


def last_completed_window(now: float, enabled: Any, start_hour: Any,
                          end_hour: Any, utc_offset: Any = 8
                          ) -> tuple[float, float] | None:
    """Return the most recent completed quiet interval, if one exists."""
    config = _normalized_config(enabled, start_hour, end_hour, utc_offset)
    if config is None:
        return None
    start, end, tz = config
    now = float(now)
    local_day = datetime.fromtimestamp(now, tz).date()
    candidates = [
        _window_for_day(local_day + timedelta(days=offset), start, end, tz)
        for offset in (-2, -1, 0)
    ]
    completed = [window for window in candidates if window[1] <= now]
    return max(completed, key=lambda window: window[1]) if completed else None


def quiet_seconds_between(start_ts: float, end_ts: float, enabled: Any,
                          start_hour: Any, end_hour: Any,
                          utc_offset: Any = 8) -> float:
    """Count quiet time inside ``[start_ts, end_ts)`` without walking every day."""
    start_ts, end_ts = float(start_ts), float(end_ts)
    if end_ts <= start_ts:
        return 0.0
    config = _normalized_config(enabled, start_hour, end_hour, utc_offset)
    if config is None:
        return 0.0
    start_hour, end_hour, tz = config
    first_day = datetime.fromtimestamp(start_ts, tz).date()
    last_day = datetime.fromtimestamp(end_ts, tz).date()
    day_span = (last_day - first_day).days

    def overlap(day: date) -> float:
        window_start, window_end = _window_for_day(day, start_hour, end_hour, tz)
        return max(0.0, min(end_ts, window_end) - max(start_ts, window_start))

    if day_span <= 2:
        return sum(overlap(first_day + timedelta(days=offset))
                   for offset in range(-1, day_span + 1))

    edge_days = {
        first_day - timedelta(days=1), first_day,
        last_day - timedelta(days=1), last_day,
    }
    total = sum(overlap(day) for day in edge_days)
    full_start = first_day + timedelta(days=1)
    full_end = last_day - timedelta(days=2)
    full_days = max(0, (full_end - full_start).days + 1)
    window_hours = (end_hour - start_hour) % 24
    return total + full_days * window_hours * 3600.0


def deadline_after_quiet_window(deadline: float, started_at: float,
                                window_start_ts: float,
                                window_end_ts: float) -> float | None:
    """Return a paused deadline for one quiet window, or None if inactive then.

    Active time before quiet remains consumed. A timer already expired at the
    window start is never revived; a timer started during quiet keeps its full
    duration for the first active moment after the window.
    """
    try:
        deadline = float(deadline)
        started_at = float(started_at)
        window_start_ts = float(window_start_ts)
        window_end_ts = float(window_end_ts)
    except (TypeError, ValueError, OverflowError):
        return None
    if (window_end_ts <= window_start_ts or deadline <= window_start_ts
            or started_at >= window_end_ts):
        return None
    lifetime = max(0.0, deadline - started_at)
    consumed = max(0.0, min(deadline, window_start_ts) - started_at)
    remaining = max(0.0, lifetime - consumed)
    return window_end_ts + remaining


def deadline_after_quiet_pause(started_at: float, duration_seconds: float,
                               enabled: Any, start_hour: Any, end_hour: Any,
                               utc_offset: Any = 8) -> float:
    """Project an activity deadline on a clock that stops inside quiet windows."""
    started_at = float(started_at)
    remaining = max(0.0, float(duration_seconds))
    config = _normalized_config(enabled, start_hour, end_hour, utc_offset)
    if config is None or remaining <= 0:
        return started_at + remaining
    start, end, tz = config
    cursor = started_at
    for _ in range(100_000):
        current = quiet_window_at(cursor, True, start, end,
                                  int(tz.utcoffset(None).total_seconds() // 3600))
        if current is not None:
            cursor = current[1]
            continue
        local_day = datetime.fromtimestamp(cursor, tz).date()
        window = _window_for_day(local_day, start, end, tz)
        if window[0] <= cursor:
            window = _window_for_day(local_day + timedelta(days=1), start, end, tz)
        active_until_quiet = max(0.0, window[0] - cursor)
        if remaining <= active_until_quiet:
            return cursor + remaining
        remaining -= active_until_quiet
        cursor = window[1]
    return cursor + remaining


def window_start(now: float, start_hour: int, end_hour: int, utc_offset: int = 8) -> float:
    """Start timestamp of the quiet window containing now; caller must verify is_quiet."""
    window = quiet_window_at(now, True, start_hour, end_hour, utc_offset)
    if window is None:
        return float(now)
    return window[0]
