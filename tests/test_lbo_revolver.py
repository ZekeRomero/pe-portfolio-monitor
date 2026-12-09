"""Revolver mechanics, worked out by hand.

Base case for this file: revenue 100 flat, no tax, capex, D&A or NWC, so free
cash flow is EBITDA minus interest. Bought at 10x LTM EBITDA of 20 (EV 200)
with a 60 term loan at 10% that amortises 6 a year and takes the sweep.
EBITDA is 5 in year 1 (a bad year) and 20 afterwards.
"""

import pytest

from conftest import make_deal
from pe_monitor.cli import main
from pe_monitor.errors import FundingShortfall, InputError
from pe_monitor.lbo.loader import load_deal
from pe_monitor.lbo.model import run_lbo
from pe_monitor.lbo.models import Revolver, Tranche, validate_deal
from pe_monitor.lbo.report import render_markdown, render_summary


def revolver_deal(**overrides):
    settings = {
        "holding_period": 3,
        "ebitda_margin": (0.05, 0.20, 0.20),
        "tranches": (Tranche("Loan", 60.0, 0.10, 0.10, True, 1),),
        "revolver": Revolver(commitment=20.0, interest_rate=0.08, undrawn_fee_pct=0.01),
    }
    settings.update(overrides)
    return make_deal(**settings)


def test_revolver_draws_to_restore_minimum_cash_and_is_repaid_before_the_sweep():
    result = run_lbo(revolver_deal())
    one, two, three = result.years

    # Year 1: interest 6.0 on the loan + 0.2 undrawn fee (1% of 20). Cash flow
    # 5 - 6.2 = -1.2, amortisation 6: 7.2 short, all of it drawn.
    assert one.interest == pytest.approx(6.2)
    assert one.free_cash_flow == pytest.approx(-1.2)
    assert one.revolver.undrawn_fee == pytest.approx(0.2)
    assert one.revolver_draw == pytest.approx(7.2)
    assert one.revolver.closing == pytest.approx(7.2)
    assert one.closing_cash == 0.0
    assert one.tranches[0].closing == pytest.approx(54.0)
    assert one.total_debt == pytest.approx(61.2)

    # Year 2: interest 5.4 + 8% x 7.2 = 0.576 + 1% x 12.8 unused = 0.128 -> 6.104.
    # Cash flow 13.896 less 6 leaves 7.896: 7.2 repays the revolver, 0.696 is swept.
    assert two.revolver.interest == pytest.approx(0.576)
    assert two.revolver.undrawn_fee == pytest.approx(0.128)
    assert two.interest == pytest.approx(6.104)
    assert two.revolver_repayment == pytest.approx(7.2)
    assert two.revolver.closing == 0.0
    assert two.cash_sweep == pytest.approx(0.696)
    assert two.tranches[0].closing == pytest.approx(47.304)

    # Year 3: interest 4.7304 + 0.2 fee; cash flow 15.0696, 6 scheduled, 9.0696 swept.
    assert three.tranches[0].closing == pytest.approx(32.2344)
    assert three.revolver_draw == 0.0

    # Exit at 10 x 20 = 200 less 32.2344 of debt, on 140 of equity.
    assert result.returns.exit_equity == pytest.approx(167.7656)
    assert result.returns.moic == pytest.approx(167.7656 / 140)


def test_revolver_interest_is_on_the_opening_balance():
    # The 7.2 drawn at the end of year 1 costs nothing in year 1.
    assert run_lbo(revolver_deal()).years[0].revolver.interest == 0.0


def test_draw_is_reported_with_its_actual_cause():
    (warning,) = run_lbo(revolver_deal()).warnings
    assert warning.startswith("Year 1: revolver drawn by 7.2 (balance 7.2 of a 20.0 commitment)")
    assert "free cash flow is negative (-1.2, after interest of 6.2 on EBITDA of 5.0)" in warning
    assert "mandatory amortisation of 6.0 also falls due" in warning


def test_drawn_revolver_counts_as_debt_at_exit():
    # Two bad years. Year 2: interest 6.104, cash flow -1.104, 6 scheduled: draw 7.104.
    result = run_lbo(
        revolver_deal(holding_period=2, ebitda_margin=(0.05, 0.05), exit_multiple=20.0)
    )
    assert result.years[1].revolver.closing == pytest.approx(14.304)
    assert result.returns.exit_debt == pytest.approx(48.0 + 14.304)
    assert result.returns.exit_net_debt == pytest.approx(62.304)
    assert result.returns.exit_equity == pytest.approx(5 * 20 - 62.304)


def test_revolver_is_repaid_in_full_even_with_a_partial_sweep():
    two = run_lbo(revolver_deal(cash_sweep_pct=0.5)).years[1]
    # Excess 7.896: the revolver takes 7.2 first, then half of the 0.696 left is swept.
    assert two.revolver_repayment == pytest.approx(7.2)
    assert two.cash_sweep == pytest.approx(0.348)
    assert two.closing_cash == pytest.approx(0.348)


def test_exhausted_revolver_is_a_funding_shortfall():
    deal = revolver_deal(revolver=Revolver(commitment=5.0, interest_rate=0.08))
    # Year 1 needs 7.0 (cash flow -1.0, amortisation 6.0) and only 5.0 is available.
    with pytest.raises(FundingShortfall, match="funding shortfall in year 1") as excinfo:
        run_lbo(deal)
    message = str(excinfo.value)
    assert "the revolver can add only 5.0 before its commitment of 5.0 is fully drawn" in message
    assert "so 2.0 is unfunded" in message


def test_minimum_cash_absorbs_what_the_revolver_cannot_and_the_report_says_so():
    deal = revolver_deal(
        minimum_cash=3.0, revolver=Revolver(commitment=5.0, interest_rate=0.08)
    )
    result = run_lbo(deal)
    one, two, _ = result.years
    # Year 1: 3 - 1 - 6 = -4, i.e. 7 under the minimum; 5 drawn leaves cash of 1.
    assert one.revolver_draw == pytest.approx(5.0)
    assert one.closing_cash == pytest.approx(1.0)
    assert any(
        "Year 1: cash of 1.0 is below the minimum balance of 3.0" in warning
        and "the revolver is fully drawn" in warning
        for warning in result.warnings
    )
    # Year 2: interest 5.4 + 0.4; 1 + 14.2 - 6 = 9.2, 6.2 above the minimum:
    # 5 repays the revolver, 1.2 is swept and cash is back at 3.
    assert two.revolver_repayment == pytest.approx(5.0)
    assert two.cash_sweep == pytest.approx(1.2)
    assert two.closing_cash == pytest.approx(3.0)


def test_cash_and_revolver_are_never_negative_and_rows_reconcile():
    for year in run_lbo(revolver_deal()).years:
        facility = year.revolver
        assert year.closing_cash >= 0
        assert 0 <= facility.closing <= facility.commitment
        assert facility.closing == pytest.approx(
            facility.opening + facility.draw - facility.repayment
        )
        assert year.closing_cash == pytest.approx(
            year.opening_cash + year.free_cash_flow - year.mandatory_amortisation
            + year.revolver_draw - year.revolver_repayment - year.cash_sweep
        )


def test_undrawn_revolver_without_a_fee_changes_nothing():
    plain = run_lbo(revolver_deal(ebitda_margin=(0.2,) * 3, revolver=None))
    with_facility = run_lbo(
        revolver_deal(ebitda_margin=(0.2,) * 3, revolver=Revolver(50.0, 0.08))
    )
    assert with_facility.returns.irr == plain.returns.irr
    assert with_facility.warnings == ()


@pytest.mark.parametrize(
    ("revolver", "message"),
    [
        (Revolver(-1.0, 0.08), "commitment must not be negative"),
        (Revolver(10.0, 1.5), "revolver: interest_rate must be in"),
        (Revolver(10.0, 0.08, -0.01), "undrawn_fee_pct must be in"),
    ],
)
def test_revolver_validation(revolver, message):
    with pytest.raises(InputError, match=message):
        validate_deal(revolver_deal(revolver=revolver))


def test_deal_file_revolver_section(deal_file):
    assert load_deal(deal_file).revolver is None
    text = deal_file.read_text()
    deal_file.write_text(
        text + "revolver:\n  commitment: 40\n  interest_rate: 0.09\n  undrawn_fee_pct: 0.005\n"
    )
    assert load_deal(deal_file).revolver == Revolver(40.0, 0.09, 0.005)
    deal_file.write_text(text + "revolver:\n  commitment: 40\n  interest_rate: 0.09\n  fee: 1\n")
    with pytest.raises(InputError, match="revolver: unknown key"):
        load_deal(deal_file)
    deal_file.write_text(text + "revolver:\n  interest_rate: 0.09\n")
    with pytest.raises(InputError, match="revolver: missing key.*commitment"):
        load_deal(deal_file)


def test_report_shows_the_revolver_schedule():
    result = run_lbo(revolver_deal())
    markdown = render_markdown(result)
    assert "| **Revolver** (8.00% drawn, 1.00% undrawn, commitment 20.0) |" in markdown
    assert "| Draw | 7.2 | 0.0 | 0.0 |" in markdown
    assert "| Repayment | 0.0 | -7.2 | 0.0 |" in markdown
    assert "| Revolver draw / (repayment) | 7.2 | -7.2 | 0.0 |" in markdown
    assert "## Warnings" in markdown
    assert "WARNING: Year 1: revolver drawn by 7.2" in render_summary(result)


def test_cli_reports_a_funding_shortfall_and_exits_2(deal_file, capsys):
    deal_file.write_text(
        deal_file.read_text().replace("amortisation_pct: 0.10", "amortisation_pct: 1.0")
    )
    assert main(["lbo", str(deal_file)]) == 2
    captured = capsys.readouterr()
    assert "error: funding shortfall in year 1" in captured.err
    assert "MOIC" not in captured.out
