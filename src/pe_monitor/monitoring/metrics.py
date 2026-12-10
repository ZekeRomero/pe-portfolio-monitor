"""Monitoring metrics.

Small pure functions, one per formula, then :func:`compute_company_metrics`
which assembles them for a company's latest reported month. A metric that
cannot be computed (too little history, a zero denominator) is ``None``; it
is never replaced with zero, because a zero would read as a real figure.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

from pe_monitor.monitoring.models import (
    INTEREST_COLUMN,
    REQUIRED_ACTUAL_COLUMNS,
    CompanyData,
    Series,
)
from pe_monitor.periods import Period, fiscal_year_start

LTM_MONTHS = 12
#: Months over which the recent change in cash (or, with a short history,
#: recent EBITDA) is averaged to estimate the burn rate. One month is too
#: noisy (a single bad month would imply a crisis); three smooths it while
#: still reacting within a quarter.
RUNWAY_LOOKBACK_MONTHS = 3
#: Fewest months of history that are annualised for an indicative covenant
#: figure. One or two months x 12 or x 6 is noise, not an estimate.
MIN_MONTHS_TO_ANNUALISE = 3

PASS, BREACH, NOT_TESTED = "pass", "breach", "not_tested"
#: Burn measures, in the order they are tried (see :func:`estimate_cash_burn`).
CASH_CHANGE, LTM_EBITDA, RECENT_EBITDA = "cash_change", "ltm_ebitda", "recent_ebitda"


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
    #: Months of history on file; set when the test could not be run on LTM
    #: figures because there are fewer than twelve.
    months_used: int | None = None
    #: Indicative result from the available months scaled to a year (sum x
    #: 12 / months). Only set for an untested covenant with at least
    #: :data:`MIN_MONTHS_TO_ANNUALISE` months. It is **not** the covenant test:
    #: ``status`` stays ``not_tested``.
    annualised_actual: float | None = None
    annualised_headroom: float | None = None
    annualised_status: str | None = None


@dataclass(frozen=True)
class CashBurn:
    """The measure behind a cash-runway figure.

    ``basis`` says which measure was negative, ``months`` how many months it
    covers and ``monthly_burn`` the positive amount of cash it implies is
    consumed each month.
    """

    basis: str
    months: int
    monthly_burn: float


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
    #: ``None`` for a quarterly file without a headcount column.
    headcount: float | None
    headcount_yoy_growth: float | None
    covenants: tuple[CovenantTest, ...]
    cash_runway_months: float | None
    #: Which measure the runway rests on (``cash_change``, ``ltm_ebitda`` or
    #: ``recent_ebitda``), the months it covers and the monthly burn; all
    #: ``None`` when no measure shows a burn.
    cash_runway_basis: str | None
    cash_burn_months: int | None
    cash_burn_monthly: float | None
    #: Consecutive *months* covered by rows that missed budget (a quarterly
    #: miss counts as three), so one ``ebitda_miss_months`` threshold applies
    #: to monthly and quarterly companies alike.
    ebitda_miss_streak: int | None
    custom_kpis: tuple[CustomKpi, ...]
    #: Months each row covers: 1 (monthly) or 3 (quarterly).
    period_months: int = 1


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
    test covenants on. ``None`` unless all twelve months are present. For
    quarterly data the window is the last four quarters, which is how LTM is
    built from public filings.
    """
    values = series.window(column, period.shift(-(LTM_MONTHS - series.step)), period)
    return None if values is None else math.fsum(values)


def ytd_sum(series: Series, column: str, period: Period, fy_start_month: int) -> float | None:
    """Fiscal-year-to-date total ending at ``period``.

    ``None`` when the data starts after the fiscal year opened, since a
    partial sum would understate the year to date.
    """
    first_row = fiscal_year_start(period, fy_start_month).shift(series.step - 1)
    values = series.window(column, first_row, period)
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


def cash_runway_months(cash: float, monthly_flows: Sequence[float]) -> float | None:
    """Months of cash left if the average of ``monthly_flows`` continues.

    Runway = cash / average monthly outflow. ``monthly_flows`` are signed
    monthly figures (changes in cash, or EBITDA as a proxy); ``None`` when
    their average is not negative, i.e. there is no burn to divide by.
    """
    if not monthly_flows:
        return None
    average = math.fsum(monthly_flows) / len(monthly_flows)
    if average >= 0:
        return None
    return max(cash, 0.0) / -average


def estimate_cash_burn(
    cash: Sequence[float], ebitda: Sequence[float], ltm_ebitda: float | None, step: int = 1
) -> CashBurn | None:
    """Pick the burn measure for the runway figure, or ``None`` if nothing burns.

    Tried in this order; the first that shows a burn is used:

    1. **Actual change in cash.** If the cash balance fell over the last
       :data:`RUNWAY_LOOKBACK_MONTHS` months (fewer if the history is shorter),
       the average monthly fall is the burn. This is the only measure that
       includes capex, interest, tax and working capital. It also includes
       financing: a debt repayment counts as burn, and a drawdown or equity
       injection can hide one, which is why a flat or rising balance does not
       end the search.
    2. **LTM EBITDA**, when twelve months exist. If it is negative, the burn is
       one twelfth of the loss. If it is zero or positive there is no runway
       figure: a couple of bad recent months in a profitable year are not a
       burn rate.
    3. **Recent average EBITDA**, only when there are fewer than twelve months
       and so no LTM figure: the average of the last
       :data:`RUNWAY_LOOKBACK_MONTHS` months, if negative.

    EBITDA-based measures ignore capex, interest, tax and working capital, so
    the runway they give is usually too long.

    With quarterly rows (``step`` = 3) the look-back is one quarter and every
    burn is still expressed per month (quarterly figure / 3), so the runway is
    in months whatever the reporting frequency.
    """
    lookback_rows = max(RUNWAY_LOOKBACK_MONTHS // step, 1)
    window = min(lookback_rows, len(cash) - 1)
    if window >= 1:
        change = cash[-1] - cash[-1 - window]
        if change < 0:
            return CashBurn(CASH_CHANGE, window * step, -change / (window * step))
    if ltm_ebitda is not None:
        if ltm_ebitda < 0:
            return CashBurn(LTM_EBITDA, LTM_MONTHS, -ltm_ebitda / LTM_MONTHS)
        return None
    recent = ebitda[-lookback_rows:]
    if recent:
        average = math.fsum(recent) / (len(recent) * step)
        if average < 0:
            return CashBurn(RECENT_EBITDA, len(recent) * step, -average)
    return None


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


def annualised(values: Sequence[float], step: int = 1) -> float | None:
    """``values`` scaled to twelve months: ``sum x 12 / (len x step)``.

    ``None`` with fewer than :data:`MIN_MONTHS_TO_ANNUALISE` months. The result
    assumes the months on file are typical of the year, which a seasonal
    business or a company still ramping up will not satisfy; it is an
    indication, never a substitute for the LTM figure.
    """
    months = len(values) * step
    if months < MIN_MONTHS_TO_ANNUALISE:
        return None
    return math.fsum(values) * LTM_MONTHS / months


def _with_annualised(test: CovenantTest, months: int, indicative: CovenantTest | None) -> (
    CovenantTest
):
    """Attach the history length and, if one was computed, the indicative result."""
    if indicative is None:
        return replace(test, months_used=months)
    return replace(
        test,
        months_used=months,
        annualised_actual=indicative.actual,
        annualised_headroom=indicative.headroom,
        annualised_status=indicative.status,
    )


def _covenant_tests(data: CompanyData, period: Period, ltm_ebitda: float | None) -> tuple[
    CovenantTest, ...
]:
    """Run each covenant on LTM figures.

    With fewer than twelve months there is no LTM EBITDA and the status is
    ``not_tested``. So that this is not a blank, the same test is also run on
    annualised figures and stored in the ``annualised_*`` fields as an
    indication; it never changes ``status`` and never counts as a breach.
    """
    covenants, actuals = data.company.covenants, data.actuals
    months = len(actuals.periods) * actuals.step
    short_history = ltm_ebitda is None
    annual_ebitda = annualised(actuals.columns["ebitda"], actuals.step) if short_history else None
    tests = []
    if covenants.max_net_leverage is not None:
        debt = net_debt(actuals.columns["total_debt"][-1], actuals.columns["cash"][-1])
        test = check_max_net_leverage(debt, ltm_ebitda, covenants.max_net_leverage)
        if short_history:
            indicative = (
                None if annual_ebitda is None
                else check_max_net_leverage(debt, annual_ebitda, covenants.max_net_leverage)
            )
            test = _with_annualised(test, months, indicative)
        tests.append(test)
    if covenants.min_interest_cover is not None:
        ltm_interest = ltm_sum(actuals, INTEREST_COLUMN, period)
        test = check_min_interest_cover(ltm_ebitda, ltm_interest, covenants.min_interest_cover)
        if short_history:
            indicative = (
                None if annual_ebitda is None
                else check_min_interest_cover(
                    annual_ebitda, annualised(actuals.columns[INTEREST_COLUMN], actuals.step),
                    covenants.min_interest_cover,
                )
            )
            test = _with_annualised(test, months, indicative)
        tests.append(test)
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
    """Compute every metric for the last month in ``data``.

    The caller decides what "last" means: the pipeline cuts the series at the
    as-of month first, so this function never sees later rows.
    """
    actuals = data.actuals
    period = actuals.periods[-1]
    revenue = _line_metrics(data, "revenue", period)
    ebitda = _line_metrics(data, "ebitda", period)

    margin_ltm = ratio(ebitda.ltm, revenue.ltm)
    margin_prior = ratio(ebitda.ltm_prior_year, revenue.ltm_prior_year)
    cash = actuals.columns["cash"][-1]
    total_debt = actuals.columns["total_debt"][-1]
    debt = net_debt(total_debt, cash)
    headcount = actuals.columns["headcount"][-1] if actuals.has("headcount") else None
    burn = estimate_cash_burn(
        actuals.columns["cash"], actuals.columns["ebitda"], ebitda.ltm, actuals.step
    )

    miss_streak = None
    if data.budget is not None:
        budget_ebitda = [data.budget.value("ebitda", p) for p in actuals.periods]
        # The loader guarantees a budget row for every actual month.
        miss_streak = actuals.step * trailing_miss_streak(
            actuals.columns["ebitda"],
            [value for value in budget_ebitda if value is not None],
            data.company.thresholds.ebitda_miss_pct,
        )

    return CompanyMetrics(
        period=period,
        months_of_data=len(actuals.periods) * actuals.step,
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
        headcount_yoy_growth=(
            None if headcount is None
            else pct_change(headcount, actuals.value("headcount", period.shift(-LTM_MONTHS)))
        ),
        covenants=_covenant_tests(data, period, ebitda.ltm),
        cash_runway_months=None if burn is None else max(cash, 0.0) / burn.monthly_burn,
        cash_runway_basis=None if burn is None else burn.basis,
        cash_burn_months=None if burn is None else burn.months,
        cash_burn_monthly=None if burn is None else burn.monthly_burn,
        ebitda_miss_streak=miss_streak,
        custom_kpis=_custom_kpis(data, period),
        period_months=actuals.step,
    )
