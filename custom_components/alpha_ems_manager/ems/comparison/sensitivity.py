"""Sensitivity of the annual contract result (pure Python).

Two scenario families built on :func:`simulate_annual_cost`:

* Volatility scaling: the deviation of every quarter's market price around the
  series mean is multiplied by a factor, so the mean is preserved. The mean is
  the mean over the whole series; seasonal structure is ignored (a winter
  quarter and a summer quarter are scaled around the same annual mean).
  Negative prices can appear after scaling; the simulator accepts them.
* Conflicting values: for a component with published conflicting values the
  simulation is re-run with each alternative and the spread is reported.
  The registry profile does not carry alternatives, so the caller supplies
  them per contract and per component name (``kind`` or ``kind#2``).

Every contract has its own import/export flows, because a per-contract LP
re-run dispatches differently. The output is a small table (contracts x
scenarios) with a low and a high total per scenario: no per-quarter data, no
ranking and no advice text.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date

from ..tariffs.registry import Profile
from ..tariffs.rules import DUTCH_RULES, RuleSet
from .simulator import simulate_annual_cost

DEFAULT_FACTORS: tuple[float, ...] = (0.5, 1.0, 1.5)
BASE_LABEL = "base"


@dataclass(frozen=True, slots=True)
class ContractCase:
    """One contract with the quarter flows of its own dispatch."""

    profile: Profile
    import_kwh: Sequence[float]
    export_kwh: Sequence[float]


@dataclass(frozen=True, slots=True)
class ScenarioRange:
    """Net result range in EUR for one scenario of one contract."""

    label: str
    low: float
    high: float
    conflict: bool


def scale_volatility(market: Sequence[float], factor: float) -> list[float]:
    """Return ``mean + factor * (price - mean)`` for every quarter."""
    if not market:
        return []
    mean = sum(market) / len(market)
    return [mean + factor * (m - mean) for m in market]


def _simulate(case: ContractCase, market, years, local_date, **kwargs):
    return simulate_annual_cost(
        case.profile,
        local_date=local_date,
        market=market,
        import_kwh=case.import_kwh,
        export_kwh=case.export_kwh,
        years=years,
        **kwargs,
    )


def volatility_sensitivity(
    contracts: Mapping[str, ContractCase],
    *,
    local_date: date,
    market: Sequence[float],
    years: Sequence[int],
    factors: Sequence[float] = DEFAULT_FACTORS,
    confirmed_conditions: Collection[str] = frozenset(),
    battery_double_tax_correction_eur: float = 0.0,
    overlapping_conditions: Collection[str] = frozenset(),
    energy_tax_alt_eur_kwh: float | None = None,
    rule_set: RuleSet = DUTCH_RULES,
    quarter_dates: Sequence[date] | None = None,
) -> dict[str, tuple[ScenarioRange, ...]]:
    """Per contract, one range per volatility factor (label ``x<factor>``)."""
    kwargs = {
        "confirmed_conditions": confirmed_conditions,
        "battery_double_tax_correction_eur": battery_double_tax_correction_eur,
        "overlapping_conditions": overlapping_conditions,
        "energy_tax_alt_eur_kwh": energy_tax_alt_eur_kwh,
        "rule_set": rule_set,
        "quarter_dates": quarter_dates,
    }
    table: dict[str, tuple[ScenarioRange, ...]] = {}
    for name, case in contracts.items():
        rows = []
        for factor in factors:
            scaled = market if factor == 1.0 else scale_volatility(market, factor)
            res = _simulate(case, scaled, years, local_date, **kwargs)
            rows.append(
                ScenarioRange(
                    f"x{factor:g}", res.total_low, res.total_high, res.provisional
                )
            )
        table[name] = tuple(rows)
    return table


def _component_names(profile: Profile) -> dict[str, int]:
    seen: dict[str, int] = {}
    names: dict[str, int] = {}
    for idx, comp in enumerate(profile.components):
        seen[comp.kind] = seen.get(comp.kind, 0) + 1
        n = seen[comp.kind]
        names[comp.kind if n == 1 else f"{comp.kind}#{n}"] = idx
    return names


def conflict_sensitivity(
    contracts: Mapping[str, ContractCase],
    conflicts: Mapping[str, Mapping[str, Sequence[float]]],
    *,
    local_date: date,
    market: Sequence[float],
    years: Sequence[int],
    confirmed_conditions: Collection[str] = frozenset(),
    battery_double_tax_correction_eur: float = 0.0,
    overlapping_conditions: Collection[str] = frozenset(),
    energy_tax_alt_eur_kwh: float | None = None,
    rule_set: RuleSet = DUTCH_RULES,
    quarter_dates: Sequence[date] | None = None,
) -> dict[str, tuple[ScenarioRange, ...]]:
    """Per contract, one range per conflicting component.

    ``conflicts[contract][component_name]`` lists the alternative values of
    that component (same unit and VAT basis as the profile value). The range
    spans the profile value and every alternative. A contract without
    alternatives returns the single base scenario with ``conflict`` False.
    """
    kwargs = {
        "confirmed_conditions": confirmed_conditions,
        "battery_double_tax_correction_eur": battery_double_tax_correction_eur,
        "overlapping_conditions": overlapping_conditions,
        "energy_tax_alt_eur_kwh": energy_tax_alt_eur_kwh,
        "rule_set": rule_set,
        "quarter_dates": quarter_dates,
    }
    table: dict[str, tuple[ScenarioRange, ...]] = {}
    for name, case in contracts.items():
        base = _simulate(case, market, years, local_date, **kwargs)
        alts = {k: v for k, v in conflicts.get(name, {}).items() if v}
        if not alts:
            table[name] = (
                ScenarioRange(BASE_LABEL, base.total_low, base.total_high, False),
            )
            continue
        index = _component_names(case.profile)
        rows = []
        for comp_name, values in alts.items():
            if comp_name not in index:
                raise ValueError(f"{name}: unknown component {comp_name!r}")
            low, high = base.total_low, base.total_high
            for value in values:
                comps = list(case.profile.components)
                i = index[comp_name]
                comps[i] = replace(comps[i], value=value)
                alt_case = replace(
                    case, profile=replace(case.profile, components=tuple(comps))
                )
                res = _simulate(alt_case, market, years, local_date, **kwargs)
                low = min(low, res.total_low)
                high = max(high, res.total_high)
            rows.append(ScenarioRange(comp_name, low, high, True))
        table[name] = tuple(rows)
    return table
