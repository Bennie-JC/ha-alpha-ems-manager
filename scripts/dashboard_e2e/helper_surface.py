"""The AlphaESS helper surface of the simulated inverter (synthetic, generic names).

The control safety gate refuses to write until every entity of the package's
``REQUIRED_ENTITIES`` exists. A real installation has them from the core AlphaESS
integration and a helper package; the harness creates them here as real Home
Assistant helpers and a stub automation, and the sim publishes the dispatch
register sensors, so the product's own write path (gate, redirected write,
read-back, verification) runs unchanged.

The read-back is simulated, not hardcoded: the write target seam redirects every
Dispatch write to a ``sim_inverter`` entity, and the sim mirrors each accepted
write onto the helper of the same meaning (and publishes the register sensors)
inside the write, so what the product reads back is what it wrote. The inverter's
own discharge cutoff register is read only and published by the sim; nothing
writes it.
"""

from __future__ import annotations

import json
from typing import Any

#: The mode labels of the dispatch select, as the sim offers them (a test pins the
#: two lists together; the sim package imports Home Assistant, so it is not imported).
DISPATCH_MODE_OPTIONS = (
    "State of Charge Control (2)",
    "Optimise Consumption (6)",
    "Maximise Consumption (7)",
    "Charge from PV only (1)",
)
_FAMILIES = ("force_discharging", "force_charging")

#: Every helper the package demands, id -> options of the helper.
_FLAT_BOOLEANS = (
    "alpha_ems_dispatch_owner",
    "alphaess_helper_dispatch",
    "alphaess_helper_dispatch_pv_switch",
    *(f"alphaess_helper_{f}" for f in _FAMILIES),
    *(f"alphaess_helper_{f}_hold" for f in _FAMILIES),
)
_FLAT_NUMBERS = (
    "alphaess_helper_dispatch_power",
    "alphaess_helper_dispatch_cutoff_soc",
    "alphaess_helper_dispatch_duration",
    *(
        f"alphaess_helper_{f}_{k}"
        for f in _FAMILIES
        for k in ("power", "cutoff_soc", "duration")
    ),
)
_TIMERS = (
    "alphaess_helper_dispatch_timer",
    *(f"alphaess_helper_{f}_timer" for f in _FAMILIES),
)
_INITIAL = {
    "input_boolean.alphaess_helper_dispatch_pv_switch": True,
    "input_number.alphaess_helper_dispatch_cutoff_soc": 100.0,
}


def helpers() -> dict[str, dict[str, Any]]:
    """The ``input_*`` and ``timer`` blocks of the configuration."""
    booleans = {
        name: {"name": name, "initial": _INITIAL.get(f"input_boolean.{name}", False)}
        for name in _FLAT_BOOLEANS
    }
    numbers = {
        name: {
            "name": name,
            "min": -100,
            "max": 1000,
            "step": 0.1,
            "mode": "box",
            "initial": _INITIAL.get(f"input_number.{name}", 0.0),
        }
        for name in _FLAT_NUMBERS
    }
    return {
        "input_boolean": booleans,
        "input_number": numbers,
        "input_select": {
            "alphaess_helper_dispatch_mode": {
                "name": "alphaess_helper_dispatch_mode",
                "options": list(DISPATCH_MODE_OPTIONS),
                "initial": DISPATCH_MODE_OPTIONS[0],
            }
        },
        "timer": {name: {"name": name} for name in _TIMERS},
    }


def automations() -> list[dict[str, Any]]:
    """The reset-to-full stub: present and enabled, and it never fires."""
    return [
        {
            "id": "alphaess_dispatch_reset_full",
            "alias": "alphaess_dispatch_reset_full",
            "trigger": [{"platform": "event", "event_type": "sim_inverter_never"}],
            "action": [{"delay": {"seconds": 0}}],
        }
    ]


def yaml_blocks() -> str:
    """Configuration blocks (JSON is valid YAML) of the helpers and the stub."""
    blocks = {**helpers(), "automation": automations()}
    return "".join(f"{key}: {json.dumps(value)}\n" for key, value in blocks.items())


def entity_ids() -> frozenset[str]:
    """Every entity id the surface creates (the sim adds the register sensors)."""
    ids = {f"{domain}.{name}" for domain, items in helpers().items() for name in items}
    ids.add("automation.alphaess_dispatch_reset_full")
    return frozenset(ids)
