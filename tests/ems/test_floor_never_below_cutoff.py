"""Guard: no minimum-SoC consumer may sit below the read-back inverter cutoff."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.battery import static_reserve
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONTROL_CUTOFF_MIN_PERCENT,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    physical_floor,
    physical_floor_percent,
)
from custom_components.alpha_ems_manager.ems.reserve_model import (
    EmergencyState,
    build_reserve_snapshot,
)
from custom_components.alpha_ems_manager.ems_runtime import manual_floor
from custom_components.alpha_ems_manager.ems_runtime.manual_floor import (
    manual_floor_percent,
)

# (reserve option on, emergency state, level target in percent)
STATES = {
    "off": (False, EmergencyState.OFF, None),
    "on_not_raised": (True, EmergencyState.ON_NOT_RAISED, None),
    "on_raised": (True, EmergencyState.ON_RAISED, 60.0),
}
CUTOFFS = [12.0, 30.0, None]
OPTIONS = [5.0, 50.0]


def _bound(cutoff: float | None) -> float:
    return float(CONTROL_CUTOFF_MIN_PERCENT) if cutoff is None else cutoff


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("cutoff", CUTOFFS)
@pytest.mark.parametrize("option", OPTIONS)
def test_no_floor_consumer_is_below_the_cutoff(monkeypatch, state, cutoff, option):
    enabled, emergency, level = STATES[state]
    options = {CONF_EMERGENCY_RESERVE_ENABLED: enabled}
    bound = _bound(cutoff)
    floors: dict[str, float | None] = {}

    floors["physical_floor"] = physical_floor(option, options, cutoff).percent
    # The bridge, the runner, the plan reserve and diagnostics share this value.
    percent = physical_floor_percent(option, options, cutoff)
    floors["physical_floor_percent"] = percent
    reserve = static_reserve(percent)
    floors["plan_configured"] = reserve.configured_min_soc_percent
    floors["plan_effective"] = reserve.effective_min_soc_percent

    snapshot = build_reserve_snapshot(
        manual_min_percent=option,
        emergency_state=emergency,
        level_target_percent=level,
        protection_floor_percent=percent if enabled else None,
        outage_confirmed=True,
    )
    floors["snapshot_physical"] = snapshot.physical.floor_percent
    floors["snapshot_outage"] = snapshot.outage.floor_percent
    if enabled:
        floors["snapshot_active"] = snapshot.active_floor_percent
        floors["snapshot_write"] = snapshot.rounded_write_floor_percent

    monkeypatch.setattr(
        manual_floor, "read_discharge_cutoff_percent", lambda hass: cutoff
    )
    coord = SimpleNamespace(
        config=SimpleNamespace(battery_min_soc_percent=option),
        entry=SimpleNamespace(data={}, options=options),
        hass=object(),
    )
    floors["manual_floor"] = manual_floor_percent(coord)

    for name, value in floors.items():
        if name.startswith("snapshot_") and not enabled:
            continue  # off: the cutoff reaches the snapshot as manual minimum
        assert value is not None, name
        assert value >= bound, (name, value, bound)


@pytest.mark.parametrize("cutoff", [12.0, 30.0])
def test_reserve_on_floor_ignores_a_lower_option_but_keeps_a_higher_one(cutoff):
    on = {CONF_EMERGENCY_RESERVE_ENABLED: True}
    assert physical_floor_percent(5.0, on, cutoff) == cutoff
    assert physical_floor_percent(50.0, on, cutoff) == 50.0
    assert physical_floor(5.0, on, cutoff).confirmed is True
    assert physical_floor(5.0, on, None).confirmed is False
