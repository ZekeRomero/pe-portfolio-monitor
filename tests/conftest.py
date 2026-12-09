"""Shared builders. Tests state only the numbers that matter to them."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path

import pytest

from pe_monitor.lbo.models import Deal, Tranche
from pe_monitor.monitoring.models import Company, CompanyData, Covenants, Series, Thresholds
from pe_monitor.periods import Period

Values = float | Sequence[float]


def _expand(values: Values, months: int) -> tuple[float, ...]:
    if isinstance(values, (int, float)):
        return (float(values),) * months
    assert len(values) == months, "series length must equal the number of months"
    return tuple(float(value) for value in values)


def make_series(start: str, months: int, **columns: Values) -> Series:
    first = Period.parse(start)
    return Series(
        tuple(first.shift(i) for i in range(months)),
        {name: _expand(values, months) for name, values in columns.items()},
    )


def make_data(
    months: int = 24,
    start: str = "2024-01",
    revenue: Values = 100.0,
    ebitda: Values = 20.0,
    cash: Values = 50.0,
    total_debt: Values = 200.0,
    headcount: Values = 10.0,
    budget: dict[str, Values] | None = None,
    covenants: Covenants = Covenants(),
    thresholds: Thresholds = Thresholds(),
    ownership: float = 1.0,
    fiscal_year_start_month: int = 1,
    name: str = "Testco",
    **extra: Values,
) -> CompanyData:
    """A company with flat (or supplied) monthly figures."""
    company = Company(
        id=name.lower(),
        name=name,
        sector="Test",
        entry_date=date(2023, 1, 1),
        ownership=ownership,
        fiscal_year_start_month=fiscal_year_start_month,
        covenants=covenants,
        thresholds=thresholds,
    )
    actuals = make_series(
        start, months, revenue=revenue, ebitda=ebitda, cash=cash, total_debt=total_debt,
        headcount=headcount, **extra,
    )
    budget_series = None if budget is None else make_series(start, months, **budget)
    return CompanyData(company, actuals, budget_series)


def make_deal(**overrides: object) -> Deal:
    """All-equity-style baseline: revenue 100, EBITDA 20, 10x in, 10x out, 5 years,
    no growth, no capex, no D&A, no tax, one zero-amount tranche."""
    years = int(overrides.get("holding_period", 5))  # type: ignore[call-overload]
    base: dict[str, object] = {
        "name": "Test deal",
        "ltm_revenue": 100.0,
        "ltm_ebitda": 20.0,
        "entry_multiple": 10.0,
        "tranches": (Tranche("Loan", 0.0, 0.0, 0.0, True, 1),),
        "revenue_growth": (0.0,) * years,
        "ebitda_margin": (0.2,) * years,
        "capex_pct": (0.0,) * years,
        "nwc_pct": (0.0,) * years,
        "da_pct": (0.0,) * years,
        "tax_rate": 0.0,
        "holding_period": years,
        "exit_multiple": 10.0,
    }
    base.update(overrides)
    return Deal(**base)  # type: ignore[arg-type]


PORTFOLIO_YAML = """\
fund: Test Fund
as_of: "2025-01"
companies:
  - id: alpha
    name: Alpha Ltd
    sector: Testing
    entry_date: 2023-01-31
    ownership_pct: 80
    covenants:
      max_net_leverage: 5.0
"""


def monthly_csv(start: str, months: int, header: str, row: str) -> str:
    """CSV text with the same value row repeated for consecutive months."""
    first = Period.parse(start)
    lines = [f"period,{header}"]
    lines.extend(f"{first.shift(i)},{row}" for i in range(months))
    return "\n".join(lines) + "\n"


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """A minimal valid monitoring folder: one company, 12 months, with a budget."""
    (tmp_path / "actuals").mkdir()
    (tmp_path / "budget").mkdir()
    (tmp_path / "portfolio.yaml").write_text(PORTFOLIO_YAML)
    (tmp_path / "actuals" / "alpha.csv").write_text(
        monthly_csv("2024-01", 12, "revenue,ebitda,cash,total_debt,headcount", "100,20,50,500,10")
    )
    (tmp_path / "budget" / "alpha.csv").write_text(
        monthly_csv("2024-01", 12, "revenue,ebitda", "110,25")
    )
    return tmp_path


DEAL_YAML = """\
name: Test deal
entry:
  ltm_revenue: 500
  ltm_ebitda: 100
  entry_multiple: 8
debt:
  - name: Senior
    amount: 300
    interest_rate: 0.10
    amortisation_pct: 0.10
    cash_sweep: true
    seniority: 1
  - name: Junior
    ebitda_multiple: 2.0
    interest_rate: 0.12
    seniority: 2
operations:
  revenue_growth: 0.0
  ebitda_margin: 0.2
  capex_pct_revenue: 0.0
  nwc_pct_revenue_change: 0.0
  da_pct_revenue: 0.0
  tax_rate: 0.0
exit:
  holding_period: 3
  exit_multiple: 8
"""


@pytest.fixture
def deal_file(tmp_path: Path) -> Path:
    path = tmp_path / "deal.yaml"
    path.write_text(DEAL_YAML)
    return path
