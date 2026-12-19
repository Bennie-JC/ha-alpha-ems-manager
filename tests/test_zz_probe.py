from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_ENABLE
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .beta38_trace import opens_at, publish, step_clock
from .test_beta24_live_charge import install_lp_targets, step_once
from .test_run_renewal_every_minute import (
    GRID_CHARGE,
    TICK,
    LapsingSurface,
    _running,
    _tick,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LapsingSurface:
    return LapsingSurface(hass)


async def test_probe(hass, config_data, source_entities, frank, live_surface, monkeypatch):
    from .forecast_helpers import NORMAL, history_before, seed
    from .test_economic_published import allow_trading

    run = GRID_CHARGE
    coordinator = await _running(hass, config_data, frank, live_surface, monkeypatch, run)
    for minute in range(1, 6):
        await _tick(hass, coordinator, live_surface, opens_at(0) + minute * TICK)
    entry = coordinator.entry
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
    from custom_components.alpha_ems_manager.const import CONF_ALLOW_GRID_CHARGING, CONF_ALLOW_BATTERY_EXPORT
    from .forecast_helpers import frozen
    import datetime as _dt
    payload = run.payload()

    async def hook(self, now, view, published_before=()):
        return (payload,)

    monkeypatch.setattr(AlphaEmsCoordinator, "_async_live_targets", hook)
    live_surface.calls.clear()
    moment = opens_at(0) + 6 * TICK + _dt.timedelta(seconds=10)
    live_surface.at(moment)
    with frozen(moment):
        hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_ALLOW_GRID_CHARGING: True, CONF_ALLOW_BATTERY_EXPORT: True})
        await hass.async_block_till_done()
    new = entry.runtime_data
    print("new is old", new is coordinator, "mode", new.control_mode, new.config.allow_grid_charging)
    print("calls during reload", [(c.data["entity_id"], c.data.get("value")) for c in live_surface.calls])
    print("record after setup", (new.store.execution_record or {}).get("run_id"))
    print("plan", new._plan and new._plan.as_dict()["starts_at"], new._quarter, new._carried and new._carried.run_id, new._quarter_progress_unknown)
    print("active", read_snapshot(hass).dispatch_active, hass.states.get(DISPATCH_ENABLE).state)
    ex = (new.control_report or {}).get("execution") or {}
    print("refresh", (ex.get("write_boundary") or {}).get("source"), (ex.get("result") or {}).get("stop_reason"), (ex.get("ownership") or {}).get("state"))
    assert False
