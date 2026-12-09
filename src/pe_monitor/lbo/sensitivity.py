"""Two-way sensitivity tables of IRR and MOIC."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from pe_monitor.errors import InputError
from pe_monitor.lbo.engine import build_sources_and_uses, project
from pe_monitor.lbo.models import Deal, validate_deal
from pe_monitor.lbo.returns import Returns, compute_returns


#: Axis units, so a renderer knows whether 9.5 is "9.5x" or 0.01 is "+1.0%".
MULTIPLE, GROWTH_SHIFT = "multiple", "growth_shift"


@dataclass(frozen=True)
class SensitivityTable:
    """IRR and MOIC over a grid. A cell is ``None`` where the deal does not work
    (for example an entry multiple so low that the debt exceeds the price, or
    a case whose cash shortfall the revolver cannot fund)."""

    title: str
    row_label: str
    column_label: str
    row_unit: str
    column_unit: str
    row_values: tuple[float, ...]
    column_values: tuple[float, ...]
    irr: tuple[tuple[float | None, ...], ...]
    moic: tuple[tuple[float | None, ...], ...]


def solve(deal: Deal) -> Returns:
    """Validate and run one case end to end, returning only the returns."""
    validate_deal(deal)
    funding = build_sources_and_uses(deal)
    return compute_returns(deal, funding, project(deal))


def axis(base: float, step: float, steps_each_side: int) -> tuple[float, ...]:
    """Values centred on ``base``. The centre is ``base + 0 * step``, i.e. exactly
    ``base``, so the middle cell reproduces the base case to the last bit."""
    return tuple(base + k * step for k in range(-steps_each_side, steps_each_side + 1))


def build_table(
    deal: Deal,
    title: str,
    row_label: str,
    column_label: str,
    row_unit: str,
    column_unit: str,
    row_values: tuple[float, ...],
    column_values: tuple[float, ...],
    apply: Callable[[Deal, float, float], Deal],
) -> SensitivityTable:
    """Re-run the model for every (row, column) pair.

    Each cell is a full rebuild of the deal, not an approximation around the
    base case, so effects such as a lower price shrinking the equity cheque
    (debt quantum is held constant) are captured.
    """
    irr_rows, moic_rows = [], []
    for row_value in row_values:
        irr_row: list[float | None] = []
        moic_row: list[float | None] = []
        for column_value in column_values:
            try:
                result = solve(apply(deal, row_value, column_value))
            except InputError:
                irr_row.append(None)
                moic_row.append(None)
            else:
                irr_row.append(result.irr)
                moic_row.append(result.moic)
        irr_rows.append(tuple(irr_row))
        moic_rows.append(tuple(moic_row))
    return SensitivityTable(
        title=title,
        row_label=row_label,
        column_label=column_label,
        row_unit=row_unit,
        column_unit=column_unit,
        row_values=row_values,
        column_values=column_values,
        irr=tuple(irr_rows),
        moic=tuple(moic_rows),
    )


def entry_exit_table(deal: Deal) -> SensitivityTable:
    """Entry multiple (rows) against exit multiple (columns)."""
    spec = deal.sensitivity
    return build_table(
        deal,
        "Entry multiple x exit multiple",
        "Entry multiple",
        "Exit multiple",
        MULTIPLE,
        MULTIPLE,
        axis(deal.entry_multiple, spec.entry_multiple_step, spec.steps_each_side),
        axis(deal.exit_multiple, spec.exit_multiple_step, spec.steps_each_side),
        lambda base, entry, exit_: replace(base, entry_multiple=entry, exit_multiple=exit_),
    )


def growth_exit_table(deal: Deal) -> SensitivityTable:
    """Change in annual revenue growth (rows) against exit multiple (columns).

    The row value is added to every year's growth rate, so the shape of the
    growth path is kept and only its level moves.
    """
    spec = deal.sensitivity
    return build_table(
        deal,
        "Revenue growth shift x exit multiple",
        "Growth shift (all years)",
        "Exit multiple",
        GROWTH_SHIFT,
        MULTIPLE,
        axis(0.0, spec.revenue_growth_step, spec.steps_each_side),
        axis(deal.exit_multiple, spec.exit_multiple_step, spec.steps_each_side),
        lambda base, shift, exit_: replace(
            base,
            revenue_growth=tuple(growth + shift for growth in base.revenue_growth),
            exit_multiple=exit_,
        ),
    )
