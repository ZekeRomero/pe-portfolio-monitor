"""Flag rules: turn metrics into a short list of things worth a look.

Each rule is a function that returns a :class:`Flag` (or nothing), so a rule
can be tested, reasoned about and tuned on its own. Messages are written for
a reader who has not seen the numbers: they state what happened, the figure
and the threshold it was judged against.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from pe_monitor.formatting import fmt_multiple, fmt_number, fmt_pct
from pe_monitor.monitoring.metrics import (
    BREACH,
    CASH_CHANGE,
    LTM_EBITDA,
    LTM_MONTHS,
    MIN_MONTHS_TO_ANNUALISE,
    NOT_TESTED,
    PASS,
    CompanyMetrics,
    CovenantTest,
)
from pe_monitor.monitoring.models import Thresholds
from pe_monitor.periods import Period


class Severity(str, Enum):
    """How urgently a flag needs attention."""

    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


#: Most to least severe; used for ordering flags and ranking companies.
SEVERITY_ORDER = (Severity.CRITICAL, Severity.WARNING, Severity.INFO)


@dataclass(frozen=True)
class Flag:
    """One finding: a stable code, a severity and a plain-English reason."""

    code: str
    severity: Severity
    message: str


def _streak_text(months: int, period_months: int) -> str:
    """``"4 consecutive months"``, or for quarterly data ``"2 consecutive quarters (6 months)"``."""
    if period_months == 1:
        return f"{months} consecutive months"
    rows = months // period_months
    noun = "quarter" if rows == 1 else "quarters"
    return f"{rows} consecutive {noun} ({months} months)"


def flag_ebitda_below_budget(metrics: CompanyMetrics, thresholds: Thresholds) -> Flag | None:
    """EBITDA short of budget by more than the threshold for N straight months."""
    streak = metrics.ebitda_miss_streak
    if streak is None or streak < thresholds.ebitda_miss_months:
        return None
    latest = metrics.ebitda.month_variance
    detail = ""
    if latest is not None:
        detail = (
            f" Latest {'month' if metrics.period_months == 1 else 'quarter'}: "
            f"{fmt_number(latest.actual)} against a budget of "
            f"{fmt_number(latest.budget)} ({fmt_pct(latest.pct, signed=True)})."
        )
    return Flag(
        "ebitda_below_budget",
        Severity.WARNING,
        f"EBITDA has been more than {fmt_pct(thresholds.ebitda_miss_pct, 0)} below budget "
        f"for {_streak_text(streak, metrics.period_months)} "
        f"(threshold: {thresholds.ebitda_miss_months} months).{detail}",
    )


def _flag_covenant_not_tested(test: CovenantTest) -> Flag:
    """A covenant that exists but could not be tested must not pass in silence.

    The message gives the reason and, when there is enough history, what the
    ratio would be on annualised figures, labelled as indicative. The severity
    stays at warning even if the annualised figure is over the limit, because
    an annualised number is not the covenant's own definition; the wording
    says "would breach" so that the reader can decide.
    """
    months = test.months_used
    have = "the history on file is shorter" if months is None else (
        f"only {months} months are on file"
    )
    message = (
        f"Covenant not tested: {test.label} needs {LTM_MONTHS} months of data and {have}."
    )
    if test.annualised_status is not None and months is not None:
        verdict = "would breach" if test.annualised_status == BREACH else "would pass"
        if test.annualised_actual is None:
            # Leverage on non-positive EBITDA, or cover with no interest charge.
            result = f"no ratio can be stated, and the test {verdict}"
        else:
            result = (
                f"it is {fmt_multiple(test.annualised_actual)} against a limit of "
                f"{fmt_multiple(test.limit)}, which {verdict}"
            )
        message += (
            f" Indicative only: annualised from those {months} months (x 12/{months}) "
            f"{result}. Annualising ignores seasonality and is not the covenant's own "
            f"LTM definition."
        )
    elif months is not None:
        message += (
            f" That is too few to annualise (minimum {MIN_MONTHS_TO_ANNUALISE}), so no "
            f"indicative figure is given."
        )
    return Flag("covenant_not_tested", Severity.WARNING, message)


def flag_covenant(test: CovenantTest, thresholds: Thresholds) -> Flag | None:
    """A breach is critical; thin headroom or an untestable covenant is a warning."""
    if test.status == NOT_TESTED:
        return _flag_covenant_not_tested(test)
    actual = "not meaningful (LTM EBITDA is not positive)" if test.actual is None else (
        fmt_multiple(test.actual)
    )
    if test.status == BREACH:
        return Flag(
            "covenant_breach",
            Severity.CRITICAL,
            f"Covenant breached: {test.label} is {actual} against a limit of "
            f"{fmt_multiple(test.limit)}.",
        )
    if (
        test.status == PASS
        and test.headroom is not None
        and test.headroom < thresholds.covenant_headroom_pct
    ):
        return Flag(
            "covenant_headroom",
            Severity.WARNING,
            f"Covenant headroom is thin: {test.label} is {actual} against a limit of "
            f"{fmt_multiple(test.limit)}. LTM EBITDA can fall {fmt_pct(test.headroom)} "
            f"before a breach (threshold: {fmt_pct(thresholds.covenant_headroom_pct, 0)}).",
        )
    return None


def flag_margin_compression(metrics: CompanyMetrics, thresholds: Thresholds) -> Flag | None:
    """LTM EBITDA margin down on the prior-year LTM by more than the threshold.

    LTM against LTM (rather than month against month) so that seasonality and
    one-off months do not trigger it. Needs 24 months of history.
    """
    change = metrics.margin_change
    if change is None or -change <= thresholds.margin_compression_pts:
        return None
    return Flag(
        "margin_compression",
        Severity.WARNING,
        f"LTM EBITDA margin has fallen {fmt_number(-change * 100)} points year over year, "
        f"from {fmt_pct(metrics.ebitda_margin_ltm_prior_year)} to "
        f"{fmt_pct(metrics.ebitda_margin_ltm)} "
        f"(threshold: {fmt_number(thresholds.margin_compression_pts * 100)} points).",
    )


def describe_burn(metrics: CompanyMetrics) -> str:
    """Sentence naming exactly which measure shows a burn, with its figure."""
    burn, months = metrics.cash_burn_monthly, metrics.cash_burn_months
    if burn is None or months is None:
        return ""
    if metrics.cash_runway_basis == CASH_CHANGE:
        plural = "month" if months == 1 else f"{months} months"
        return f"Cash fell by an average of {fmt_number(burn)} a month over the last {plural}"
    if metrics.cash_runway_basis == LTM_EBITDA:
        return (
            f"LTM EBITDA is negative ({fmt_number(metrics.ebitda.ltm)}, an average of "
            f"{fmt_number(-burn)} a month) although cash did not fall over the last quarter"
        )
    return (
        f"Average EBITDA over the last {months} months is negative ({fmt_number(-burn)} a "
        f"month); with under 12 months of data there is no LTM figure"
    )


def flag_cash_runway(metrics: CompanyMetrics, thresholds: Thresholds) -> Flag | None:
    """Fewer than N months of cash at the burn rate of the measure that applies.

    The measure is chosen by :func:`pe_monitor.monitoring.metrics.estimate_cash_burn`
    and named in the message, so the reader knows whether the runway rests on
    an observed fall in cash or on EBITDA standing in for it.
    """
    runway = metrics.cash_runway_months
    if runway is None or runway >= thresholds.min_cash_runway_months:
        return None
    caveat = (
        ""
        if metrics.cash_runway_basis == CASH_CHANGE
        else " EBITDA ignores capex, interest, tax and working capital, so the true "
        "runway is probably shorter."
    )
    return Flag(
        "cash_runway",
        Severity.CRITICAL,
        f"{describe_burn(metrics)}; cash of {fmt_number(metrics.cash)} covers about "
        f"{fmt_number(runway)} months at that rate "
        f"(threshold: {fmt_number(thresholds.min_cash_runway_months, 0)} months).{caveat}",
    )


def flag_stale_data(latest: Period, as_of: Period, thresholds: Thresholds) -> Flag | None:
    """Latest reported month is further behind the as-of month than allowed.

    ``latest`` is the last month on or before the as-of month (later rows are
    cut off before metrics are computed). Every other metric describes
    ``latest``, so when it is old the rest of the company's section describes
    the past; the flag says so explicitly.
    """
    lag = as_of.months_since(latest)
    if lag <= thresholds.stale_after_months:
        return None
    return Flag(
        "stale_data",
        Severity.WARNING,
        f"Data is stale: the latest reported month is {latest}, {lag} months before "
        f"the as-of month {as_of} (allowed lag: {thresholds.stale_after_months} months). "
        f"All figures for this company describe {latest}.",
    )


def flag_no_budget(metrics: CompanyMetrics) -> Flag | None:
    """No budget file, so variance metrics and the budget-miss rule are off."""
    if metrics.has_budget:
        return None
    return Flag(
        "no_budget",
        Severity.INFO,
        "No budget on file: variance to budget is not available and the "
        "EBITDA-below-budget rule was not evaluated.",
    )


def evaluate_flags(metrics: CompanyMetrics, thresholds: Thresholds, as_of: Period) -> tuple[
    Flag, ...
]:
    """Run every rule and return the flags that fired, most severe first."""
    candidates = [
        *(flag_covenant(test, thresholds) for test in metrics.covenants),
        flag_cash_runway(metrics, thresholds),
        flag_ebitda_below_budget(metrics, thresholds),
        flag_margin_compression(metrics, thresholds),
        flag_stale_data(metrics.period, as_of, thresholds),
        flag_no_budget(metrics),
    ]
    fired = [flag for flag in candidates if flag is not None]
    # sorted() is stable, so rules keep their listed order within a severity.
    return tuple(sorted(fired, key=lambda flag: SEVERITY_ORDER.index(flag.severity)))
