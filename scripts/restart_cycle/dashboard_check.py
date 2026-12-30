"""Post-restart dashboard check: every dashboard entity exists and has a value.

Reuses ``scripts/verify_dashboard_entities.py`` (``classify``, ``build_result``)
on the states export taken after the restart. Only the class counts reach the
restart-cycle result: no entity id, no sensor key and no state value.
"""

from __future__ import annotations

import importlib
from typing import Any

from scripts.dashboard_e2e import token
from scripts.restart_cycle.result import RestartResult

CHECK_NAME = "dashboard_entities"
DEFAULT_PROFILE = "full"
DEFAULT_PREFIX = "alpha_ems_"
#: The profile of the seeded installation: a PV system with a battery, no EV, no
#: heating, no boiler and no outage detection.
SEED_PROFILE = "pv,battery"
#: Dashboard keys whose sensors the integration creates only for some options
#: (``sensor.py`` ``_option_gated_sensor_keys``); the seed has the emergency
#: reserve off in its base state and no deferrable device, so these do not exist
#: there by design. With the reserve on, the reserve keys are checked again.
RESERVE_KEYS = (
    "emergency_reserve_kwh",
    "emergency_reserve_percent",
    "emergency_reserve_reason",
)
NO_DEFERRABLE_DEVICE_KEYS = ("ng_start_advice_time",)
#: The airco expectation sensors exist only with airco planning or an ``airco``
#: device role (``sensor.py`` ``_expectation_descriptions``). The dashboard lists
#: them for every profile and the live resolver drops them; the seed has neither.
NO_AIRCO_KEYS = ("expected_airco_today", "expected_airco_tomorrow")


def not_created(emergency_reserve: str) -> tuple[str, ...]:
    """Keys the seeded options do not create, so they are not expected."""
    keys = NO_DEFERRABLE_DEVICE_KEYS + NO_AIRCO_KEYS
    return keys + (RESERVE_KEYS if emergency_reserve == "off" else ())


def fetch_states(base_url: str, access: str) -> list[dict[str, Any]]:
    """The states export of the running Home Assistant (``/api/states``)."""
    return token.api_get(base_url, access, "/api/states")


def check_dashboard(
    result: RestartResult,
    states: list[dict[str, Any]],
    profile: str = DEFAULT_PROFILE,
    prefix: str = DEFAULT_PREFIX,
    skip_keys: tuple[str, ...] = (),
) -> None:
    """Add the ``dashboard_entities`` check; the detail holds counts only."""
    vde = importlib.import_module("scripts.verify_dashboard_entities")
    keys, unmapped = vde.dashboard_entities(vde.build_profile(profile))
    keys = {key: entity for key, entity in keys.items() if key not in skip_keys}
    outcome = vde.build_result(vde.classify(keys, states, prefix), unmapped)
    counts = ", ".join(f"{name}={n}" for name, n in outcome["counts"].items())
    result.add(CHECK_NAME, bool(outcome["passed"]), counts)
