"""Persistent 10-minute meditation healing sessions."""
from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import math
from typing import Any

EXT_KEY = "meditate_heal"
INTERVAL_SECONDS = 10 * 60
HEAL_RATE_PER_INTERVAL = 0.04
HEAL_CAP_RATIO = 0.5


def session_of(doc: Any) -> dict[str, Any] | None:
    ext = getattr(doc, "ext", None)
    value = ext.get(EXT_KEY) if isinstance(ext, dict) else None
    return dict(value) if isinstance(value, dict) else None


def start(
    doc: Any, now: float, platform_id: str, user_id: str, group_id: str = ""
) -> tuple[bool, str]:
    if session_of(doc):
        return False, "你正在打坐疗伤中；发送其他指令会先结算已完成的周期并中断打坐。"
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        return False, "当前存档无法开始打坐疗伤。"
    ext[EXT_KEY] = {
        "started_at": float(now),
        "settled_at": float(now),
        "platform_id": str(platform_id or ""),
        "user_id": str(user_id or ""),
        "group_id": str(group_id or ""),
    }
    return True, "已开始打坐疗伤；每满 10 分钟恢复一次气血，最多恢复至气血上限的 50%。发送其他指令会结算并中断。"


def settle(
    doc: Any,
    now: float,
    hp_cur: int,
    hp_max: int,
    *,
    interrupt: bool = False,
) -> tuple[bool, str, bool]:
    """Apply completed intervals and optionally interrupt; returns (changed, text, ended)."""
    state = session_of(doc)
    ext = getattr(doc, "ext", None)
    if not state or not isinstance(ext, dict):
        return False, "", False

    try:
        settled_at = float(state.get("settled_at", state.get("started_at", now)))
    except (TypeError, ValueError, OverflowError):
        settled_at = float(now)
    settled_at = min(float(now), settled_at)
    intervals = max(0, int((float(now) - settled_at) // INTERVAL_SECONDS))
    current = max(0, int(hp_cur))
    maximum = max(0, int(hp_max))
    healing_cap = max(1, int(maximum * HEAL_CAP_RATIO)) if maximum > 0 else 0
    lines: list[str] = []

    if current >= healing_cap and maximum > 0:
        ext.pop(EXT_KEY, None)
        lines.append("已达到打坐疗伤上限（气血上限的 50%）；剩余气血需使用灵石或丹药恢复。")
        if interrupt:
            lines.append("收到新的操作，打坐疗伤已中断。")
        ended = True
    else:
        restored = 0
        if intervals and maximum > 0:
            amount_per_interval = max(1, math.ceil(maximum * HEAL_RATE_PER_INTERVAL))
            restored = min(max(0, healing_cap - current), amount_per_interval * intervals)
            current += restored
            ext["hp"] = current
            state["settled_at"] = settled_at + intervals * INTERVAL_SECONDS
            if current >= healing_cap:
                ext.pop(EXT_KEY, None)
                lines.append(
                    f"已达到打坐疗伤上限（气血上限的 50%），本次恢复 {_format_game_number(restored)} 点；"
                    "剩余气血需使用灵石或丹药恢复。"
                )
                if interrupt:
                    lines.append("收到新的操作，打坐疗伤已中断。")
                ended = True
            else:
                ext[EXT_KEY] = state
                if interrupt:
                    lines.append(
                        f"本次完成 {intervals} 个周期，气血恢复 {_format_game_number(restored)} 点"
                        f"（{_format_game_number(current)}/{_format_game_number(maximum)}）。"
                    )
                ended = False
        else:
            ended = False

        if interrupt and not ended:
            ext.pop(EXT_KEY, None)
            ended = True
            if intervals == 0:
                lines.append("本次静坐未满 10 分钟，没有结算恢复。")
            lines.append("收到新的操作，打坐疗伤已中断。")
    if not lines:
        return bool(intervals and maximum > 0), "", False
    return True, "【打坐疗伤】\n" + "\n".join(lines), ended
