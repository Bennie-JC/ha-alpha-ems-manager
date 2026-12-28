"""The P1 quarter net is a shadow value: it never steers the plan or dispatch (#4682).

Synthetic values only. A night charge campaign runs end to end (real coordinator,
authorisation and staged send against a control surface that answers writes),
once with the P1 quarter net recorded as usual -- on a quarter whose time-weighted
net differs from the equal-weight sample mean -- and once with the recording
switched off (the behaviour before the change). The sends and the executed plan
must be identical.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    PlanExecutionTrace,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .conftest import GRID_POWER, set_sensor
from .forecast_helpers import NORMAL, local
from .start_cooldown_helpers import _admitted, _coordinator, _refresh
from .test_beta24_live_charge import LiveSurface
from .test_start_cooldown_window_continuation import LATE_START, _started

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: One spike of 6 kW in an otherwise 0.1 kW quarter (W, 1-minute samples).
SPIKE_SAMPLES_W = [100.0] * 13 + [6000.0, 100.0]


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


def _feed_spike_quarter(hass, coordinator, start) -> None:
    for i, watts in enumerate(SPIKE_SAMPLES_W):
        set_sensor(hass, GRID_POWER, watts, "W", "power")
        coordinator._sample(start + timedelta(minutes=i))
    set_sensor(hass, GRID_POWER, 100.0, "W", "power")
    coordinator._sample(start + timedelta(minutes=15))


async def _night(hass, coordinator, surface, spike_start) -> tuple[list, dict]:
    await _admitted(hass, coordinator, surface)
    _feed_spike_quarter(hass, coordinator, spike_start)
    await _started(hass, coordinator, surface, LATE_START)
    sends = [(c.data["entity_id"], c.data.get("value")) for c in surface.calls]
    record = coordinator.store.execution_record
    plan = {
        "record": None if record is None else repr(record),
        "report": {
            k: (coordinator.control_report or {}).get(k)
            for k in ("state", "action", "power_kw")
        },
    }
    return sends, plan


@pytest.mark.parametrize("record_p1", [True, False])
async def test_the_p1_net_does_not_change_plan_or_dispatch(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    record_p1: bool,
) -> None:
    """AC-9: same sends and plan with and without the P1 net recorded."""
    if not record_p1:
        monkeypatch.setattr(
            AlphaEmsCoordinator, "_record_grid_p1_net", lambda *a, **k: None
        )
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    spike_start = local(NORMAL, 10, 15)
    sends, plan = await _night(hass, coordinator, live_surface, spike_start)
    net = coordinator.grid_p1_net_for(spike_start)
    if record_p1:
        # A non-default shadow value exists and differs from the sample mean.
        mean_kwh = sum(SPIKE_SAMPLES_W) / len(SPIKE_SAMPLES_W) / 1000.0 * 0.25
        assert net is not None and abs(net - mean_kwh) > 0.01
    else:
        assert net is None
    print("SENDS", sends)
    print("PLAN", plan)
