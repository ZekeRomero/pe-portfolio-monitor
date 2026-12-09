"""Exit valuation, sponsor returns and the value-creation bridge."""

from __future__ import annotations

import math
from dataclasses import dataclass

from pe_monitor.lbo.engine import SourcesAndUses, YearResult
from pe_monitor.lbo.models import Deal

#: IRR reported when the sponsor gets nothing back: the whole stake is lost.
TOTAL_LOSS_IRR = -1.0
#: The bridge's "% of gain" column is only shown when the total gain is at
#: least this fraction of the equity invested. Below that (and for any loss)
#: the shares are ratios to a denominator near zero or of the wrong sign:
#: figures such as "-2,400% of gain" that say nothing.
MIN_GAIN_FOR_SHARES = 0.01


@dataclass(frozen=True)
class Returns:
    """Exit value and the sponsor's return."""

    exit_revenue: float
    exit_ebitda: float
    exit_enterprise_value: float
    exit_debt: float
    exit_cash: float
    exit_net_debt: float
    exit_equity: float
    sponsor_equity: float
    sponsor_proceeds: float
    cash_flows: tuple[float, ...]
    moic: float
    irr: float
    #: Lowest exit multiple at which the sponsor gets its money back (1.0x
    #: MOIC); ``None`` when exit EBITDA is not positive.
    breakeven_exit_multiple: float | None


@dataclass(frozen=True)
class Bridge:
    """Split of the equity gain.

    ``revenue_growth + margin_expansion`` equals ``ebitda_growth`` (kept as a
    subtotal), and ``ebitda_growth + multiple_expansion + net_debt_reduction +
    fees`` equals ``total_gain``.
    """

    revenue_growth: float
    margin_expansion: float
    ebitda_growth: float
    multiple_expansion: float
    net_debt_reduction: float
    fees: float
    total_gain: float
    #: False when the gain is negative or too close to zero for each piece's
    #: share of it to mean anything (see :data:`MIN_GAIN_FOR_SHARES`).
    shares_meaningful: bool


def sponsor_irr(invested: float, proceeds: float, years: int) -> float:
    """IRR of one outflow at time 0 and one inflow ``years`` later.

    With only two flows the NPV equation solves directly:
    ``invested = proceeds / (1 + r) ** years`` gives
    ``r = (proceeds / invested) ** (1 / years) - 1``, i.e. MOIC annualised.
    Nothing is searched for, so a near-total loss has its true rate (a MOIC of
    0.005x over one year is -99.5%) and exactly zero proceeds is -100%.
    """
    if proceeds <= 0:
        return TOTAL_LOSS_IRR
    return (proceeds / invested) ** (1 / years) - 1


def breakeven_exit_multiple(
    sponsor_equity: float, exit_net_debt: float, exit_ebitda: float
) -> float | None:
    """Exit multiple at which exit equity equals the equity invested.

    Exit equity = exit EBITDA x multiple - net debt at exit, and neither exit
    EBITDA nor net debt depends on the exit multiple, so setting exit equity
    equal to the equity invested gives
    ``multiple = (equity invested + net debt at exit) / exit EBITDA``.
    Any lower multiple returns less than 1.0x. Undefined when exit EBITDA is
    not positive (no multiple of it can repay anyone).
    """
    if exit_ebitda <= 0:
        return None
    return (sponsor_equity + exit_net_debt) / exit_ebitda


def compute_returns(deal: Deal, funding: SourcesAndUses, years: tuple[YearResult, ...]) -> Returns:
    """Value the business at exit and compute MOIC and IRR.

    * Exit EV = final-year EBITDA x exit multiple, sold at the end of the
      final year with no exit costs.
    * Exit equity = exit EV - debt outstanding (term debt and any drawn
      revolver) + cash on the balance sheet.
    * The sponsor has two cash flows: equity in at time 0 and proceeds out at
      exit. There are no interim dividends, so cash that is not swept
      accumulates and is collected at exit.
    * Proceeds are floored at zero: equity holders cannot lose more than they
      put in. MOIC = proceeds / equity invested; IRR is the closed form
      ``MOIC ** (1 / years) - 1`` (see :func:`sponsor_irr`), which is -100%
      only when proceeds are exactly zero.
    """
    final = years[-1]
    exit_enterprise_value = final.ebitda * deal.exit_multiple
    exit_equity = exit_enterprise_value - final.net_debt
    proceeds = max(exit_equity, 0.0)
    cash_flows = (-funding.sponsor_equity, *([0.0] * (deal.holding_period - 1)), proceeds)
    return Returns(
        exit_revenue=final.revenue,
        exit_ebitda=final.ebitda,
        exit_enterprise_value=exit_enterprise_value,
        exit_debt=final.total_debt,
        exit_cash=final.closing_cash,
        exit_net_debt=final.net_debt,
        exit_equity=exit_equity,
        sponsor_equity=funding.sponsor_equity,
        sponsor_proceeds=proceeds,
        cash_flows=cash_flows,
        moic=proceeds / funding.sponsor_equity,
        irr=sponsor_irr(funding.sponsor_equity, proceeds, deal.holding_period),
        breakeven_exit_multiple=breakeven_exit_multiple(
            funding.sponsor_equity, final.net_debt, final.ebitda
        ),
    )


def value_creation_bridge(deal: Deal, funding: SourcesAndUses, returns: Returns) -> Bridge:
    """Attribute the change in equity value to its sources.

    Exit equity - equity invested is split as:

    * Revenue growth = (exit revenue - entry revenue) x entry margin x entry
      multiple: the extra sales at the margin and multiple the sponsor bought.
    * Margin expansion = (exit margin - entry margin) x exit revenue x entry
      multiple: the change in margin applied to the sales actually sold.
    * Multiple expansion = (exit multiple - entry multiple) x exit EBITDA: the
      re-rating applied to the profits actually sold.
    * Net debt reduction = net debt at close - net debt at exit: repayment
      plus cash built up, both funded by the company's own cash flow.
    * Fees = minus the fees paid at close. They were funded with equity but
      bought no enterprise value, so they are a day-one loss.

    Cross-term convention: each later driver is valued on the *exit* level of
    the earlier ones. The growth-times-margin cross term (change in revenue x
    change in margin) therefore sits in margin expansion, and the
    EBITDA-times-re-rating cross term in multiple expansion. That is one
    common convention, not the only one; its merit is that nothing is left
    over: revenue growth + margin expansion is exactly the change in EBITDA x
    entry multiple, and adding multiple expansion gives exactly the change in
    enterprise value.

    The gain is measured on exit equity before the zero floor applied to
    sponsor proceeds, so the identity holds even for an underwater deal.
    """
    net_debt_at_close = deal.total_debt - deal.minimum_cash
    fees = funding.uses["Transaction fees"] + funding.uses["Financing fees"]
    entry_margin = deal.ltm_ebitda / deal.ltm_revenue
    exit_margin = returns.exit_ebitda / returns.exit_revenue
    revenue_growth = (returns.exit_revenue - deal.ltm_revenue) * entry_margin * deal.entry_multiple
    margin_expansion = (exit_margin - entry_margin) * returns.exit_revenue * deal.entry_multiple
    total_gain = returns.exit_equity - funding.sponsor_equity
    return Bridge(
        revenue_growth=revenue_growth,
        margin_expansion=margin_expansion,
        ebitda_growth=math.fsum([revenue_growth, margin_expansion]),
        multiple_expansion=(deal.exit_multiple - deal.entry_multiple) * returns.exit_ebitda,
        net_debt_reduction=net_debt_at_close - returns.exit_net_debt,
        fees=-fees,
        total_gain=total_gain,
        shares_meaningful=total_gain >= MIN_GAIN_FOR_SHARES * funding.sponsor_equity,
    )
