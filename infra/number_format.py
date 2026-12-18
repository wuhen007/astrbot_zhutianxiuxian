"""Compact large numeric values for player-facing messages."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from typing import Any

_UNITS = ((10**16, "京"), (10**12, "兆"), (10**8, "亿"))


def format_large_number(
    value: Any,
    *,
    sign: bool = False,
    precision: int | None = None,
    group_below: bool = True,
) -> str:
    """Format large values with Chinese units, preserving smaller-value style."""
    spec = "," if precision is None else f",.{precision}f"
    if sign:
        spec = "+" + spec

    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return str(value)

    if not number.is_finite():
        return format(value, spec)
    if abs(number) < 10**8:
        return format(value, spec) if group_below else str(value)

    negative = number < 0
    magnitude = abs(number)
    with localcontext() as context:
        context.prec = max(32, len(number.as_tuple().digits) + 4)
        unit_index = next(
            index for index, (scale, _unit) in enumerate(_UNITS)
            if magnitude >= scale
        )
        scale, unit = _UNITS[unit_index]
        compact = (magnitude / scale).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        # Avoid displaying a rounded 10000 亿 as 10000 亿 when it is 1 兆,
        # and likewise carry 10000 兆 into 京.
        if compact >= 10_000 and unit_index > 0:
            scale, unit = _UNITS[unit_index - 1]
            compact = (magnitude / scale).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    rendered = format(compact, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    prefix = "-" if negative else "+" if sign else ""
    return f"{prefix}{rendered}{unit}"
