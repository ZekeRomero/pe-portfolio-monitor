"""Render a monitoring result as Markdown and as a short console summary."""

from __future__ import annotations

from pe_monitor.formatting import fmt_multiple, fmt_number, fmt_pct, md_table
from pe_monitor.monitoring.flags import SEVERITY_ORDER
from pe_monitor.monitoring.metrics import CompanyMetrics, LineMetrics
from pe_monitor.monitoring.pipeline import MonitoringResult
from pe_monitor.monitoring.rollup import CompanyResult, RankedCompany, count_by_severity

DISCLAIMER = (
    "Educational tool. Output is not investment advice and has not been "
    "checked against any credit agreement's own covenant definitions."
)


def _counts_text(counts: dict[str, int]) -> str:
    return ", ".join(f"{counts[severity.value]} {severity.value}" for severity in SEVERITY_ORDER)


def _summary_table(result: MonitoringResult) -> str:
    rows = []
    for item in result.companies:
        metrics = item.metrics
        by_severity = count_by_severity(item.flags)
        counts = "/".join(str(by_severity[severity.value]) for severity in SEVERITY_ORDER)
        rows.append(
            [
                item.company.name,
                item.company.sector,
                fmt_pct(item.company.ownership),
                str(metrics.period),
                fmt_number(metrics.revenue.ltm),
                fmt_number(metrics.ebitda.ltm),
                fmt_pct(metrics.ebitda_margin_ltm),
                fmt_multiple(metrics.net_leverage),
                counts,
            ]
        )
    rollup = result.rollup
    rows.append(
        ["**Total (100%)**", "", "", "", fmt_number(rollup.total_ltm_revenue),
         fmt_number(rollup.total_ltm_ebitda), "", "", ""]
    )
    rows.append(
        ["**Ownership-weighted**", "", "", "", fmt_number(rollup.weighted_ltm_revenue),
         fmt_number(rollup.weighted_ltm_ebitda), "", "", ""]
    )
    headers = ["Company", "Sector", "Ownership", "Latest month", "LTM revenue", "LTM EBITDA",
               "LTM margin", "Net leverage", "Flags (C/W/I)"]
    return md_table(headers, rows, left_columns=(0, 1))


def _ranking_line(entry: RankedCompany) -> str:
    if entry.worst_severity is None:
        return f"{entry.rank}. {entry.name}: no flags"
    return (
        f"{entry.rank}. {entry.name}: worst severity {entry.worst_severity.value} "
        f"({_counts_text(entry.flag_counts)})"
    )


def _line_row(label: str, line: LineMetrics) -> list[str]:
    month_var, ytd_var = line.month_variance, line.ytd_variance
    return [
        label,
        fmt_number(line.month),
        fmt_number(month_var.budget if month_var else None),
        fmt_number(month_var.absolute if month_var else None),
        fmt_pct(month_var.pct if month_var else None, signed=True),
        fmt_number(line.ytd),
        fmt_number(ytd_var.budget if ytd_var else None),
        fmt_pct(ytd_var.pct if ytd_var else None, signed=True),
        fmt_pct(line.yoy_growth, signed=True),
    ]


def _position_rows(metrics: CompanyMetrics) -> list[list[str]]:
    runway = metrics.cash_runway_months
    return [
        ["LTM revenue", fmt_number(metrics.revenue.ltm)],
        ["LTM revenue growth", fmt_pct(metrics.revenue.ltm_growth, signed=True)],
        ["LTM EBITDA", fmt_number(metrics.ebitda.ltm)],
        ["LTM EBITDA growth", fmt_pct(metrics.ebitda.ltm_growth, signed=True)],
        ["LTM EBITDA margin", fmt_pct(metrics.ebitda_margin_ltm)],
        ["LTM EBITDA margin, prior year", fmt_pct(metrics.ebitda_margin_ltm_prior_year)],
        ["Cash", fmt_number(metrics.cash)],
        ["Total debt", fmt_number(metrics.total_debt)],
        ["Net debt", fmt_number(metrics.net_debt)],
        ["Net debt / LTM EBITDA", fmt_multiple(metrics.net_leverage)],
        ["Headcount", fmt_number(metrics.headcount, 0)],
        ["Headcount growth, year over year", fmt_pct(metrics.headcount_yoy_growth, signed=True)],
        [
            "Cash runway",
            "not applicable (EBITDA positive)" if runway is None else f"{fmt_number(runway)} months",
        ],
    ]


def _company_section(item: CompanyResult) -> str:
    company, metrics = item.company, item.metrics
    parts = [
        f"## {company.name}",
        f"{company.sector}. Entry {company.entry_date.isoformat()}. "
        f"Ownership {fmt_pct(company.ownership)}. Latest month {metrics.period} "
        f"({metrics.months_of_data} months of data).",
        md_table(
            ["Metric", "Month", "Budget", "Variance", "Var %", "YTD", "YTD budget",
             "YTD var %", "Month YoY"],
            [_line_row("Revenue", metrics.revenue), _line_row("EBITDA", metrics.ebitda)],
        ),
        md_table(["Position", "Value"], _position_rows(metrics)),
    ]
    if metrics.covenants:
        parts.append(
            md_table(
                ["Covenant", "Limit", "Actual", "EBITDA headroom", "Status"],
                [
                    [test.label, fmt_multiple(test.limit), fmt_multiple(test.actual),
                     fmt_pct(test.headroom), test.status.replace("_", " ")]
                    for test in metrics.covenants
                ],
            )
        )
    if metrics.custom_kpis:
        parts.append(
            md_table(
                ["Company KPI", "Month", "Budget", "Var %", "Month YoY"],
                [
                    [kpi.name, fmt_number(kpi.actual),
                     fmt_number(kpi.variance.budget if kpi.variance else None),
                     fmt_pct(kpi.variance.pct if kpi.variance else None, signed=True),
                     fmt_pct(kpi.yoy_growth, signed=True)]
                    for kpi in metrics.custom_kpis
                ],
            )
        )
    if item.flags:
        flag_lines = [f"- **{flag.severity.value.upper()}** {flag.message}" for flag in item.flags]
        parts.append("**Flags**\n\n" + "\n".join(flag_lines))
    else:
        parts.append("**Flags**\n\nNone.")
    return "\n\n".join(parts)


def render_markdown(result: MonitoringResult) -> str:
    """Full report: portfolio summary first, then one section per company."""
    unit = f" Amounts in {result.unit}." if result.unit else ""
    rollup = result.rollup
    parts = [
        f"# Portfolio monitoring report: {result.fund}",
        f"As of {result.as_of}.{unit} LTM figures are each company's last twelve "
        f"reported months, which may end in different months.",
        "## Portfolio summary",
        _summary_table(result),
        f"Flags: {_counts_text(rollup.flag_counts)}.",
    ]
    if rollup.excluded_from_totals:
        parts.append(
            "Excluded from totals (fewer than 12 months of data): "
            + ", ".join(rollup.excluded_from_totals) + "."
        )
    parts.append(
        "### Where to look first\n\n" + "\n".join(_ranking_line(e) for e in rollup.ranking)
    )
    parts.extend(_company_section(item) for item in result.companies)
    parts.append(f"---\n\n{DISCLAIMER}")
    return "\n\n".join(parts) + "\n"


def render_summary(result: MonitoringResult) -> str:
    """Console summary: totals, flag counts and every flag, ranked."""
    rollup = result.rollup
    by_id = {item.company.id: item for item in result.companies}
    lines = [
        f"{result.fund}: {len(result.companies)} companies, as of {result.as_of}",
        f"LTM revenue {fmt_number(rollup.total_ltm_revenue)} "
        f"(ownership-weighted {fmt_number(rollup.weighted_ltm_revenue)}), "
        f"LTM EBITDA {fmt_number(rollup.total_ltm_ebitda)} "
        f"(ownership-weighted {fmt_number(rollup.weighted_ltm_ebitda)})",
        f"Flags: {_counts_text(rollup.flag_counts)}",
    ]
    for entry in rollup.ranking:
        lines.append(_ranking_line(entry))
        for flag in by_id[entry.company_id].flags:
            lines.append(f"   [{flag.severity.value}] {flag.message}")
    return "\n".join(lines)
