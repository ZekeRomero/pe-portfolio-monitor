"""Run the whole LBO: funding, projection, returns, bridge, sensitivities."""

from __future__ import annotations

from dataclasses import dataclass

from pe_monitor.lbo.engine import (
    BALANCE_TOLERANCE,
    SourcesAndUses,
    YearResult,
    build_sources_and_uses,
    project,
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
    """Describe results that are arithmetically valid but financially broken."""
    warnings = []
    for year in years:
        if year.closing_cash < -BALANCE_TOLERANCE:
            warnings.append(
                f"Year {year.year}: cash is negative ({year.closing_cash:,.1f}). Cash flow did "
                f"not cover mandatory amortisation and the model has no revolver."
            )
        elif year.closing_cash < deal.minimum_cash - BALANCE_TOLERANCE:
            warnings.append(
                f"Year {year.year}: cash of {year.closing_cash:,.1f} is below the minimum "
                f"balance of {deal.minimum_cash:,.1f}."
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
