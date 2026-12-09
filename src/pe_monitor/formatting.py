"""Presentation-layer formatting.

This is the only module that rounds. Everything upstream carries full float
precision so that, for example, a bridge still sums to the total gain and a
covenant sitting exactly on its limit is not tipped over by display rounding.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

NOT_AVAILABLE = "n/a"


def _display_round(value: float, decimals: int) -> float:
    """Round for display, mapping a result of -0.0 to 0.0 so it prints unsigned."""
    rounded = round(value, decimals)
    return 0.0 if rounded == 0 else rounded


def fmt_number(value: float | None, decimals: int = 1) -> str:
    """Thousands-separated number, or ``n/a`` when the metric is undefined."""
    if value is None:
        return NOT_AVAILABLE
    return f"{_display_round(value, decimals):,.{decimals}f}"


def fmt_pct(value: float | None, decimals: int = 1, signed: bool = False) -> str:
    """Format a fraction (0.125) as a percentage (12.5%)."""
    if value is None:
        return NOT_AVAILABLE
    shown = _display_round(value * 100, decimals)
    sign = "+" if signed and shown > 0 else ""
    return f"{sign}{shown:,.{decimals}f}%"


def fmt_multiple(value: float | None, decimals: int = 2) -> str:
    """Format a ratio as a multiple (4.25x)."""
    if value is None:
        return NOT_AVAILABLE
    return f"{value:,.{decimals}f}x"


def md_table(
    headers: Sequence[str], rows: Sequence[Sequence[str]], left_columns: Collection[int] = (0,)
) -> str:
    """Render a GitHub-flavoured Markdown table.

    Columns are right-aligned so figures line up, except those listed in
    ``left_columns`` (labels).
    """
    align = ["---" if i in left_columns else "---:" for i in range(len(headers))]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(align) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(lines)
