"""Run the whole LBO: funding, projection, returns, bridge, sensitivities."""

from __future__ import annotations

from dataclasses import dataclass

from pe_monitor.lbo.engine import (
    BALANCE_TOLERANCE,
    SourcesAndUses,
    YearResult,
    build_sources_and_uses,
    project,
    shortfall_cause,
)
from pe_monitor.lbo.models import Deal, validate_deal
from pe_monitor.lbo.returns import Bridge, Returns, compute_returns, value_creation_bridge
from pe_monitor.lbo.sensitivity import SensitivityTable, entry_exit_table, growth_exit_table


@dataclass(frozen=True)
class LboResult:
    """Full model output. ``warnings`` lists outcomes a reader should not miss."""

    deal: Deal
    entry_debt_to_ebitda: float
    sources_and_uses: SourcesAndUses
    years: tuple[YearResult, ...]
    returns: Returns
    bridge: Bridge
    sensitivities: tuple[SensitivityTable, ...]
    warnings: tuple[str, ...]


def model_warnings(deal: Deal, years: tuple[YearResult, ...], returns: Returns) -> tuple[str, ...]:
    """Describe results that are arithmetically valid but need a reader's attention.

    A year that needed outside cash is reported with its actual cause (negative
    free cash flow, amortisation that cash flow did not cover, or both), taken
    from that year's figures by :func:`pe_monitor.lbo.engine.shortfall_cause`.
    A year in which cash would have gone below zero never reaches this point:
    :func:`project` raises ``FundingShortfall`` instead.
    """
    warnings = []
    for year in years:
        cause = shortfall_cause(
            year.free_cash_flow, year.mandatory_amortisation, year.ebitda, year.interest
        )
        if year.revolver_draw > BALANCE_TOLERANCE and year.revolver is not None:
            warnings.append(
                f"Year {year.year}: revolver drawn by {year.revolver_draw:,.1f} (balance "
                f"{year.revolver.closing:,.1f} of a {year.revolver.commitment:,.1f} "
                f"commitment) because {cause}."
            )
        if year.closing_cash < deal.minimum_cash - BALANCE_TOLERANCE:
            facility = (
                "the deal has no revolver" if year.revolver is None
                else "the revolver is fully drawn"
            )
            warnings.append(
                f"Year {year.year}: cash of {year.closing_cash:,.1f} is below the minimum "
                f"balance of {deal.minimum_cash:,.1f} because {cause}, and {facility}."
            )
    if returns.exit_equity <= 0:
        warnings.append(
            f"Exit equity is {returns.exit_equity:,.1f}: net debt exceeds exit enterprise "
            f"value, so sponsor proceeds are zero."
        )
    return tuple(warnings)


def run_lbo(deal: Deal) -> LboResult:
    """Validate ``deal`` and compute every output. Raises ``InputError`` if invalid."""
    validate_deal(deal)
    funding = build_sources_and_uses(deal)
    years = project(deal)
    returns = compute_returns(deal, funding, years)
    return LboResult(
        deal=deal,
        entry_debt_to_ebitda=deal.total_debt / deal.ltm_ebitda,
        sources_and_uses=funding,
        years=years,
        returns=returns,
        bridge=value_creation_bridge(deal, funding, returns),
        sensitivities=(entry_exit_table(deal), growth_exit_table(deal)),
        warnings=model_warnings(deal, years, returns),
    )
