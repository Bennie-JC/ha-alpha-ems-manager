"""Output privacy guard for the simulation harness.

``tools/strategy_sim.py`` owns the base allow-list and its helpers. They are
imported, not copied. ``check_output`` there reads a module constant, so this
module has its own walker with the same rules over ``SIM_ALLOWED_KEYS``.
``strategy_sim.ALLOWED_KEYS`` is never modified. Scenarios add keys to the one
``SIM_ALLOWED_KEYS`` set below and nowhere else.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_TOOLS = Path(__file__).resolve().parent.parent
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import strategy_sim  # noqa: E402
from strategy_sim import (  # noqa: E402
    _ENTITY_ID,
    PrivacyError,
    _is_month,
    inside_git_tree,
    sha256_file,
)

__all__ = [
    "SIM_ALLOWED_KEYS",
    "PrivacyError",
    "check_out_path",
    "check_sim_output",
    "inside_git_tree",
    "sha256_file",
]

#: The single allow-list of output keys of the simulation harness.
SIM_ALLOWED_KEYS = strategy_sim.ALLOWED_KEYS | frozenset(
    {
        "schema_version",
        "bundle",
        "bundle_sha256",
        "assumptions",
        "assumptions_sha256",
        "rows",
        "start",
        "end",
        "tariff_regime",
        "wear_eur_per_kwh",
        "efficiency_one_way",
        "reserve_rule",
        "kind",
        "reserve_frac",
        "horizon_h",
        "forecast_source",
        "seed",
        "capacity_kwh",
        "max_charge_kw",
        "max_discharge_kw",
        "min_soc",
        "max_soc",
        "start_soc",
        "warranty_cycles",
        "end_soc_value_eur_kwh",
        "price_known_until_hour",
        "results",
        "imported_kwh",
        "exported_kwh",
        "end_soc_kwh",
        "soc_corrected_net_eur",
        "hours_simulated",
        "noise_sigma",
        "solve_time_limit_s",
        "max_hours",
        "solve_failures",
    }
)


def check_sim_output(node: Any) -> None:
    """Raise ``PrivacyError`` on a key outside ``SIM_ALLOWED_KEYS`` or an entity id."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key not in SIM_ALLOWED_KEYS and not _is_month(key):
                raise PrivacyError("output contains a key outside the allow-list")
            check_sim_output(key)
            check_sim_output(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            check_sim_output(item)
    elif isinstance(node, str) and _ENTITY_ID.search(node):
        raise PrivacyError("output contains a string shaped like an entity id")


def check_out_path(path: Path) -> None:
    """Refuse an ``--out`` path inside a git tree."""
    if inside_git_tree(path):
        raise PrivacyError("--out must not be inside a git tree")
