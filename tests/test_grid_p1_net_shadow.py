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
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .conftest import GRID_POWER, set_sensor
from .start_cooldown_helpers import _admitted, _coordinator
from .test_beta24_live_charge import LiveSurface
from .test_start_cooldown_window_continuation import LATE_START, _started

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: ``(minute, watts)``: eight dense 0.1 kW samples, one 1-minute 6 kW spike, then a
#: long quiet hold. Equal weight over the samples gives about 0.6 kW; the time
#: weighted quarter is about 0.5 kW.
SPIKE_SAMPLES = [(m, 100.0) for m in range(8)] + [(8, 6000.0), (9, 100.0), (14, 100.0)]


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


def _feed_spike_quarter(hass, coordinator, start) -> None:
    for minute, watts in SPIKE_SAMPLES:
        set_sensor(hass, GRID_POWER, watts, "W", "power")
        coordinator._sample(start + timedelta(minutes=minute))
    set_sensor(hass, GRID_POWER, 100.0, "W", "power")
    coordinator._sample(start + timedelta(minutes=15))


async def _night(hass, coordinator, surface, spike_start) -> tuple[list, dict]:
    await _admitted(hass, coordinator, surface)
    _feed_spike_quarter(hass, coordinator, spike_start)
    await _started(hass, coordinator, surface, LATE_START)
    sends = [(c.data["entity_id"], c.data.get("value")) for c in surface.calls]
    target = dict((coordinator.store.execution_record or {}).get("target") or {})
    plan = {
        key: target.get(key)
        for key in ("plan_id", "intent", "battery_target_kwh", "quarter_schedule")
    }
    return sends, plan


#: What the night campaign sends and plans, identical with and without the P1 net.
GOLDEN_SENDS = [
    ("input_boolean.alpha_ems_dispatch_owner", None),
    ("input_select.alphaess_helper_dispatch_mode", None),
    ("input_number.alphaess_helper_dispatch_power", -3.0),
    ("input_number.alphaess_helper_dispatch_cutoff_soc", 100.0),
    ("input_number.alphaess_helper_dispatch_duration", 3.0),
    ("input_boolean.alphaess_helper_dispatch_pv_switch", None),
    ("input_boolean.alphaess_helper_dispatch", None),
]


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
    # The accumulators run on the sample clock; take the first quarter after it.
    cursor = coordinator._grid_import_accumulator._cursor
    floor = cursor.replace(minute=cursor.minute // 15 * 15, second=0, microsecond=0)
    spike_start = floor + timedelta(minutes=15)
    sends, plan = await _night(hass, coordinator, live_surface, spike_start)
    net = coordinator.grid_p1_net_for(spike_start)
    # AC-5: the spike makes the time-weighted quarter differ from the plain mean.
    mean_kwh = sum(w for _, w in SPIKE_SAMPLES) / len(SPIKE_SAMPLES) / 4000.0
    if record_p1:
        assert net == pytest.approx(0.12333, abs=1e-4)
        assert mean_kwh == pytest.approx(0.15909, abs=1e-4)
    else:
        assert net is None
    # AC-9: the sends and the executed plan are the same either way.
    assert sends == GOLDEN_SENDS
    assert plan["plan_id"] == "fbad35200fec105c"
    assert plan["intent"] == "grid_charge"
    assert plan["battery_target_kwh"] == 6.0
    assert len(plan["quarter_schedule"]) >= 4
    assert all(row["battery_kwh"] == 0.5 for row in plan["quarter_schedule"][:4])
