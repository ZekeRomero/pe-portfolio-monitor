"""Monitoring metrics.

Small pure functions, one per formula, then :func:`compute_company_metrics`
which assembles them for a company's latest reported month. A metric that
cannot be computed (too little history, a zero denominator) is ``None``; it
is never replaced with zero, because a zero would read as a real figure.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from pe_monitor.monitoring.models import (
    INTEREST_COLUMN,
    REQUIRED_ACTUAL_COLUMNS,
    CompanyData,
    Series,
)
from pe_monitor.periods import Period, fiscal_year_start

LTM_MONTHS = 12
#: Months of EBITDA averaged to estimate the burn rate. One month is too noisy
#: (a single bad month would imply a crisis); three smooths it while still
#: reacting within a quarter.
RUNWAY_LOOKBACK_MONTHS = 3

PASS, BREACH, NOT_TESTED = "pass", "breach", "not_tested"


@dataclass(frozen=True)
class Variance:
    """Actual against a reference figure (budget)."""

    actual: float
    budget: float
    absolute: float
    pct: float | None


@dataclass(frozen=True)
class LineMetrics:
    """One P&L line (revenue or EBITDA) at the latest month."""

    month: float
    month_variance: Variance | None
    ytd: float | None
    ytd_variance: Variance | None
    yoy_growth: float | None
    ltm: float | None
    ltm_prior_year: float | None
    ltm_growth: float | None


@dataclass(frozen=True)
class CovenantTest:
    """Result of one covenant test.

    ``headroom`` is the fraction by which LTM EBITDA could fall, with debt and
    interest unchanged, before the covenant is breached. Using the same
    definition for both tests makes the numbers comparable across covenants.
    """

    name: str
    label: str
    limit: float
    actual: float | None
    headroom: float | None
    status: str


@dataclass(frozen=True)
class CustomKpi:
    """A company-specific KPI column carried through to the report."""

    name: str
    actual: float
    variance: Variance | None
    yoy_growth: float | None


@dataclass(frozen=True)
class CompanyMetrics:
    """All metrics for one company at its latest reported month."""

    period: Period
    months_of_data: int
    has_budget: bool
    revenue: LineMetrics
    ebitda: LineMetrics
    ebitda_margin_month: float | None
    ebitda_margin_ltm: float | None
    ebitda_margin_ltm_prior_year: float | None
    margin_change: float | None
    cash: float
    total_debt: float
    net_debt: float
    net_leverage: float | None
    headcount: float
    headcount_yoy_growth: float | None
    covenants: tuple[CovenantTest, ...]
    cash_runway_months: float | None
    ebitda_miss_streak: int | None
    custom_kpis: tuple[CustomKpi, ...]


def variance(actual: float, budget: float) -> Variance:
    """Variance to budget: ``actual - budget``, and that as a share of ``|budget|``.

    Dividing by the absolute budget keeps the sign meaningful when the budget
    itself is negative (a budgeted loss of 100 and an actual loss of 150 is
    -50%, not +50%). The percentage is undefined for a zero budget.
    """
    absolute = actual - budget
    return Variance(actual, budget, absolute, absolute / abs(budget) if budget != 0 else None)


def pct_change(current: float | None, prior: float | None) -> float | None:
    """Growth from ``prior`` to ``current`` relative to ``|prior|``.

    Undefined (``None``) when either figure is missing or the base is zero.
    """
    if current is None or prior is None or prior == 0:
        return None
    return (current - prior) / abs(prior)


def ratio(numerator: float | None, denominator: float | None) -> float | None:
    """``numerator / denominator``, or ``None`` if missing or dividing by zero."""
    if numerator is None or denominator is None or denominator == 0:
        return None
    return numerator / denominator


def ltm_sum(series: Series, column: str, period: Period) -> float | None:
    """Last-twelve-months total ending at ``period``.

    LTM removes seasonality and is the EBITDA definition credit agreements
    test covenants on. ``None`` unless all twelve months are present.
    """
    values = series.window(column, period.shift(-(LTM_MONTHS - 1)), period)
    return None if values is None else math.fsum(values)


def ytd_sum(series: Series, column: str, period: Period, fy_start_month: int) -> float | None:
    """Fiscal-year-to-date total ending at ``period``.

    ``None`` when the data starts after the fiscal year opened, since a
    partial sum would understate the year to date.
    """
    values = series.window(column, fiscal_year_start(period, fy_start_month), period)
    return None if values is None else math.fsum(values)


def net_debt(total_debt: float, cash: float) -> float:
    """Net debt = total debt - cash. Negative means a net cash position."""
    return total_debt - cash


def net_leverage(net_debt_value: float, ltm_ebitda: float | None) -> float | None:
    """Net leverage = net debt / LTM EBITDA.

    Not meaningful when LTM EBITDA is zero or negative (the ratio would flip
    sign and look like low leverage), so ``None`` is returned in that case.
    """
    if ltm_ebitda is None or ltm_ebitda <= 0:
        return None
    return net_debt_value / ltm_ebitda


def check_max_net_leverage(
    net_debt_value: float, ltm_ebitda: float | None, limit: float
) -> CovenantTest:
    """Test net debt / LTM EBITDA against a maximum.

    Breached when the ratio exceeds the limit (sitting exactly on it passes).
    Headroom = ``(limit - actual) / limit``: with net debt fixed, EBITDA can
    fall by that fraction before leverage reaches the limit. With no positive
    LTM EBITDA, any positive net debt counts as a breach because no multiple
    of a non-positive number covers it.
    """
    name, label = "max_net_leverage", "Net debt / LTM EBITDA (max)"
    if ltm_ebitda is None:
        return CovenantTest(name, label, limit, None, None, NOT_TESTED)
    if ltm_ebitda <= 0:
        status = BREACH if net_debt_value > 0 else PASS
        return CovenantTest(name, label, limit, None, None, status)
    actual = net_debt_value / ltm_ebitda
    status = BREACH if actual > limit else PASS
    return CovenantTest(name, label, limit, actual, (limit - actual) / limit, status)


def check_min_interest_cover(
    ltm_ebitda: float | None, ltm_interest: float | None, limit: float
) -> CovenantTest:
    """Test LTM EBITDA / LTM interest expense against a minimum.

    Breached when cover is below the limit. Headroom = ``(actual - limit) /
    actual``, again the fraction EBITDA can fall before breach. With no
    interest charge there is nothing to cover and the test passes.
    """
    name, label = "min_interest_cover", "LTM EBITDA / LTM interest (min)"
    if ltm_ebitda is None or ltm_interest is None:
        return CovenantTest(name, label, limit, None, None, NOT_TESTED)
    if ltm_interest <= 0:
        return CovenantTest(name, label, limit, None, None, PASS)
    actual = ltm_ebitda / ltm_interest
    status = BREACH if actual < limit else PASS
    headroom = (actual - limit) / actual if actual > 0 else None
    return CovenantTest(name, label, limit, actual, headroom, status)


def cash_runway_months(cash: float, recent_ebitda: Sequence[float]) -> float | None:
    """Months of cash left at the recent average EBITDA burn.

    Runway = cash / average monthly EBITDA loss. EBITDA is used as the burn
    proxy because it is the one cash-like figure every monthly pack has; it
    ignores capex, interest, tax and working capital, so true runway is
    usually shorter. ``None`` when average EBITDA is not negative.
    """
    if not recent_ebitda:
        return None
    average = math.fsum(recent_ebitda) / len(recent_ebitda)
    if average >= 0:
        return None
    return max(cash, 0.0) / -average


def trailing_miss_streak(
    actuals: Sequence[float], budgets: Sequence[float], miss_pct: float
) -> int:
    """Number of consecutive months, ending with the latest, that missed budget.

    A month counts as a miss when the shortfall ``budget - actual`` is larger
    than ``miss_pct`` of ``|budget|``. Counting only the unbroken run up to the
    latest month separates a persistent problem from one bad month last spring.
    """
    streak = 0
    for actual, budget in zip(reversed(actuals), reversed(budgets)):
        if budget - actual > miss_pct * abs(budget):
            streak += 1
        else:
            break
    return streak


def _line_metrics(data: CompanyData, column: str, period: Period) -> LineMetrics:
    actuals, budget = data.actuals, data.budget
    start_month = data.company.fiscal_year_start_month
    month = actuals.columns[column][-1]
    ytd = ytd_sum(actuals, column, period, start_month)

    month_variance = ytd_variance = None
    if budget is not None:
        budget_month = budget.value(column, period)
        if budget_month is not None:
            month_variance = variance(month, budget_month)
        budget_ytd = ytd_sum(budget, column, period, start_month)
        if ytd is not None and budget_ytd is not None:
            ytd_variance = variance(ytd, budget_ytd)

    ltm = ltm_sum(actuals, column, period)
    ltm_prior = ltm_sum(actuals, column, period.shift(-LTM_MONTHS))
    return LineMetrics(
        month=month,
        month_variance=month_variance,
        ytd=ytd,
        ytd_variance=ytd_variance,
        yoy_growth=pct_change(month, actuals.value(column, period.shift(-LTM_MONTHS))),
        ltm=ltm,
        ltm_prior_year=ltm_prior,
        ltm_growth=pct_change(ltm, ltm_prior),
    )


def _covenant_tests(data: CompanyData, period: Period, ltm_ebitda: float | None) -> tuple[
    CovenantTest, ...
]:
    covenants, actuals = data.company.covenants, data.actuals
    tests = []
    if covenants.max_net_leverage is not None:
        debt = net_debt(actuals.columns["total_debt"][-1], actuals.columns["cash"][-1])
        tests.append(check_max_net_leverage(debt, ltm_ebitda, covenants.max_net_leverage))
    if covenants.min_interest_cover is not None:
        ltm_interest = ltm_sum(actuals, INTEREST_COLUMN, period)
        tests.append(
            check_min_interest_cover(ltm_ebitda, ltm_interest, covenants.min_interest_cover)
        )
    return tuple(tests)


def _custom_kpis(data: CompanyData, period: Period) -> tuple[CustomKpi, ...]:
    standard = {*REQUIRED_ACTUAL_COLUMNS, INTEREST_COLUMN}
    kpis = []
    for name, values in data.actuals.columns.items():
        if name in standard:
            continue
        budget_value = (
            data.budget.value(name, period)
            if data.budget is not None and data.budget.has(name)
            else None
        )
        kpis.append(
            CustomKpi(
                name=name,
                actual=values[-1],
                variance=None if budget_value is None else variance(values[-1], budget_value),
                yoy_growth=pct_change(
                    values[-1], data.actuals.value(name, period.shift(-LTM_MONTHS))
                ),
            )
        )
    return tuple(kpis)


def compute_company_metrics(data: CompanyData) -> CompanyMetrics:
    """Compute every metric for the company's latest reported month."""
    actuals = data.actuals
    period = actuals.periods[-1]
    revenue = _line_metrics(data, "revenue", period)
    ebitda = _line_metrics(data, "ebitda", period)

    margin_ltm = ratio(ebitda.ltm, revenue.ltm)
    margin_prior = ratio(ebitda.ltm_prior_year, revenue.ltm_prior_year)
    cash = actuals.columns["cash"][-1]
    total_debt = actuals.columns["total_debt"][-1]
    debt = net_debt(total_debt, cash)
    headcount = actuals.columns["headcount"][-1]

    miss_streak = None
    if data.budget is not None:
        budget_ebitda = [data.budget.value("ebitda", p) for p in actuals.periods]
        # The loader guarantees a budget row for every actual month.
        miss_streak = trailing_miss_streak(
            actuals.columns["ebitda"],
            [value for value in budget_ebitda if value is not None],
            data.company.thresholds.ebitda_miss_pct,
        )

    return CompanyMetrics(
        period=period,
        months_of_data=len(actuals.periods),
        has_budget=data.budget is not None,
        revenue=revenue,
        ebitda=ebitda,
        ebitda_margin_month=ratio(ebitda.month, revenue.month),
        ebitda_margin_ltm=margin_ltm,
        ebitda_margin_ltm_prior_year=margin_prior,
        margin_change=(
            None if margin_ltm is None or margin_prior is None else margin_ltm - margin_prior
        ),
        cash=cash,
        total_debt=total_debt,
        net_debt=debt,
        net_leverage=net_leverage(debt, ebitda.ltm),
        headcount=headcount,
        headcount_yoy_growth=pct_change(
            headcount, actuals.value("headcount", period.shift(-LTM_MONTHS))
        ),
        covenants=_covenant_tests(data, period, ebitda.ltm),
        cash_runway_months=cash_runway_months(
            cash, actuals.columns["ebitda"][-RUNWAY_LOOKBACK_MONTHS:]
        ),
        ebitda_miss_streak=miss_streak,
        custom_kpis=_custom_kpis(data, period),
    )
