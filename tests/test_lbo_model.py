"""LBO mechanics checked against figures worked out by hand."""

from dataclasses import replace

import pytest

from conftest import make_deal
from pe_monitor.errors import FundingShortfall, InputError
from pe_monitor.lbo.engine import (
    allocate_sweep,
    build_sources_and_uses,
    income_tax,
    mandatory_amortisation,
    project,
)
from pe_monitor.lbo.model import run_lbo
from pe_monitor.lbo.models import Revolver, SensitivitySpec, Tranche, validate_deal
from pe_monitor.lbo.sensitivity import axis


def two_tranche_deal(**overrides):
    """EBITDA 100 flat on revenue 500, bought and sold at 8x, 3 years.
    Senior 300 at 10% with 10% amortisation; Junior 200 at 12%; both swept.
    No tax, capex, D&A, NWC or fees, so free cash flow = 100 - interest."""
    settings = {
        "ltm_revenue": 500.0,
        "ltm_ebitda": 100.0,
        "entry_multiple": 8.0,
        "exit_multiple": 8.0,
        "holding_period": 3,
        "tranches": (
            Tranche("Junior", 200.0, 0.12, 0.0, True, 2),
            Tranche("Senior", 300.0, 0.10, 0.10, True, 1),
        ),
    }
    settings.update(overrides)
    return make_deal(**settings)


# --- sources and uses -------------------------------------------------------


def test_sources_and_uses_balance_with_equity_as_plug():
    deal = two_tranche_deal(transaction_fee_pct=0.02, financing_fee_pct=0.03, minimum_cash=10.0)
    funding = build_sources_and_uses(deal)
    # Uses: 800 price + 16 transaction fees + 15 financing fees + 10 cash = 841.
    assert funding.uses == {
        "Purchase enterprise value": 800.0,
        "Transaction fees": 16.0,
        "Financing fees": 15.0,
        "Cash to balance sheet": 10.0,
    }
    assert funding.total_uses == pytest.approx(841.0)
    assert funding.sponsor_equity == pytest.approx(341.0)
    assert funding.total_sources == pytest.approx(funding.total_uses, abs=1e-9)
    assert list(funding.sources) == ["Senior", "Junior", "Sponsor equity"]


def test_debt_exceeding_uses_is_rejected():
    deal = two_tranche_deal(entry_multiple=4.0)  # price 400 against debt of 500
    with pytest.raises(InputError, match="sponsor equity would be"):
        run_lbo(deal)


# --- building blocks --------------------------------------------------------


def test_income_tax_is_zero_on_a_loss():
    assert income_tax(100.0, 0.25) == 25.0
    assert income_tax(-40.0, 0.25) == 0.0


def test_mandatory_amortisation_is_capped_at_the_balance():
    assert mandatory_amortisation(300.0, 300.0, 0.10) == 30.0
    assert mandatory_amortisation(300.0, 12.0, 0.10) == 12.0
    assert mandatory_amortisation(300.0, 0.0, 0.10) == 0.0


def test_sweep_fills_senior_before_junior():
    assert allocate_sweep([50.0, 200.0], 71.0) == [50.0, 21.0]
    assert allocate_sweep([50.0, 200.0], 30.0) == [30.0, 0.0]


def test_sweep_never_repays_more_than_is_owed_or_available():
    assert allocate_sweep([50.0, 20.0], 500.0) == [50.0, 20.0]
    assert allocate_sweep([50.0, 20.0], -5.0) == [0.0, 0.0]
    assert allocate_sweep([0.0, 20.0], 10.0) == [0.0, 10.0]  # first takes no sweep


# --- debt schedule ----------------------------------------------------------


def test_debt_schedule_by_hand():
    years = project(two_tranche_deal())
    senior = [year.tranches[0] for year in years]
    junior = [year.tranches[1] for year in years]

    # Year 1: interest 30 + 24 = 54, FCF 46, mandatory 30, sweep 16.
    assert years[0].interest == pytest.approx(54.0)
    assert years[0].free_cash_flow == pytest.approx(46.0)
    assert (senior[0].mandatory, senior[0].sweep) == pytest.approx((30.0, 16.0))
    assert senior[0].closing == pytest.approx(254.0)
    # Year 2: interest 25.4 + 24 = 49.4, FCF 50.6, sweep 20.6.
    assert years[1].interest == pytest.approx(49.4)
    assert senior[1].closing == pytest.approx(203.4)
    # Year 3: interest 20.34 + 24 = 44.34, FCF 55.66, sweep 25.66.
    assert senior[2].interest == pytest.approx(20.34)
    assert senior[2].closing == pytest.approx(147.74)

    # Senior never fully repaid, so the junior tranche gets no sweep.
    assert [row.sweep for row in junior] == [0.0, 0.0, 0.0]
    assert [row.closing for row in junior] == [200.0, 200.0, 200.0]
    assert [year.closing_cash for year in years] == pytest.approx([0.0, 0.0, 0.0])
    assert years[2].debt_to_ebitda == pytest.approx(3.4774)


def test_interest_is_charged_on_opening_balances():
    for year in project(two_tranche_deal()):
        for row, rate in zip(year.tranches, (0.10, 0.12)):
            assert row.interest == pytest.approx(row.opening * rate)


def test_opening_balance_is_prior_closing_and_rows_reconcile():
    years = project(two_tranche_deal())
    for previous, current in zip(years, years[1:]):
        for before, after in zip(previous.tranches, current.tranches):
            assert after.opening == before.closing
    for year in years:
        for row in year.tranches:
            assert row.closing == pytest.approx(row.opening - row.mandatory - row.sweep)


def test_sweep_spills_to_junior_once_senior_is_repaid():
    deal = two_tranche_deal(
        tranches=(
            Tranche("Senior", 50.0, 0.10, 0.0, True, 1),
            Tranche("Junior", 200.0, 0.12, 0.0, True, 2),
        )
    )
    years = project(deal)
    # Year 1: interest 5 + 24 = 29, FCF 71: 50 clears Senior, 21 goes to Junior.
    assert years[0].tranches[0].closing == 0.0
    assert years[0].tranches[1].sweep == pytest.approx(21.0)
    assert years[0].tranches[1].closing == pytest.approx(179.0)
    # Year 2: interest 21.48, FCF 78.52, all to Junior.
    assert years[1].tranches[1].closing == pytest.approx(100.48)


def test_tranche_without_sweep_lets_cash_build_instead():
    deal = two_tranche_deal(
        tranches=(
            Tranche("Senior", 50.0, 0.10, 0.0, True, 1),
            Tranche("Notes", 200.0, 0.12, 0.0, False, 2),
        )
    )
    year_one = project(deal)[0]
    assert year_one.tranches[1].closing == 200.0
    assert year_one.closing_cash == pytest.approx(21.0)


def test_partial_sweep_keeps_the_rest_as_cash():
    year_one = project(two_tranche_deal(cash_sweep_pct=0.5))[0]
    # Excess cash is 46 - 30 = 16: half prepays debt, half stays.
    assert year_one.cash_sweep == pytest.approx(8.0)
    assert year_one.closing_cash == pytest.approx(8.0)


def test_minimum_cash_is_never_swept():
    years = project(two_tranche_deal(minimum_cash=25.0))
    assert [year.closing_cash for year in years] == pytest.approx([25.0, 25.0, 25.0])


def test_debt_never_negative_even_with_far_more_cash_than_debt():
    deal = two_tranche_deal(
        holding_period=6,
        tranches=(
            Tranche("Senior", 60.0, 0.10, 0.50, True, 1),
            Tranche("Junior", 40.0, 0.12, 0.0, True, 2),
        ),
    )
    years = project(deal)
    for year in years:
        for row in year.tranches:
            assert row.opening >= 0 and row.closing >= 0
            assert row.mandatory >= 0 and row.sweep >= 0
            assert row.mandatory + row.sweep <= row.opening + 1e-12
    assert years[-1].total_debt == 0.0
    assert years[-1].closing_cash > 0  # cash builds once the debt is gone


def test_operating_lines_by_hand():
    deal = make_deal(
        revenue_growth=(0.10,) * 5, ebitda_margin=(0.25,) * 5, capex_pct=(0.04,) * 5,
        nwc_pct=(0.20,) * 5, da_pct=(0.05,) * 5, tax_rate=0.30,
        tranches=(Tranche("Loan", 50.0, 0.08, 0.0, False, 1),),
    )
    year = project(deal)[0]
    assert year.revenue == pytest.approx(110.0)
    assert year.ebitda == pytest.approx(27.5)
    assert year.depreciation == pytest.approx(5.5)
    assert year.ebit == pytest.approx(22.0)
    assert year.interest == pytest.approx(4.0)
    assert year.pre_tax_profit == pytest.approx(18.0)
    assert year.tax == pytest.approx(5.4)
    assert year.net_income == pytest.approx(12.6)
    assert year.capex == pytest.approx(4.4)
    assert year.change_in_nwc == pytest.approx(2.0)  # 20% of the 10 revenue increase
    # 12.6 + 5.5 - 4.4 - 2.0
    assert year.free_cash_flow == pytest.approx(11.7)


def test_shrinking_revenue_releases_working_capital():
    deal = make_deal(revenue_growth=(-0.10,) * 5, nwc_pct=(0.20,) * 5)
    assert project(deal)[0].change_in_nwc == pytest.approx(-2.0)


# --- returns ----------------------------------------------------------------


def test_all_equity_flat_ebitda_moic_is_one_plus_cash_build():
    # Equity 200, cash flow 20 a year for 5 years, sold for the 200 paid.
    result = run_lbo(make_deal())
    assert result.sources_and_uses.sponsor_equity == 200.0
    assert result.returns.exit_cash == pytest.approx(100.0)
    assert result.returns.moic == pytest.approx(1 + 100 / 200)
    assert result.returns.irr == pytest.approx(1.5 ** (1 / 5) - 1, abs=1e-10)


def test_all_equity_with_tax_capex_and_depreciation():
    # EBIT 18, tax 4.5, net income 13.5, + D&A 2 - capex 2 = 13.5 a year.
    deal = make_deal(da_pct=(0.02,) * 5, capex_pct=(0.02,) * 5, tax_rate=0.25)
    result = run_lbo(deal)
    assert result.returns.exit_cash == pytest.approx(67.5)
    assert result.returns.moic == pytest.approx(1 + 67.5 / 200)


def test_doubling_equity_in_five_years_gives_14_87_percent():
    # No cash flow (EBITDA fully reinvested as capex) and exit at twice the multiple.
    deal = make_deal(capex_pct=(0.2,) * 5, exit_multiple=20.0)
    result = run_lbo(deal)
    assert result.returns.moic == pytest.approx(2.0)
    assert round(result.returns.irr * 100, 2) == 14.87


def test_levered_returns_by_hand():
    result = run_lbo(two_tranche_deal())
    returns = result.returns
    assert returns.sponsor_equity == pytest.approx(300.0)
    assert returns.exit_enterprise_value == pytest.approx(800.0)
    assert returns.exit_net_debt == pytest.approx(347.74)
    assert returns.exit_equity == pytest.approx(452.26)
    assert returns.moic == pytest.approx(452.26 / 300)
    assert returns.irr == pytest.approx((452.26 / 300) ** (1 / 3) - 1, abs=1e-10)
    assert returns.cash_flows == pytest.approx((-300.0, 0.0, 0.0, 452.26))
    assert result.entry_debt_to_ebitda == pytest.approx(5.0)


def test_leverage_raises_returns_when_the_deal_works():
    unlevered = run_lbo(two_tranche_deal(tranches=(Tranche("None", 0.0, 0.0, 0.0, True, 1),)))
    levered = run_lbo(two_tranche_deal())
    assert levered.returns.irr > unlevered.returns.irr


def test_wiped_out_equity_gives_zero_moic_and_total_loss():
    result = run_lbo(two_tranche_deal(exit_multiple=3.0))  # EV 300 against net debt 347.74
    assert result.returns.exit_equity == pytest.approx(-47.74)
    assert result.returns.sponsor_proceeds == 0.0
    assert result.returns.moic == 0.0
    assert result.returns.irr == -1.0
    assert any("sponsor proceeds are zero" in warning for warning in result.warnings)


def test_cash_shortfall_is_reported_not_hidden():
    deal = make_deal(
        ltm_ebitda=10.0, ebitda_margin=(0.1,) * 5,
        tranches=(Tranche("Loan", 50.0, 0.20, 0.20, True, 1),),
    )
    # Year 1: EBITDA 10 - interest 10 = 0 of cash flow against 10 of amortisation.
    # Nothing can fund the 10, so the model stops instead of showing cash of -10.
    with pytest.raises(FundingShortfall, match="funding shortfall in year 1") as excinfo:
        run_lbo(deal)
    assert "so 10.0 is unfunded" in str(excinfo.value)
    assert "free cash flow of 0.0 does not cover mandatory amortisation of 10.0" in str(
        excinfo.value
    )


def test_clean_deal_has_no_warnings():
    assert run_lbo(two_tranche_deal()).warnings == ()


# --- bridge -----------------------------------------------------------------


def _bridge_sum(bridge):
    return (
        bridge.revenue_growth + bridge.margin_expansion + bridge.multiple_expansion
        + bridge.net_debt_reduction + bridge.fees
    )


def test_bridge_is_all_debt_paydown_when_nothing_else_changes():
    bridge = run_lbo(two_tranche_deal()).bridge
    assert bridge.ebitda_growth == 0.0
    assert bridge.multiple_expansion == 0.0
    assert bridge.fees == 0.0
    assert bridge.net_debt_reduction == pytest.approx(152.26)
    assert bridge.total_gain == pytest.approx(152.26)


def test_bridge_components_by_hand():
    # EBITDA grows 20 -> 20 * 1.1^5 = 32.2102; bought at 10x, sold at 12x.
    deal = make_deal(revenue_growth=(0.10,) * 5, exit_multiple=12.0, capex_pct=(0.2,) * 5)
    bridge = run_lbo(deal).bridge
    assert bridge.ebitda_growth == pytest.approx(12.2102 * 10)
    assert bridge.multiple_expansion == pytest.approx(2 * 32.2102)
    assert bridge.net_debt_reduction == pytest.approx(0.0)
    assert bridge.total_gain == pytest.approx(32.2102 * 12 - 200)


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"exit_multiple": 9.5},
        {"exit_multiple": 6.0, "revenue_growth": (-0.05,) * 3},
        {"transaction_fee_pct": 0.02, "financing_fee_pct": 0.03, "minimum_cash": 15.0},
        {"revenue_growth": (0.08, 0.06, 0.04), "ebitda_margin": (0.21, 0.22, 0.23),
         "tax_rate": 0.25, "da_pct": (0.03,) * 3, "capex_pct": (0.03,) * 3,
         "nwc_pct": (0.1,) * 3, "exit_multiple": 9.0, "transaction_fee_pct": 0.015,
         # Year 1 cash flow of 28.4 is 1.6 short of the 30 of amortisation.
         "revolver": Revolver(commitment=10.0, interest_rate=0.09)},
        {"exit_multiple": 3.0},  # underwater: identity holds on unfloored equity
    ],
)
def test_bridge_pieces_sum_to_total_gain(overrides):
    result = run_lbo(two_tranche_deal(**overrides))
    assert _bridge_sum(result.bridge) == pytest.approx(result.bridge.total_gain, abs=1e-9)
    assert result.bridge.total_gain == pytest.approx(
        result.returns.exit_equity - result.returns.sponsor_equity
    )


def test_bridge_shows_fees_as_a_day_one_loss():
    bridge = run_lbo(two_tranche_deal(transaction_fee_pct=0.02)).bridge
    assert bridge.fees == pytest.approx(-16.0)


# --- sensitivities ----------------------------------------------------------


def test_axis_is_centred_exactly_on_the_base():
    assert axis(10.0, 0.5, 2) == (9.0, 9.5, 10.0, 10.5, 11.0)
    assert axis(0.1, 0.01, 2)[2] == 0.1


def test_sensitivity_centre_cell_equals_base_case():
    deal = two_tranche_deal(
        revenue_growth=(0.05, 0.04, 0.03), exit_multiple=8.5, tax_rate=0.25,
        sensitivity=SensitivitySpec(0.5, 0.5, 0.01, 2),
    )
    result = run_lbo(deal)
    for table in result.sensitivities:
        assert len(table.irr) == 5 and all(len(row) == 5 for row in table.irr)
        assert table.irr[2][2] == result.returns.irr
        assert table.moic[2][2] == result.returns.moic


def test_sensitivity_moves_in_the_expected_directions():
    entry_exit, growth_exit = run_lbo(two_tranche_deal()).sensitivities
    for row in entry_exit.irr:  # higher exit multiple, higher return
        assert list(row) == sorted(row)
    for column in zip(*entry_exit.irr):  # higher entry price, lower return
        assert list(column) == sorted(column, reverse=True)
    for column in zip(*growth_exit.moic):  # more growth, higher multiple
        assert list(column) == sorted(column)


def test_sensitivity_cell_matches_a_separate_run():
    deal = two_tranche_deal()
    table = run_lbo(deal).sensitivities[0]
    rerun = run_lbo(replace(deal, entry_multiple=table.row_values[0],
                            exit_multiple=table.column_values[4]))
    assert table.irr[0][4] == rerun.returns.irr


def test_sensitivity_marks_unworkable_cells_as_none():
    # At 5.0x the price is 500, equal to the debt, leaving no equity.
    deal = two_tranche_deal(
        entry_multiple=6.0, sensitivity=SensitivitySpec(entry_multiple_step=1.0, steps_each_side=1)
    )
    table = run_lbo(deal).sensitivities[0]
    assert table.row_values == (5.0, 6.0, 7.0)
    assert table.irr[0] == (None, None, None)
    assert all(cell is not None for cell in table.irr[1])


# --- validation -------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"ltm_ebitda": -5.0}, "ltm_ebitda must be positive"),
        ({"ltm_ebitda": 0.0}, "ltm_ebitda must be positive"),
        ({"ltm_revenue": 0.0}, "ltm_revenue must be positive"),
        ({"tranches": ()}, "tranche list is empty"),
        ({"revenue_growth": (0.05, 0.05)}, "revenue_growth: has 2 value"),
        ({"ebitda_margin": (0.2,)}, "ebitda_margin: has 1 value"),
        ({"entry_multiple": 0.0}, "entry_multiple must be positive"),
        ({"exit_multiple": -1.0}, "exit_multiple must be positive"),
        ({"holding_period": 0, "revenue_growth": ()}, "holding_period must be"),
        ({"tax_rate": 1.2}, "tax_rate must be in"),
        ({"cash_sweep_pct": 1.5}, "cash_sweep_pct must be in"),
        ({"minimum_cash": -1.0}, "minimum_cash must not be negative"),
        ({"transaction_fee_pct": -0.01}, "transaction_fee_pct must not be negative"),
        ({"revenue_growth": (0.0, -1.5, 0.0)}, "revenue_growth: must be above -100%"),
        ({"ebitda_margin": (0.2, 1.4, 0.2)}, "ebitda_margin: must not exceed 100%"),
        ({"tranches": (Tranche("A", -1.0, 0.1, 0.0, True, 1),)}, "amount must not be negative"),
        ({"tranches": (Tranche("A", 10.0, 1.5, 0.0, True, 1),)}, "interest_rate must be in"),
        ({"tranches": (Tranche("A", 10.0, 0.1, 2.0, True, 1),)}, "amortisation_pct must be in"),
        (
            {"tranches": (Tranche("A", 1.0, 0.1, 0.0, True, 1), Tranche("A", 1.0, 0.1, 0.0, True, 2))},
            "names must be unique",
        ),
        (
            {"tranches": (Tranche("A", 1.0, 0.1, 0.0, True, 1), Tranche("B", 1.0, 0.1, 0.0, True, 1))},
            "distinct seniority",
        ),
        ({"sensitivity": SensitivitySpec(steps_each_side=0)}, "steps_each_side"),
    ],
)
def test_validation_errors(overrides, message):
    with pytest.raises(InputError, match=message):
        validate_deal(two_tranche_deal(**overrides))


def test_longer_year_lists_are_accepted():
    deal = two_tranche_deal(revenue_growth=(0.0,) * 10)
    assert len(run_lbo(deal).years) == 3


# --- review fixes: returns close to a total loss ----------------------------


def test_near_total_loss_reports_its_true_irr():
    # One year: interest 30 + 24 = 54, cash flow 46, amortisation 30, sweep 16.
    # Net debt 454; sold at 4.55x = 455, so equity is 1.0 on 300 invested.
    result = run_lbo(two_tranche_deal(holding_period=1, exit_multiple=4.55))
    assert result.returns.exit_equity == pytest.approx(1.0)
    assert result.returns.moic == pytest.approx(1 / 300)
    assert result.returns.irr == pytest.approx(1 / 300 - 1)  # -99.67%, not n/a and not -100%


def test_irr_is_the_closed_form_of_moic():
    result = run_lbo(two_tranche_deal(exit_multiple=9.0))
    assert result.returns.irr == pytest.approx(result.returns.moic ** (1 / 3) - 1, abs=1e-14)


# --- review fixes: cash can no longer go negative ---------------------------


def test_unfundable_amortisation_is_a_funding_shortfall_not_a_free_overdraft():
    # 100% amortisation in year 1: 300 due against 46 of cash flow.
    deal = two_tranche_deal(
        tranches=(Tranche("Junior", 200.0, 0.12, 0.0, True, 2),
                  Tranche("Senior", 300.0, 0.10, 1.0, True, 1)),
    )
    with pytest.raises(InputError, match="funding shortfall") as excinfo:
        run_lbo(deal)
    assert "mandatory amortisation of 300.0" in str(excinfo.value)


def test_shortfall_from_operating_losses_is_not_blamed_on_amortisation():
    # No debt at all; EBITDA of -5 a year with no cash to absorb it.
    with pytest.raises(InputError, match="funding shortfall") as excinfo:
        run_lbo(make_deal(ebitda_margin=(-0.05,) * 5))
    message = str(excinfo.value)
    assert "free cash flow is negative" in message
    assert "amortisation" not in message


def test_sensitivity_cell_that_cannot_be_funded_is_none_not_a_number():
    # Senior amortises 45 a year. The base case has 46 of cash flow in year 1,
    # which covers it; a -10% growth shift cuts EBITDA to 90 and cash flow to
    # 36, so that row cannot be funded and shows n/a instead of a return.
    deal = two_tranche_deal(
        tranches=(Tranche("Junior", 200.0, 0.12, 0.0, True, 2),
                  Tranche("Senior", 300.0, 0.10, 0.15, True, 1)),
        sensitivity=SensitivitySpec(revenue_growth_step=0.10, steps_each_side=1),
    )
    table = run_lbo(deal).sensitivities[1]
    assert table.row_values[0] == pytest.approx(-0.10)
    assert table.irr[0] == (None, None, None)
    assert all(cell is not None for cell in table.irr[1])


# --- review additions: break-even exit multiple and the five-part bridge ----


def test_breakeven_exit_multiple_by_hand():
    # Equity invested 300, net debt at exit 347.74, exit EBITDA 100:
    # (300 + 347.74) / 100 = 6.4774x.
    result = run_lbo(two_tranche_deal())
    assert result.returns.breakeven_exit_multiple == pytest.approx(6.4774)
    at_breakeven = run_lbo(two_tranche_deal(exit_multiple=result.returns.breakeven_exit_multiple))
    assert at_breakeven.returns.moic == pytest.approx(1.0)
    assert at_breakeven.returns.irr == pytest.approx(0.0, abs=1e-12)
    assert run_lbo(two_tranche_deal(exit_multiple=6.40)).returns.moic < 1.0


def test_breakeven_exit_multiple_does_not_depend_on_the_exit_multiple():
    low, high = run_lbo(two_tranche_deal(exit_multiple=5.0)), run_lbo(two_tranche_deal())
    assert low.returns.breakeven_exit_multiple == high.returns.breakeven_exit_multiple


def test_breakeven_exit_multiple_undefined_without_positive_exit_ebitda():
    deal = make_deal(ebitda_margin=(0.2, 0.0), holding_period=2)
    assert run_lbo(deal).returns.breakeven_exit_multiple is None


def test_bridge_splits_ebitda_growth_into_revenue_and_margin_by_hand():
    # Revenue 100 -> 121 (10% a year for two years); margin 20% -> 25%;
    # EBITDA 20 -> 30.25; bought at 10x, sold at 12x; all equity.
    deal = make_deal(holding_period=2, revenue_growth=(0.10, 0.10),
                     ebitda_margin=(0.20, 0.25), exit_multiple=12.0)
    bridge = run_lbo(deal).bridge
    assert bridge.revenue_growth == pytest.approx(21 * 0.20 * 10)        # 42.0
    assert bridge.margin_expansion == pytest.approx(0.05 * 121 * 10)     # 60.5, incl. cross term
    assert bridge.ebitda_growth == pytest.approx(10.25 * 10)             # their sum
    assert bridge.multiple_expansion == pytest.approx(2 * 30.25)         # 60.5
    assert bridge.net_debt_reduction == pytest.approx(22 + 30.25)        # cash built up
    assert bridge.fees == 0.0
    assert bridge.total_gain == pytest.approx(215.25)
    assert _bridge_sum(bridge) == pytest.approx(bridge.total_gain, abs=1e-9)
    assert bridge.shares_meaningful


def test_bridge_margin_decline_is_negative_and_revenue_growth_unaffected():
    deal = make_deal(holding_period=1, revenue_growth=(0.10,), ebitda_margin=(0.15,))
    bridge = run_lbo(deal).bridge
    assert bridge.revenue_growth == pytest.approx(10 * 0.20 * 10)     # +20
    assert bridge.margin_expansion == pytest.approx(-0.05 * 110 * 10)  # -55
    assert bridge.ebitda_growth == pytest.approx((16.5 - 20) * 10)


def test_bridge_shares_are_flagged_as_meaningless_for_a_loss_or_a_tiny_gain():
    assert not run_lbo(two_tranche_deal(exit_multiple=3.0)).bridge.shares_meaningful
    # 6.48x against a break-even of 6.4774x: a gain of 0.26 on 300 invested.
    tiny = run_lbo(two_tranche_deal(exit_multiple=6.48)).bridge
    assert tiny.total_gain == pytest.approx(0.26)
    assert not tiny.shares_meaningful
    assert run_lbo(two_tranche_deal()).bridge.shares_meaningful
