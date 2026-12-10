"""Markdown and console output for :mod:`pe_monitor.lbo.scenarios`."""

from __future__ import annotations

from pe_monitor.formatting import fmt_multiple, fmt_number, fmt_pct, md_table
from pe_monitor.lbo.scenarios import CaseResult, ScenarioAnalysis, covenants_set

DISCLAIMER = (
    "Educational model on fictional inputs. Not investment advice. Annual covenant "
    "tests on projected figures; a real agreement tests quarterly on its own definitions."
)


def _case_row(case: CaseResult, with_covenants: bool) -> list[str]:
    if case.result is None:
        return [case.name, "n/a", "n/a", "n/a", "n/a", "n/a", "funding shortfall"]
    returns, years = case.result.returns, case.result.years
    covers = [y.ebitda / y.interest for y in years if y.interest > 0]
    breach = "none" if case.first_breach_year is None else f"year {case.first_breach_year}"
    if not with_covenants:
        breach = "no covenants set"
    return [
        case.name,
        fmt_number(returns.exit_ebitda),
        fmt_pct(returns.irr),
        fmt_multiple(returns.moic),
        fmt_multiple(years[-1].net_debt_to_ebitda),
        fmt_multiple(min(covers) if covers else None),
        breach,
    ]


def _covenant_table(case: CaseResult) -> str:
    rows = [
        [
            str(row.year),
            fmt_number(row.ebitda),
            fmt_number(row.net_debt),
            fmt_multiple(row.net_leverage),
            fmt_pct(row.leverage_headroom),
            fmt_multiple(row.interest_cover),
            fmt_pct(row.cover_headroom),
            "BREACH" if row.breach else "pass",
        ]
        for row in case.covenant_years
    ]
    return md_table(
        ["Year", "EBITDA", "Net debt", "Net debt / EBITDA", "Headroom",
         "EBITDA / interest", "Headroom", "Status"],
        rows,
    )


def _solves(analysis: ScenarioAnalysis) -> list[str]:
    lines = []
    if analysis.max_ebitda_decline_covenant is not None:
        lines.append(
            f"- Base case survives EBITDA up to {fmt_pct(analysis.max_ebitda_decline_covenant)} "
            f"below plan in every year before a covenant breach."
        )
    funding = analysis.max_ebitda_decline_funding
    lines.append(
        "- No EBITDA shortfall down to zero EBITDA causes a funding shortfall."
        if funding is None
        else f"- Base case survives EBITDA up to {fmt_pct(funding)} below plan in every year "
        f"before cash runs out."
    )
    if analysis.target_irr is not None:
        lines.append(
            f"- Entry multiple for a {fmt_pct(analysis.target_irr)} IRR (exit multiple held): "
            f"{fmt_multiple(analysis.entry_multiple_for_target)}."
        )
    capacity = analysis.debt_capacity
    if capacity is not None:
        lines.append(
            f"- Debt capacity in the {capacity.case} case with interest cover of at least "
            f"{fmt_multiple(capacity.min_cover)} every year: "
            f"{fmt_multiple(capacity.max_leverage)} entry EBITDA "
            f"({fmt_number(capacity.max_debt)}), lowest cover "
            f"{fmt_multiple(capacity.binding_cover)}."
        )
    return lines


def render_markdown(analysis: ScenarioAnalysis, deal_name: str) -> str:
    parts = [
        f"# Scenario analysis: {deal_name}",
        "## Cases side by side",
        md_table(
            ["Case", "Exit EBITDA", "IRR", "MOIC", "Exit net leverage", "Lowest cover",
             "First breach"],
            [_case_row(case, covenants_set(analysis.covenants)) for case in analysis.cases],
        ),
    ]
    for case in analysis.cases:
        if case.shortfall is not None:
            parts.append(f"**{case.name}:** {case.shortfall}")
        elif covenants_set(analysis.covenants):
            parts.extend([f"## Covenant projection: {case.name}", _covenant_table(case)])
    parts.extend(["## Stress and solves", "\n".join(_solves(analysis)), f"---\n\n{DISCLAIMER}"])
    return "\n\n".join(parts) + "\n"


def render_summary(analysis: ScenarioAnalysis) -> str:
    lines = ["", "Scenarios: " + "; ".join(
        f"{case.name} " + (
            "funding shortfall" if case.result is None
            else f"IRR {fmt_pct(case.result.returns.irr)}, MOIC "
            f"{fmt_multiple(case.result.returns.moic)}"
            + ("" if case.first_breach_year is None
               else f", first covenant breach year {case.first_breach_year}")
        )
        for case in analysis.cases
    )]
    lines.extend(line[2:] for line in _solves(analysis))
    return "\n".join(lines)
