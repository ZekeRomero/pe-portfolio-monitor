"""Render an LBO result as Markdown and as a short console summary."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from pe_monitor.formatting import fmt_multiple, fmt_number, fmt_pct, md_table
from pe_monitor.lbo.engine import YearResult
from pe_monitor.lbo.model import LboResult
from pe_monitor.lbo.models import REVOLVER_NAME
from pe_monitor.lbo.sensitivity import MULTIPLE, SensitivityTable

DISCLAIMER = "Educational tool. Output is not investment advice."


def _year_headers(years: Sequence[YearResult]) -> list[str]:
    return [f"Year {year.year}" for year in years]


def _rows_by_year(
    years: Sequence[YearResult], lines: Sequence[tuple[str, Callable[[YearResult], str]]]
) -> list[list[str]]:
    return [[label, *(getter(year) for year in years)] for label, getter in lines]


def _sources_and_uses(result: LboResult) -> str:
    funding = result.sources_and_uses
    uses, sources = list(funding.uses.items()), list(funding.sources.items())
    rows = []
    for i in range(max(len(uses), len(sources))):
        use = uses[i] if i < len(uses) else None
        source = sources[i] if i < len(sources) else None
        rows.append(
            [
                source[0] if source else "",
                fmt_number(source[1]) if source else "",
                fmt_pct(source[1] / funding.total_sources) if source else "",
                use[0] if use else "",
                fmt_number(use[1]) if use else "",
            ]
        )
    rows.append(
        ["**Total sources**", fmt_number(funding.total_sources), "100.0%", "**Total uses**",
         fmt_number(funding.total_uses)]
    )
    return md_table(
        ["Sources", "Amount", "% of total", "Uses", "Amount"], rows, left_columns=(0, 3)
    )


def _projection(result: LboResult) -> str:
    def money(getter: Callable[[YearResult], float]) -> Callable[[YearResult], str]:
        return lambda year: fmt_number(getter(year))

    lines = [
        ("Revenue", money(lambda y: y.revenue)),
        ("EBITDA", money(lambda y: y.ebitda)),
        ("EBITDA margin", lambda y: fmt_pct(y.ebitda / y.revenue)),
        ("D&A", money(lambda y: -y.depreciation)),
        ("EBIT", money(lambda y: y.ebit)),
        ("Interest", money(lambda y: -y.interest)),
        ("Pre-tax profit", money(lambda y: y.pre_tax_profit)),
        ("Tax", money(lambda y: -y.tax)),
        ("Net income", money(lambda y: y.net_income)),
        ("Add back D&A", money(lambda y: y.depreciation)),
        ("Capex", money(lambda y: -y.capex)),
        ("Change in NWC", money(lambda y: -y.change_in_nwc)),
        ("Free cash flow before debt repayment", money(lambda y: y.free_cash_flow)),
        ("Mandatory amortisation", money(lambda y: -y.mandatory_amortisation)),
    ]
    if result.deal.revolver is not None:
        lines.append(
            ("Revolver draw / (repayment)", money(lambda y: y.revolver_draw - y.revolver_repayment))
        )
    lines.extend(
        [
            ("Cash sweep", money(lambda y: -y.cash_sweep)),
            ("Closing cash", money(lambda y: y.closing_cash)),
        ]
    )
    return md_table(["", *_year_headers(result.years)], _rows_by_year(result.years, lines))


def _debt_schedule(result: LboResult) -> str:
    rows: list[list[str]] = []
    for index, tranche in enumerate(result.deal.ordered_tranches):
        label = f"**{tranche.name}** ({fmt_pct(tranche.interest_rate, 2)})"
        rows.append([label, *("" for _ in result.years)])
        for name, getter in (
            ("Opening", lambda t: t.opening),
            ("Interest (on opening)", lambda t: t.interest),
            ("Mandatory amortisation", lambda t: -t.mandatory),
            ("Cash sweep", lambda t: -t.sweep),
            ("Closing", lambda t: t.closing),
        ):
            rows.append([name, *(fmt_number(getter(y.tranches[index])) for y in result.years)])
    facility = result.deal.revolver
    if facility is not None:
        label = (
            f"**{REVOLVER_NAME}** ({fmt_pct(facility.interest_rate, 2)} drawn, "
            f"{fmt_pct(facility.undrawn_fee_pct, 2)} undrawn, "
            f"commitment {fmt_number(facility.commitment)})"
        )
        rows.append([label, *("" for _ in result.years)])
        for name, getter in (
            ("Opening", lambda r: r.opening),
            ("Interest (on opening)", lambda r: r.interest),
            ("Undrawn fee (on opening unused)", lambda r: r.undrawn_fee),
            ("Draw", lambda r: r.draw),
            ("Repayment", lambda r: -r.repayment),
            ("Closing", lambda r: r.closing),
        ):
            rows.append(
                [name, *(fmt_number(getter(y.revolver)) for y in result.years if y.revolver)]
            )
    rows.extend(
        _rows_by_year(
            result.years,
            [
                ("**Total debt**", lambda y: fmt_number(y.total_debt)),
                ("Net debt", lambda y: fmt_number(y.net_debt)),
                ("Debt / EBITDA", lambda y: fmt_multiple(y.debt_to_ebitda)),
                ("Net debt / EBITDA", lambda y: fmt_multiple(y.net_debt_to_ebitda)),
            ],
        )
    )
    return md_table(["", *_year_headers(result.years)], rows)


def _returns(result: LboResult) -> str:
    returns = result.returns
    return md_table(
        ["Returns", "Value"],
        [
            ["Exit EBITDA", fmt_number(returns.exit_ebitda)],
            ["Exit multiple", fmt_multiple(result.deal.exit_multiple, 1)],
            ["Exit enterprise value", fmt_number(returns.exit_enterprise_value)],
            ["Less: debt at exit", fmt_number(-returns.exit_debt)],
            ["Plus: cash at exit", fmt_number(returns.exit_cash)],
            ["Exit equity", fmt_number(returns.exit_equity)],
            ["Sponsor equity invested", fmt_number(returns.sponsor_equity)],
            ["MOIC", fmt_multiple(returns.moic)],
            ["IRR", fmt_pct(returns.irr)],
            ["Break-even exit multiple (1.00x MOIC)",
             fmt_multiple(returns.breakeven_exit_multiple)],
        ],
    )


def _bridge_rows(result: LboResult) -> list[tuple[str, float]]:
    bridge = result.bridge
    return [
        ("Revenue growth", bridge.revenue_growth),
        ("Margin expansion", bridge.margin_expansion),
        ("Multiple expansion", bridge.multiple_expansion),
        ("Net debt reduction", bridge.net_debt_reduction),
        ("Fees paid at close", bridge.fees),
        ("Total equity gain", bridge.total_gain),
    ]


def _bridge(result: LboResult) -> str:
    """Bridge table. The "% of gain" column is dropped, with a sentence saying
    why, when the total gain is negative or close to zero."""
    bridge = result.bridge
    if bridge.shares_meaningful:
        rows = [
            [label, fmt_number(value), fmt_pct(value / bridge.total_gain)]
            for label, value in _bridge_rows(result)
        ]
        return md_table(["Value creation", "Amount", "% of gain"], rows)
    table = md_table(
        ["Value creation", "Amount"],
        [[label, fmt_number(value)] for label, value in _bridge_rows(result)],
    )
    reason = "negative" if bridge.total_gain < 0 else "close to zero"
    return (
        f"{table}\n\nShares of the gain are not shown because the total equity gain is "
        f"{reason}: each item divided by it would be a meaningless percentage."
    )


def _axis_label(value: float, unit: str) -> str:
    """Multiples print as 9.0x; a growth shift prints as signed points."""
    return fmt_multiple(value, 1) if unit == MULTIPLE else fmt_pct(value, 1, signed=True)


def _sensitivity_grid(
    table: SensitivityTable, cells: Sequence[Sequence[float | None]], fmt: Callable[..., str]
) -> tuple[list[str], list[list[str]]]:
    headers = [
        f"{table.row_label} \\ {table.column_label}",
        *(_axis_label(value, table.column_unit) for value in table.column_values),
    ]
    rows = [
        [_axis_label(row_value, table.row_unit), *(fmt(cell) for cell in row)]
        for row_value, row in zip(table.row_values, cells)
    ]
    return headers, rows


def _sensitivity(table: SensitivityTable) -> str:
    irr_table = md_table(*_sensitivity_grid(table, table.irr, fmt_pct))
    moic_table = md_table(*_sensitivity_grid(table, table.moic, fmt_multiple))
    return f"### {table.title}\n\nIRR\n\n{irr_table}\n\nMOIC\n\n{moic_table}"


def render_markdown(result: LboResult) -> str:
    """Full LBO report."""
    deal = result.deal
    unit = f" Amounts in {deal.unit}." if deal.unit else ""
    if deal.revolver is None:
        revolver = " No revolver: cash may not fall below zero in any year."
    else:
        revolver = (
            f" Revolver of {fmt_number(deal.revolver.commitment)}, undrawn at close, "
            f"funds any year that would end below minimum cash."
        )
    parts = [
        f"# LBO model: {deal.name}",
        f"Entry at {fmt_multiple(deal.entry_multiple, 1)} LTM EBITDA of "
        f"{fmt_number(deal.ltm_ebitda)}, {fmt_multiple(result.entry_debt_to_ebitda, 1)} "
        f"debt / EBITDA at close, {deal.holding_period}-year hold, exit at "
        f"{fmt_multiple(deal.exit_multiple, 1)}.{unit}{revolver}",
        "## Sources and uses",
        _sources_and_uses(result),
        "## Projection",
        _projection(result),
        "## Debt schedule",
        _debt_schedule(result),
        "## Returns",
        _returns(result),
        "## Value creation bridge",
        _bridge(result),
        "## Sensitivities",
        *(_sensitivity(table) for table in result.sensitivities),
    ]
    if result.warnings:
        parts.append("## Warnings\n\n" + "\n".join(f"- {warning}" for warning in result.warnings))
    parts.append(f"---\n\n{DISCLAIMER}")
    return "\n\n".join(parts) + "\n"


def _text_grid(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    """Fixed-width table for the console."""
    widths = [max(len(row[i]) for row in (headers, *rows)) for i in range(len(headers))]
    return "\n".join(
        "  ".join(cell.rjust(width) for cell, width in zip(row, widths)) for row in (headers, *rows)
    )


def render_summary(result: LboResult) -> str:
    """Console summary: funding, returns, bridge and the entry/exit IRR grid."""
    deal, funding, returns = result.deal, result.sources_and_uses, result.returns
    table = result.sensitivities[0]
    lines = [
        f"{deal.name}",
        f"Entry EV {fmt_number(funding.enterprise_value)} "
        f"({fmt_multiple(deal.entry_multiple, 1)} EBITDA of {fmt_number(deal.ltm_ebitda)}); "
        f"total uses {fmt_number(funding.total_uses)}",
        f"Debt {fmt_number(deal.total_debt)} ({fmt_multiple(result.entry_debt_to_ebitda, 1)} "
        f"EBITDA), sponsor equity {fmt_number(funding.sponsor_equity)} "
        f"({fmt_pct(funding.sponsor_equity / funding.total_sources)} of sources)",
        f"Exit year {deal.holding_period}: EV {fmt_number(returns.exit_enterprise_value)}, "
        f"net debt {fmt_number(returns.exit_net_debt)}, equity {fmt_number(returns.exit_equity)}",
        f"MOIC {fmt_multiple(returns.moic)}   IRR {fmt_pct(returns.irr)}   "
        f"break-even exit multiple {fmt_multiple(returns.breakeven_exit_multiple)}",
        "Value creation: "
        + ", ".join(f"{label.lower()} {fmt_number(value)}" for label, value in _bridge_rows(result)),
        "",
        f"IRR, {table.row_label.lower()} (rows) x {table.column_label.lower()} (columns)",
        _text_grid(*_sensitivity_grid(table, table.irr, fmt_pct)),
    ]
    lines.extend(f"WARNING: {warning}" for warning in result.warnings)
    return "\n".join(lines)
