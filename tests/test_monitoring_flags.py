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
    assert flag_covenant(check_min_interest_cover(None, 40.0, 2.0), DEFAULTS) is None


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
