"""Data structures for the monitoring inputs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from pe_monitor.periods import Period

#: Columns every actuals file must carry.
REQUIRED_ACTUAL_COLUMNS = ("revenue", "ebitda", "cash", "total_debt", "headcount")
#: A budget is only compared on the P&L lines, so only these are compulsory.
REQUIRED_BUDGET_COLUMNS = ("revenue", "ebitda")
#: Optional actuals column; compulsory once an interest-cover covenant is set.
INTEREST_COLUMN = "interest_expense"
#: Quarterly files (typically built from public filings, which rarely give a
#: quarterly headcount) may leave out ``headcount``.
REQUIRED_QUARTERLY_ACTUAL_COLUMNS = ("revenue", "ebitda", "cash", "total_debt")
#: Reporting frequencies and the number of months each row covers.
FREQUENCY_MONTHS = {"monthly": 1, "quarterly": 3}


@dataclass(frozen=True)
class Thresholds:
    """Flag thresholds. Fractions are decimals (0.10 means 10%).

    The defaults are deliberately conservative starting points: a 10% EBITDA
    miss sustained for a quarter, 15% covenant headroom, two points of margin
    lost, six months of cash and a two-month reporting lag are the levels at
    which a deal team would usually expect a conversation with management.
    """

    ebitda_miss_pct: float = 0.10
    ebitda_miss_months: int = 3
    covenant_headroom_pct: float = 0.15
    margin_compression_pts: float = 0.02
    min_cash_runway_months: float = 6.0
    stale_after_months: int = 2


@dataclass(frozen=True)
class Covenants:
    """Financial maintenance covenants; ``None`` means the test does not apply."""

    max_net_leverage: float | None = None
    min_interest_cover: float | None = None


@dataclass(frozen=True)
class Company:
    """Static description of one portfolio company from ``portfolio.yaml``."""

    id: str
    name: str
    sector: str
    entry_date: date
    ownership: float  # fraction of equity held by the fund, 0-1
    fiscal_year_start_month: int
    covenants: Covenants
    thresholds: Thresholds
    #: ``monthly`` or ``quarterly`` (see :data:`FREQUENCY_MONTHS`).
    frequency: str = "monthly"


@dataclass(frozen=True)
class Series:
    """Figures for one company: consecutive periods, one tuple per column.

    ``step`` is the number of months each row covers: 1 for monthly data, 3
    for quarterly data. A quarterly row is labelled with the last month of its
    quarter (``2025-03`` is the quarter January to March), so "twelve months
    earlier" is still ``period.shift(-12)`` and LTM is the last four rows.
    """

    periods: tuple[Period, ...]
    columns: dict[str, tuple[float, ...]]
    step: int = 1

    def has(self, column: str) -> bool:
        return column in self.columns

    def through(self, period: Period) -> Series | None:
        """The rows up to and including ``period``; ``None`` if there are none.

        Used to make a report point-in-time: nothing after the as-of month may
        reach any metric.
        """
        keep = sum(1 for own in self.periods if own <= period)
        if keep == 0:
            return None
        if keep == len(self.periods):
            return self
        return Series(
            self.periods[:keep],
            {name: values[:keep] for name, values in self.columns.items()},
            self.step,
        )

    def index_of(self, period: Period) -> int | None:
        """Row index of ``period``; relies on the periods being consecutive.

        ``None`` for a month that is not a row end (for quarterly data, any
        month that does not close one of the file's quarters).
        """
        offset = period.months_since(self.periods[0])
        index, remainder = divmod(offset, self.step)
        if remainder or not 0 <= index < len(self.periods):
            return None
        return index

    def value(self, column: str, period: Period) -> float | None:
        """Value for ``period``, or ``None`` when the period is outside the data."""
        index = self.index_of(period)
        return None if index is None else self.columns[column][index]

    def window(self, column: str, first: Period, last: Period) -> tuple[float, ...] | None:
        """Values from ``first`` to ``last`` inclusive, or ``None`` if not fully covered.

        Returning ``None`` for partial coverage stops a ten-month sum being
        reported as an LTM figure.
        """
        start, end = self.index_of(first), self.index_of(last)
        if start is None or end is None or start > end:
            return None
        return self.columns[column][start : end + 1]


@dataclass(frozen=True)
class CompanyData:
    """A company with its actuals and, when one was supplied, its budget."""

    company: Company
    actuals: Series
    budget: Series | None


@dataclass(frozen=True)
class Portfolio:
    """Everything loaded from a monitoring data directory."""

    fund: str
    unit: str
    as_of: Period | None
    companies: tuple[CompanyData, ...]
