"""Calendar-month arithmetic.

Monthly reporting needs "twelve months earlier" and "how many months apart"
far more often than it needs days, so a month is modelled directly instead of
borrowing ``datetime.date`` and pretending every period falls on the 1st.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from pe_monitor.errors import InputError

_PERIOD_RE = re.compile(r"^(\d{4})-(\d{2})$")


@dataclass(frozen=True, order=True)
class Period:
    """A calendar month. Ordering is chronological."""

    year: int
    month: int

    @classmethod
    def parse(cls, text: str) -> Period:
        """Parse ``YYYY-MM``. Anything else is rejected rather than guessed at,
        because ``03/04/2025`` style dates are ambiguous between locales."""
        match = _PERIOD_RE.match(text.strip())
        if not match:
            raise InputError(f"invalid period {text!r}: expected YYYY-MM")
        year, month = int(match.group(1)), int(match.group(2))
        if not 1 <= month <= 12:
            raise InputError(f"invalid period {text!r}: month must be 01-12")
        return cls(year, month)

    @property
    def ordinal(self) -> int:
        """Months since year 0; makes month differences a plain subtraction."""
        return self.year * 12 + (self.month - 1)

    def shift(self, months: int) -> Period:
        """The period ``months`` later (earlier when negative)."""
        year, month_index = divmod(self.ordinal + months, 12)
        return Period(year, month_index + 1)

    def months_since(self, earlier: Period) -> int:
        """Whole months from ``earlier`` to this period (negative if later)."""
        return self.ordinal - earlier.ordinal

    def __str__(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


def fiscal_year_start(period: Period, start_month: int) -> Period:
    """First month of the fiscal year containing ``period``.

    ``start_month`` is the calendar month in which the fiscal year opens
    (1 for a calendar-year company, 4 for an April-March year).
    """
    year = period.year if period.month >= start_month else period.year - 1
    return Period(year, start_month)
