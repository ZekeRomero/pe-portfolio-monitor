"""End-to-end monitoring run: load, compute, flag, roll up."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from pe_monitor.errors import InputError
from pe_monitor.monitoring.flags import evaluate_flags
from pe_monitor.monitoring.loader import load_portfolio
from pe_monitor.monitoring.metrics import compute_company_metrics
from pe_monitor.monitoring.models import CompanyData, Portfolio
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
    #: Names of companies whose first reported month is after ``as_of``; they
    #: have nothing to show at that date and are left out of ``companies``.
    not_yet_reporting: tuple[str, ...] = ()


def resolve_as_of(explicit: Period | None, portfolio: Portfolio, today: date) -> Period:
    """Pick the month the report is "as of".

    Order: the caller's value, then ``as_of`` in ``portfolio.yaml``, then the
    current month. Pinning it in the file makes a report reproducible; leaving
    it out makes the stale-data rule track the calendar. Whatever is chosen,
    data after that month is ignored (see :func:`analyse_portfolio`).
    """
    if explicit is not None:
        return explicit
    if portfolio.as_of is not None:
        return portfolio.as_of
    return Period(today.year, today.month)


def cut_at(data: CompanyData, as_of: Period) -> CompanyData | None:
    """``data`` without any row later than ``as_of``; ``None`` if nothing is left.

    Actuals and budget are both cut, so month, YTD and LTM figures, the budget
    comparison, covenants and every flag describe the position at ``as_of``
    using only what had been reported by then.
    """
    actuals = data.actuals.through(as_of)
    if actuals is None:
        return None
    budget = None if data.budget is None else data.budget.through(as_of)
    return CompanyData(data.company, actuals, budget)


def analyse_portfolio(portfolio: Portfolio, as_of: Period) -> MonitoringResult:
    """Compute metrics, flags and the roll-up for an already-loaded portfolio.

    The report is point-in-time: rows after ``as_of`` are dropped before any
    metric is computed, and each result records how many were dropped.
    A company that had not reported anything by ``as_of`` is left out and
    named in ``not_yet_reporting``; if that is every company the as-of month
    is treated as a mistake.
    """
    results, not_yet_reporting = [], []
    for data in portfolio.companies:
        cut = cut_at(data, as_of)
        if cut is None:
            not_yet_reporting.append(data.company.name)
            continue
        metrics = compute_company_metrics(cut)
        flags = evaluate_flags(metrics, data.company.thresholds, as_of)
        excluded = len(data.actuals.periods) - len(cut.actuals.periods)
        results.append(
            CompanyResult(
                data.company,
                metrics,
                flags,
                months_excluded=excluded,
                excluded_from=data.actuals.periods[-excluded] if excluded else None,
                excluded_to=data.actuals.periods[-1] if excluded else None,
            )
        )
    if portfolio.companies and not results:
        first = min(data.actuals.periods[0] for data in portfolio.companies)
        raise InputError(
            f"no company has data on or before {as_of} (the earliest month on file is {first})"
        )
    return MonitoringResult(
        fund=portfolio.fund,
        unit=portfolio.unit,
        as_of=as_of,
        companies=tuple(results),
        rollup=build_rollup(results),
        not_yet_reporting=tuple(not_yet_reporting),
    )


def run_monitoring(
    data_dir: Path, as_of: Period | None = None, today: date | None = None
) -> MonitoringResult:
    """Load ``data_dir`` and analyse it. Raises ``InputError`` on bad input."""
    portfolio = load_portfolio(Path(data_dir))
    return analyse_portfolio(portfolio, resolve_as_of(as_of, portfolio, today or date.today()))
