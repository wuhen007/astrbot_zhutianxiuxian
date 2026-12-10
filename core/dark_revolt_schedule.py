"""Daily Shanghai-time trigger and durable notification outbox helpers for Dark Revolt."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import Any


def game_day_key(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(float(ts) + 8 * 3600))


def is_due(ts: float) -> bool:
    """Catch up on any poll after 20:00 Shanghai time on the same game day."""
    local = time.gmtime(float(ts) + 8 * 3600)
    return local.tm_hour >= 20


def is_retryable(record: Mapping[str, Any]) -> bool:
    if record.get("status") != "started" or not record.get("message"):
        return False
    deliveries = record.get("delivery") or {}
    return (bool(record.get("unresolved_groups"))
            or any(isinstance(item, Mapping) and item.get("status") == "pending"
                   for item in deliveries.values()))


def is_due_for_day(ts: float, scheduled_day: str) -> bool:
    """Catch up a missed schedule only for today's Shanghai date, never yesterday's."""
    return game_day_key(ts) == str(scheduled_day) and is_due(ts)


def outbox_record(message: str, targets: Sequence[tuple[str, str]], now: float,
                  event_id: str) -> dict[str, Any]:
    """Persist the exact announcement and per-route status before attempting delivery."""
    return {
        "status": "started",
        "notice_status": "pending" if targets else "complete",
        "at": float(now),
        "event_id": str(event_id),
        "message": str(message),
        "unresolved_groups": [],
        "delivery": {
            f"{platform_id}:{group_id}": {
                "platform_id": str(platform_id), "group_id": str(group_id), "status": "pending",
            }
            for platform_id, group_id in targets
        },
    }


def update_delivery(record: Mapping[str, Any], route_key: str, status: str,
                    error: str = "") -> dict[str, Any]:
    """Copy an outbox record and update one route without regressing its ACK."""
    updated = dict(record)
    deliveries = dict(updated.get("delivery") or {})
    target = dict(deliveries.get(str(route_key)) or {})
    previous = str(target.get("status") or "pending")
    terminal = {"sent", "skipped", "uncertain"}
    requested = status if status in {"pending", "sending", "sent", "skipped", "uncertain"} else "pending"
    target["status"] = previous if previous in terminal else requested
    if previous == "sending" and target["status"] == "sending":
        target["lease_until"] = time.time() + 120
    if error:
        target["last_error"] = str(error)[:240]
    else:
        target.pop("last_error", None)
    deliveries[str(route_key)] = target
    updated["delivery"] = deliveries
    unresolved = [str(value) for value in (updated.get("unresolved_groups") or [])]
    updated["notice_status"] = ("complete" if all(
        isinstance(item, Mapping) and item.get("status") in terminal
        for item in deliveries.values()) and not unresolved else "pending")
    return updated


def recover_interrupted_delivery(record: Mapping[str, Any], now: float | None = None) -> dict[str, Any]:
    """Return in-flight sends to pending so a restart can catch up the durable outbox."""
    updated = dict(record)
    now = time.time() if now is None else float(now)
    deliveries = {str(key): dict(value) for key, value in
                  (record.get("delivery") or {}).items() if isinstance(value, Mapping)}
    for value in deliveries.values():
        if value.get("status") == "sending" and float(value.get("lease_until", 0) or 0) <= now:
            # Delivery may have succeeded before the process died. Do not auto-retry an
            # ambiguous proactive send because that can duplicate the announcement.
            value["status"] = "uncertain"
            value["lease_until"] = 0
            value.pop("claim_token", None)
            value["last_error"] = "发送结果未确认；为避免重复推送，已标记为状态未知。"
    updated["delivery"] = deliveries
    unresolved = [str(value) for value in (updated.get("unresolved_groups") or [])]
    updated["notice_status"] = (
        "complete" if all(value.get("status") in {"sent", "skipped", "uncertain"}
                           for value in deliveries.values()) and not unresolved else "pending"
    )
    return updated


def pending_routes(record: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    deliveries = record.get("delivery")
    if not isinstance(deliveries, Mapping):
        return []
    result = []
    for key, value in deliveries.items():
        if not isinstance(value, Mapping) or value.get("status") != "pending":
            continue
        result.append((str(key), str(value.get("platform_id") or ""),
                       str(value.get("group_id") or "")))
    known = {route_key for route_key, _platform_id, _group_id in result}
    for group_id in (record.get("unresolved_groups") or []):
        key = f"unresolved:{group_id}"
        if key not in known:
            result.append((key, "", str(group_id)))
    return result


def notice_complete(record: Mapping[str, Any]) -> bool:
    deliveries = record.get("delivery")
    deliveries = deliveries if isinstance(deliveries, Mapping) else {}
    return (not record.get("unresolved_groups")
            and all(isinstance(value, Mapping) and value.get("status") in {"sent", "skipped", "uncertain"}
                    for value in deliveries.values()))


def mark_started(record: Mapping[str, Any]) -> dict[str, Any]:
    updated = dict(record)
    updated["status"] = "started"
    updated["notice_status"] = "pending" if not notice_complete(updated) else "complete"
    return updated
