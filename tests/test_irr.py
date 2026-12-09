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
    # -x^2 + 1e6 x + 1e9 = 0 has its positive root near x = 1,001,000, i.e. about
    # 100,099,900%: beyond the +100,000% cap of the numerical search.
    assert irr([-1.0, 1e6, 1e9]) is None


def test_multiple_roots_returns_the_one_nearest_zero():
    # -100 + 230/x - 132/x^2 has roots at x = 1.10 and x = 1.20.
    assert irr([-100.0, 230.0, -132.0]) == pytest.approx(0.10, abs=1e-9)


def test_long_series_does_not_overflow():
    flows = [-1000.0] + [80.0] * 59 + [1080.0]
    assert irr(flows) == pytest.approx(0.08, abs=1e-10)  # an 8% par bond


# --- rates close to -100% ---------------------------------------------------


def test_near_total_loss_is_solved_not_reported_as_missing():
    # Two flows have a closed form: (proceeds / invested) ** (1 / years) - 1.
    assert irr([-100.0, 0.5]) == pytest.approx(-0.995, abs=1e-12)
    assert irr([-100.0, 0.0, 0.0, 1e-7]) == pytest.approx(-0.999, abs=1e-12)  # (1e-9)^(1/3)


def test_near_total_loss_with_interim_flows():
    # -100 x^2 + 0.001 x + 0.001 = 0  =>  x = (0.001 + sqrt(0.001^2 + 0.4)) / 200 = 0.003167
    expected = (0.001 + (1e-6 + 0.4) ** 0.5) / 200 - 1
    assert expected < -0.99
    assert irr([-100.0, 0.001, 0.001]) == pytest.approx(expected, abs=1e-12)


def test_two_flows_use_the_closed_form_at_any_size():
    # sqrt(1e9) - 1: far beyond the grid, but exact without any search.
    assert irr([-1.0, 0.0, 1e9]) == pytest.approx(1e9**0.5 - 1, rel=1e-12)
    assert irr([0.0, -50.0, 0.0, 200.0]) == pytest.approx(1.0, abs=1e-12)  # 4x in two periods
    assert irr([100.0, -110.0]) == pytest.approx(0.10, abs=1e-12)  # a loan seen by the borrower


# --- tangent (double) roots -------------------------------------------------


def test_double_root_at_zero_is_found():
    # -1 + 2/x - 1/x^2 = -(x - 1)^2 / x^2: touches zero at x = 1 and never changes sign.
    assert irr([-1.0, 2.0, -1.0]) == pytest.approx(0.0, abs=1e-6)


def test_double_root_at_ten_percent_is_found():
    # -(x - 1.1)^2 / x^2.
    assert irr([-1.0, 2.2, -1.21]) == pytest.approx(0.10, abs=1e-6)


def test_near_miss_without_a_root_is_not_reported_as_one():
    # -(x - 1)^2 - 0.01 is negative everywhere: NPV comes close to zero but never reaches it.
    assert irr([-1.0, 2.0, -1.01]) is None


def test_two_roots_closer_together_than_the_grid_are_not_missed():
    # -(x - 1.100)(x - 1.102): NPV is positive only between the two roots, a gap
    # narrower than the scan's grid, so no sign change is seen. The minimum
    # search still lands on one of the pair.
    result = irr([-1.0, 2.202, -1.2122])
    assert 0.10 - 1e-6 <= result <= 0.102 + 1e-6
    assert npv(result, [-1.0, 2.202, -1.2122]) == pytest.approx(0.0, abs=1e-9)
