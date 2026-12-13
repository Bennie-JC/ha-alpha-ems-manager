"""Measurement-source selector wiring for grid and PV power."""

from __future__ import annotations

from types import SimpleNamespace

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.energy.source_select import (
    HYSTERESIS_MARGIN,
    SourceChoice,
)
from custom_components.alpha_ems_manager.ems_runtime.learned import (
    SOURCE_MIN_CONFIDENCE,
    SourceSeries,
    record_source_samples,
    resolve_source,
)
from custom_components.alpha_ems_manager.normalization import PowerFlows


def _choice(chosen: str, confidence: float) -> SourceChoice:
    return SourceChoice(chosen, {}, confidence)


def test_override_wins_over_auto_and_confidence() -> None:
    res = resolve_source("alternative", _choice("primary", 0.9), "sensor.p", "sensor.a")
    assert (res.source, res.entity, res.mode) == ("alternative", "sensor.a", "override")
    res = resolve_source("primary", _choice("alternative", 1.0), "sensor.p", "sensor.a")
    assert (res.source, res.entity) == ("primary", "sensor.p")


def test_auto_needs_confidence_to_leave_primary() -> None:
    low = resolve_source(
        "auto", _choice("alternative", SOURCE_MIN_CONFIDENCE - 0.01), "p", "a"
    )
    assert (low.source, low.mode) == ("primary", "low_confidence")
    high = resolve_source(
        "auto", _choice("alternative", SOURCE_MIN_CONFIDENCE), "p", "a"
    )
    assert (high.source, high.entity) == ("alternative", "a")
    assert resolve_source("auto", _choice("primary", 0.8), "p", "a").source == "primary"


def _series(alt_residual: float, primary_residual: float = 100.0) -> SourceSeries:
    series = SourceSeries()
    for i in range(30):
        series.add("primary", i * 60.0, 100.0, primary_residual)
        series.add("alternative", i * 60.0, 100.0, alt_residual)
    return series


def test_no_flapping_with_alternating_scores() -> None:
    """Scores alternating inside the hysteresis margin never leave the primary."""
    from custom_components.alpha_ems_manager.ems.energy.source_select import (
        RESIDUAL_SCALE_W,
        WEIGHT_RESIDUAL,
        select_source,
    )

    # Residual difference worth less than the margin in either direction.
    delta = (HYSTERESIS_MARGIN / 2) * RESIDUAL_SCALE_W / WEIGHT_RESIDUAL
    for alt in (100.0 - delta, 100.0 + delta) * 5:
        choice = select_source(_series(alt).candidates(), "primary")
        assert resolve_source("auto", choice, "p", "a").source == "primary"


def test_clearly_better_alternative_is_chosen() -> None:
    from custom_components.alpha_ems_manager.ems.energy.source_select import (
        select_source,
    )

    choice = select_source(_series(0.0, 400.0).candidates(), "primary")
    res = resolve_source("auto", choice, "p", "a")
    assert res.source == "alternative" and res.confidence >= SOURCE_MIN_CONFIDENCE


def test_series_is_bounded() -> None:
    series = SourceSeries()
    for i in range(1000):
        series.add("primary", float(i), 1.0, 0.0)
    assert len(series.values["primary"]) < 1000


def _coord(**cfg) -> SimpleNamespace:
    config = SimpleNamespace(
        grid_power_entity="sensor.g",
        grid_power_alt_entity=None,
        grid_source_override="auto",
        pv_power_entity="sensor.pv",
        pv_power_alt_entity=None,
        pv_source_override="auto",
        has_pv=True,
    )
    for key, val in cfg.items():
        setattr(config, key, val)
    values = {"sensor.g": 100.0, "sensor.ga": 100.0, "sensor.pv": 0.0}
    coord = SimpleNamespace(
        config=config,
        source_series={},
        source_resolution={},
        _read_power=values.get,
        read_flows=lambda **kw: PowerFlows(0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
    )
    return coord


def test_no_alternative_changes_nothing() -> None:
    coord = _coord()
    record_source_samples(coord, 1.0)
    assert coord.source_series == {} and coord.source_resolution == {}


def test_override_alternative_is_resolved_from_sampling() -> None:
    coord = _coord(
        grid_power_alt_entity="sensor.ga", grid_source_override="alternative"
    )
    record_source_samples(coord, 1.0)
    assert coord.source_resolution["grid"].entity == "sensor.ga"
    assert "pv" not in coord.source_resolution
    coord.config.grid_power_alt_entity = None
    record_source_samples(coord, 2.0)
    assert coord.source_resolution == {}


async def test_diagnostics_list_value_source_confidence(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["learning"]["measurement_source"]
    assert set(block) == {"grid", "pv"}
    for flow in block.values():
        assert {"value", "source", "confidence"} <= set(flow)
        assert flow["source"] == "primary"
        assert flow["alternative_configured"] is False


async def test_resolved_alternative_drives_read_flows(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems_runtime.learned import (
        SourceResolution,
    )

    coordinator = setup_integration.runtime_data
    primary = coordinator.config.grid_power_entity
    assert coordinator.resolved_entity("grid") == primary
    coordinator.source_resolution["grid"] = SourceResolution(
        "alternative", "sensor.alt_grid", 0.9, "override"
    )
    assert coordinator.resolved_entity("grid") == "sensor.alt_grid"
    hass.states.async_set("sensor.alt_grid", "1500", {"unit_of_measurement": "W"})
    flows = coordinator.read_flows()
    assert 1500.0 in (flows.grid_import_w, flows.grid_export_w)
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["measurement_source"]
    assert block["grid"]["source"] == "alternative"
    assert block["grid"]["value"] == 1500.0
