"""One set of assumptions (round-trip efficiency, wear) for every result.

Planned, actual, no-battery baseline and the hindsight optimum are all
reported under the same round-trip efficiency and wear. The default source is
the planner's own resolved values in the start diagnostics (plain JSON reads;
the integration resolvers are not imported). CLI values override them.

This module never imports the integration, so it works without Home Assistant.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping
from typing import Any

FIELDS = ("round_trip_percent", "wear_eur_per_dc_kwh")
#: Tolerance when two echoed round trips (percent) are compared.
RT_TOLERANCE_PERCENT = 1e-6
WEAR_TOLERANCE = 1e-12


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _block(diag: Mapping[str, Any], *path: str) -> Mapping[str, Any]:
    node: Any = diag
    for key in path:
        node = node.get(key) if isinstance(node, Mapping) else None
    return node if isinstance(node, Mapping) else {}


def resolve_assumptions(
    start_diag: Mapping[str, Any],
    overrides: Mapping[str, float | None],
    spec_file: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The assumptions for the window and where each one came from.

    Round trip: ``--round-trip-percent`` (``cli_override``), else
    ``battery_efficiency.resolved.value`` (``diagnostics``), else unknown
    (``spec_default``, flag ``efficiency_unknown``). Wear: CLI, else
    ``wear_cost.value`` (``diagnostics``), else the spec file (``spec_file``),
    else zero (``default_zero``, flag ``wear_default_zero``).
    """
    flags: list[str] = []
    rt_cli = _num(overrides.get("round_trip_percent"))
    rt_diag = _block(start_diag, "battery_efficiency", "resolved")
    rt_planner_source = rt_diag.get("source")
    rt = _num(rt_diag.get("value"))
    if rt is not None and not 0.0 < rt <= 100.0:
        rt = None
    if rt_cli is not None:
        rt, rt_source = rt_cli, "cli_override"
    elif rt is not None:
        rt_source = "diagnostics"
    else:
        rt_source = "spec_default"
        flags.append("efficiency_unknown")

    wear_cli = _num(overrides.get("wear_eur_per_dc_kwh"))
    wear_block = _block(start_diag, "wear_cost")
    wear = _num(wear_block.get("value"))
    if wear is not None and wear < 0.0:
        wear = None
    spec_wear = _num((spec_file or {}).get("wear_eur_per_dc_kwh"))
    if wear_cli is not None:
        wear, wear_source = wear_cli, "cli_override"
    elif wear is not None:
        wear_source = "diagnostics"
    elif spec_wear is not None:
        wear, wear_source = spec_wear, "spec_file"
    else:
        wear, wear_source = 0.0, "default_zero"
        flags.append("wear_default_zero")
    return {
        "round_trip_percent": rt,
        "round_trip_source": rt_source,
        "round_trip_planner_source": (
            rt_planner_source if rt_source == "diagnostics" else None
        ),
        "wear_eur_per_dc_kwh": wear,
        "wear_source": wear_source,
        "flags": flags,
    }


def echo(assumptions: Mapping[str, Any]) -> dict[str, Any]:
    """The compared part of the assumptions (efficiency and wear)."""
    return {name: assumptions.get(name) for name in FIELDS}


def band_round_trip_percent(battery: Any) -> float | None:
    """Round trip (percent) of a ``BatterySpec``; None when its bands differ."""
    products = [b.eta_charge * b.eta_discharge * 100.0 for b in battery.bands]
    if not products or max(products) - min(products) > RT_TOLERANCE_PERCENT:
        return None
    return products[0]


def apply_round_trip(battery: Any, rt_percent: float) -> Any:
    """``BatterySpec`` with ``eta_charge * eta_discharge == rt_percent / 100``.

    Every band gets ``sqrt(RT / 100)`` for both etas; the band ``upper_kw``
    boundaries stay. Raises ``ValueError`` outside (0, 100].
    """
    if not 0.0 < rt_percent <= 100.0:
        raise ValueError(f"round trip must be in (0, 100]: {rt_percent}")
    eta = math.sqrt(rt_percent / 100.0)
    bands = tuple(
        dataclasses.replace(b, eta_charge=eta, eta_discharge=eta) for b in battery.bands
    )
    return dataclasses.replace(battery, bands=bands)


def mismatches(results: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Fields whose value differs between the results' assumption echoes.

    A round trip of None (spec default bands) is not compared.
    """
    found: list[str] = []
    rts = [r.get("round_trip_percent") for r in results.values()]
    rts = [v for v in rts if v is not None]
    if rts and max(rts) - min(rts) > RT_TOLERANCE_PERCENT:
        found.append("round_trip_percent")
    wears = [r.get("wear_eur_per_dc_kwh") for r in results.values()]
    wears = [v for v in wears if v is not None]
    if wears and max(wears) - min(wears) > WEAR_TOLERANCE:
        found.append("wear_eur_per_dc_kwh")
    return found
