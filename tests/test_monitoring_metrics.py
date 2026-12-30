"""Hand-calculated checks for each monitoring formula."""

import pytest

from conftest import make_data, make_series
from pe_monitor.monitoring.metrics import (
    BREACH,
    NOT_TESTED,
    PASS,
    cash_runway_months,
    check_max_net_leverage,
    check_min_interest_cover,
    compute_company_metrics,
    ltm_sum,
    net_debt,
    net_leverage,
    pct_change,
    ratio,
    trailing_miss_streak,
    variance,
    ytd_sum,
)
from pe_monitor.monitoring.models import Covenants
from pe_monitor.periods import Period

RAMP = make_series("2024-07", 24, x=list(range(1, 25)))


def test_variance_absolute_and_percent():
    result = variance(90.0, 100.0)
    assert result.absolute == -10.0
    assert result.pct == pytest.approx(-0.10)


def test_variance_against_negative_budget_keeps_sign():
    result = variance(-150.0, -100.0)
    assert result.absolute == -50.0
    assert result.pct == pytest.approx(-0.5)


def test_variance_pct_undefined_for_zero_budget():
    assert variance(5.0, 0.0).pct is None


def test_pct_change_and_undefined_cases():
    assert pct_change(110.0, 100.0) == pytest.approx(0.10)
    assert pct_change(-50.0, -100.0) == pytest.approx(0.5)
    assert pct_change(10.0, 0.0) is None
    assert pct_change(10.0, None) is None


def test_ratio_handles_missing_and_zero():
    assert ratio(20.0, 100.0) == pytest.approx(0.2)
    assert ratio(20.0, 0.0) is None
    assert ratio(None, 100.0) is None


def test_ltm_sum_spans_the_year_boundary():
    assert ltm_sum(RAMP, "x", Period(2026, 6)) == 222
    assert ltm_sum(RAMP, "x", Period(2025, 12)) == 150


def test_ltm_sum_needs_twelve_months():
    assert ltm_sum(RAMP, "x", Period(2025, 5)) is None
    assert ltm_sum(RAMP, "x", Period(2025, 6)) == 78


def test_ytd_sum_calendar_year():
    assert ytd_sum(RAMP, "x", Period(2026, 6), 1) == 129


def test_ytd_sum_fiscal_year_crossing_december():
    assert ytd_sum(RAMP, "x", Period(2026, 2), 4) == 165


def test_ytd_sum_none_when_year_start_precedes_data():
    assert ytd_sum(RAMP, "x", Period(2024, 9), 1) is None


def test_net_debt_and_net_leverage():
    assert net_debt(500.0, 80.0) == 420.0
    assert net_leverage(420.0, 120.0) == pytest.approx(3.5)


@pytest.mark.parametrize("ltm_ebitda", [None, 0.0, -10.0])
def test_net_leverage_undefined_without_positive_ebitda(ltm_ebitda):
    assert net_leverage(420.0, ltm_ebitda) is None


def test_leverage_covenant_pass_with_headroom():
    test = check_max_net_leverage(400.0, 100.0, 5.0)
    assert test.status == PASS
    assert test.actual == pytest.approx(4.0)
    assert test.headroom == pytest.approx(0.20)
    assert 400.0 / (100.0 * (1 - test.headroom)) == pytest.approx(5.0)


def test_leverage_covenant_exactly_on_limit_passes():
    test = check_max_net_leverage(500.0, 100.0, 5.0)
    assert test.status == PASS
    assert test.headroom == 0.0


def test_leverage_covenant_breach_has_negative_headroom():
    test = check_max_net_leverage(550.0, 100.0, 5.0)
    assert test.status == BREACH
    assert test.headroom == pytest.approx(-0.10)


def test_leverage_covenant_with_negative_ebitda():
    assert check_max_net_leverage(100.0, -5.0, 5.0).status == BREACH
    assert check_max_net_leverage(-20.0, -5.0, 5.0).status == PASS
    assert check_max_net_leverage(100.0, None, 5.0).status == NOT_TESTED


def test_interest_cover_pass_breach_and_headroom():
    test = check_min_interest_cover(100.0, 40.0, 2.0)
    assert test.status == PASS
    assert test.actual == pytest.approx(2.5)
    assert test.headroom == pytest.approx(0.20)
    assert check_min_interest_cover(70.0, 40.0, 2.0).status == BREACH


def test_interest_cover_edge_cases():
    assert check_min_interest_cover(100.0, 0.0, 2.0).status == PASS
    assert check_min_interest_cover(None, 40.0, 2.0).status == NOT_TESTED
    negative = check_min_interest_cover(-10.0, 40.0, 2.0)
    assert negative.status == BREACH and negative.headroom is None


def test_cash_runway_uses_average_burn():
    assert cash_runway_months(45.0, [-5.0, -10.0, -15.0]) == pytest.approx(4.5)


def test_cash_runway_not_applicable_when_profitable():
    assert cash_runway_months(45.0, [5.0, -2.0, 3.0]) is None
    assert cash_runway_months(45.0, []) is None


def test_cash_runway_zero_when_cash_is_gone():
    assert cash_runway_months(-3.0, [-10.0]) == 0.0


def test_miss_streak_counts_only_the_trailing_run():
    budgets = [100.0] * 6
    actuals = [80.0, 100.0, 100.0, 80.0, 85.0, 89.0]
    assert trailing_miss_streak(actuals, budgets, 0.10) == 3


def test_miss_streak_boundary_is_strict():
    assert trailing_miss_streak([90.0], [100.0], 0.10) == 0
    assert trailing_miss_streak([89.9], [100.0], 0.10) == 1


def test_company_metrics_end_to_end_with_growth_and_budget():
    data = make_data(
        revenue=[100.0] * 12 + [120.0] * 12,
        ebitda=[20.0] * 12 + [30.0] * 12,
        cash=100.0,
        total_debt=1000.0,
        headcount=[10.0] * 12 + [12.0] * 12,
        budget={"revenue": 125.0, "ebitda": 33.0},
        covenants=Covenants(max_net_leverage=3.0),
    )
    metrics = compute_company_metrics(data)

    assert metrics.period == Period(2025, 12)
    assert metrics.revenue.ltm == 1440.0
    assert metrics.revenue.ltm_prior_year == 1200.0
    assert metrics.revenue.ltm_growth == pytest.approx(0.20)
    assert metrics.revenue.yoy_growth == pytest.approx(0.20)
    assert metrics.revenue.month_variance.absolute == -5.0
    assert metrics.revenue.month_variance.pct == pytest.approx(-0.04)
    assert metrics.revenue.ytd == 1440.0
    assert metrics.revenue.ytd_variance.absolute == pytest.approx(-60.0)
    assert metrics.ebitda.ltm == 360.0
    assert metrics.ebitda.ytd_variance.pct == pytest.approx(-36 / 396)
    assert metrics.ebitda_margin_month == pytest.approx(0.25)
    assert metrics.ebitda_margin_ltm == pytest.approx(0.25)
    assert metrics.ebitda_margin_ltm_prior_year == pytest.approx(0.20)
    assert metrics.margin_change == pytest.approx(0.05)
    assert metrics.net_debt == 900.0
    assert metrics.net_leverage == pytest.approx(2.5)
    assert metrics.covenants[0].headroom == pytest.approx(1 - 2.5 / 3.0)
    assert metrics.headcount_yoy_growth == pytest.approx(0.20)
    assert metrics.cash_runway_months is None
    assert metrics.ebitda_miss_streak == 0


def test_company_metrics_with_short_history_and_no_budget():
    metrics = compute_company_metrics(make_data(months=6))
    assert metrics.revenue.ltm is None
    assert metrics.revenue.yoy_growth is None
    assert metrics.net_leverage is None
    assert metrics.margin_change is None
    assert metrics.revenue.month_variance is None
    assert metrics.ebitda_miss_streak is None
    assert metrics.revenue.ytd == 600.0


def test_interest_cover_covenant_uses_ltm_interest():
    data = make_data(
        months=12, ebitda=20.0, interest_expense=5.0, covenants=Covenants(min_interest_cover=3.0)
    )
    (test,) = compute_company_metrics(data).covenants
    assert test.actual == pytest.approx(240 / 60)
    assert test.status == PASS


def test_custom_kpis_carry_variance_and_yoy():
    data = make_data(
        budget={"revenue": 100.0, "ebitda": 20.0, "stores": 50.0},
        stores=[40.0] * 12 + [48.0] * 12,
    )
    (kpi,) = compute_company_metrics(data).custom_kpis
    assert kpi.name == "stores"
    assert kpi.actual == 48.0
    assert kpi.variance.pct == pytest.approx(-0.04)
    assert kpi.yoy_growth == pytest.approx(0.20)
