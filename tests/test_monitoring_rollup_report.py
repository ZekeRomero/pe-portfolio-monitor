import json
from datetime import date

import pytest

from conftest import make_data
from pe_monitor.errors import InputError
from pe_monitor.monitoring.models import Covenants, Portfolio
from pe_monitor.monitoring.pipeline import analyse_portfolio, resolve_as_of, run_monitoring
from pe_monitor.monitoring.report import render_markdown, render_summary
from pe_monitor.periods import Period
from pe_monitor.serialise import to_jsonable, write_reports


def _result():
    """Three companies ending Dec 2025: one clean, one in breach, one too new for LTM."""
    companies = (
        make_data(name="Clean", revenue=100.0, ebitda=20.0, ownership=0.5,
                  budget={"revenue": 100.0, "ebitda": 20.0}),
        make_data(name="Breach", revenue=200.0, ebitda=10.0, total_debt=1000.0, ownership=0.8,
                  budget={"revenue": 200.0, "ebitda": 10.0},
                  covenants=Covenants(max_net_leverage=5.0)),
        make_data(name="Newco", months=6, start="2025-07", revenue=50.0, ebitda=5.0,
                  budget={"revenue": 50.0, "ebitda": 5.0}),
    )
    return analyse_portfolio(Portfolio("Fund", "USD k", None, companies), Period(2026, 1))


def test_rollup_totals_and_ownership_weighting():
    rollup = _result().rollup
    # LTM revenue 1,200 and 2,400; LTM EBITDA 240 and 120. Newco has no LTM.
    assert rollup.total_ltm_revenue == 3600.0
    assert rollup.total_ltm_ebitda == 360.0
    assert rollup.weighted_ltm_revenue == pytest.approx(0.5 * 1200 + 0.8 * 2400)
    assert rollup.weighted_ltm_ebitda == pytest.approx(0.5 * 240 + 0.8 * 120)
    assert rollup.excluded_from_totals == ("Newco",)


def test_rollup_counts_flags_by_severity():
    # Breach: net debt 950 / LTM EBITDA 120 = 7.9x against 5.0x. Nothing else fires.
    assert _result().rollup.flag_counts == {"critical": 1, "warning": 0, "info": 0}


def test_ranking_puts_most_severe_first_then_alphabetical():
    ranking = _result().rollup.ranking
    assert [entry.name for entry in ranking] == ["Breach", "Clean", "Newco"]
    assert [entry.rank for entry in ranking] == [1, 2, 3]
    assert ranking[0].worst_severity.value == "critical"
    assert ranking[1].worst_severity is None


def test_one_critical_outranks_several_warnings():
    many_warnings = make_data(
        name="Aardvark", revenue=100.0, ebitda=[20.0] * 12 + [15.0] * 12,
        budget={"revenue": 100.0, "ebitda": 20.0},
    )  # budget miss and margin compression, and stale at the as-of below
    one_critical = make_data(name="Zebra", ebitda=-10.0, cash=30.0,
                             budget={"revenue": 100.0, "ebitda": -10.0})
    result = analyse_portfolio(
        Portfolio("Fund", "", None, (many_warnings, one_critical)), Period(2026, 6)
    )
    assert [entry.name for entry in result.rollup.ranking] == ["Zebra", "Aardvark"]
    assert result.rollup.ranking[1].flag_counts["warning"] == 3


def test_markdown_has_summary_then_a_section_per_company():
    markdown = render_markdown(_result())
    positions = [markdown.index(text) for text in (
        "## Portfolio summary", "## Clean", "## Breach", "## Newco")]
    assert positions == sorted(positions)
    assert "**CRITICAL** Covenant breached" in markdown
    assert "| **Total (100%)** |  |  |  | 3,600.0 | 360.0 |" in markdown
    assert "Excluded from totals (fewer than 12 months of data): Newco." in markdown
    assert "not investment advice" in markdown


def test_summary_lists_flags_under_ranked_companies():
    summary = render_summary(_result())
    assert "Flags: 1 critical, 0 warning, 0 info" in summary
    assert summary.index("1. Breach") < summary.index("[critical]") < summary.index("2. Clean")


def test_json_carries_the_same_data_at_full_precision(tmp_path):
    result = _result()
    markdown_path, json_path = write_reports(tmp_path / "out", "report", "# x\n", result)
    data = json.loads(json_path.read_text())
    assert markdown_path.read_text() == "# x\n"
    assert data["as_of"] == "2026-01"
    assert data["rollup"]["total_ltm_revenue"] == 3600.0
    breach = data["companies"][1]
    assert breach["company"]["entry_date"] == "2023-01-01"
    assert breach["metrics"]["net_leverage"] == 950 / 120  # unrounded
    assert breach["flags"][0]["severity"] == "critical"
    assert to_jsonable(result)["companies"][2]["metrics"]["revenue"]["ltm"] is None


def test_as_of_precedence(data_dir):
    today = date(2030, 5, 17)
    assert run_monitoring(data_dir, today=today).as_of == Period(2025, 1)  # from the file
    assert run_monitoring(data_dir, as_of=Period(2026, 3), today=today).as_of == Period(2026, 3)
    portfolio = Portfolio("Fund", "", None, ())
    assert resolve_as_of(None, portfolio, today) == Period(2030, 5)


def test_run_monitoring_end_to_end(data_dir):
    result = run_monitoring(data_dir)
    (item,) = result.companies
    # Net debt 450 / LTM EBITDA 240 = 1.875x. EBITDA 20 vs budget 25 all year.
    assert item.metrics.net_leverage == pytest.approx(1.875)
    assert [flag.code for flag in item.flags] == ["ebitda_below_budget"]
    assert "12 consecutive months" in item.flags[0].message


# --- as-of truncation -------------------------------------------------------


def _ramp_portfolio():
    """Nov 2024 to Oct 2026, revenue 1..24 and EBITDA ten times that."""
    months = list(range(1, 25))
    late = make_data(name="Late", start="2024-11", revenue=months,
                     ebitda=[10.0 * m for m in months],
                     budget={"revenue": months, "ebitda": [10.0 * m for m in months]})
    return Portfolio("Fund", "", None, (late,))


def test_as_of_truncates_actuals_and_budget():
    result = analyse_portfolio(_ramp_portfolio(), Period(2025, 12))
    (item,) = result.companies
    metrics = item.metrics
    # Dec 2025 is month 14: the ten later months must not reach any figure.
    assert metrics.period == Period(2025, 12)
    assert metrics.months_of_data == 14
    assert metrics.revenue.month == 14.0
    assert metrics.revenue.ltm == sum(range(3, 15))  # months 3..14 = 102
    assert metrics.ebitda.month_variance.budget == 140.0
    assert item.months_excluded == 10
    assert "stale_data" not in [flag.code for flag in item.flags]


def test_report_says_when_later_rows_were_excluded():
    result = analyse_portfolio(_ramp_portfolio(), Period(2025, 12))
    note = "Late (10 months, 2026-01 to 2026-10)"
    assert note in render_markdown(result)
    assert note in render_summary(result)
    untouched = analyse_portfolio(_ramp_portfolio(), Period(2026, 10))
    assert untouched.companies[0].months_excluded == 0
    assert "excluded" not in render_summary(untouched)


def test_company_with_no_data_by_the_as_of_month_is_left_out_and_named():
    early = make_data(name="Early", start="2024-01", months=12)
    portfolio = Portfolio("Fund", "", None, (early, *_ramp_portfolio().companies))
    result = analyse_portfolio(portfolio, Period(2024, 6))
    assert [item.company.name for item in result.companies] == ["Early"]
    assert result.not_yet_reporting == ("Late",)
    assert "No data on or before 2024-06: Late." in render_markdown(result)


def test_as_of_before_all_data_is_an_error():
    with pytest.raises(InputError, match="no company has data on or before 2020-01"):
        analyse_portfolio(_ramp_portfolio(), Period(2020, 1))
