"""The manual battery efficiency is no longer a form field but stays the fallback."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.alpha_ems_manager.config_flow import _battery_planning_schema
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig


def _entry(data=None, options=None):
    return SimpleNamespace(data=data or {}, options=options or {})


def _keys(schema) -> set[str]:
    return {str(k) for k in schema.schema}


def test_field_is_gone_from_both_forms() -> None:
    assert CONF_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT not in _keys(
        _battery_planning_schema()
    )
    assert CONF_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT not in _keys(
        _battery_planning_schema(lambda _key, default: default)
    )


def test_stored_efficiency_is_the_fallback() -> None:
    entry = _entry(data={CONF_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT: 84.0})
    cfg = SourceConfig.from_entry(entry)
    assert cfg.battery_round_trip_efficiency_percent == 84.0


def test_stored_efficiency_in_options_is_the_fallback() -> None:
    entry = _entry(options={CONF_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT: 77.0})
    cfg = SourceConfig.from_entry(entry)
    assert cfg.battery_round_trip_efficiency_percent == 77.0


def test_absent_efficiency_uses_the_default_constant() -> None:
    cfg = SourceConfig.from_entry(_entry())
    assert (
        cfg.battery_round_trip_efficiency_percent
        == DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT
    )


def test_fallback_is_identical_for_an_unchanged_installation() -> None:
    """An entry that stored the default value plans exactly like one without it."""
    stored = SourceConfig.from_entry(
        _entry(
            data={
                CONF_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT: (
                    DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT
                )
            }
        )
    )
    assert stored == SourceConfig.from_entry(_entry())
