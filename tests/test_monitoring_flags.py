"""Each flag rule is shown firing and not firing."""

from dataclasses import replace

from conftest import make_data
from pe_monitor.monitoring.flags import (
    Severity,
    evaluate_flags,
    flag_cash_runway,
    flag_covenant,
    flag_ebitda_below_budget,
    flag_margin_compression,
    flag_no_budget,
    flag_stale_data,
)
from pe_monitor.monitoring.metrics import (
    check_max_net_leverage,
    check_min_interest_cover,
    compute_company_metrics,
)
from pe_monitor.monitoring.models import Covenants, Thresholds
from pe_monitor.periods import Period

DEFAULTS = Thresholds()


def _metrics_with_misses(missed_months: int):
    """EBITDA budget of 100; the last ``missed_months`` come in at 80."""
    ebitda = [100.0] * (24 - missed_months) + [80.0] * missed_months
    return compute_company_metrics(
        make_data(revenue=1000.0, ebitda=ebitda, budget={"revenue": 1000.0, "ebitda": 100.0})
    )


def test_ebitda_below_budget_fires_after_three_months():
    flag = flag_ebitda_below_budget(_metrics_with_misses(3), DEFAULTS)
    assert flag is not None
    assert flag.code == "ebitda_below_budget"
    assert flag.severity is Severity.WARNING
    assert "3 consecutive months" in flag.message
    assert "-20.0%" in flag.message


def test_ebitda_below_budget_quiet_for_two_months():
    assert flag_ebitda_below_budget(_metrics_with_misses(2), DEFAULTS) is None


def test_ebitda_below_budget_respects_configured_months():
    relaxed = replace(DEFAULTS, ebitda_miss_months=6)
    assert flag_ebitda_below_budget(_metrics_with_misses(5), relaxed) is None
    assert flag_ebitda_below_budget(_metrics_with_misses(6), relaxed) is not None


def test_ebitda_below_budget_not_evaluated_without_budget():
    assert flag_ebitda_below_budget(compute_company_metrics(make_data()), DEFAULTS) is None


def test_covenant_breach_is_critical():
    flag = flag_covenant(check_max_net_leverage(510.0, 100.0, 5.0), DEFAULTS)
    assert flag.code == "covenant_breach"
    assert flag.severity is Severity.CRITICAL
    assert "5.10x" in flag.message and "5.00x" in flag.message


def test_covenant_thin_headroom_is_a_warning():
    # 4.5x against 5.0x leaves 10% headroom, under the 15% default.
    flag = flag_covenant(check_max_net_leverage(450.0, 100.0, 5.0), DEFAULTS)
    assert flag.code == "covenant_headroom"
    assert flag.severity is Severity.WARNING
    assert "10.0%" in flag.message


def test_covenant_with_ample_headroom_is_quiet():
    assert flag_covenant(check_max_net_leverage(400.0, 100.0, 5.0), DEFAULTS) is None


def test_covenant_headroom_threshold_is_configurable():
    test = check_max_net_leverage(400.0, 100.0, 5.0)  # 20% headroom
    assert flag_covenant(test, replace(DEFAULTS, covenant_headroom_pct=0.25)) is not None


def test_interest_cover_breach_and_untested():
    assert flag_covenant(check_min_interest_cover(70.0, 40.0, 2.0), DEFAULTS).code == (
        "covenant_breach"
    )
    # An untestable covenant used to pass in silence; it now raises a warning.
    untested = flag_covenant(check_min_interest_cover(None, 40.0, 2.0), DEFAULTS)
    assert (untested.code, untested.severity) == ("covenant_not_tested", Severity.WARNING)


def test_breach_with_negative_ebitda_explains_itself():
    flag = flag_covenant(check_max_net_leverage(100.0, -5.0, 5.0), DEFAULTS)
    assert flag.severity is Severity.CRITICAL
    assert "not meaningful" in flag.message


def _metrics_with_margins(prior: float, current: float):
    return compute_company_metrics(
        make_data(revenue=100.0, ebitda=[100 * prior] * 12 + [100 * current] * 12)
    )


def test_margin_compression_fires_beyond_two_points():
    flag = flag_margin_compression(_metrics_with_margins(0.20, 0.17), DEFAULTS)
    assert flag.code == "margin_compression"
    assert "3.0 points" in flag.message
    assert "20.0%" in flag.message and "17.0%" in flag.message


def test_margin_compression_quiet_for_one_point_or_expansion():
    assert flag_margin_compression(_metrics_with_margins(0.20, 0.19), DEFAULTS) is None
    assert flag_margin_compression(_metrics_with_margins(0.20, 0.25), DEFAULTS) is None


def test_margin_compression_needs_two_years():
    metrics = compute_company_metrics(make_data(months=18))
    assert flag_margin_compression(metrics, DEFAULTS) is None


def test_cash_runway_fires_under_six_months():
    metrics = compute_company_metrics(make_data(ebitda=-10.0, cash=50.0))
    flag = flag_cash_runway(metrics, DEFAULTS)
    assert flag.code == "cash_runway"
    assert flag.severity is Severity.CRITICAL
    assert "5.0 months" in flag.message


def test_cash_runway_quiet_with_enough_cash_or_positive_ebitda():
    assert flag_cash_runway(compute_company_metrics(make_data(ebitda=-10.0, cash=100.0)),
                            DEFAULTS) is None
    assert flag_cash_runway(compute_company_metrics(make_data(ebitda=10.0, cash=1.0)),
                            DEFAULTS) is None


def test_stale_data_fires_beyond_allowed_lag():
    flag = flag_stale_data(Period(2025, 10), Period(2026, 1), DEFAULTS)
    assert flag.code == "stale_data"
    assert "3 months" in flag.message


def test_stale_data_quiet_within_allowed_lag():
    assert flag_stale_data(Period(2025, 11), Period(2026, 1), DEFAULTS) is None


def test_no_budget_is_informational():
    assert flag_no_budget(compute_company_metrics(make_data())).severity is Severity.INFO
    with_budget = make_data(budget={"revenue": 100.0, "ebitda": 20.0})
    assert flag_no_budget(compute_company_metrics(with_budget)) is None


def test_evaluate_flags_orders_most_severe_first():
    data = make_data(
        ebitda=[-10.0] * 24, cash=30.0, total_debt=100.0,
        covenants=Covenants(max_net_leverage=4.0),
    )
    flags = evaluate_flags(compute_company_metrics(data), DEFAULTS, Period(2026, 6))
    assert [flag.code for flag in flags] == [
        "covenant_breach", "cash_runway", "stale_data", "no_budget",
    ]
    assert [flag.severity for flag in flags] == [
        Severity.CRITICAL, Severity.CRITICAL, Severity.WARNING, Severity.INFO,
    ]


def test_healthy_company_raises_nothing():
    data = make_data(
        budget={"revenue": 100.0, "ebitda": 20.0}, covenants=Covenants(max_net_leverage=3.0)
    )
    # Net debt 150 / LTM EBITDA 240 = 0.63x against 3.0x.
    assert evaluate_flags(compute_company_metrics(data), DEFAULTS, Period(2026, 1)) == ()


# --- review fixes: covenants that cannot be tested --------------------------


def test_untested_covenant_raises_a_warning_with_an_annualised_figure():
    # Eight months of EBITDA at 20 = 160, annualised x 12/8 = 240. Net debt 290 - 50 = 240.
    data = make_data(months=8, total_debt=290.0, covenants=Covenants(max_net_leverage=4.0))
    metrics = compute_company_metrics(data)
    (test,) = metrics.covenants
    assert test.status == "not_tested" and test.actual is None
    assert test.months_used == 8
    assert test.annualised_actual == 1.0
    assert test.annualised_headroom == 0.75
    assert test.annualised_status == "pass"
    (flag,) = evaluate_flags(metrics, DEFAULTS, Period(2024, 8))[:1]
    assert flag.code == "covenant_not_tested"
    assert flag.severity is Severity.WARNING
    assert "8 months" in flag.message and "annualised" in flag.message
    assert "(x 12/8) it is 1.00x against a limit of 4.00x, which would pass" in flag.message


def test_annualised_figure_that_would_breach_says_so():
    data = make_data(months=8, total_debt=1250.0, covenants=Covenants(max_net_leverage=4.0))
    flag = flag_covenant(compute_company_metrics(data).covenants[0], DEFAULTS)
    # Net debt 1,200 / annualised EBITDA 240 = 5.0x against 4.0x.
    assert flag.code == "covenant_not_tested"
    assert "5.00x" in flag.message and "would breach" in flag.message


def test_too_little_history_to_annualise_still_warns():
    data = make_data(months=2, covenants=Covenants(max_net_leverage=4.0))
    test = compute_company_metrics(data).covenants[0]
    assert test.annualised_actual is None and test.annualised_status is None
    flag = flag_covenant(test, DEFAULTS)
    assert flag.code == "covenant_not_tested"
    assert "2 months" in flag.message


def test_annualised_interest_cover():
    # Six months: EBITDA 120 and interest 30, both x 2: cover 4.0x against 2.0x.
    data = make_data(months=6, interest_expense=5.0, covenants=Covenants(min_interest_cover=2.0))
    test = compute_company_metrics(data).covenants[0]
    assert test.status == "not_tested"
    assert test.annualised_actual == 4.0
    assert test.annualised_headroom == 0.5


# --- review fixes: cash runway ----------------------------------------------


def test_runway_quiet_when_only_the_recent_average_is_negative():
    # LTM EBITDA is 9 x 10 - 30 = 60 and the latest month is +30; cash is not falling.
    ebitda = [10.0] * 21 + [-30.0, -30.0, 30.0]
    metrics = compute_company_metrics(make_data(ebitda=ebitda, cash=50.0))
    assert metrics.ebitda.ltm == 60.0
    assert metrics.cash_runway_months is None
    assert flag_cash_runway(metrics, DEFAULTS) is None


def test_runway_fires_on_negative_ltm_despite_three_good_months():
    # LTM EBITDA is 9 x -100 + 3 = -897, i.e. 74.75 a month against cash of 50.
    ebitda = [-100.0] * 21 + [1.0, 1.0, 1.0]
    metrics = compute_company_metrics(make_data(ebitda=ebitda, cash=50.0))
    assert metrics.ebitda.ltm == -897.0
    assert metrics.cash_runway_basis == "ltm_ebitda"
    assert metrics.cash_runway_months == 50 / 74.75
    flag = flag_cash_runway(metrics, DEFAULTS)
    assert flag.severity is Severity.CRITICAL
    assert "LTM EBITDA is negative (-897.0" in flag.message
    assert "0.7 months" in flag.message


def test_runway_prefers_the_actual_fall_in_cash():
    # EBITDA says -10 a month, but cash fell 110 -> 50 over three months: 20 a month.
    cash = [200.0] * 20 + [110.0, 90.0, 70.0, 50.0]
    metrics = compute_company_metrics(make_data(ebitda=-10.0, cash=cash))
    assert metrics.cash_runway_basis == "cash_change"
    assert metrics.cash_burn_monthly == 20.0
    assert metrics.cash_runway_months == 2.5
    flag = flag_cash_runway(metrics, DEFAULTS)
    assert "Cash fell by an average of 20.0 a month over the last 3 months" in flag.message
    assert "EBITDA is negative" not in flag.message


def test_runway_on_falling_cash_even_when_ebitda_is_positive():
    # Profitable on paper, but capex and debt service are draining 15 a month.
    cash = [200.0] * 20 + [75.0, 60.0, 45.0, 30.0]
    metrics = compute_company_metrics(make_data(ebitda=10.0, cash=cash))
    assert metrics.cash_runway_months == 2.0
    assert "Cash fell" in flag_cash_runway(metrics, DEFAULTS).message


def test_runway_with_short_history_uses_recent_average_ebitda_and_says_so():
    metrics = compute_company_metrics(make_data(months=6, ebitda=-10.0, cash=40.0))
    assert metrics.cash_runway_basis == "recent_ebitda"
    assert metrics.cash_runway_months == 4.0
    message = flag_cash_runway(metrics, DEFAULTS).message
    assert "Average EBITDA over the last 3 months is negative (-10.0 a month)" in message


def test_annualised_loss_would_breach_without_a_ratio():
    data = make_data(months=6, ebitda=-5.0, covenants=Covenants(max_net_leverage=4.0))
    flag = flag_covenant(compute_company_metrics(data).covenants[0], DEFAULTS)
    assert "no ratio can be stated, and the test would breach" in flag.message
