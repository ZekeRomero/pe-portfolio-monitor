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
from pe_monitor.monitoring.metrics import BREACH, PASS, CompanyMetrics, CovenantTest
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


def flag_ebitda_below_budget(metrics: CompanyMetrics, thresholds: Thresholds) -> Flag | None:
    """EBITDA short of budget by more than the threshold for N straight months."""
    streak = metrics.ebitda_miss_streak
    if streak is None or streak < thresholds.ebitda_miss_months:
        return None
    latest = metrics.ebitda.month_variance
    detail = ""
    if latest is not None:
        detail = (
            f" Latest month: {fmt_number(latest.actual)} against a budget of "
            f"{fmt_number(latest.budget)} ({fmt_pct(latest.pct, signed=True)})."
        )
    return Flag(
        "ebitda_below_budget",
        Severity.WARNING,
        f"EBITDA has been more than {fmt_pct(thresholds.ebitda_miss_pct, 0)} below budget "
        f"for {streak} consecutive months (threshold: {thresholds.ebitda_miss_months}).{detail}",
    )


def flag_covenant(test: CovenantTest, thresholds: Thresholds) -> Flag | None:
    """A breach is critical; thin headroom on a passing test is a warning."""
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


def flag_cash_runway(metrics: CompanyMetrics, thresholds: Thresholds) -> Flag | None:
    """Loss-making and fewer than N months of cash at the recent burn rate."""
    runway = metrics.cash_runway_months
    if runway is None or runway >= thresholds.min_cash_runway_months:
        return None
    return Flag(
        "cash_runway",
        Severity.CRITICAL,
        f"EBITDA is negative and cash of {fmt_number(metrics.cash)} covers about "
        f"{fmt_number(runway)} months at the recent burn rate "
        f"(threshold: {fmt_number(thresholds.min_cash_runway_months, 0)} months).",
    )


def flag_stale_data(latest: Period, as_of: Period, thresholds: Thresholds) -> Flag | None:
    """Latest reported month is further behind the as-of month than allowed.

    Every other metric describes ``latest``, so when it is old the rest of the
    company's section describes the past; the flag says so explicitly.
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
