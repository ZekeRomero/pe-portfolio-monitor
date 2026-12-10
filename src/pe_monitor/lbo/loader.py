"""Read a deal YAML file into a validated :class:`Deal`."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import yaml

from pe_monitor.errors import InputError
from pe_monitor.lbo.models import (
    AnalysisSpec,
    Deal,
    DealCovenants,
    Revolver,
    Scenario,
    SensitivitySpec,
    Tranche,
    validate_deal,
)

_TOP_KEYS = {
    "name",
    "unit",
    "entry",
    "debt",
    "revolver",
    "operations",
    "exit",
    "cash_sweep_pct",
    "sensitivity",
    "scenarios",
    "covenants",
    "analysis",
}
#: Scenario keys use the same names as the ``operations`` section.
_SCENARIO_KEYS = {
    "revenue_growth": "revenue_growth",
    "ebitda_margin": "ebitda_margin",
    "capex_pct_revenue": "capex_pct",
    "nwc_pct_revenue_change": "nwc_pct",
    "da_pct_revenue": "da_pct",
}
_COVENANT_KEYS = {"max_net_leverage", "min_interest_cover"}
_ANALYSIS_KEYS = {"target_irr", "debt_capacity_min_cover", "debt_capacity_case"}
_REVOLVER_KEYS = {"commitment", "interest_rate", "undrawn_fee_pct"}
_ENTRY_KEYS = {
    "ltm_revenue",
    "ltm_ebitda",
    "entry_multiple",
    "transaction_fee_pct",
    "financing_fee_pct",
    "minimum_cash",
}
_TRANCHE_KEYS = {
    "name",
    "amount",
    "ebitda_multiple",
    "interest_rate",
    "amortisation_pct",
    "cash_sweep",
    "seniority",
}
_OPERATIONS_KEYS = {
    "revenue_growth",
    "ebitda_margin",
    "capex_pct_revenue",
    "nwc_pct_revenue_change",
    "da_pct_revenue",
    "tax_rate",
}
_EXIT_KEYS = {"holding_period", "exit_multiple"}
_SENSITIVITY_KEYS = {
    "entry_multiple_step",
    "exit_multiple_step",
    "revenue_growth_step",
    "steps_each_side",
}


def load_deal(path: Path) -> Deal:
    """Parse and validate a deal file. Raises :class:`InputError` with the reason."""
    if not path.is_file():
        raise InputError(f"deal file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise InputError(f"{path.name}: invalid YAML: {exc}") from None
    deal = parse_deal(raw)
    validate_deal(deal)
    return deal


def parse_deal(raw: Any) -> Deal:
    """Build a :class:`Deal` from parsed YAML, checking structure and types."""
    top = _section(raw, "deal file", _TOP_KEYS, required=("entry", "debt", "operations", "exit"))
    entry = _section(
        top["entry"], "entry", _ENTRY_KEYS, required=("ltm_revenue", "ltm_ebitda", "entry_multiple")
    )
    operations = _section(
        top["operations"], "operations", _OPERATIONS_KEYS, required=tuple(sorted(_OPERATIONS_KEYS))
    )
    exit_ = _section(top["exit"], "exit", _EXIT_KEYS, required=("holding_period", "exit_multiple"))
    holding_period = exit_["holding_period"]
    if isinstance(holding_period, bool) or not isinstance(holding_period, int):
        raise InputError("exit: holding_period must be a whole number of years")
    ltm_ebitda = _number(entry["ltm_ebitda"], "entry: ltm_ebitda")

    return Deal(
        name=str(top.get("name", "Unnamed deal")),
        unit=str(top.get("unit", "")),
        ltm_revenue=_number(entry["ltm_revenue"], "entry: ltm_revenue"),
        ltm_ebitda=ltm_ebitda,
        entry_multiple=_number(entry["entry_multiple"], "entry: entry_multiple"),
        transaction_fee_pct=_number(
            entry.get("transaction_fee_pct", 0.0), "entry: transaction_fee_pct"
        ),
        financing_fee_pct=_number(entry.get("financing_fee_pct", 0.0), "entry: financing_fee_pct"),
        minimum_cash=_number(entry.get("minimum_cash", 0.0), "entry: minimum_cash"),
        tranches=_parse_tranches(top["debt"], ltm_ebitda),
        revolver=_parse_revolver(top.get("revolver")),
        revenue_growth=_by_year(operations["revenue_growth"], "revenue_growth", holding_period),
        ebitda_margin=_by_year(operations["ebitda_margin"], "ebitda_margin", holding_period),
        capex_pct=_by_year(operations["capex_pct_revenue"], "capex_pct_revenue", holding_period),
        nwc_pct=_by_year(
            operations["nwc_pct_revenue_change"], "nwc_pct_revenue_change", holding_period
        ),
        da_pct=_by_year(operations["da_pct_revenue"], "da_pct_revenue", holding_period),
        tax_rate=_number(operations["tax_rate"], "operations: tax_rate"),
        holding_period=holding_period,
        exit_multiple=_number(exit_["exit_multiple"], "exit: exit_multiple"),
        cash_sweep_pct=_number(top.get("cash_sweep_pct", 1.0), "cash_sweep_pct"),
        sensitivity=_parse_sensitivity(top.get("sensitivity")),
        scenarios=_parse_scenarios(top.get("scenarios"), holding_period),
        covenants=_parse_covenants(top.get("covenants")),
        analysis=_parse_analysis(top.get("analysis")),
    )


def _section(raw: Any, where: str, allowed: set[str], required: tuple[str, ...]) -> dict[str, Any]:
    """Check a mapping for unknown and missing keys so typos fail loudly."""
    if not isinstance(raw, dict):
        raise InputError(f"{where}: expected a mapping")
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise InputError(f"{where}: unknown key(s): {', '.join(map(str, unknown))}")
    missing = [key for key in required if key not in raw]
    if missing:
        raise InputError(f"{where}: missing key(s): {', '.join(missing)}")
    return raw


def _number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise InputError(f"{where} must be a number, got {value!r}")
    return float(value)


def _by_year(value: Any, name: str, holding_period: int) -> tuple[float, ...]:
    """Accept one number (applied to every year) or a list with one value per year.

    A list shorter than the holding period is passed through unchanged so that
    :func:`validate_deal` reports it; a longer one is cut to the years used.
    """
    if isinstance(value, list):
        numbers = tuple(_number(item, f"operations: {name}") for item in value)
        return numbers[: max(holding_period, 0)] if len(numbers) > holding_period else numbers
    return (_number(value, f"operations: {name}"),) * max(holding_period, 0)


def _parse_tranches(raw: Any, ltm_ebitda: float) -> tuple[Tranche, ...]:
    if not isinstance(raw, list):
        raise InputError("debt: expected a list of tranches")
    tranches = []
    for position, item in enumerate(raw, start=1):
        where = f"debt tranche #{position}"
        entry = _section(item, where, _TRANCHE_KEYS, required=("name", "interest_rate"))
        where = f"debt tranche {entry['name']!r}"
        if ("amount" in entry) == ("ebitda_multiple" in entry):
            raise InputError(f"{where}: give exactly one of 'amount' or 'ebitda_multiple'")
        if "amount" in entry:
            amount = _number(entry["amount"], f"{where}: amount")
        else:
            amount = _number(entry["ebitda_multiple"], f"{where}: ebitda_multiple") * ltm_ebitda
        cash_sweep = entry.get("cash_sweep", False)
        seniority = entry.get("seniority", position)
        if not isinstance(cash_sweep, bool):
            raise InputError(f"{where}: cash_sweep must be true or false")
        if isinstance(seniority, bool) or not isinstance(seniority, int):
            raise InputError(f"{where}: seniority must be a whole number")
        tranches.append(
            Tranche(
                name=str(entry["name"]),
                amount=amount,
                interest_rate=_number(entry["interest_rate"], f"{where}: interest_rate"),
                amortisation_pct=_number(
                    entry.get("amortisation_pct", 0.0), f"{where}: amortisation_pct"
                ),
                cash_sweep=cash_sweep,
                seniority=seniority,
            )
        )
    return tuple(tranches)


def _parse_revolver(raw: Any) -> Revolver | None:
    """The optional ``revolver`` section; leaving it out means no facility."""
    if raw is None:
        return None
    entry = _section(raw, "revolver", _REVOLVER_KEYS, required=("commitment", "interest_rate"))
    return Revolver(
        commitment=_number(entry["commitment"], "revolver: commitment"),
        interest_rate=_number(entry["interest_rate"], "revolver: interest_rate"),
        undrawn_fee_pct=_number(entry.get("undrawn_fee_pct", 0.0), "revolver: undrawn_fee_pct"),
    )


def _parse_sensitivity(raw: Any) -> SensitivitySpec:
    if raw is None:
        return SensitivitySpec()
    entry = _section(raw, "sensitivity", _SENSITIVITY_KEYS, required=())
    values: dict[str, Any] = {}
    for key, value in entry.items():
        if key == "steps_each_side":
            if isinstance(value, bool) or not isinstance(value, int):
                raise InputError("sensitivity: steps_each_side must be a whole number")
            values[key] = value
        else:
            values[key] = _number(value, f"sensitivity: {key}")
    return SensitivitySpec(**values)


def _parse_scenarios(raw: Any, holding_period: int) -> tuple[Scenario, ...]:
    """``scenarios: {name: {operations keys to override}}``; absent means none."""
    if raw is None:
        return ()
    if not isinstance(raw, dict):
        raise InputError("scenarios: expected a mapping of name to overrides")
    scenarios = []
    for name, entry in raw.items():
        where = f"scenario {name!r}"
        fields = _section(entry, where, set(_SCENARIO_KEYS), required=())
        scenarios.append(
            Scenario(
                name=str(name),
                overrides={
                    _SCENARIO_KEYS[key]: _by_year(value, key, holding_period)
                    for key, value in fields.items()
                },
            )
        )
    return tuple(scenarios)


def _parse_covenants(raw: Any) -> DealCovenants:
    if raw is None:
        return DealCovenants()
    entry = _section(raw, "covenants", _COVENANT_KEYS, required=())
    return DealCovenants(**{k: _number(v, f"covenants: {k}") for k, v in entry.items()})


def _parse_analysis(raw: Any) -> AnalysisSpec:
    if raw is None:
        return AnalysisSpec()
    entry = _section(raw, "analysis", _ANALYSIS_KEYS, required=())
    case = entry.get("debt_capacity_case")
    return AnalysisSpec(
        target_irr=(
            None if "target_irr" not in entry
            else _number(entry["target_irr"], "analysis: target_irr")
        ),
        debt_capacity_min_cover=(
            None if "debt_capacity_min_cover" not in entry
            else _number(entry["debt_capacity_min_cover"], "analysis: debt_capacity_min_cover")
        ),
        debt_capacity_case=None if case is None else str(case),
    )
