"""Every validation error, plus the happy path."""

from datetime import date

import pytest

from conftest import PORTFOLIO_YAML, monthly_csv
from pe_monitor.errors import InputError
from pe_monitor.monitoring.loader import load_portfolio
from pe_monitor.periods import Period

ACTUAL_HEADER = "revenue,ebitda,cash,total_debt,headcount"


def _replace_in(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def test_loads_a_valid_folder(data_dir):
    portfolio = load_portfolio(data_dir)
    (item,) = portfolio.companies
    assert portfolio.fund == "Test Fund"
    assert portfolio.as_of == Period(2025, 1)
    assert item.company.name == "Alpha Ltd"
    assert item.company.ownership == pytest.approx(0.8)
    assert item.company.entry_date == date(2023, 1, 31)
    assert item.company.covenants.max_net_leverage == 5.0
    assert item.actuals.periods[0] == Period(2024, 1)
    assert item.actuals.columns["total_debt"][-1] == 500.0
    assert item.budget.columns["ebitda"][0] == 25.0


def test_rows_may_arrive_out_of_order(data_dir):
    path = data_dir / "actuals" / "alpha.csv"
    header, *rows = path.read_text().splitlines()
    path.write_text("\n".join([header, *reversed(rows)]) + "\n")
    assert load_portfolio(data_dir).companies[0].actuals.periods[0] == Period(2024, 1)


def test_missing_data_dir(tmp_path):
    with pytest.raises(InputError, match="data directory not found"):
        load_portfolio(tmp_path / "nope")


def test_missing_portfolio_yaml(data_dir):
    (data_dir / "portfolio.yaml").unlink()
    with pytest.raises(InputError, match="file not found"):
        load_portfolio(data_dir)


def test_missing_month(data_dir):
    _replace_in(data_dir / "actuals" / "alpha.csv", "2024-05,100,20,50,500,10\n", "")
    with pytest.raises(InputError, match=r"alpha\.csv: missing month\(s\): 2024-05"):
        load_portfolio(data_dir)


def test_duplicate_period(data_dir):
    with (data_dir / "actuals" / "alpha.csv").open("a") as handle:
        handle.write("2024-03,1,1,1,1,1\n")
    with pytest.raises(InputError, match="line 14: duplicate period 2024-03"):
        load_portfolio(data_dir)


@pytest.mark.parametrize("bad", ["abc", "", "nan", "inf"])
def test_non_numeric_value(data_dir, bad):
    _replace_in(data_dir / "actuals" / "alpha.csv", "2024-02,100,20,", f"2024-02,100,{bad},")
    with pytest.raises(InputError, match="line 3: non-numeric value .* in column 'ebitda'"):
        load_portfolio(data_dir)


def test_bad_period_format(data_dir):
    _replace_in(data_dir / "actuals" / "alpha.csv", "2024-02,", "Feb-24,")
    with pytest.raises(InputError, match="line 3: invalid period 'Feb-24'"):
        load_portfolio(data_dir)


def test_missing_required_column(data_dir):
    (data_dir / "actuals" / "alpha.csv").write_text(
        monthly_csv("2024-01", 12, "revenue,ebitda,cash", "100,20,50")
    )
    with pytest.raises(InputError, match=r"missing required column\(s\): total_debt, headcount"):
        load_portfolio(data_dir)


def test_empty_csv(data_dir):
    (data_dir / "actuals" / "alpha.csv").write_text(f"period,{ACTUAL_HEADER}\n")
    with pytest.raises(InputError, match="no data rows"):
        load_portfolio(data_dir)


def test_budget_actual_period_mismatch(data_dir):
    (data_dir / "budget" / "alpha.csv").write_text(
        monthly_csv("2024-01", 10, "revenue,ebitda", "110,25")
    )
    with pytest.raises(InputError, match="budget/actual period mismatch.*2024-11, 2024-12"):
        load_portfolio(data_dir)


def test_budget_may_run_ahead_of_actuals(data_dir):
    (data_dir / "budget" / "alpha.csv").write_text(
        monthly_csv("2024-01", 18, "revenue,ebitda", "110,25")
    )
    assert len(load_portfolio(data_dir).companies[0].budget.periods) == 18


def test_missing_budget_file_is_allowed(data_dir):
    (data_dir / "budget" / "alpha.csv").unlink()
    assert load_portfolio(data_dir).companies[0].budget is None


@pytest.mark.parametrize("folder", ["actuals", "budget"])
def test_unknown_company_file(data_dir, folder):
    (data_dir / folder / "ghost.csv").write_text("period,revenue,ebitda\n")
    with pytest.raises(InputError, match=f"unknown company in {folder}/: ghost"):
        load_portfolio(data_dir)


def test_company_without_actuals(data_dir):
    (data_dir / "actuals" / "alpha.csv").unlink()
    with pytest.raises(InputError, match="'alpha' is in portfolio.yaml but has no actuals"):
        load_portfolio(data_dir)


def test_duplicate_company_id(data_dir):
    entry = PORTFOLIO_YAML.split("companies:\n")[1]
    (data_dir / "portfolio.yaml").write_text(PORTFOLIO_YAML + entry)
    with pytest.raises(InputError, match="duplicate company id 'alpha'"):
        load_portfolio(data_dir)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("ownership_pct: 80", "ownership_pct: 180", "ownership_pct must be in"),
        ("ownership_pct: 80", "ownership_pct: lots", "must be a number"),
        ("    sector: Testing\n", "", "missing 'sector'"),
        ("entry_date: 2023-01-31", "entry_date: last spring", "entry_date must be YYYY-MM-DD"),
        ("max_net_leverage: 5.0", "max_leverage: 5.0", "unknown covenant"),
        ("max_net_leverage: 5.0", "max_net_leverage: -1", "must be positive"),
        ("sector: Testing", "sector: Testing\n    colour: blue", "unknown key"),
        (
            "sector: Testing",
            "sector: Testing\n    thresholds:\n      ebitda_mis_pct: 0.1",
            "unknown threshold",
        ),
        (
            "sector: Testing",
            "sector: Testing\n    thresholds:\n      ebitda_miss_months: 2.5",
            "whole number",
        ),
        ("companies:", "companies: []\nold:", "non-empty list"),
        ('as_of: "2025-01"', 'as_of: "January"', "invalid period"),
    ],
)
def test_portfolio_yaml_errors(data_dir, old, new, message):
    _replace_in(data_dir / "portfolio.yaml", old, new)
    with pytest.raises(InputError, match=message):
        load_portfolio(data_dir)


def test_invalid_yaml_syntax(data_dir):
    (data_dir / "portfolio.yaml").write_text("fund: [unclosed\n")
    with pytest.raises(InputError, match="invalid YAML"):
        load_portfolio(data_dir)


def test_interest_cover_covenant_requires_interest_column(data_dir):
    _replace_in(
        data_dir / "portfolio.yaml",
        "max_net_leverage: 5.0",
        "max_net_leverage: 5.0\n      min_interest_cover: 2.0",
    )
    with pytest.raises(InputError, match="'interest_expense' column"):
        load_portfolio(data_dir)


def test_thresholds_merge_defaults_then_company(data_dir):
    _replace_in(
        data_dir / "portfolio.yaml",
        "companies:",
        "defaults:\n  thresholds:\n    ebitda_miss_pct: 0.05\n    stale_after_months: 4\ncompanies:",
    )
    _replace_in(
        data_dir / "portfolio.yaml",
        "sector: Testing",
        "sector: Testing\n    thresholds:\n      stale_after_months: 1",
    )
    thresholds = load_portfolio(data_dir).companies[0].company.thresholds
    assert thresholds.ebitda_miss_pct == 0.05  # from defaults
    assert thresholds.stale_after_months == 1  # company override wins
    assert thresholds.covenant_headroom_pct == 0.15  # built-in default
