"""Scenario analysis: cases, covenant projection, stress to breach, price and debt solves."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from conftest import DEAL_YAML, make_deal
from pe_monitor.cli import main
from pe_monitor.errors import InputError
from pe_monitor.lbo.loader import load_deal
from pe_monitor.lbo.model import run_lbo
from pe_monitor.lbo.models import AnalysisSpec, DealCovenants, Scenario, Tranche
from pe_monitor.lbo.scenarios import (
    cover_test,
    covenant_projection,
    debt_capacity,
    entry_multiple_for_irr,
    fails_covenants,
    fails_funding,
    has_analysis,
    leverage_test,
    max_ebitda_decline,
    run_scenario_analysis,
    with_ebitda_haircut,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "deal.yaml"


def levered(**overrides: object) -> object:
    """EBITDA 20 a year, 100 of bullet debt at 10% (interest 10), no tax, no sweep."""
    base = {"tranches": (Tranche("Loan", 100.0, 0.10, 0.0, False, 1),)}
    base.update(overrides)
    return make_deal(**base)


def test_leverage_and_cover_tests_hand_checked() -> None:
    # 400 / 100 = 4.0x against 5.0x: headroom (5 - 4) / 5 = 20%.
    assert leverage_test(400, 100, 5.0) == pytest.approx((4.0, 0.2, False))
    assert leverage_test(10, 0, 5.0) == (None, None, True)
    assert leverage_test(-5, 0, 5.0) == (None, None, False)
    # 100 / 40 = 2.5x against 2.0x: headroom (2.5 - 2) / 2.5 = 20%.
    assert cover_test(100, 40, 2.0) == pytest.approx((2.5, 0.2, False))
    assert cover_test(100, 0, 2.0) == (None, None, False)
    assert cover_test(30, 20, 2.0)[2] is True


def test_covenant_projection_by_year() -> None:
    deal = levered()
    years = run_lbo(deal).years
    rows = covenant_projection(years, DealCovenants(max_net_leverage=5.0, min_interest_cover=1.5))
    # Year 1: cash 0 + FCF (20 - 10) = 10; net debt 90; 90 / 20 = 4.5x. Cover 20 / 10 = 2x.
    assert rows[0].net_leverage == pytest.approx(4.5)
    assert rows[0].interest_cover == pytest.approx(2.0)
    assert rows[0].cover_headroom == pytest.approx(0.25)
    # Year 3: net debt 100 - 30 = 70 -> 3.5x.
    assert rows[2].net_leverage == pytest.approx(3.5)
    assert not any(row.breach for row in rows)


def test_stress_to_covenant_breach_hand_checked() -> None:
    # Cover = 20 (1 - h) / 10 >= 1.5  <=>  h <= 25%.
    deal = levered(covenants=DealCovenants(min_interest_cover=1.5))
    decline = max_ebitda_decline(deal, fails_covenants)
    assert decline == pytest.approx(0.25, abs=1e-5)
    assert not fails_covenants(with_ebitda_haircut(deal, decline))
    assert fails_covenants(with_ebitda_haircut(deal, decline + 1e-4))


def test_stress_to_funding_shortfall_hand_checked() -> None:
    # No cash at close: FCF = 20 (1 - h) - 10 must not be negative, so h <= 50%.
    decline = max_ebitda_decline(levered(), fails_funding)
    assert decline == pytest.approx(0.5, abs=1e-5)


def test_stress_returns_zero_when_plan_fails_and_none_when_nothing_fails() -> None:
    tight = levered(covenants=DealCovenants(min_interest_cover=3.0))  # cover 2x < 3x
    assert max_ebitda_decline(tight, fails_covenants) == 0.0
    assert max_ebitda_decline(make_deal(), fails_funding) is None  # no debt, no costs


def test_entry_multiple_for_target_irr_hand_checked() -> None:
    deal = levered()
    proceeds = run_lbo(deal).returns.sponsor_proceeds
    # Exit EV 200, net debt 100 - 50 cash = 50: proceeds 150.
    assert proceeds == pytest.approx(150.0)
    multiple = entry_multiple_for_irr(deal, 0.10, proceeds)
    # Equity = 150 / 1.1^5 = 93.1382; M = (93.1382 + 100) / 20 = 9.65691.
    assert multiple == pytest.approx((150 / 1.1**5 + 100) / 20)
    assert multiple == pytest.approx(9.65691, abs=1e-5)
    assert run_lbo(replace(deal, entry_multiple=multiple)).returns.irr == pytest.approx(0.10)
    assert entry_multiple_for_irr(deal, 0.10, 0.0) is None


def test_entry_multiple_with_fees_round_trips() -> None:
    deal = levered(transaction_fee_pct=0.02, financing_fee_pct=0.03, minimum_cash=5.0)
    proceeds = run_lbo(deal).returns.sponsor_proceeds
    multiple = entry_multiple_for_irr(deal, 0.15, proceeds)
    assert multiple is not None
    assert run_lbo(replace(deal, entry_multiple=multiple)).returns.irr == pytest.approx(0.15)


def test_debt_capacity_hand_checked() -> None:
    # Cover = 20 / (10% x 20 L) >= 2  <=>  L <= 5.0x (debt 100).
    deal = levered()
    capacity = debt_capacity(deal, "base", deal, 2.0)
    assert capacity is not None
    assert capacity.max_leverage == pytest.approx(5.0, abs=1e-5)
    assert capacity.max_debt == pytest.approx(100.0, abs=1e-4)
    assert capacity.binding_cover == pytest.approx(2.0, abs=1e-5)
    assert debt_capacity(make_deal(), "base", make_deal(), 2.0) is None


def test_cases_side_by_side_and_shortfall_reported() -> None:
    deal = levered(
        scenarios=(
            Scenario("downside", {"ebitda_margin": (0.04,) * 5}),  # EBITDA 4 < interest 10
            Scenario("upside", {"revenue_growth": (0.10,) * 5}),
        ),
        covenants=DealCovenants(min_interest_cover=1.5),
    )
    analysis = run_scenario_analysis(deal)
    names = [case.name for case in analysis.cases]
    assert names == ["base", "downside", "upside"]
    base, downside, upside = analysis.cases
    assert base.result is not None
    assert base.result.returns.irr == pytest.approx(run_lbo(deal).returns.irr)
    assert downside.result is None and "funding shortfall in year 1" in (downside.shortfall or "")
    assert upside.result is not None and upside.result.returns.irr > base.result.returns.irr


def test_first_breach_year() -> None:
    # Margin falls to 0.14 in year 3: EBITDA 14, cover 1.4x < 1.5x.
    deal = levered(
        scenarios=(Scenario("downside", {"ebitda_margin": (0.2, 0.2, 0.14, 0.2, 0.2)}),),
        covenants=DealCovenants(min_interest_cover=1.5),
    )
    assert run_scenario_analysis(deal).cases[1].first_breach_year == 3


def test_example_deal_base_case_unchanged_by_analysis_sections() -> None:
    deal = load_deal(EXAMPLE)
    bare = replace(deal, scenarios=(), covenants=DealCovenants(), analysis=AnalysisSpec())
    assert run_lbo(deal).returns.irr == run_lbo(bare).returns.irr
    assert not has_analysis(bare)


def test_example_deal_analysis_cross_checks() -> None:
    deal = load_deal(EXAMPLE)
    analysis = run_scenario_analysis(deal)
    base = analysis.cases[0]
    # Year-1 interest is on opening balances, so it does not move with EBITDA:
    # the stress to breach equals year-1 cover headroom.
    assert analysis.max_ebitda_decline_covenant == pytest.approx(
        base.covenant_years[0].cover_headroom, abs=1e-5
    )
    multiple = analysis.entry_multiple_for_target
    assert multiple is not None
    assert run_lbo(replace(deal, entry_multiple=multiple)).returns.irr == pytest.approx(0.20)
    assert analysis.debt_capacity is not None
    assert analysis.debt_capacity.case == "downside"


def test_loader_parses_analysis_sections(tmp_path: Path) -> None:
    path = tmp_path / "d.yaml"
    path.write_text(DEAL_YAML + """\
scenarios:
  downside:
    ebitda_margin: 0.15
    revenue_growth: [0.0, -0.1, 0.0]
covenants:
  min_interest_cover: 2.0
analysis:
  target_irr: 0.2
  debt_capacity_case: downside
""")
    deal = load_deal(path)
    assert deal.scenarios[0].overrides == {
        "ebitda_margin": (0.15, 0.15, 0.15), "revenue_growth": (0.0, -0.1, 0.0)
    }
    assert deal.covenants.min_interest_cover == 2.0
    assert deal.analysis.target_irr == 0.2


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ("scenarios:\n  base:\n    ebitda_margin: 0.1\n", "'base' is the deal itself"),
        ("scenarios:\n  x:\n    tax_rate: 0.1\n", "unknown key"),
        ("covenants:\n  min_interest_cover: -1\n", "must be positive"),
        ("analysis:\n  debt_capacity_case: nope\n", "is not a scenario"),
    ],
)
def test_loader_rejects_bad_analysis(tmp_path: Path, extra: str, message: str) -> None:
    path = tmp_path / "d.yaml"
    path.write_text(DEAL_YAML + extra)
    with pytest.raises(InputError, match=message):
        load_deal(path)


def test_cli_writes_scenario_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "out"
    assert main(["lbo", str(EXAMPLE), "-o", str(out)]) == 0
    assert "Scenarios: base IRR" in capsys.readouterr().out
    text = (out / "lbo_scenarios.md").read_text()
    assert "## Covenant projection: downside" in text
    assert (out / "lbo_scenarios.json").is_file()


def test_cli_without_analysis_sections_writes_no_scenario_report(
    deal_file: Path, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    assert main(["lbo", str(deal_file), "-o", str(out)]) == 0
    assert not (out / "lbo_scenarios.md").exists()
