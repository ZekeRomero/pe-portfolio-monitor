import pytest

from pe_monitor.lbo.irr import irr, npv


def test_npv_discounts_from_time_zero():
    assert npv(0.10, [-100.0, 110.0]) == pytest.approx(0.0)
    assert npv(0.0, [-100.0, 60.0, 60.0]) == pytest.approx(20.0)


def test_one_period():
    assert irr([-100.0, 110.0]) == pytest.approx(0.10, abs=1e-12)


def test_doubling_in_five_years_is_14_87_percent():
    result = irr([-100.0, 0.0, 0.0, 0.0, 0.0, 200.0])
    assert result == pytest.approx(2 ** (1 / 5) - 1, abs=1e-12)
    assert round(result * 100, 2) == 14.87


def test_interim_cash_flows_match_the_quadratic_solution():
    # -100 + 60/x + 60/x^2 = 0  =>  x = (60 + sqrt(60^2 + 4*100*60)) / 200
    expected = (60 + (3600 + 24000) ** 0.5) / 200 - 1
    assert irr([-100.0, 60.0, 60.0]) == pytest.approx(expected, abs=1e-12)


def test_negative_irr():
    assert irr([-100.0, 50.0]) == pytest.approx(-0.5, abs=1e-12)
    assert irr([-100.0, 0.0, 0.0, 25.0]) == pytest.approx(0.25 ** (1 / 3) - 1, abs=1e-12)


def test_zero_irr_when_money_is_returned_unchanged():
    assert irr([-100.0, 0.0, 100.0]) == pytest.approx(0.0, abs=1e-12)


def test_very_high_irr():
    assert irr([-1.0, 100.0]) == pytest.approx(99.0, rel=1e-12)


def test_npv_is_zero_at_the_solution():
    flows = [-250.0, 40.0, 55.0, -20.0, 90.0, 310.0]
    assert npv(irr(flows), flows) == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize(
    "flows",
    [[-100.0, -10.0], [100.0, 10.0], [0.0, 0.0], [-100.0], [], [-100.0, 0.0, 0.0]],
)
def test_no_solution_without_a_sign_change(flows):
    assert irr(flows) is None


def test_no_solution_outside_the_search_range():
    # Needs 1 + r = sqrt(1e9), about 3,162,178%: beyond the +100,000% cap.
    assert irr([-1.0, 0.0, 1e9]) is None


def test_multiple_roots_returns_the_one_nearest_zero():
    # -100 + 230/x - 132/x^2 has roots at x = 1.10 and x = 1.20.
    assert irr([-100.0, 230.0, -132.0]) == pytest.approx(0.10, abs=1e-9)


def test_long_series_does_not_overflow():
    flows = [-1000.0] + [80.0] * 59 + [1080.0]
    assert irr(flows) == pytest.approx(0.08, abs=1e-10)  # an 8% par bond
