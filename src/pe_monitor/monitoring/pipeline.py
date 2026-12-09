"""End-to-end monitoring run: load, compute, flag, roll up."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from pe_monitor.monitoring.flags import evaluate_flags
from pe_monitor.monitoring.loader import load_portfolio
from pe_monitor.monitoring.metrics import compute_company_metrics
from pe_monitor.monitoring.models import Portfolio
from pe_monitor.monitoring.rollup import CompanyResult, Rollup, build_rollup
from pe_monitor.periods import Period


@dataclass(frozen=True)
class MonitoringResult:
    """Everything the reports are rendered from."""

    fund: str
    unit: str
    as_of: Period
    companies: tuple[CompanyResult, ...]
    rollup: Rollup


def resolve_as_of(explicit: Period | None, portfolio: Portfolio, today: date) -> Period:
    """Pick the month the report is "as of".

    Order: the caller's value, then ``as_of`` in ``portfolio.yaml``, then the
    current month. Pinning it in the file makes a report reproducible; leaving
    it out makes the stale-data rule track the calendar.
    """
    if explicit is not None:
        return explicit
    if portfolio.as_of is not None:
        return portfolio.as_of
    return Period(today.year, today.month)


def analyse_portfolio(portfolio: Portfolio, as_of: Period) -> MonitoringResult:
    """Compute metrics, flags and the roll-up for an already-loaded portfolio."""
    results = []
    for data in portfolio.companies:
        metrics = compute_company_metrics(data)
        flags = evaluate_flags(metrics, data.company.thresholds, as_of)
        results.append(CompanyResult(data.company, metrics, flags))
    return MonitoringResult(
        fund=portfolio.fund,
        unit=portfolio.unit,
        as_of=as_of,
        companies=tuple(results),
        rollup=build_rollup(results),
    )


def run_monitoring(
    data_dir: Path, as_of: Period | None = None, today: date | None = None
) -> MonitoringResult:
    """Load ``data_dir`` and analyse it. Raises ``InputError`` on bad input."""
    portfolio = load_portfolio(Path(data_dir))
    return analyse_portfolio(portfolio, resolve_as_of(as_of, portfolio, today or date.today()))
