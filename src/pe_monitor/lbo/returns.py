"""Exit valuation, sponsor returns and the value-creation bridge."""

from __future__ import annotations

from dataclasses import dataclass

from pe_monitor.lbo.engine import SourcesAndUses, YearResult
from pe_monitor.lbo.irr import irr
from pe_monitor.lbo.models import Deal

#: IRR reported when the sponsor gets nothing back: the whole stake is lost.
TOTAL_LOSS_IRR = -1.0


@dataclass(frozen=True)
class Returns:
    """Exit value and the sponsor's return."""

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
    irr: float | None


@dataclass(frozen=True)
class Bridge:
    """Split of the equity gain; the four components sum to ``total_gain``."""

    ebitda_growth: float
    multiple_expansion: float
    net_debt_reduction: float
    fees: float
    total_gain: float


def compute_returns(deal: Deal, funding: SourcesAndUses, years: tuple[YearResult, ...]) -> Returns:
    """Value the business at exit and compute MOIC and IRR.

    * Exit EV = final-year EBITDA x exit multiple, sold at the end of the
      final year with no exit costs.
    * Exit equity = exit EV - debt outstanding + cash on the balance sheet.
    * The sponsor has two cash flows: equity in at time 0 and proceeds out at
      exit. There are no interim dividends, so cash that is not swept
      accumulates and is collected at exit.
    * Proceeds are floored at zero: equity holders cannot lose more than they
      put in. MOIC = proceeds / equity invested; IRR solves the NPV equation
      for those flows and is -100% when proceeds are zero.
    """
    final = years[-1]
    exit_enterprise_value = final.ebitda * deal.exit_multiple
    exit_equity = exit_enterprise_value - final.net_debt
    proceeds = max(exit_equity, 0.0)
    cash_flows = (-funding.sponsor_equity, *([0.0] * (deal.holding_period - 1)), proceeds)
    return Returns(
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
        irr=TOTAL_LOSS_IRR if proceeds == 0 else irr(cash_flows),
    )


def value_creation_bridge(deal: Deal, funding: SourcesAndUses, returns: Returns) -> Bridge:
    """Attribute the change in equity value to its sources.

    Exit equity - equity invested is split as:

    * EBITDA growth = (exit EBITDA - entry EBITDA) x entry multiple: what the
      profit growth is worth if the market paid the same multiple as at entry.
    * Multiple expansion = (exit multiple - entry multiple) x exit EBITDA: the
      re-rating applied to the profits actually sold. Valuing it on exit
      EBITDA puts the growth-times-re-rating cross term here, the usual
      convention, so the two EV pieces sum exactly to the change in EV.
    * Net debt reduction = net debt at close - net debt at exit: repayment
      plus cash built up, both funded by the company's own cash flow.
    * Fees = minus the fees paid at close. They were funded with equity but
      bought no enterprise value, so they are a day-one loss. With no fees the
      first three components alone equal the gain.

    The gain is measured on exit equity before the zero floor applied to
    sponsor proceeds, so the identity holds even for an underwater deal.
    """
    net_debt_at_close = deal.total_debt - deal.minimum_cash
    fees = funding.uses["Transaction fees"] + funding.uses["Financing fees"]
    return Bridge(
        ebitda_growth=(returns.exit_ebitda - deal.ltm_ebitda) * deal.entry_multiple,
        multiple_expansion=(deal.exit_multiple - deal.entry_multiple) * returns.exit_ebitda,
        net_debt_reduction=net_debt_at_close - returns.exit_net_debt,
        fees=-fees,
        total_gain=returns.exit_equity - funding.sponsor_equity,
    )
