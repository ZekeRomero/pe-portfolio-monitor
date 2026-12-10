"""Quarterly reporting: rows are quarter ends, LTM is four quarters, flags adapt."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from pe_monitor.errors import InputError
from pe_monitor.monitoring.flags import flag_ebitda_below_budget
from pe_monitor.monitoring.loader import load_portfolio, read_series
from pe_monitor.monitoring.metrics import (
    CASH_CHANGE,
    annualised,
    compute_company_metrics,
    estimate_cash_burn,
    ltm_sum,
    ytd_sum,
)
from pe_monitor.monitoring.models import (
    Company,
    CompanyData,
    Covenants,
    Series,
    Thresholds,
)
from pe_monitor.periods import Period


def quarterly(start: str, quarters: int, **columns: list[float]) -> Series:
    first = Period.parse(start)
    return Series(
        tuple(first.shift(3 * i) for i in range(quarters)),
        {name: tuple(values) for name, values in columns.items()},
        step=3,
    )


def company(**overrides: object) -> Company:
    base: dict[str, object] = {
        "id": "pubco",
        "name": "Pubco",
        "sector": "Test",
        "entry_date": date(2023, 1, 1),
        "ownership": 1.0,
        "fiscal_year_start_month": 1,
        "covenants": Covenants(),
        "thresholds": Thresholds(),
        "frequency": "quarterly",
    }
    base.update(overrides)
    return Company(**base)  # type: ignore[arg-type]


def test_series_index_only_matches_quarter_ends() -> None:
    series = quarterly("2024-03", 4, revenue=[1, 2, 3, 4])
    assert series.index_of(Period(2024, 9)) == 2
    assert series.index_of(Period(2024, 8)) is None
    assert series.value("revenue", Period(2024, 12)) == 4


def test_ltm_is_last_four_quarters() -> None:
    # 10 + 20 + 30 + 40 = 100; the quarter before (5) is outside the window.
    series = quarterly("2023-12", 5, ebitda=[5, 10, 20, 30, 40])
    assert ltm_sum(series, "ebitda", Period(2024, 12)) == pytest.approx(100.0)
    # Only three quarters end on or before 2024-09 after 2023-12: not an LTM.
    assert ltm_sum(series, "ebitda", Period(2024, 6)) is None


def test_ytd_on_quarters_respects_fiscal_year() -> None:
    # Fiscal year opens in July: FY quarters end 09, 12, 03, 06.
    series = quarterly("2024-09", 4, revenue=[10, 20, 30, 40])
    assert ytd_sum(series, "revenue", Period(2025, 3), fy_start_month=7) == pytest.approx(60.0)
    # Calendar year: 2025 YTD at 2025-03 is just Q1 = 30.
    assert ytd_sum(series, "revenue", Period(2025, 3), fy_start_month=1) == pytest.approx(30.0)


def test_annualised_counts_months_not_rows() -> None:
    # Two quarters = 6 months: (10 + 20) x 12 / 6 = 60.
    assert annualised([10.0, 20.0], step=3) == pytest.approx(60.0)
    assert annualised([10.0], step=3) == pytest.approx(40.0)


def test_cash_burn_per_month_from_quarters() -> None:
    # Cash 90 -> 60 over one quarter: burn 30 / 3 = 10 a month.
    burn = estimate_cash_burn([90.0, 60.0], [5.0, 5.0], None, step=3)
    assert burn is not None
    assert burn.basis == CASH_CHANGE
    assert burn.months == 3
    assert burn.monthly_burn == pytest.approx(10.0)


def test_quarterly_metrics_and_miss_flag() -> None:
    actuals = quarterly(
        "2024-03", 8,
        revenue=[100.0] * 8, ebitda=[20, 20, 20, 20, 20, 20, 15, 15],
        cash=[50.0] * 8, total_debt=[300.0] * 8,
    )
    budget = quarterly("2024-03", 8, revenue=[100.0] * 8, ebitda=[20.0] * 8)
    data = CompanyData(company(covenants=Covenants(max_net_leverage=4.0)), actuals, budget)
    metrics = compute_company_metrics(data)
    # LTM EBITDA = 20 + 20 + 15 + 15 = 70; net debt 250; leverage 250 / 70.
    assert metrics.ebitda.ltm == pytest.approx(70.0)
    assert metrics.net_leverage == pytest.approx(250 / 70)
    assert metrics.months_of_data == 24
    assert metrics.headcount is None
    # Two quarters 25% below budget = six months of misses.
    assert metrics.ebitda_miss_streak == 6
    assert metrics.period_months == 3
    flag = flag_ebitda_below_budget(metrics, Thresholds())
    assert flag is not None
    assert "2 consecutive quarters (6 months)" in flag.message
    # YoY growth compares with the same quarter a year earlier: 15 / 20 - 1.
    assert metrics.ebitda.yoy_growth == pytest.approx(-0.25)


PORTFOLIO = """\
fund: Q Fund
as_of: "2024-12"
companies:
  - id: pubco
    name: Pubco
    sector: Test
    entry_date: 2023-01-31
    ownership_pct: 100
    frequency: quarterly
"""


def _write(tmp_path: Path, rows: list[str], portfolio: str = PORTFOLIO) -> Path:
    (tmp_path / "actuals").mkdir(exist_ok=True)
    (tmp_path / "portfolio.yaml").write_text(portfolio)
    header = "period,revenue,ebitda,cash,total_debt"
    (tmp_path / "actuals" / "pubco.csv").write_text("\n".join([header, *rows]) + "\n")
    return tmp_path


def test_loader_reads_quarterly_without_headcount(tmp_path: Path) -> None:
    rows = [f"{p},100,20,50,300" for p in ("2024-03", "2024-06", "2024-09", "2024-12")]
    portfolio = load_portfolio(_write(tmp_path, rows))
    series = portfolio.companies[0].actuals
    assert series.step == 3
    assert len(series.periods) == 4


def test_loader_rejects_missing_quarter(tmp_path: Path) -> None:
    rows = [f"{p},100,20,50,300" for p in ("2024-03", "2024-09", "2024-12")]
    with pytest.raises(InputError, match=r"missing quarter\(s\): 2024-06"):
        load_portfolio(_write(tmp_path, rows))


def test_loader_rejects_off_grid_quarter(tmp_path: Path) -> None:
    rows = [f"{p},100,20,50,300" for p in ("2024-03", "2024-05")]
    with pytest.raises(InputError, match="not 3 months after"):
        load_portfolio(_write(tmp_path, rows))


def test_loader_rejects_quarter_not_ending_fiscal_quarter(tmp_path: Path) -> None:
    rows = ["2024-02,100,20,50,300"]
    with pytest.raises(InputError, match="does not end a fiscal quarter"):
        load_portfolio(_write(tmp_path, rows))


def test_loader_rejects_unknown_frequency(tmp_path: Path) -> None:
    rows = ["2024-03,100,20,50,300"]
    with pytest.raises(InputError, match="frequency must be one of"):
        load_portfolio(_write(tmp_path, rows, PORTFOLIO.replace("quarterly", "weekly")))


def test_monthly_read_series_default_step_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "m.csv"
    path.write_text("period,revenue\n2024-01,1\n2024-02,2\n")
    assert read_series(path, ("revenue",)).step == 1
