"""Drive the seeded Home Assistant until the LP reaches the scenario's state.

Standard library only. The integration plans on refreshes, and the live
selector only chooses the LP after ``RECOVERY_CYCLES`` (3) solves in a row. On
its own that takes up to three quarter boundaries, so the harness speeds it up:
it sets the control mode to ``trial`` (the full pipeline, nothing written to any
device), then nudges the synthetic SOC source sensor by more than the planner's
SOC-deviation trigger and asks for a refresh, spaced past the planner's 60 s
debounce. Only the harness's own synthetic ``sensor.test_*`` state is touched.
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from typing import Any

from scripts.dashboard_e2e import expect, token

CONTROL_MODE_ENTITY = "select.test_ems_control_mode"
#: The integration's own sensors in the seed (the entry is named "Test EMS").
OWN_SENSOR_PREFIX = "sensor.test_ems_"
CONTROL_MODE = "trial"
#: Active control exists only in the write scenario, where every write is
#: redirected to the simulated inverter (``seed.e2e_environment``).
WRITE_CONTROL_MODE = "active"
#: The synthetic SOC source of the seed and the two values it alternates between.
#: Both sit low enough that the stored energy does not cover the night load: the
#: seed allows no battery export, so the LP buys from the grid only to serve load
#: it cannot cover from the battery. At 55 and 70 percent the battery covers the
#: whole night, the plan holds and no charge is ever written. 10 points are
#: 1.25 kWh of 12.5 kWh, well above the 0.5 kWh trigger.
SOC_ENTITY = "sensor.test_battery_soc"
SOC_VALUES = ("30", "40")
#: The planner debounces non-quarter triggers to one per 60 s.
NUDGE_INTERVAL_S = 65.0
DRIVE_TIMEOUT_S = 600.0
#: The write scenarios wait for their charge window, which opens at the first
#: quarter boundary at least ``seed.WRITE_CHARGE_LEAD`` after the seed: up to
#: 19 minutes after it, plus the refresh and tick that arm the dispatch. For
#: ``charge_write_mid_quarter`` it is the next boundary after the takeover, one
#: further quarter at the latest (re-anchoring), so the same bound covers it.
WRITE_DRIVE_TIMEOUT_S = 1500.0
#: A scenario that needs confirmed tariffs gives up when the tariff gate keeps
#: naming the same block reasons for this many nudges in a row: the seed cannot
#: reach it, and waiting for the job timeout only hides that. (The ``blocked``
#: scenario wants the block, so it never gives up this way.)
STUCK_NUDGES = 4


def _post(base_url: str, access: str, path: str, body: dict) -> Any:
    return token._request(
        base_url + path,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {access}",
            "Content-Type": "application/json",
        },
    )


def states(base_url: str, access: str) -> list[dict]:
    return token.api_get(base_url, access, "/api/states")


def control_mode(scenario: str) -> str:
    return WRITE_CONTROL_MODE if scenario in expect.WRITE_SCENARIOS else CONTROL_MODE


def set_control_mode(base_url: str, access: str, mode: str = CONTROL_MODE) -> None:
    _post(
        base_url,
        access,
        "/api/services/select/select_option",
        {"entity_id": CONTROL_MODE_ENTITY, "option": mode},
    )


def nudge(base_url: str, access: str, value: str, refresh_entity: str) -> None:
    """Set the synthetic SOC source to ``value`` and request a refresh."""
    current = token.api_get(base_url, access, f"/api/states/{SOC_ENTITY}")
    _post(
        base_url,
        access,
        f"/api/states/{SOC_ENTITY}",
        {"state": value, "attributes": current.get("attributes", {})},
    )
    _post(
        base_url,
        access,
        "/api/services/homeassistant/update_entity",
        {"entity_id": refresh_entity},
    )


def refresh_entity(found: list[dict]) -> str:
    """An entity of the integration to refresh (the coordinator behind it runs).

    The explanation sensor only carries attributes once a plan exists, so before
    the first plan any other sensor of the integration (same coordinator) is
    refreshed. A refresh on a coordinator sensor requests a coordinator refresh.
    """
    entity = expect.explanation_entity(found)
    if entity is not None:
        return entity["entity_id"]
    for item in found:
        entity_id = str(item.get("entity_id", ""))
        if entity_id.startswith(OWN_SENSOR_PREFIX):
            return entity_id
    raise RuntimeError("no entity of the integration found to refresh")


def drive(
    base_url: str,
    access: str,
    scenario: str,
    *,
    timeout_s: float = DRIVE_TIMEOUT_S,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Nudge until the scenario's state is reached or ``timeout_s`` passes.

    Returns ``{"reached": bool, "nudges": int, "seconds": float}``. A miss is not
    raised: the expectations afterwards report exactly what is missing.
    """
    start = clock()
    set_control_mode(base_url, access, control_mode(scenario))
    nudges = 0
    stuck_on: list[str] = []
    stuck_for = 0
    while True:
        found = states(base_url, access)
        if expect.plan_reached(scenario, found):
            return {"reached": True, "nudges": nudges, "seconds": clock() - start}
        reasons = [] if scenario == "blocked" else expect.gate_reasons(found)
        stuck_for = stuck_for + 1 if reasons and reasons == stuck_on else 0
        stuck_on = reasons
        if stuck_for >= STUCK_NUDGES:
            print(
                json.dumps(
                    {
                        "step": "drive",
                        "scenario": scenario,
                        "error": "unreachable: the tariff gate blocks the plan",
                        "gate_reasons": reasons,
                    }
                ),
                file=sys.stderr,
                flush=True,
            )
            return {
                "reached": False,
                "nudges": nudges,
                "seconds": clock() - start,
                "gate_reasons": reasons,
            }
        if clock() - start >= timeout_s:
            return {"reached": False, "nudges": nudges, "seconds": clock() - start}
        print(
            json.dumps({"step": "drive", "scenario": scenario, "nudge": nudges + 1}),
            file=sys.stderr,
            flush=True,
        )
        sleep(NUDGE_INTERVAL_S)
        nudge(
            base_url,
            access,
            SOC_VALUES[nudges % len(SOC_VALUES)],
            refresh_entity(found),
        )
        nudges += 1
