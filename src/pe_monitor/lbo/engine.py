"""LBO mechanics: sources and uses, annual projection and the debt schedule.

Conventions (also listed in the README):

* Annual periods. The deal closes at time 0; every later cash flow falls at a
  year end.
* The target is bought cash-free and debt-free: enterprise value is the price,
  and the minimum operating cash is funded at close as a use of funds.
* Interest is charged on each tranche's **opening** balance. Using the average
  balance would make interest depend on the sweep, which depends on cash flow,
  which depends on interest: a circular reference. The opening-balance basis
  removes the circularity at the cost of slightly overstating interest in
  years with large repayments.
* Tax is ``tax_rate`` times pre-tax profit when that is positive, otherwise
  zero. Losses are not carried forward.
* Fees are paid at close and not capitalised, so they create no tax shield.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from pe_monitor.errors import InputError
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


def project(deal: Deal) -> tuple[YearResult, ...]:
    """Project each year of the holding period.

    Order of operations within a year:

    1. Revenue grows; EBITDA, D&A, capex and the change in net working
       capital follow from the percentage assumptions. NWC investment is
       ``nwc_pct`` of the *change* in revenue (growth absorbs cash).
    2. Interest = opening balance x rate, per tranche.
    3. Tax on pre-tax profit, then net income.
    4. Free cash flow = net income + D&A - capex - change in NWC. This is
       cash after interest and tax, available for debt repayment.
    5. Mandatory amortisation is paid on every tranche.
    6. Cash above the minimum balance, times ``cash_sweep_pct``, prepays the
       sweep tranches in seniority order. Whatever is left stays as cash.

    There is no revolver: if cash flow cannot cover mandatory amortisation the
    cash balance simply falls below the minimum (and can go negative), which
    :func:`pe_monitor.lbo.model.run_lbo` reports as a warning.
    """
    tranches = deal.ordered_tranches
    balances = [tranche.amount for tranche in tranches]
    cash = deal.minimum_cash
    prior_revenue = deal.ltm_revenue
    years = []

    for i in range(deal.holding_period):
        revenue = prior_revenue * (1 + deal.revenue_growth[i])
        ebitda = revenue * deal.ebitda_margin[i]
        depreciation = revenue * deal.da_pct[i]
        ebit = ebitda - depreciation
        interest = math.fsum(
            balance * tranche.interest_rate for tranche, balance in zip(tranches, balances)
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
        excess_cash = cash + free_cash_flow - scheduled_total - deal.minimum_cash
        rows = _tranche_years(
            tranches, balances, scheduled, max(excess_cash, 0.0) * deal.cash_sweep_pct
        )
        sweep_total = math.fsum(row.sweep for row in rows)
        closing_cash = cash + free_cash_flow - scheduled_total - sweep_total
        total_debt = math.fsum(row.closing for row in rows)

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
                total_debt=total_debt,
                net_debt=total_debt - closing_cash,
                debt_to_ebitda=total_debt / ebitda if ebitda > 0 else None,
                net_debt_to_ebitda=(total_debt - closing_cash) / ebitda if ebitda > 0 else None,
            )
        )
        balances = [row.closing for row in rows]
        cash = closing_cash
        prior_revenue = revenue

    return tuple(years)
