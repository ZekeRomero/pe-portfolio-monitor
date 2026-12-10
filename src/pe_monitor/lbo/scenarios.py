"""Scenario analysis on top of the LBO: cases, covenant projection and solves.

Everything here re-runs the unchanged engine on modified copies of the deal,
so the base case is exactly what ``run_lbo`` reports.

* **Cases.** The base case plus each named scenario in the deal file, run
  side by side. A case whose cash runs out is shown with its shortfall
  rather than dropped.
* **Covenant projection.** Each year's net debt / EBITDA and EBITDA /
  interest against the covenant levels, with headroom defined as in
  monitoring: the share by which that year's EBITDA could fall before the
  test fails. Tests are annual because the model is annual; a real credit
  agreement tests quarterly on LTM figures, which an annual model cannot
  reproduce. Interest includes the revolver's undrawn fee, as most
  agreements define cash interest to include commitment fees.
* **Stress to breach.** The largest uniform EBITDA shortfall against plan
  (the same percentage in every year, with revenue, capex and working
  capital as planned) that the deal survives, once for the covenants and
  once for funding. Found by bisection, which assumes a deeper cut never
  helps; with taxes floored at zero and debt repaid from cash flow, lower
  EBITDA only ever raises leverage and lowers cover and cash.
* **Solve for price.** The entry multiple that gives a target IRR. With no
  interim cash flows the exit proceeds do not depend on the price paid (the
  debt is fixed in amount), so the equity that earns the target is
  ``proceeds / (1 + target) ** years`` and the multiple follows from the
  sources-and-uses identity in closed form. The exit multiple is held at
  its input, so paying more also means less multiple expansion.
* **Debt capacity.** The highest total leverage (debt / entry EBITDA),
  scaling every tranche in proportion, at which interest cover stays at or
  above a floor in every year of the chosen case and the cash never runs
  out. Bisection again: more debt means more interest in every year.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from pe_monitor.errors import FundingShortfall, InputError
from pe_monitor.lbo.engine import YearResult, project
from pe_monitor.lbo.model import LboResult, run_lbo
from pe_monitor.lbo.models import Deal, DealCovenants, Scenario

BASE_CASE = "base"
DOWNSIDE_CASE = "downside"
#: Bisection stops when the bracket is narrower than this (0.0001% of EBITDA,
#: or 0.000001x of leverage): far below anything a reader would act on.
SOLVE_TOLERANCE = 1e-6
_MAX_BISECTION_STEPS = 200


@dataclass(frozen=True)
class CovenantYear:
    """Covenant tests for one projection year. ``None`` where a test does not apply."""

    year: int
    ebitda: float
    net_debt: float
    interest: float
    net_leverage: float | None
    leverage_headroom: float | None
    leverage_breach: bool
    interest_cover: float | None
    cover_headroom: float | None
    cover_breach: bool

    @property
    def breach(self) -> bool:
        return self.leverage_breach or self.cover_breach


@dataclass(frozen=True)
class CaseResult:
    """One operating case: the model result, or why it could not be funded."""

    name: str
    result: LboResult | None
    shortfall: str | None
    covenant_years: tuple[CovenantYear, ...]
    first_breach_year: int | None


@dataclass(frozen=True)
class DebtCapacity:
    case: str
    min_cover: float
    max_leverage: float
    max_debt: float
    #: Lowest yearly interest cover at that leverage (equals the floor when
    #: the floor binds; higher when the limit came from the funding test or
    #: the equity-cannot-be-negative bound).
    binding_cover: float | None


@dataclass(frozen=True)
class ScenarioAnalysis:
    cases: tuple[CaseResult, ...]
    covenants: DealCovenants
    #: Largest uniform EBITDA shortfall (0-1) the base case takes before a
    #: covenant breach / a funding shortfall; ``None`` when even zero EBITDA
    #: does not cause one, 0.0 when the plan itself fails.
    max_ebitda_decline_covenant: float | None
    max_ebitda_decline_funding: float | None
    target_irr: float | None
    entry_multiple_for_target: float | None
    debt_capacity: DebtCapacity | None


def apply_scenario(deal: Deal, scenario: Scenario) -> Deal:
    """The deal with the scenario's operating assumptions in place of the base ones."""
    return replace(deal, **scenario.overrides)


def leverage_test(
    net_debt: float, ebitda: float, limit: float
) -> tuple[float | None, float | None, bool]:
    """(net leverage, headroom, breach) with the monitoring conventions.

    Headroom = ``(limit - actual) / limit``. With EBITDA at or below zero the
    ratio is meaningless; any positive net debt is then a breach.
    """
    if ebitda <= 0:
        return None, None, net_debt > 0
    actual = net_debt / ebitda
    return actual, (limit - actual) / limit, actual > limit


def cover_test(
    ebitda: float, interest: float, limit: float
) -> tuple[float | None, float | None, bool]:
    """(interest cover, headroom, breach). Headroom = ``(actual - limit) / actual``.

    No interest means nothing to cover: a pass with no ratio.
    """
    if interest <= 0:
        return None, None, False
    actual = ebitda / interest
    headroom = (actual - limit) / actual if actual > 0 else None
    return actual, headroom, actual < limit


def covenant_projection(
    years: tuple[YearResult, ...], covenants: DealCovenants
) -> tuple[CovenantYear, ...]:
    """Test each projection year against the covenants that are set."""
    rows = []
    for year in years:
        leverage = headroom_l = None
        breach_l = False
        if covenants.max_net_leverage is not None:
            leverage, headroom_l, breach_l = leverage_test(
                year.net_debt, year.ebitda, covenants.max_net_leverage
            )
        cover = headroom_c = None
        breach_c = False
        if covenants.min_interest_cover is not None:
            cover, headroom_c, breach_c = cover_test(
                year.ebitda, year.interest, covenants.min_interest_cover
            )
        rows.append(
            CovenantYear(
                year.year, year.ebitda, year.net_debt, year.interest,
                leverage, headroom_l, breach_l, cover, headroom_c, breach_c,
            )
        )
    return tuple(rows)


def first_breach_year(rows: tuple[CovenantYear, ...]) -> int | None:
    return next((row.year for row in rows if row.breach), None)


def case_deals(deal: Deal) -> tuple[tuple[str, Deal], ...]:
    """The base case and every named scenario, in file order."""
    return ((BASE_CASE, deal), *((s.name, apply_scenario(deal, s)) for s in deal.scenarios))


def run_case(name: str, deal: Deal) -> CaseResult:
    try:
        result = run_lbo(deal)
    except FundingShortfall as exc:
        return CaseResult(name, None, str(exc), (), None)
    rows = covenant_projection(result.years, deal.covenants)
    return CaseResult(name, result, None, rows, first_breach_year(rows))


def with_ebitda_haircut(deal: Deal, haircut: float) -> Deal:
    """EBITDA ``haircut`` (0-1) below plan in every year; revenue and the rest as planned."""
    return replace(deal, ebitda_margin=tuple(m * (1 - haircut) for m in deal.ebitda_margin))


def fails_funding(deal: Deal) -> bool:
    try:
        project(deal)
    except FundingShortfall:
        return True
    return False


def fails_covenants(deal: Deal) -> bool:
    """A covenant breach in any year. An unfunded year also counts: the
    company would be in default before the next test date."""
    try:
        years = project(deal)
    except FundingShortfall:
        return True
    return first_breach_year(covenant_projection(years, deal.covenants)) is not None


def boundary(passes: Callable[[float], bool], low: float, high: float) -> float:
    """Largest ``x`` in ``[low, high]`` with ``passes(x)``, given ``passes(low)``
    and not ``passes(high)`` and a single switch between them (bisection)."""
    for _ in range(_MAX_BISECTION_STEPS):
        if high - low <= SOLVE_TOLERANCE:
            break
        middle = (low + high) / 2
        if passes(middle):
            low = middle
        else:
            high = middle
    return low


def max_ebitda_decline(deal: Deal, fails: Callable[[Deal], bool]) -> float | None:
    """Largest uniform EBITDA shortfall (0-1) for which ``fails`` is still false."""
    if fails(deal):
        return 0.0
    if not fails(with_ebitda_haircut(deal, 1.0)):
        return None
    return boundary(lambda h: not fails(with_ebitda_haircut(deal, h)), 0.0, 1.0)


def entry_multiple_for_irr(deal: Deal, target_irr: float, exit_proceeds: float) -> float | None:
    """Entry multiple at which the sponsor's IRR equals ``target_irr``.

    Equity needed: ``E = proceeds / (1 + target) ** years``. Sources and uses:
    ``E = M x EBITDA x (1 + transaction fee %) + debt x financing fee % +
    minimum cash - debt``, so
    ``M = (E + debt x (1 - financing fee %) - minimum cash) / (EBITDA x (1 +
    transaction fee %))``. ``None`` when proceeds are zero (no price earns a
    positive return) or the multiple would not be positive.
    """
    if exit_proceeds <= 0:
        return None
    equity = exit_proceeds / (1 + target_irr) ** deal.holding_period
    debt = deal.total_debt
    multiple = (equity + debt * (1 - deal.financing_fee_pct) - deal.minimum_cash) / (
        deal.ltm_ebitda * (1 + deal.transaction_fee_pct)
    )
    return multiple if multiple > 0 else None


def scale_debt(deal: Deal, leverage: float) -> Deal:
    """Every tranche scaled in proportion so total debt = ``leverage`` x entry EBITDA."""
    factor = leverage * deal.ltm_ebitda / deal.total_debt
    return replace(
        deal, tranches=tuple(replace(t, amount=t.amount * factor) for t in deal.tranches)
    )


def min_interest_cover(years: tuple[YearResult, ...]) -> float | None:
    covers = [y.ebitda / y.interest for y in years if y.interest > 0]
    return min(covers) if covers else None


def _capacity_ok(deal: Deal, floor: float) -> bool:
    try:
        years = project(deal)
    except FundingShortfall:
        return False
    cover = min_interest_cover(years)
    return cover is None or cover >= floor


def debt_capacity(deal: Deal, case: str, case_deal: Deal, floor: float) -> DebtCapacity | None:
    """Highest leverage keeping cover >= ``floor`` every year in ``case_deal``.

    The search is capped at the leverage where sponsor equity would reach
    zero, ``(EV x (1 + transaction fee %) + minimum cash) / ((1 - financing
    fee %) x EBITDA)``, since beyond it the deal needs no equity at all.
    ``None`` when the deal has no debt to scale.
    """
    if deal.total_debt <= 0:
        return None
    ev = deal.ltm_ebitda * deal.entry_multiple
    ceiling = (ev * (1 + deal.transaction_fee_pct) + deal.minimum_cash) / (
        (1 - deal.financing_fee_pct) * deal.ltm_ebitda
    ) * (1 - SOLVE_TOLERANCE)
    if _capacity_ok(scale_debt(case_deal, ceiling), floor):
        leverage = ceiling
    elif not _capacity_ok(scale_debt(case_deal, 0.0), floor):
        leverage = 0.0
    else:
        leverage = boundary(lambda x: _capacity_ok(scale_debt(case_deal, x), floor), 0.0, ceiling)
    years = project(scale_debt(case_deal, leverage))
    return DebtCapacity(
        case, floor, leverage, leverage * deal.ltm_ebitda, min_interest_cover(years)
    )


def covenants_set(covenants: DealCovenants) -> bool:
    return covenants.max_net_leverage is not None or covenants.min_interest_cover is not None


def has_analysis(deal: Deal) -> bool:
    """True when the deal file asks for anything this module computes."""
    return bool(
        deal.scenarios
        or covenants_set(deal.covenants)
        or deal.analysis.target_irr is not None
        or deal.analysis.debt_capacity_min_cover is not None
    )


def run_scenario_analysis(deal: Deal) -> ScenarioAnalysis:
    """Every analysis the deal file asks for. Raises ``InputError`` if the base case fails."""
    cases = tuple(run_case(name, case) for name, case in case_deals(deal))
    base = cases[0]
    if base.result is None:
        raise InputError(f"base case is not funded: {base.shortfall}")
    has_covenants = covenants_set(deal.covenants)
    target = deal.analysis.target_irr
    floor = deal.analysis.debt_capacity_min_cover or deal.covenants.min_interest_cover
    names = dict(case_deals(deal))
    case_name = deal.analysis.debt_capacity_case or (
        DOWNSIDE_CASE if DOWNSIDE_CASE in names else BASE_CASE
    )
    return ScenarioAnalysis(
        cases=cases,
        covenants=deal.covenants,
        max_ebitda_decline_covenant=(
            max_ebitda_decline(deal, fails_covenants) if has_covenants else None
        ),
        max_ebitda_decline_funding=max_ebitda_decline(deal, fails_funding),
        target_irr=target,
        entry_multiple_for_target=(
            None if target is None
            else entry_multiple_for_irr(deal, target, base.result.returns.sponsor_proceeds)
        ),
        debt_capacity=(
            None if floor is None else debt_capacity(deal, case_name, names[case_name], floor)
        ),
    )

