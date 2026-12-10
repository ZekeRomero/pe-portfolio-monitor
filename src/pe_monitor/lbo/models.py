"""Deal inputs for the LBO model and their validation."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from pe_monitor.errors import InputError

#: Label of the revolving facility in schedules and reports.
REVOLVER_NAME = "Revolver"


@dataclass(frozen=True)
class Tranche:
    """One debt instrument.

    ``amortisation_pct`` is the share of the *original* principal repaid each
    year (the usual term-loan convention, e.g. 1% a year on a term loan B), so
    the scheduled payment stays level as the balance falls.
    """

    name: str
    amount: float
    interest_rate: float
    amortisation_pct: float
    cash_sweep: bool
    seniority: int


@dataclass(frozen=True)
class Revolver:
    """A revolving credit facility that funds cash shortfalls after close.

    It is undrawn at close. ``interest_rate`` is charged on the drawn balance
    and ``undrawn_fee_pct`` on the unused part of the ``commitment``, both on
    opening balances.
    """

    commitment: float
    interest_rate: float
    undrawn_fee_pct: float = 0.0


@dataclass(frozen=True)
class SensitivitySpec:
    """Step sizes for the sensitivity grids; each axis is base +/- steps * step."""

    entry_multiple_step: float = 1.0
    exit_multiple_step: float = 1.0
    revenue_growth_step: float = 0.01
    steps_each_side: int = 2


#: Operating assumptions a named scenario may override, by ``Deal`` field.
SCENARIO_FIELDS = ("revenue_growth", "ebitda_margin", "capex_pct", "nwc_pct", "da_pct")


@dataclass(frozen=True)
class Scenario:
    """A named operating case: per-year overrides of the base assumptions.

    Only operating assumptions change; price, debt and exit multiple stay as
    in the base case, so the cases differ in what the business does, not in
    how the deal is struck.
    """

    name: str
    overrides: dict[str, tuple[float, ...]]


@dataclass(frozen=True)
class DealCovenants:
    """Maintenance covenants projected year by year on the LBO schedule.

    Same definitions as the monitoring side: net debt / EBITDA at most
    ``max_net_leverage``; EBITDA / interest at least ``min_interest_cover``.
    """

    max_net_leverage: float | None = None
    min_interest_cover: float | None = None


@dataclass(frozen=True)
class AnalysisSpec:
    """Inputs for the scenario analysis; every field is optional."""

    #: IRR the solve-for-price searches for.
    target_irr: float | None = None
    #: Interest-cover floor for the debt-capacity calculation (defaults to
    #: the ``min_interest_cover`` covenant).
    debt_capacity_min_cover: float | None = None
    #: Case used for debt capacity; ``downside`` if that case exists, else base.
    debt_capacity_case: str | None = None


@dataclass(frozen=True)
class Deal:
    """All assumptions for one transaction.

    Per-year assumptions are tuples indexed from year 1 and hold at least
    ``holding_period`` values. Rates and percentages are decimals.
    """

    name: str
    ltm_revenue: float
    ltm_ebitda: float
    entry_multiple: float
    tranches: tuple[Tranche, ...]
    revenue_growth: tuple[float, ...]
    ebitda_margin: tuple[float, ...]
    capex_pct: tuple[float, ...]
    nwc_pct: tuple[float, ...]
    da_pct: tuple[float, ...]
    tax_rate: float
    holding_period: int
    exit_multiple: float
    transaction_fee_pct: float = 0.0
    financing_fee_pct: float = 0.0
    minimum_cash: float = 0.0
    cash_sweep_pct: float = 1.0
    unit: str = ""
    revolver: Revolver | None = None
    sensitivity: SensitivitySpec = field(default_factory=SensitivitySpec)
    #: Optional named operating cases, run beside the base case.
    scenarios: tuple[Scenario, ...] = ()
    covenants: DealCovenants = field(default_factory=DealCovenants)
    analysis: AnalysisSpec = field(default_factory=AnalysisSpec)

    @property
    def total_debt(self) -> float:
        return math.fsum(tranche.amount for tranche in self.tranches)

    @property
    def ordered_tranches(self) -> tuple[Tranche, ...]:
        """Tranches from most to least senior (lowest ``seniority`` first)."""
        return tuple(sorted(self.tranches, key=lambda tranche: tranche.seniority))


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise InputError(message)


def _validate_tranches(tranches: tuple[Tranche, ...]) -> None:
    _require(len(tranches) > 0, "debt: tranche list is empty (use amount 0 for an all-equity deal)")
    names = [tranche.name for tranche in tranches]
    _require(len(set(names)) == len(names), "debt: tranche names must be unique")
    ranks = [tranche.seniority for tranche in tranches]
    _require(
        len(set(ranks)) == len(ranks),
        "debt: each tranche needs a distinct seniority so the sweep order is unambiguous",
    )
    for tranche in tranches:
        where = f"debt tranche {tranche.name!r}"
        _require(tranche.amount >= 0, f"{where}: amount must not be negative")
        _require(0 <= tranche.interest_rate < 1, f"{where}: interest_rate must be in [0, 1)")
        _require(
            0 <= tranche.amortisation_pct <= 1, f"{where}: amortisation_pct must be in [0, 1]"
        )


def _validate_revolver(revolver: Revolver | None) -> None:
    if revolver is None:
        return
    _require(revolver.commitment >= 0, "revolver: commitment must not be negative")
    _require(0 <= revolver.interest_rate < 1, "revolver: interest_rate must be in [0, 1)")
    _require(0 <= revolver.undrawn_fee_pct < 1, "revolver: undrawn_fee_pct must be in [0, 1)")
    _require(
        math.isfinite(revolver.commitment), "revolver: commitment must be a finite number"
    )


def _validate_year_lists(deal: Deal) -> None:
    year_lists = {
        "revenue_growth": deal.revenue_growth,
        "ebitda_margin": deal.ebitda_margin,
        "capex_pct_revenue": deal.capex_pct,
        "nwc_pct_revenue_change": deal.nwc_pct,
        "da_pct_revenue": deal.da_pct,
    }
    for name, values in year_lists.items():
        _require(
            len(values) >= deal.holding_period,
            f"{name}: has {len(values)} value(s) but the holding period is "
            f"{deal.holding_period} years",
        )
    years = range(deal.holding_period)
    _require(all(deal.revenue_growth[i] > -1 for i in years), "revenue_growth: must be above -100%")
    _require(all(deal.ebitda_margin[i] <= 1 for i in years), "ebitda_margin: must not exceed 100%")
    _require(all(deal.capex_pct[i] >= 0 for i in years), "capex_pct_revenue: must not be negative")
    _require(all(deal.da_pct[i] >= 0 for i in years), "da_pct_revenue: must not be negative")


def validate_deal(deal: Deal) -> None:
    """Raise :class:`InputError` for assumptions the model cannot sensibly run on.

    These checks sit on the dataclass rather than in the YAML loader so that a
    deal built in code, or perturbed by the sensitivity grid, gets the same
    protection as one read from a file.
    """
    _require(deal.ltm_revenue > 0, "entry ltm_revenue must be positive")
    _require(
        deal.ltm_ebitda > 0,
        "entry ltm_ebitda must be positive: a purchase price set as a multiple of "
        "negative or zero EBITDA has no meaning",
    )
    _require(deal.entry_multiple > 0, "entry_multiple must be positive")
    _require(deal.exit_multiple > 0, "exit_multiple must be positive")
    _require(deal.transaction_fee_pct >= 0, "transaction_fee_pct must not be negative")
    _require(deal.financing_fee_pct >= 0, "financing_fee_pct must not be negative")
    _require(deal.minimum_cash >= 0, "minimum_cash must not be negative")
    _require(0 <= deal.tax_rate < 1, "tax_rate must be in [0, 1)")
    _require(0 <= deal.cash_sweep_pct <= 1, "cash_sweep_pct must be in [0, 1]")
    _require(
        isinstance(deal.holding_period, int) and deal.holding_period >= 1,
        "holding_period must be a whole number of years, at least 1",
    )
    _validate_tranches(deal.tranches)
    _validate_revolver(deal.revolver)
    _require(
        deal.revolver is None or all(t.name != REVOLVER_NAME for t in deal.tranches),
        f"debt: a tranche cannot be named {REVOLVER_NAME!r} when the deal has a revolver",
    )
    _validate_year_lists(deal)
    _require(
        deal.sensitivity.steps_each_side >= 1, "sensitivity steps_each_side must be at least 1"
    )
    for step_name in ("entry_multiple_step", "exit_multiple_step", "revenue_growth_step"):
        _require(getattr(deal.sensitivity, step_name) > 0, f"sensitivity {step_name} must be > 0")
    _validate_analysis(deal)


def _validate_analysis(deal: Deal) -> None:
    names = [scenario.name for scenario in deal.scenarios]
    _require(len(set(names)) == len(names), "scenarios: names must be unique")
    _require("base" not in names, "scenarios: 'base' is the deal itself; choose another name")
    for scenario in deal.scenarios:
        for name, values in scenario.overrides.items():
            _require(name in SCENARIO_FIELDS, f"scenario {scenario.name!r}: unknown field {name}")
            _require(
                len(values) >= deal.holding_period,
                f"scenario {scenario.name!r}: {name} needs {deal.holding_period} values",
            )
    for name in ("max_net_leverage", "min_interest_cover"):
        limit = getattr(deal.covenants, name)
        _require(limit is None or limit > 0, f"covenants: {name} must be positive")
    spec = deal.analysis
    _require(
        spec.target_irr is None or spec.target_irr > -1, "analysis: target_irr must be above -100%"
    )
    _require(
        spec.debt_capacity_min_cover is None or spec.debt_capacity_min_cover > 0,
        "analysis: debt_capacity_min_cover must be positive",
    )
    _require(
        spec.debt_capacity_case in (None, "base", *names),
        f"analysis: debt_capacity_case {spec.debt_capacity_case!r} is not a scenario",
    )
