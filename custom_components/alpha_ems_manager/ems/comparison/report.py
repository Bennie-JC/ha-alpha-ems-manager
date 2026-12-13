"""Neutral contract comparison report (pure Python, no Home Assistant import).

Turns the simulator and sensitivity results into a small aggregate dict: per
contract an annual cost range, the status of every component, the source
reference date and the fixed disclaimers. No per-quarter values, no ordering of
contracts and no advice wording. Cost is the negated net result of the
simulator (positive = money paid).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import date
from typing import Any

from ..tariffs.rules import DUTCH_RULES, RuleSet
from .sensitivity import (
    ContractCase,
    ScenarioRange,
    conflict_sensitivity,
    volatility_sensitivity,
)
from .simulator import COMPARISON_UNCONFIRMED, simulate_annual_cost

REPORT_VERSION = 1
MAX_CONTRACTS = 20
MAX_COMPONENTS = 30

#: The one fixed disclaimer text, per language. Every report carries it.
DISCLAIMERS: dict[str, str] = {
    "en": (
        "Indicative ranges based on your own profile and published contract "
        "data. Unconfirmed components widen the range. Rules for 2027 are "
        "provisional until confirmed. Not an offer; check the "
        "supplier's own conditions."
    ),
    "nl": (
        "Indicatieve bandbreedtes op basis van uw eigen profiel en "
        "gepubliceerde contractgegevens. Onbevestigde onderdelen vergroten de "
        "bandbreedte. Regels voor 2027 zijn voorlopig tot ze bevestigd zijn. "
        "Geen aanbod; controleer de voorwaarden van de "
        "leverancier zelf."
    ),
}

_SUMMARY = {
    "en": (
        "Based on your profile, contract {name} would cost "
        "EUR {low} to {high} per year."
    ),
    "nl": (
        "Op basis van uw profiel kost contract {name} EUR {low} tot {high} per jaar."
    ),
}


def _cost_range(net_low: float, net_high: float) -> dict[str, float]:
    return {"low": round(-net_high, 2), "high": round(-net_low, 2)}


def _scenarios(rows: Sequence[ScenarioRange]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        cost = _cost_range(row.low, row.high)
        out.append(
            {
                "label": row.label,
                "cost_low_eur": cost["low"],
                "cost_high_eur": cost["high"],
                "conflict": row.conflict,
            }
        )
    return out


def build_report(
    contracts: Mapping[str, ContractCase],
    *,
    own: str | None,
    local_date: date,
    market: Sequence[float],
    years: Sequence[int],
    confirmed_conditions: Collection[str] = frozenset(),
    conflicts: Mapping[str, Mapping[str, Sequence[float]]] | None = None,
    battery_double_tax_correction_eur: float = 0.0,
    overlapping_conditions: Collection[str] = frozenset(),
    energy_tax_alt_eur_kwh: float | None = None,
    rule_set: RuleSet = DUTCH_RULES,
    quarter_dates: Sequence[date] | None = None,
) -> dict[str, Any]:
    """Build the report for at most ``MAX_CONTRACTS`` contracts."""
    names = list(contracts)[:MAX_CONTRACTS]
    chosen = {n: contracts[n] for n in names}
    common = {
        "local_date": local_date,
        "market": market,
        "years": years,
        "confirmed_conditions": confirmed_conditions,
        "battery_double_tax_correction_eur": battery_double_tax_correction_eur,
        "overlapping_conditions": overlapping_conditions,
        "energy_tax_alt_eur_kwh": energy_tax_alt_eur_kwh,
        "rule_set": rule_set,
        "quarter_dates": quarter_dates,
    }
    volatility = volatility_sensitivity(chosen, **common)
    conflict = conflict_sensitivity(chosen, conflicts or {}, **common)
    rows = []
    for name, case in chosen.items():
        res = simulate_annual_cost(
            case.profile,
            import_kwh=case.import_kwh,
            export_kwh=case.export_kwh,
            **common,
        )
        cost = _cost_range(res.total_low, res.total_high)
        components = [
            {
                "name": c.name,
                "status": c.status,
                "source_date": c.source_date.isoformat() if c.source_date else None,
                "provisional": c.status == COMPARISON_UNCONFIRMED,
            }
            for c in res.components[:MAX_COMPONENTS]
        ]
        rows.append(
            {
                "contract": name,
                "own": name == own,
                "annual_cost_eur": cost,
                "provisional": res.provisional,
                "source_date": (
                    case.profile.source.doc_date or case.profile.source.retrieved_at
                ).isoformat(),
                "components": components,
                "volatility": _scenarios(volatility[name]),
                "conflicts": _scenarios(conflict[name]),
                "summary": {
                    lang: text.format(
                        name=name, low=f"{cost['low']:.0f}", high=f"{cost['high']:.0f}"
                    )
                    for lang, text in _SUMMARY.items()
                },
            }
        )
    return {
        "report_version": REPORT_VERSION,
        "rules_reference_date": local_date.isoformat(),
        "disclaimer": dict(DISCLAIMERS),
        "contracts": rows,
        "truncated": len(contracts) > MAX_CONTRACTS,
    }


def empty_report(local_date: date, reason: str) -> dict[str, Any]:
    """Report without contracts, when the integration holds no usable inputs."""
    return {
        "report_version": REPORT_VERSION,
        "rules_reference_date": local_date.isoformat(),
        "disclaimer": dict(DISCLAIMERS),
        "contracts": [],
        "truncated": False,
        "unavailable_reason": reason,
    }
