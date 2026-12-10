"""Read and validate a monitoring data directory.

Layout::

    <data_dir>/portfolio.yaml
    <data_dir>/actuals/<company id>.csv
    <data_dir>/budget/<company id>.csv     (optional per company)

Validation is strict and happens before any metric is computed: a silently
skipped month would shift every LTM and year-over-year figure, which is worse
than refusing to run.
"""

from __future__ import annotations

import csv
import math
from dataclasses import fields, replace
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from pe_monitor.errors import InputError
from pe_monitor.monitoring.models import (
    FREQUENCY_MONTHS,
    INTEREST_COLUMN,
    REQUIRED_ACTUAL_COLUMNS,
    REQUIRED_QUARTERLY_ACTUAL_COLUMNS,
    REQUIRED_BUDGET_COLUMNS,
    Company,
    CompanyData,
    Covenants,
    Portfolio,
    Series,
    Thresholds,
)
from pe_monitor.periods import Period

PORTFOLIO_FILE = "portfolio.yaml"
_COMPANY_KEYS = {
    "id",
    "name",
    "sector",
    "entry_date",
    "ownership_pct",
    "fiscal_year_start_month",
    "frequency",
    "covenants",
    "thresholds",
}
_INTEGER_THRESHOLDS = {"ebitda_miss_months", "stale_after_months"}


def load_portfolio(data_dir: Path) -> Portfolio:
    """Load ``portfolio.yaml`` and every company's CSV files, fully validated."""
    if not data_dir.is_dir():
        raise InputError(f"data directory not found: {data_dir}")
    config = _read_yaml(data_dir / PORTFOLIO_FILE)
    companies = _parse_companies(config)
    known_ids = {company.id for company in companies}

    actual_files = _csv_files(data_dir / "actuals", known_ids)
    budget_files = _csv_files(data_dir / "budget", known_ids)

    loaded = []
    for company in companies:
        if company.id not in actual_files:
            raise InputError(
                f"company {company.id!r} is in {PORTFOLIO_FILE} but has no "
                f"actuals file (expected actuals/{company.id}.csv)"
            )
        step = FREQUENCY_MONTHS[company.frequency]
        required = REQUIRED_ACTUAL_COLUMNS if step == 1 else REQUIRED_QUARTERLY_ACTUAL_COLUMNS
        actuals = read_series(actual_files[company.id], required, step)
        if step > 1:
            _check_quarters_align(actual_files[company.id].name, actuals, company)
        if company.covenants.min_interest_cover is not None and not actuals.has(INTEREST_COLUMN):
            raise InputError(
                f"{actual_files[company.id].name}: company {company.id!r} has a "
                f"min_interest_cover covenant, so the actuals need an "
                f"{INTEREST_COLUMN!r} column"
            )
        budget = None
        if company.id in budget_files:
            budget = read_series(budget_files[company.id], REQUIRED_BUDGET_COLUMNS, step)
            _check_budget_covers_actuals(company.id, actuals, budget)
        loaded.append(CompanyData(company, actuals, budget))

    as_of = config.get("as_of")
    return Portfolio(
        fund=str(config.get("fund", "Portfolio")),
        unit=str(config.get("unit", "")),
        as_of=None if as_of is None else Period.parse(str(as_of)),
        companies=tuple(loaded),
    )


def read_series(path: Path, required_columns: tuple[str, ...], step: int = 1) -> Series:
    """Read one CSV into a :class:`Series` with rows ``step`` months apart.

    Rows may arrive in any order; they are sorted, then checked for duplicate
    and missing periods. Every column other than ``period`` must be numeric.
    """
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        header = [name.strip() for name in (reader.fieldnames or [])]
        missing = [name for name in ("period", *required_columns) if name not in header]
        if missing:
            raise InputError(f"{path.name}: missing required column(s): {', '.join(missing)}")
        reader.fieldnames = header
        value_columns = [name for name in header if name != "period"]
        rows: dict[Period, list[float]] = {}
        for line_number, row in enumerate(reader, start=2):
            try:
                period = Period.parse(row["period"] or "")
            except InputError as exc:
                raise InputError(f"{path.name} line {line_number}: {exc}") from None
            if period in rows:
                raise InputError(f"{path.name} line {line_number}: duplicate period {period}")
            rows[period] = [
                _parse_number(row[name], path.name, line_number, name) for name in value_columns
            ]
    if not rows:
        raise InputError(f"{path.name}: no data rows")

    periods = sorted(rows)
    _check_no_missing_months(path.name, periods, step)
    columns = {
        name: tuple(rows[period][i] for period in periods) for i, name in enumerate(value_columns)
    }
    return Series(tuple(periods), columns, step)


def _parse_number(text: str | None, file_name: str, line_number: int, column: str) -> float:
    """Parse one CSV cell; blanks, text, NaN and infinities are all rejected."""
    try:
        value = float((text or "").replace(",", ""))
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise InputError(
            f"{file_name} line {line_number}: non-numeric value {text!r} in column {column!r}"
        )
    return value


def _check_no_missing_months(file_name: str, periods: list[Period], step: int = 1) -> None:
    """Rows must be exactly ``step`` months apart with none missing."""
    off_grid = [str(p) for p in periods if p.months_since(periods[0]) % step]
    if off_grid:
        raise InputError(
            f"{file_name}: period(s) {', '.join(off_grid)} are not {step} months after the "
            f"previous row; quarterly files label each quarter with its last month"
        )
    present = set(periods)
    span = periods[-1].months_since(periods[0])
    expected = (periods[0].shift(i) for i in range(0, span + 1, step))
    missing = [str(period) for period in expected if period not in present]
    if missing:
        noun = "month(s)" if step == 1 else "quarter(s)"
        raise InputError(f"{file_name}: missing {noun}: {', '.join(missing)}")


def _check_quarters_align(file_name: str, series: Series, company: Company) -> None:
    """Quarter ends must close a fiscal quarter, so a fiscal year is four whole rows.

    Without this a year-to-date sum would start part-way through a quarter.
    """
    first = series.periods[0]
    if (first.month - company.fiscal_year_start_month + 1) % 3:
        raise InputError(
            f"{file_name}: quarterly period {first} does not end a fiscal quarter for a "
            f"fiscal year starting in month {company.fiscal_year_start_month}"
        )


def _check_budget_covers_actuals(company_id: str, actuals: Series, budget: Series) -> None:
    """Every actual month needs a budget month.

    A budget may run ahead of actuals (a full-year budget in June is normal),
    but an actual month without a budget row would leave a hole in the
    year-to-date variance, so that is treated as a mismatch.
    """
    budget_periods = set(budget.periods)
    uncovered = [str(period) for period in actuals.periods if period not in budget_periods]
    if uncovered:
        raise InputError(
            f"budget/actual period mismatch for {company_id!r}: budget has no "
            f"row for {', '.join(uncovered)}"
        )


def _csv_files(folder: Path, known_ids: set[str]) -> dict[str, Path]:
    """Map company id to CSV path, rejecting files that match no company."""
    if not folder.is_dir():
        if folder.name == "actuals":
            raise InputError(f"actuals folder not found: {folder}")
        return {}
    files = {path.stem: path for path in sorted(folder.glob("*.csv"))}
    unknown = sorted(set(files) - known_ids)
    if unknown:
        raise InputError(
            f"unknown company in {folder.name}/: {', '.join(unknown)} "
            f"(not listed in {PORTFOLIO_FILE})"
        )
    return files


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise InputError(f"file not found: {path}")
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise InputError(f"{path.name}: invalid YAML: {exc}") from None
    if not isinstance(content, dict):
        raise InputError(f"{path.name}: expected a mapping at the top level")
    return content


def _parse_companies(config: dict[str, Any]) -> list[Company]:
    entries = config.get("companies")
    if not isinstance(entries, list) or not entries:
        raise InputError(f"{PORTFOLIO_FILE}: 'companies' must be a non-empty list")
    defaults = config.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise InputError(f"{PORTFOLIO_FILE}: 'defaults' must be a mapping")
    base_thresholds = _parse_thresholds(defaults.get("thresholds"), Thresholds(), "defaults")

    companies: list[Company] = []
    seen: set[str] = set()
    for entry in entries:
        company = _parse_company(entry, base_thresholds)
        if company.id in seen:
            raise InputError(f"{PORTFOLIO_FILE}: duplicate company id {company.id!r}")
        seen.add(company.id)
        companies.append(company)
    return companies


def _parse_company(entry: Any, base_thresholds: Thresholds) -> Company:
    if not isinstance(entry, dict) or "id" not in entry:
        raise InputError(f"{PORTFOLIO_FILE}: every company needs an 'id'")
    company_id = str(entry["id"])
    where = f"company {company_id!r}"
    unknown = sorted(set(entry) - _COMPANY_KEYS)
    if unknown:
        raise InputError(f"{PORTFOLIO_FILE}: {where}: unknown key(s): {', '.join(unknown)}")
    for key in ("name", "sector", "entry_date", "ownership_pct"):
        if key not in entry:
            raise InputError(f"{PORTFOLIO_FILE}: {where}: missing '{key}'")

    ownership_pct = _number(entry["ownership_pct"], f"{where}: ownership_pct")
    if not 0 < ownership_pct <= 100:
        raise InputError(f"{PORTFOLIO_FILE}: {where}: ownership_pct must be in (0, 100]")
    start_month = entry.get("fiscal_year_start_month", 1)
    if not isinstance(start_month, int) or not 1 <= start_month <= 12:
        raise InputError(f"{PORTFOLIO_FILE}: {where}: fiscal_year_start_month must be 1-12")

    frequency = entry.get("frequency", "monthly")
    if frequency not in FREQUENCY_MONTHS:
        raise InputError(
            f"{PORTFOLIO_FILE}: {where}: frequency must be one of "
            f"{', '.join(FREQUENCY_MONTHS)}, got {frequency!r}"
        )

    return Company(
        id=company_id,
        name=str(entry["name"]),
        sector=str(entry["sector"]),
        entry_date=_parse_date(entry["entry_date"], where),
        ownership=ownership_pct / 100,
        fiscal_year_start_month=start_month,
        covenants=_parse_covenants(entry.get("covenants"), where),
        thresholds=_parse_thresholds(entry.get("thresholds"), base_thresholds, where),
        frequency=frequency,
    )


def _parse_date(value: Any, where: str) -> date:
    """YAML already turns ``2023-06-30`` into a date; quoted strings are parsed here."""
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise InputError(
            f"{PORTFOLIO_FILE}: {where}: entry_date must be YYYY-MM-DD, got {value!r}"
        ) from None


def _parse_covenants(raw: Any, where: str) -> Covenants:
    if raw is None:
        return Covenants()
    if not isinstance(raw, dict):
        raise InputError(f"{PORTFOLIO_FILE}: {where}: covenants must be a mapping")
    allowed = {field.name for field in fields(Covenants)}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise InputError(f"{PORTFOLIO_FILE}: {where}: unknown covenant(s): {', '.join(unknown)}")
    values = {}
    for name, value in raw.items():
        limit = _number(value, f"{where}: covenant {name}")
        if limit <= 0:
            raise InputError(f"{PORTFOLIO_FILE}: {where}: covenant {name} must be positive")
        values[name] = limit
    return Covenants(**values)


def _parse_thresholds(raw: Any, base: Thresholds, where: str) -> Thresholds:
    """Overlay ``raw`` on ``base`` so a company only states what differs."""
    if raw is None:
        return base
    if not isinstance(raw, dict):
        raise InputError(f"{PORTFOLIO_FILE}: {where}: thresholds must be a mapping")
    allowed = {field.name for field in fields(Thresholds)}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise InputError(f"{PORTFOLIO_FILE}: {where}: unknown threshold(s): {', '.join(unknown)}")
    values: dict[str, float | int] = {}
    for name, value in raw.items():
        number = _number(value, f"{where}: threshold {name}")
        if number < 0:
            raise InputError(f"{PORTFOLIO_FILE}: {where}: threshold {name} must not be negative")
        if name in _INTEGER_THRESHOLDS:
            if number != int(number) or number < 1:
                raise InputError(
                    f"{PORTFOLIO_FILE}: {where}: threshold {name} must be a whole number >= 1"
                )
            values[name] = int(number)
        else:
            values[name] = number
    return replace(base, **values)


def _number(value: Any, where: str) -> float:
    # bool is a subclass of int; "ownership_pct: true" should not pass as 1.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise InputError(f"{PORTFOLIO_FILE}: {where} must be a number, got {value!r}")
    return float(value)
