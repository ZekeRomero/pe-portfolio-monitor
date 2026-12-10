"""Turn company facts into a quarterly actuals CSV, a portfolio stub and provenance.

NEVER RUN AGAINST THE LIVE SERVICE (see the package docstring).

Tag choice is made **per quarter**, in the priority order of
:data:`FLOW_TAGS` and :data:`BALANCE_TAGS`. Companies change tags over time
(revenue moved to ``RevenueFromContractWithCustomer...`` with the 2018
revenue standard), so a per-company choice would lose either the old or the
new quarters. The provenance file records the tag behind every number.

EBITDA here is operating income plus depreciation and amortisation, the
usual quick definition from public statements. It is *reported* EBITDA:
none of the add-backs a credit agreement allows. Where no D&A tag exists for
a quarter, EBITDA falls back to operating income alone and a warning says
so, because that understates EBITDA rather than inventing a figure.
"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pe_monitor.edgar.xbrl import (
    Fact,
    Sourced,
    fiscal_year_end_month,
    instants,
    quarterly_flows,
    read_facts,
)
from pe_monitor.errors import InputError
from pe_monitor.periods import Period

FLOW_TAGS: dict[str, tuple[str, ...]] = {
    "revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ),
    "operating_income": ("OperatingIncomeLoss",),
    "depreciation_amortisation": (
        "DepreciationDepletionAndAmortization",
        "DepreciationAndAmortization",
        "DepreciationAmortizationAndAccretionNet",
    ),
    "interest_expense": ("InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"),
}
BALANCE_TAGS: dict[str, tuple[str, ...]] = {
    "cash": (
        "CashAndCashEquivalentsAtCarryingValue",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    ),
    "total_debt": ("LongTermDebt",),
}
#: When no total-debt tag is filed, debt = non-current + current portion,
#: both at the same date (either current-portion tag).
DEBT_COMPONENTS = ("LongTermDebtNoncurrent", ("LongTermDebtCurrent", "DebtCurrent"))
REQUIRED = ("revenue", "operating_income", "cash", "total_debt")
CSV_COLUMNS = (
    "revenue", "ebitda", "cash", "total_debt", "interest_expense",
    "operating_income", "depreciation_amortisation",
)


@dataclass
class EdgarBuild:
    """Result of :func:`build_quarterly`: rows to write and their provenance."""

    company_id: str
    entity_name: str
    cik: int | None
    fiscal_year_start_month: int
    scale: float
    rows: list[dict[str, Any]]
    provenance: dict[str, dict[str, dict[str, Any]]]
    warnings: list[str] = field(default_factory=list)
    columns: tuple[str, ...] = CSV_COLUMNS


def _by_priority(tables: list[dict[Period, Sourced]]) -> dict[Period, Sourced]:
    """For each period, the value from the first table (highest-priority tag) that has one."""
    merged: dict[Period, Sourced] = {}
    for table in tables:
        for period, value in table.items():
            merged.setdefault(period, value)
    return merged


def _flow(company_facts: dict[str, Any], tags: tuple[str, ...]) -> dict[Period, Sourced]:
    return _by_priority([quarterly_flows(read_facts(company_facts, tag)) for tag in tags])


def _balance(company_facts: dict[str, Any], tags: tuple[str, ...]) -> dict[Period, Sourced]:
    return _by_priority([instants(read_facts(company_facts, tag)) for tag in tags])


def _sum_sources(first: Sourced, second: Sourced) -> Sourced:
    return Sourced(
        value=first.value + second.value,
        method="sum of non-current and current debt",
        tags=first.tags + second.tags,
        accns=first.accns + second.accns,
        forms=first.forms + second.forms,
        filed=first.filed + second.filed,
    )


def debt_series(company_facts: dict[str, Any]) -> dict[Period, Sourced]:
    """Total debt per quarter end: the total tag, else the sum of its two components."""
    total = _balance(company_facts, BALANCE_TAGS["total_debt"])
    noncurrent = _balance(company_facts, (DEBT_COMPONENTS[0],))
    current = _balance(company_facts, DEBT_COMPONENTS[1])
    for period in set(noncurrent) & set(current):
        total.setdefault(period, _sum_sources(noncurrent[period], current[period]))
    return total


def latest_contiguous(periods: list[Period], step: int = 3) -> list[Period]:
    """The longest run of periods ``step`` months apart that ends at the latest one.

    The monitoring loader refuses gaps, so a gap in the filings (a missing
    tag in one quarter) truncates the history rather than being filled.
    """
    ordered = sorted(periods)
    if not ordered:
        return []
    run = [ordered[-1]]
    for period in reversed(ordered[:-1]):
        if run[0].months_since(period) != step:
            break
        run.insert(0, period)
    return run


def _cell(source: Sourced, scale: float) -> dict[str, Any]:
    cell: dict[str, Any] = {
        "value": source.value / scale,
        "method": source.method,
        "tags": list(source.tags),
        "accession_numbers": list(source.accns),
        "forms": list(source.forms),
        "filed": list(source.filed),
    }
    if source.restated_from is not None:
        cell["restated_from"] = source.restated_from / scale
    return cell


def build_quarterly(
    company_facts: dict[str, Any], company_id: str, scale: float = 1e6
) -> EdgarBuild:
    """Quarterly actuals in units of ``scale`` (default: millions), with provenance.

    Raises :class:`InputError` when a required metric has no tag at all, or
    when no quarter has every required metric.
    """
    series = {name: _flow(company_facts, tags) for name, tags in FLOW_TAGS.items()}
    series["cash"] = _balance(company_facts, BALANCE_TAGS["cash"])
    series["total_debt"] = debt_series(company_facts)
    absent = [name for name in REQUIRED if not series[name]]
    if absent:
        raise InputError(
            f"company facts have no usable tag for: {', '.join(absent)} "
            f"(tags tried are listed in pe_monitor.edgar.build)"
        )
    complete = [p for p in series["revenue"] if all(p in series[name] for name in REQUIRED)]
    periods = latest_contiguous(complete)
    if not periods:
        raise InputError("no quarter has revenue, operating income, cash and debt together")

    warnings: list[str] = []
    dropped = sorted(set(complete) - set(periods))
    if dropped:
        warnings.append(
            f"quarters before a gap were left out: {', '.join(map(str, dropped))}"
        )
    has_interest = all(p in series["interest_expense"] for p in periods)
    if not has_interest:
        warnings.append("interest expense is missing for some quarters; column left out")
    has_da = all(p in series["depreciation_amortisation"] for p in periods)
    columns = tuple(
        name for name in CSV_COLUMNS
        if (name != "interest_expense" or has_interest)
        and (name != "depreciation_amortisation" or has_da)
    )

    rows, provenance = [], {}
    for period in periods:
        cells = {
            name: _cell(series[name][period], scale)
            for name in (*REQUIRED, "interest_expense", "depreciation_amortisation")
            if name in columns and period in series[name]
        }
        da = series["depreciation_amortisation"].get(period)
        ebitda = math.fsum([series["operating_income"][period].value, da.value if da else 0.0])
        cells["ebitda"] = {
            "value": ebitda / scale,
            "method": (
                "operating_income + depreciation_amortisation" if da
                else "operating_income only (no D&A tag for this quarter): understated"
            ),
        }
        if da is None:
            warnings.append(f"{period}: no D&A tag; EBITDA is operating income alone")
        provenance[str(period)] = cells
        rows.append({"period": str(period), **{c: cells[c]["value"] for c in columns}})

    year_end = fiscal_year_end_month(
        _all_facts(company_facts, tuple(t for tags in FLOW_TAGS.values() for t in tags))
    )
    if year_end is None:
        year_end = 12
        warnings.append("no 10-K annual period found; fiscal year assumed to end in December")
    cik = company_facts.get("cik")
    return EdgarBuild(
        company_id=company_id,
        entity_name=str(company_facts.get("entityName", company_id)),
        cik=int(cik) if cik is not None else None,
        fiscal_year_start_month=year_end % 12 + 1,
        scale=scale,
        rows=rows,
        provenance=provenance,
        warnings=warnings,
        columns=columns,
    )


def _all_facts(company_facts: dict[str, Any], tags: tuple[str, ...]) -> list[Fact]:
    return [fact for tag in tags for fact in read_facts(company_facts, tag)]


def _portfolio_stub(build: EdgarBuild) -> str:
    first = Period.parse(build.rows[0]["period"]).shift(-2)
    return (
        "# Generated by pe-monitor fetch-edgar from SEC EDGAR company facts.\n"
        "# A public company is not a fund holding: entry_date is the start of the\n"
        "# data and ownership_pct is a placeholder so the monitor can run.\n"
        f"fund: Public-company check ({build.entity_name})\n"
        f"unit: USD {'millions' if build.scale == 1e6 else f'x {build.scale:g}'}\n"
        f'as_of: "{build.rows[-1]["period"]}"\n'
        "companies:\n"
        f"  - id: {build.company_id}\n"
        f"    name: {json.dumps(build.entity_name)}\n"
        "    sector: Public company (SEC filings)\n"
        f"    entry_date: {first.year:04d}-{first.month:02d}-01\n"
        "    ownership_pct: 100\n"
        "    frequency: quarterly\n"
        f"    fiscal_year_start_month: {build.fiscal_year_start_month}\n"
    )


def write_build(build: EdgarBuild, out_dir: Path, source: str) -> list[Path]:
    """Write ``actuals/<id>.csv``, ``portfolio.yaml`` and ``provenance/<id>.json``.

    ``source`` names where the facts came from (a URL or a file name). The
    User-Agent is deliberately not a parameter: it must never reach a file.
    """
    actuals = out_dir / "actuals" / f"{build.company_id}.csv"
    provenance = out_dir / "provenance" / f"{build.company_id}.json"
    portfolio = out_dir / "portfolio.yaml"
    actuals.parent.mkdir(parents=True, exist_ok=True)
    provenance.parent.mkdir(parents=True, exist_ok=True)
    with actuals.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["period", *build.columns])
        writer.writeheader()
        for row in build.rows:
            writer.writerow(
                {k: (f"{v:.12g}" if isinstance(v, float) else v) for k, v in row.items()}
            )
    provenance.write_text(
        json.dumps(
            {
                "source": source,
                "entity_name": build.entity_name,
                "cik": build.cik,
                "unit_scale": build.scale,
                "fiscal_year_start_month": build.fiscal_year_start_month,
                "tested_against_live_service": False,
                "warnings": build.warnings,
                "periods": build.provenance,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    portfolio.write_text(_portfolio_stub(build), encoding="utf-8")
    return [actuals, portfolio, provenance]
