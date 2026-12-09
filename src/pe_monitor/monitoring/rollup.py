"""Portfolio roll-up: totals, ownership-weighted totals, flag counts, ranking."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from pe_monitor.monitoring.flags import SEVERITY_ORDER, Flag, Severity
from pe_monitor.monitoring.metrics import CompanyMetrics
from pe_monitor.monitoring.models import Company
from pe_monitor.periods import Period


@dataclass(frozen=True)
class CompanyResult:
    """A company with its computed metrics and the flags that fired.

    ``months_excluded`` counts the rows of actuals later than the as-of month
    that were left out, and ``excluded_from``/``excluded_to`` give their range.
    """

    company: Company
    metrics: CompanyMetrics
    flags: tuple[Flag, ...]
    months_excluded: int = 0
    excluded_from: Period | None = None
    excluded_to: Period | None = None


@dataclass(frozen=True)
class RankedCompany:
    """A company's position in the attention ranking."""

    rank: int
    company_id: str
    name: str
    worst_severity: Severity | None
    flag_counts: dict[str, int]


@dataclass(frozen=True)
class Rollup:
    """Portfolio-level aggregates.

    ``total_*`` adds each company's LTM figure at 100% (the scale of the
    businesses under management). ``weighted_*`` multiplies each by the fund's
    ownership first (the fund's look-through share). Companies with under
    twelve months of data have no LTM figure and are listed in
    ``excluded_from_totals`` instead of being counted as zero.

    Each company's LTM ends at its own latest month on or before the as-of
    month, so the totals can add twelve-month windows that end in different
    months. That is a simplification: the sum is not the portfolio's LTM for
    any single period end.
    """

    total_ltm_revenue: float
    total_ltm_ebitda: float
    weighted_ltm_revenue: float
    weighted_ltm_ebitda: float
    excluded_from_totals: tuple[str, ...]
    flag_counts: dict[str, int]
    ranking: tuple[RankedCompany, ...]


def count_by_severity(flags: Sequence[Flag]) -> dict[str, int]:
    """Number of flags at each severity, always including zero counts."""
    return {
        severity.value: sum(1 for flag in flags if flag.severity is severity)
        for severity in SEVERITY_ORDER
    }


def rank_companies(results: Sequence[CompanyResult]) -> tuple[RankedCompany, ...]:
    """Order companies by where attention is needed first.

    Sorted by number of critical flags, then warnings, then info, each
    descending, so one critical flag outranks any number of warnings. Ties
    are broken by name to keep the report stable between runs.
    """

    def sort_key(result: CompanyResult) -> tuple[int | str, ...]:
        counts = count_by_severity(result.flags)
        return (*(-counts[severity.value] for severity in SEVERITY_ORDER), result.company.name)

    ranked = []
    for position, result in enumerate(sorted(results, key=sort_key), start=1):
        worst = result.flags[0].severity if result.flags else None
        ranked.append(
            RankedCompany(
                rank=position,
                company_id=result.company.id,
                name=result.company.name,
                worst_severity=worst,
                flag_counts=count_by_severity(result.flags),
            )
        )
    return tuple(ranked)


def build_rollup(results: Sequence[CompanyResult]) -> Rollup:
    """Aggregate company results into the portfolio summary."""
    with_ltm = [
        result
        for result in results
        if result.metrics.revenue.ltm is not None and result.metrics.ebitda.ltm is not None
    ]
    revenue = [(r.metrics.revenue.ltm or 0.0, r.company.ownership) for r in with_ltm]
    ebitda = [(r.metrics.ebitda.ltm or 0.0, r.company.ownership) for r in with_ltm]
    all_flags = [flag for result in results for flag in result.flags]
    return Rollup(
        total_ltm_revenue=math.fsum(value for value, _ in revenue),
        total_ltm_ebitda=math.fsum(value for value, _ in ebitda),
        weighted_ltm_revenue=math.fsum(value * share for value, share in revenue),
        weighted_ltm_ebitda=math.fsum(value * share for value, share in ebitda),
        excluded_from_totals=tuple(r.company.name for r in results if r not in with_ltm),
        flag_counts=count_by_severity(all_flags),
        ranking=rank_companies(results),
    )
