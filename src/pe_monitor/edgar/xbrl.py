"""Parse XBRL facts from the SEC ``companyfacts`` JSON into quarterly figures.

Shape of the input (abridged)::

    {"cik": 123, "entityName": "...",
     "facts": {"us-gaap": {"Revenues": {"units": {"USD": [
         {"start": "2023-10-01", "end": "2023-12-30", "val": 100000000,
          "accn": "0000000000-24-000001", "fy": 2024, "fp": "Q1",
          "form": "10-Q", "filed": "2024-02-01", "frame": "CY2023Q4"}, ...]}}}}}

Conventions, and why:

* **Periods are keyed by their dates, not by ``fy``/``fp``.** ``fy`` and
  ``fp`` describe the *filing* a fact came from, so the prior-year comparative
  in a 10-K carries the new year's ``fy``. The ``start``/``end`` dates are the
  only reliable description of the period a number measures.
* **The latest filing wins.** The same period is reported several times (the
  original 10-Q, the comparative column a year later, an amendment). Facts
  with the same dates are grouped; the one with the latest ``filed`` date is
  used, and an earlier different value is kept as ``restated_from``. The
  ``frame`` field is not relied on: the SEC assigns it to one fact per period,
  but which one is a service-side choice this code cannot test offline.
* **Quarters are taken directly when filed, otherwise derived from
  year-to-date figures.** Income statements in 10-Qs usually give the three
  months; cash-flow items (D&A) are usually year-to-date only, and Q4 is
  almost never filed on its own because the 10-K reports the full year. A
  quarter is therefore also ``YTD(start, end) - YTD(start, earlier end)``
  when both share a start date and the difference spans one quarter.
* **52/53-week years.** Many companies end periods on a weekday (e.g.
  2024-09-28) and some year ends spill into the next month (2023-01-01). A
  period is labelled with its calendar month unless it ends in the first
  week, in which case it belongs to the previous month.
* **Forms.** Only 10-K and 10-Q filings (and their amendments and
  transition reports) are used; 8-K earnings releases and registration
  statements are ignored because their figures are unaudited or repeated.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Any

from pe_monitor.periods import Period

ACCEPTED_FORMS = frozenset({"10-K", "10-Q", "10-K/A", "10-Q/A", "10-KT", "10-QT"})
#: A quarter is 91 days +/- a margin for 52/53-week calendars and the
#: occasional 14-week quarter; the same window the SEC's frames use.
QUARTER_DAYS = (80, 100)
#: A fiscal year is 365 days +/- 30 (the frames API uses the same tolerance).
YEAR_DAYS = (335, 395)
#: Period ends on or before this day of the month belong to the previous month.
SPILLOVER_DAY = 7


@dataclass(frozen=True)
class Fact:
    """One reported XBRL value. ``start`` is ``None`` for an instant (a balance)."""

    tag: str
    start: date | None
    end: date
    value: float
    accn: str
    form: str
    filed: date
    fy: int | None
    fp: str | None

    @property
    def days(self) -> int | None:
        """Length of a duration fact in days, inclusive of both ends."""
        return None if self.start is None else (self.end - self.start).days + 1


@dataclass(frozen=True)
class Sourced:
    """A number with the facts it came from, for the provenance file."""

    value: float
    method: str
    tags: tuple[str, ...]
    accns: tuple[str, ...]
    forms: tuple[str, ...]
    filed: tuple[str, ...]
    #: The earlier value of a fact that a later filing changed, if any.
    restated_from: float | None = None


def period_label(end: date) -> Period:
    """Month a period end belongs to (see the 52/53-week note in the module doc)."""
    month = Period(end.year, end.month)
    return month.shift(-1) if end.day <= SPILLOVER_DAY else month


def read_facts(
    company_facts: dict[str, Any], tag: str, taxonomy: str = "us-gaap", unit: str = "USD"
) -> list[Fact]:
    """Every fact for ``tag`` in ``unit`` from 10-K/10-Q filings; ``[]`` if the tag is absent."""
    try:
        entries = company_facts["facts"][taxonomy][tag]["units"][unit]
    except (KeyError, TypeError):
        return []
    facts = []
    for entry in entries:
        if entry.get("form") not in ACCEPTED_FORMS:
            continue
        facts.append(
            Fact(
                tag=tag,
                start=date.fromisoformat(entry["start"]) if entry.get("start") else None,
                end=date.fromisoformat(entry["end"]),
                value=float(entry["val"]),
                accn=str(entry["accn"]),
                form=str(entry["form"]),
                filed=date.fromisoformat(entry["filed"]),
                fy=entry.get("fy"),
                fp=entry.get("fp"),
            )
        )
    return facts


@dataclass(frozen=True)
class Latest:
    """The fact used for one set of dates, and the value it replaced if restated."""

    fact: Fact
    restated_from: float | None


def latest_by_period(facts: list[Fact]) -> dict[tuple[date | None, date], Latest]:
    """Collapse duplicates: for each (start, end) keep the most recently filed fact.

    Ties on ``filed`` are broken by accession number, which the SEC issues in
    sequence. ``restated_from`` is the most recent earlier value that differs
    from the one kept, so an unchanged comparative is not reported as a
    restatement.
    """
    groups: dict[tuple[date | None, date], list[Fact]] = defaultdict(list)
    for fact in facts:
        groups[(fact.start, fact.end)].append(fact)
    result = {}
    for key, group in groups.items():
        ordered = sorted(group, key=lambda f: (f.filed, f.accn))
        kept = ordered[-1]
        earlier = [f.value for f in ordered[:-1] if f.value != kept.value]
        result[key] = Latest(kept, earlier[-1] if earlier else None)
    return result


def _in(days: int | None, bounds: tuple[int, int]) -> bool:
    return days is not None and bounds[0] <= days <= bounds[1]


def _direct(latest: Latest) -> Sourced:
    fact = latest.fact
    return Sourced(
        value=fact.value,
        method="reported for the quarter",
        tags=(fact.tag,),
        accns=(fact.accn,),
        forms=(fact.form,),
        filed=(fact.filed.isoformat(),),
        restated_from=latest.restated_from,
    )


def _derived(longer: Latest, shorter: Latest) -> Sourced:
    long_fact, short_fact = longer.fact, shorter.fact
    return Sourced(
        value=long_fact.value - short_fact.value,
        method=(
            f"derived: {long_fact.start} to {long_fact.end} less "
            f"{short_fact.start} to {short_fact.end}"
        ),
        tags=(long_fact.tag,),
        accns=(long_fact.accn, short_fact.accn),
        forms=(long_fact.form, short_fact.form),
        filed=(long_fact.filed.isoformat(), short_fact.filed.isoformat()),
        restated_from=(
            _original(longer) - _original(shorter)
            if longer.restated_from is not None or shorter.restated_from is not None
            else None
        ),
    )


def _original(item: Latest) -> float:
    """The value before any restatement (the kept value if there was none)."""
    return item.fact.value if item.restated_from is None else item.restated_from


def quarterly_flows(facts: list[Fact]) -> dict[Period, Sourced]:
    """Quarterly values of a flow item (revenue, income, D&A, interest).

    A quarter reported directly is used as is. Otherwise, for any two facts
    with the same start date whose end dates are one quarter apart, the
    quarter is their difference: six months less three gives Q2, the full
    year less nine months gives Q4. Each quarter is labelled by the month of
    its end (see :func:`period_label`).
    """
    latest = {key: item for key, item in latest_by_period(facts).items() if key[0] is not None}
    result: dict[Period, Sourced] = {}
    for item in latest.values():
        if _in(item.fact.days, QUARTER_DAYS):
            result[period_label(item.fact.end)] = _direct(item)
    by_start: dict[date, list[Latest]] = defaultdict(list)
    for (start, _end), item in latest.items():
        by_start[start].append(item)  # type: ignore[index]
    for group in by_start.values():
        group.sort(key=lambda item: item.fact.end)
        for shorter, longer in zip(group, group[1:]):
            gap = (longer.fact.end - shorter.fact.end).days
            label = period_label(longer.fact.end)
            if label not in result and _in(gap, QUARTER_DAYS):
                result[label] = _derived(longer, shorter)
    direct = {label: item for label, item in result.items() if item.method.startswith("reported")}
    for item in latest.values():
        label = period_label(item.fact.end)
        if label not in result and _in(item.fact.days, YEAR_DAYS):
            fourth = _fourth_from_quarters(item, direct)
            if fourth is not None:
                result[label] = fourth
    return result


def _fourth_from_quarters(year: Latest, direct: dict[Period, Sourced]) -> Sourced | None:
    """Q4 = full year - the three quarters reported before it.

    Used when a company tags each of Q1-Q3 for three months but never a
    nine-month total. Only when those quarters are all present, so a missing
    quarter is never silently treated as zero.
    """
    label = period_label(year.fact.end)
    quarters = [direct.get(label.shift(-months)) for months in (9, 6, 3)]
    if any(q is None for q in quarters):
        return None
    found = [q for q in quarters if q is not None]
    fact = year.fact
    return Sourced(
        value=fact.value - math.fsum(q.value for q in found),
        method=f"derived: {fact.start} to {fact.end} less the three reported quarters",
        tags=(fact.tag,),
        accns=(fact.accn, *(a for q in found for a in q.accns)),
        forms=(fact.form, *(f for q in found for f in q.forms)),
        filed=(fact.filed.isoformat(), *(d for q in found for d in q.filed)),
    )


def instants(facts: list[Fact]) -> dict[Period, Sourced]:
    """Balance-sheet values (cash, debt) by the month of their date."""
    result = {}
    for (start, end), item in latest_by_period(facts).items():
        if start is None:
            source = _direct(item)
            result[period_label(end)] = Sourced(
                source.value, "reported balance", source.tags, source.accns,
                source.forms, source.filed, source.restated_from,
            )
    return result


def fiscal_year_end_month(facts: list[Fact]) -> int | None:
    """Calendar month in which the company's fiscal year ends, from its 10-K periods.

    Uses the most recent annual-length duration fact filed on a 10-K. ``None``
    when there is none (a company with no annual report yet).
    """
    annual = [
        f for f in facts if f.form.startswith("10-K") and _in(f.days, YEAR_DAYS)
    ]
    if not annual:
        return None
    return period_label(max(annual, key=lambda f: f.end).end).month
