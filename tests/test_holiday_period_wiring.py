"""Call-site wiring of option ``holiday_period_day_type`` (#5297).

Each test drives the real caller with the option ON (a non-default value) and
asserts the switch reaches the day-typing function. Dropping the argument at
the call site turns the test red.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import CONF_HOLIDAY_PERIOD_DAY_TYPE
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod


async def test_coordinator_refresh_passes_the_switch(
    hass, mock_config_entry, source_entities
) -> None:
    entry = MockConfigEntry(
        domain=mock_config_entry.domain,
        title=mock_config_entry.title,
        data=mock_config_entry.data,
        options={CONF_HOLIDAY_PERIOD_DAY_TYPE: True},
        version=mock_config_entry.version,
        entry_id="holiday-period-entry",
    )
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = entry.runtime_data
    assert coord.config.holiday_period_day_type is True
    seen_inputs: list = []
    seen_forecasts: list = []
    real_inputs = coord_mod.collect_forecast_inputs
    real_forecast = coord_mod.build_forecast

    def spy_inputs(*args, **kwargs):
        seen_inputs.append((args, kwargs))
        return real_inputs(*args, **kwargs)

    def spy_forecast(*args, **kwargs):
        seen_forecasts.append((args, kwargs))
        return real_forecast(*args, **kwargs)

    with (
        patch.object(coord_mod, "collect_forecast_inputs", spy_inputs),
        patch.object(coord_mod, "build_forecast", spy_forecast),
    ):
        await coord._async_update_data()
    assert seen_inputs and seen_forecasts
    assert all((*a, *k.values())[-1] is True for a, k in seen_inputs)
    assert all((*a, *k.values())[-1] is True for a, k in seen_forecasts)
    assert len(seen_forecasts) >= 2


def _spy_profiled(monkeypatch, module):
    calls: list[dict] = []

    def spy(*args, **kwargs):
        calls.append(kwargs)
        return [0.0] * len(args[3])

    monkeypatch.setattr(module, "profiled_role_means", spy)
    return calls


def test_runner_profiled_means_passes_the_switch(monkeypatch) -> None:
    calls = _spy_profiled(monkeypatch, ems_runner)
    monkeypatch.setattr(ems_runner, "learned_days", lambda coordinator: [])
    monkeypatch.setattr(
        ems_runner, "_add_back_temperatures", lambda *a, **k: (0.0, {}, {})
    )
    monkeypatch.setattr(ems_runner, "_tracker", lambda coordinator: None)
    series = SimpleNamespace(
        start=datetime(2026, 12, 30, 23, 0, tzinfo=UTC),
        step_minutes=15,
        p50=[0.0] * 8,
    )
    for on in (True, False):
        coordinator = SimpleNamespace(
            config=SimpleNamespace(holiday_period_day_type=on)
        )
        calls.clear()
        ems_runner._profiled_means(
            coordinator, series, ["boiler"], frozenset({"boiler"}), UTC
        )
        assert calls[0]["holiday_period"] is on


def test_champion_load_flex_means_pass_the_switch(monkeypatch) -> None:
    calls = _spy_profiled(monkeypatch, learned_mod)
    monkeypatch.setattr(learned_mod, "entry_options", lambda coord: {})
    monkeypatch.setattr(learned_mod, "resolve_device_roles", lambda options: {})
    monkeypatch.setattr(learned_mod, "flex_roles", lambda roles: {"boiler"})
    monkeypatch.setattr(learned_mod, "learned_base_subtract_roles", lambda o: ())
    monkeypatch.setattr(learned_mod, "learned_days", lambda coord: [])
    keys = [
        datetime(2026, 12, 31, 0, 0, tzinfo=UTC) + timedelta(minutes=15 * i)
        for i in range(4)
    ]
    for on in (True, False):
        coord = SimpleNamespace(config=SimpleNamespace(holiday_period_day_type=on))
        calls.clear()
        out = learned_mod._flex_slot_means(coord, keys, UTC)
        assert set(out) == {"boiler"}
        assert calls[0]["holiday_period"] is on


def test_runner_holiday_period_on_defaults_off() -> None:
    assert ems_runner._holiday_period_on(SimpleNamespace()) is False
    on = SimpleNamespace(config=SimpleNamespace(holiday_period_day_type=True))
    assert ems_runner._holiday_period_on(on) is True
