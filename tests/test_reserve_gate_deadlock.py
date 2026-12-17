"""Restart deadlock: the real runner and bridge must open the reserve gate.

With the reserve on and the gate closed the coordinator builds no plan; the
bridge then needs a SoC that does not come from the plan, or the reserve attempt
never runs. Synthetic values only; the runner is not faked.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .forecast_helpers import NORMAL, history_before, local, refresh_at, seed

pytestmark = pytest.mark.usefixtures("setup_integration")

_MOD = "custom_components.alpha_ems_manager.coordinator"
_DIAG = "custom_components.alpha_ems_manager.diagnostics"


async def test_real_runner_attempts_the_reserve_while_the_gate_is_closed(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coord = setup_integration.runtime_data
    seed(coord, history_before(NORMAL))
    runtime = coord.ems_shadow._emergency
    coord.emergency_reserve = None
    runtime._reserve_attempted = False
    with (
        patch(f"{_MOD}.emergency_enabled", return_value=True),
        patch(f"{_DIAG}.emergency_enabled", return_value=True),
    ):
        assert coord.reserve_gate_state == "closed"
        diag = await async_get_config_entry_diagnostics(hass, setup_integration)
        reserve = diag["emergency_reserve"]
        assert reserve["enabled"] is True
        assert reserve["next_change_status_reason"] == "gate_closed"
        await refresh_at(coord, local(NORMAL, 12, 5))
        assert coord.reserve_gate_state == "closed"
        assert coord.data["battery_plan"] is None


def test_real_runner_and_bridge_use_the_measured_soc_without_a_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No plan (gate closed): the real runner still attempts the reserve."""
    from custom_components.alpha_ems_manager.const import (
        CONF_EMERGENCY_RESERVE_ENABLED,
    )

    from .test_ems_shadow_runner import NOW, _coordinator, _view

    coord = _coordinator()
    coord.entry.options = {CONF_EMERGENCY_RESERVE_ENABLED: True}
    coord.read_soc_percent = lambda: 50.0
    runtime = coord.ems_shadow._emergency
    assert runtime.reserve_attempted is False
    view = dataclasses.replace(_view(), plan=None)
    out = asyncio.run(coord.ems_shadow.async_run(coord, NOW, view))
    assert coord.ems_shadow.last_reason == "ok"
    assert out is not None and out.status == "ok"
    assert runtime.reserve_attempted is True
    assert coord.ems_shadow.measured_soc_kwh == 5.0


def test_skipped_rounds_log_warning_then_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from custom_components.alpha_ems_manager.ems_runner import (
        SKIP_ERROR_ROUNDS,
        ShadowRunner,
    )

    runner = ShadowRunner.__new__(ShadowRunner)
    runner._skip_streak = 0
    with caplog.at_level(logging.WARNING):
        for _ in range(SKIP_ERROR_ROUNDS):
            runner._note_skip("no_soc")
    levels = [r.levelno for r in caplog.records]
    assert levels[0] == logging.WARNING
    assert levels[1:] == [logging.ERROR] * (SKIP_ERROR_ROUNDS - 2)
    assert all("no_soc" in r.getMessage() for r in caplog.records)


async def test_isolated_plan_exception_logs_error_with_trace_when_it_persists(
    setup_integration: MockConfigEntry, caplog: pytest.LogCaptureFixture
) -> None:
    coord = setup_integration.runtime_data
    kwargs = {
        "today": local(NORMAL, 12, 0).date(),
        "elapsed": 0,
        "baseline_today": None,
        "tomorrow": None,
        "tz_key": "UTC",
    }
    caplog.set_level(logging.DEBUG)
    with patch(f"{_MOD}.build_plan", side_effect=RuntimeError("synthetic")):
        for _ in range(3):
            caplog.clear()
            assert coord._build_battery_plan(**kwargs) is None
            first_round = coord._battery_plan_failures == 1
            if first_round:
                assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1 and errors[0].exc_info is not None
    assert "3 refreshes in a row" in errors[0].getMessage()


# --- full refresh path: own price engine, real runner and bridge, no stubs ---
from .test_price_engine_integration import (  # noqa: E402
    NOW as _PRICE_NOW,
    _refresh,
    frank_config_entry,  # noqa: F401
    sources,  # noqa: F401
)
from .tariff_fixtures import confirmed_tariffs  # noqa: E402, F401


@pytest.mark.usefixtures("confirmed_tariffs")
async def test_restart_with_reserve_on_opens_the_gate_and_builds_a_plan(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities,
    sources,
    freezer,
) -> None:
    """Restart, reserve on, gate closed: within a few real refreshes the attempt
    is done, the gate is open, a plan exists and the SoC is known."""
    from custom_components.alpha_ems_manager.const import (
        CONF_CONTROL_EXECUTION_ENABLED,  # noqa: F401
        CONF_EMERGENCY_RESERVE_ENABLED,
        CONF_ENERGY_TAX_EUR_KWH,
        CONF_OWN_PRICE_SOURCE_ENABLED,
        CONF_SUPPLIER_ID,
        CONF_TARIFF_RULES_FROM,
    )

    freezer.move_to(_PRICE_NOW)
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = MockConfigEntry(
        domain=mock_config_entry.domain,
        title=mock_config_entry.title,
        data=mock_config_entry.data,
        options={
            CONF_OWN_PRICE_SOURCE_ENABLED: True,
            CONF_SUPPLIER_ID: "",
            CONF_TARIFF_RULES_FROM: "2027-01-01",
            CONF_ENERGY_TAX_EUR_KWH: 0.10,
            CONF_EMERGENCY_RESERVE_ENABLED: True,
        },
        version=mock_config_entry.version,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = entry.runtime_data
    seed(coord, history_before(_PRICE_NOW.date()))
    runtime = coord.ems_shadow._emergency
    # The restart state: reserve on, no attempt yet, no decision, no plan.
    runtime._reserve_attempted = False
    coord.emergency_reserve = None
    assert coord.reserve_gate_state == "closed"
    with patch(
        "custom_components.alpha_ems_manager.coordinator.AlphaEmsCoordinator."
        "_async_pv_forecasts_safely",
        _synthetic_pv,
    ):
        for _ in range(3):
            await _refresh(hass, entry, _PRICE_NOW)
            if coord.reserve_gate_state != "closed":
                break
    assert coord.ems_shadow.last_reason == "ok"
    assert runtime.reserve_attempted is True
    assert coord.reserve_gate_state == "open"
    assert coord.data["battery_plan"] is not None
    assert coord.read_soc_percent() is not None
    assert coord.ems_shadow.measured_soc_kwh is not None


async def _synthetic_pv(self, *, today, tz):
    from datetime import timedelta

    from custom_components.alpha_ems_manager.pv_forecast import PvForecast

    return {
        day: PvForecast(
            target_day=day,
            tz_key=str(tz),
            interval_count=96,
            intervals=(0.1,) * 96,
            available=True,
        )
        for day in (today, today + timedelta(days=1))
    }
