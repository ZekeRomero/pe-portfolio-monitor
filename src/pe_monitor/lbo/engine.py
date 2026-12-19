"""LBO mechanics: sources and uses, annual projection and the debt schedule.

Conventions (also listed in docs/lbo-conventions.md):

* Annual periods. The deal closes at time 0; every later cash flow falls at a
  year end.
* The target is bought cash-free and debt-free: enterprise value is the price,
  and the minimum operating cash is funded at close as a use of funds.
* Interest is charged on each tranche's **opening** balance. Using the average
  balance would make interest depend on the sweep, which depends on cash flow,
  which depends on interest: a circular reference. The opening-balance basis
  removes the circularity at the cost of slightly overstating interest in
  years with large repayments (and so slightly understating the IRR compared
  with an average-balance model).
* The revolver follows the same rule: interest on its opening drawn balance
  and the undrawn fee on its opening unused commitment. A draw therefore
  costs nothing in the year it is made and a full year's interest in the year
  it is repaid.
* Cash never goes negative. A year that would end below the minimum balance
  draws on the revolver; once that is exhausted the minimum-cash buffer is
  used; if cash would still be below zero the projection stops with a
  :class:`~pe_monitor.errors.FundingShortfall`.
* Tax is ``tax_rate`` times pre-tax profit when that is positive, otherwise
  zero. Losses are not carried forward.
* Fees are paid at close and not capitalised, so they create no tax shield.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from pe_monitor.errors import FundingShortfall, InputError
from pe_monitor.lbo.models import Deal, Tranche

#: Differences smaller than this are float noise, not a real shortfall.
BALANCE_TOLERANCE = 1e-9


@dataclass(frozen=True)
class SourcesAndUses:
    """Funding of the transaction at close. Sponsor equity is the balancing item."""

    enterprise_value: float
    uses: dict[str, float]
    sources: dict[str, float]
    total_uses: float
    total_sources: float
    sponsor_equity: float


@dataclass(frozen=True)
class TrancheYear:
    """One tranche in one year: opening - mandatory - sweep = closing."""

    name: str
    opening: float
    interest: float
    mandatory: float
    sweep: float
    closing: float


@dataclass(frozen=True)
class RevolverYear:
    """The revolver in one year: opening + draw - repayment = closing.

    ``interest`` and ``undrawn_fee`` are charged on the opening drawn balance
    and the opening unused commitment respectively.
    """

    commitment: float
    opening: float
    interest: float
    undrawn_fee: float
    draw: float
    repayment: float
    closing: float


@dataclass(frozen=True)
class YearResult:
    """Income statement, cash flow and debt position for one projection year."""

    year: int
    revenue: float
    ebitda: float
    depreciation: float
    ebit: float
    interest: float
    pre_tax_profit: float
    tax: float
    net_income: float
    capex: float
    change_in_nwc: float
    free_cash_flow: float
    mandatory_amortisation: float
    cash_sweep: float
    opening_cash: float
    closing_cash: float
    tranches: tuple[TrancheYear, ...]
    #: ``None`` when the deal has no revolver.
    revolver: RevolverYear | None
    revolver_draw: float
    revolver_repayment: float
    #: Term debt plus the drawn revolver.
    total_debt: float
    net_debt: float
    debt_to_ebitda: float | None
    net_debt_to_ebitda: float | None


def entry_enterprise_value(deal: Deal) -> float:
    """Entry EV = LTM EBITDA x entry multiple."""
    return deal.ltm_ebitda * deal.entry_multiple


def build_sources_and_uses(deal: Deal) -> SourcesAndUses:
    """Build the sources and uses table with sponsor equity as the plug.

    Uses: the purchase price, transaction fees (a percentage of EV), financing
    fees (a percentage of debt raised) and the cash left on the balance sheet.
    Sources: each debt tranche, then equity = total uses - total debt, which
    makes the table balance by construction. A non-positive plug means the
    debt alone over-funds the deal and is rejected.
    """
    enterprise_value = entry_enterprise_value(deal)
    uses = {
        "Purchase enterprise value": enterprise_value,
        "Transaction fees": enterprise_value * deal.transaction_fee_pct,
        "Financing fees": deal.total_debt * deal.financing_fee_pct,
        "Cash to balance sheet": deal.minimum_cash,
    }
    total_uses = math.fsum(uses.values())
    sponsor_equity = total_uses - deal.total_debt
    if sponsor_equity <= 0:
        raise InputError(
            f"debt of {deal.total_debt:,.1f} covers total uses of {total_uses:,.1f}: "
            f"sponsor equity would be {sponsor_equity:,.1f}; reduce debt or raise the price"
        )
    sources = {tranche.name: tranche.amount for tranche in deal.ordered_tranches}
    sources["Sponsor equity"] = sponsor_equity
    return SourcesAndUses(
        enterprise_value=enterprise_value,
        uses=uses,
        sources=sources,
        total_uses=total_uses,
        total_sources=math.fsum(sources.values()),
        sponsor_equity=sponsor_equity,
    )


def income_tax(pre_tax_profit: float, tax_rate: float) -> float:
    """Cash tax: rate x pre-tax profit, floored at zero (no loss carry-forward)."""
    return max(pre_tax_profit, 0.0) * tax_rate


def mandatory_amortisation(original: float, opening: float, pct: float) -> float:
    """Scheduled repayment: ``pct`` of original principal, capped at what is still owed."""
    return min(opening, original * pct)


def allocate_sweep(capacities: Sequence[float], cash: float) -> list[float]:
    """Spread ``cash`` over tranches in the order given, filling each before the next.

    ``capacities`` is the most each tranche can still absorb (zero for one
    that takes no sweep), ordered most senior first. Each repayment is capped
    at both the capacity and the cash left, so a balance cannot go negative
    and no more cash is paid out than is available.
    """
    remaining = max(cash, 0.0)
    payments = []
    for capacity in capacities:
        payment = min(max(capacity, 0.0), remaining)
        payments.append(payment)
        remaining -= payment
    return payments


def _tranche_years(
    tranches: Sequence[Tranche],
    openings: Sequence[float],
    scheduled: Sequence[float],
    sweep_cash: float,
) -> tuple[TrancheYear, ...]:
    """One year of the debt schedule for every tranche, most senior first."""
    capacities = [
        opening - payment if tranche.cash_sweep else 0.0
        for tranche, opening, payment in zip(tranches, openings, scheduled)
    ]
    sweeps = allocate_sweep(capacities, sweep_cash)
    return tuple(
        TrancheYear(
            name=tranche.name,
            opening=opening,
            interest=opening * tranche.interest_rate,
            mandatory=payment,
            sweep=sweep,
            # Guards against a -1e-13 balance from float subtraction.
            closing=max(opening - payment - sweep, 0.0),
        )
        for tranche, opening, payment, sweep in zip(tranches, openings, scheduled, sweeps)
    )


def shortfall_cause(year_free_cash_flow: float, mandatory: float, ebitda: float,
                    interest: float) -> str:
    """Why a year needed outside funding, in words, from that year's own figures.

    Three cases: the business itself consumed cash; it generated cash but not
    enough for the scheduled repayments; or both at once.
    """
    negative = (
        f"free cash flow is negative ({year_free_cash_flow:,.1f}, after interest of "
        f"{interest:,.1f} on EBITDA of {ebitda:,.1f})"
    )
    if year_free_cash_flow < 0 and mandatory <= BALANCE_TOLERANCE:
        return negative
    if year_free_cash_flow < 0:
        return f"{negative} and mandatory amortisation of {mandatory:,.1f} also falls due"
    return (
        f"free cash flow of {year_free_cash_flow:,.1f} does not cover mandatory "
        f"amortisation of {mandatory:,.1f}"
    )


def project(deal: Deal) -> tuple[YearResult, ...]:
    """Project each year of the holding period.

    Order of operations within a year:

    1. Revenue grows; EBITDA, D&A, capex and the change in net working
       capital follow from the percentage assumptions. NWC investment is
       ``nwc_pct`` of the *change* in revenue (growth absorbs cash).
    2. Interest = opening balance x rate, per tranche and on the drawn
       revolver, plus the undrawn fee on the revolver's opening unused
       commitment.
    3. Tax on pre-tax profit, then net income.
    4. Free cash flow = net income + D&A - capex - change in NWC. This is
       cash after interest and tax, available for debt repayment.
    5. Mandatory amortisation is paid on every tranche.
    6. If that leaves cash below the minimum balance, the revolver is drawn
       to restore it, up to the unused commitment.
    7. Otherwise cash above the minimum first repays the revolver in full
       (regardless of ``cash_sweep_pct``); ``cash_sweep_pct`` of what is left
       prepays the sweep tranches in seniority order. The rest stays as cash.

    If the revolver cannot cover the gap (or there is none) the year ends
    below the minimum balance, which :func:`pe_monitor.lbo.model.run_lbo`
    reports as a warning. If cash would end below zero the deal is not funded
    and :class:`FundingShortfall` is raised: there is no implicit overdraft.
    """
    tranches = deal.ordered_tranches
    balances = [tranche.amount for tranche in tranches]
    facility = deal.revolver
    commitment = facility.commitment if facility is not None else 0.0
    drawn = 0.0
    cash = deal.minimum_cash
    prior_revenue = deal.ltm_revenue
    years = []

    for i in range(deal.holding_period):
        revenue = prior_revenue * (1 + deal.revenue_growth[i])
        ebitda = revenue * deal.ebitda_margin[i]
        depreciation = revenue * deal.da_pct[i]
        ebit = ebitda - depreciation
        revolver_interest = drawn * facility.interest_rate if facility is not None else 0.0
        undrawn_fee = (
            (commitment - drawn) * facility.undrawn_fee_pct if facility is not None else 0.0
        )
        interest = math.fsum(
            [
                *(balance * tranche.interest_rate for tranche, balance in zip(tranches, balances)),
                revolver_interest,
                undrawn_fee,
            ]
        )
        pre_tax_profit = ebit - interest
        tax = income_tax(pre_tax_profit, deal.tax_rate)
        net_income = pre_tax_profit - tax
        capex = revenue * deal.capex_pct[i]
        change_in_nwc = (revenue - prior_revenue) * deal.nwc_pct[i]
        free_cash_flow = net_income + depreciation - capex - change_in_nwc

        scheduled = [
            mandatory_amortisation(tranche.amount, balance, tranche.amortisation_pct)
            for tranche, balance in zip(tranches, balances)
        ]
        scheduled_total = math.fsum(scheduled)
        cash_before_revolver = cash + free_cash_flow - scheduled_total
        excess_cash = cash_before_revolver - deal.minimum_cash

        draw = repayment = sweep_cash = 0.0
        if excess_cash < -BALANCE_TOLERANCE:
            draw = min(-excess_cash, max(commitment - drawn, 0.0))
            if cash_before_revolver + draw < -BALANCE_TOLERANCE:
                raise FundingShortfall(
                    _shortfall_message(
                        deal, i + 1, cash, free_cash_flow, scheduled_total, draw,
                        shortfall_cause(free_cash_flow, scheduled_total, ebitda, interest),
                    )
                )
        elif excess_cash > 0:
            repayment = min(drawn, excess_cash)
            sweep_cash = (excess_cash - repayment) * deal.cash_sweep_pct

        rows = _tranche_years(tranches, balances, scheduled, sweep_cash)
        sweep_total = math.fsum(row.sweep for row in rows)
        if draw > 0 and draw == -excess_cash:
            closing_cash = deal.minimum_cash  # exactly restored; avoids a 1e-15 residue
        else:
            closing_cash = max(cash_before_revolver + draw - repayment - sweep_total, 0.0)
        closing_drawn = max(drawn + draw - repayment, 0.0)
        total_debt = math.fsum([*(row.closing for row in rows), closing_drawn])

        years.append(
            YearResult(
                year=i + 1,
                revenue=revenue,
                ebitda=ebitda,
                depreciation=depreciation,
                ebit=ebit,
                interest=interest,
                pre_tax_profit=pre_tax_profit,
                tax=tax,
                net_income=net_income,
                capex=capex,
                change_in_nwc=change_in_nwc,
                free_cash_flow=free_cash_flow,
                mandatory_amortisation=scheduled_total,
                cash_sweep=sweep_total,
                opening_cash=cash,
                closing_cash=closing_cash,
                tranches=rows,
                revolver=(
                    None
                    if facility is None
                    else RevolverYear(
                        commitment=commitment,
                        opening=drawn,
                        interest=revolver_interest,
                        undrawn_fee=undrawn_fee,
                        draw=draw,
                        repayment=repayment,
                        closing=closing_drawn,
                    )
                ),
                revolver_draw=draw,
                revolver_repayment=repayment,
                total_debt=total_debt,
                net_debt=total_debt - closing_cash,
                debt_to_ebitda=total_debt / ebitda if ebitda > 0 else None,
                net_debt_to_ebitda=(total_debt - closing_cash) / ebitda if ebitda > 0 else None,
            )
        )
        balances = [row.closing for row in rows]
        drawn = closing_drawn
        cash = closing_cash
        prior_revenue = revenue

    return tuple(years)


def _shortfall_message(
    deal: Deal,
    year: int,
    opening_cash: float,
    free_cash_flow: float,
    scheduled_total: float,
    draw: float,
    cause: str,
) -> str:
    """One-line explanation of an unfunded year: the cash walk, then the cause."""
    walk = f"opening cash of {opening_cash:,.1f} plus free cash flow of {free_cash_flow:,.1f}"
    if scheduled_total > BALANCE_TOLERANCE:
        walk += f" less mandatory amortisation of {scheduled_total:,.1f}"
    before = opening_cash + free_cash_flow - scheduled_total
    if deal.revolver is None:
        facility = "the deal has no revolver"
    elif draw > 0:
        facility = (
            f"the revolver can add only {draw:,.1f} before its commitment of "
            f"{deal.revolver.commitment:,.1f} is fully drawn"
        )
    else:
        facility = f"the revolver commitment of {deal.revolver.commitment:,.1f} is fully drawn"
    return (
        f"funding shortfall in year {year}: {walk} leaves {before:,.1f}, and {facility}, "
        f"so {-(before + draw):,.1f} is unfunded. Cause: {cause}. Reduce debt or "
        f"its scheduled repayments, add or enlarge a revolver, or fund more cash at close."
    )
