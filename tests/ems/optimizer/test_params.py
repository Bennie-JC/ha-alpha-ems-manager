"""Parameter resolver: provenance, units, non-negativity, migration (#1712)."""

import math
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import _migrate_2_5_to_2_6
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    CONF_MINIMUM_TRADE_GAIN_EUR,
)
from custom_components.alpha_ems_manager.ems.optimizer.params import (
    PARAM_GRID_CHARGE_MARGIN,
    PARAM_MIN_TRADE_GAIN,
    PARAM_WEAR,
    PARAMETERS,
    provenance_report,
    resolve_parameter,
    resolve_parameters,
)
from custom_components.alpha_ems_manager.ems.provenance import (
    SOURCE_DEFAULT_UNCONFIRMED,
    SOURCE_OVERRIDE,
)


def test_defaults_unchanged_when_nothing_is_known() -> None:
    for options in (None, {}):
        got = resolve_parameters(options)
        assert got[PARAM_WEAR].value == 0.005
        assert got[PARAM_MIN_TRADE_GAIN].value == 0.10
        assert got[PARAM_GRID_CHARGE_MARGIN].value == 0.0
        assert {s.source for s in got.values()} == {SOURCE_DEFAULT_UNCONFIRMED}
        assert all(s.confidence is None for s in got.values())


def test_stored_options_are_overrides_including_zero() -> None:
    options = {
        CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0,
        CONF_MINIMUM_TRADE_GAIN_EUR: 0.25,
        CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH: 0.02,
    }
    got = resolve_parameters(options)
    assert got[PARAM_WEAR].value == 0.0
    assert got[PARAM_MIN_TRADE_GAIN].value == 0.25
    assert got[PARAM_GRID_CHARGE_MARGIN].value == 0.02
    assert {s.source for s in got.values()} == {SOURCE_OVERRIDE}


@pytest.mark.parametrize("bad", [-0.1, math.nan, math.inf, True, "0.2", None])
def test_unusable_values_fall_back_to_the_default(bad: object) -> None:
    for name, (key, default, _unit) in PARAMETERS.items():
        got = resolve_parameter({key: bad}, name)
        assert got.value == default
        assert got.source == SOURCE_DEFAULT_UNCONFIRMED
        assert got.value >= 0


def test_units_are_distinct_per_base() -> None:
    units = {name: unit for name, (_k, _d, unit) in PARAMETERS.items()}
    assert units[PARAM_MIN_TRADE_GAIN] == "EUR/run"
    assert units[PARAM_GRID_CHARGE_MARGIN] == "EUR/kWh grid"
    assert units[PARAM_WEAR] == "EUR/kWh throughput"
    report = provenance_report({CONF_MINIMUM_TRADE_GAIN_EUR: 0.3})
    assert set(report) == set(PARAMETERS) | {"season"}
    assert report[PARAM_MIN_TRADE_GAIN] == {
        "value": 0.3,
        "unit": "EUR/run",
        "source": SOURCE_OVERRIDE,
        "confidence": None,
    }
    assert report[PARAM_WEAR]["source"] == SOURCE_DEFAULT_UNCONFIRMED


def _migrate(options: dict) -> dict:
    hass = MagicMock()
    entry = SimpleNamespace(options=options, minor_version=5)
    _migrate_2_5_to_2_6(hass, entry)
    return dict(hass.config_entries.async_update_entry.call_args.kwargs["options"])


def test_an_old_stored_default_is_not_a_deliberate_choice() -> None:
    migrated = _migrate({CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0})
    wear = resolve_parameter(migrated, PARAM_WEAR)
    assert wear.source == SOURCE_DEFAULT_UNCONFIRMED
    assert wear.value == 0.005


def test_a_deliberate_stored_value_survives_the_migration() -> None:
    migrated = _migrate({CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.037})
    wear = resolve_parameter(migrated, PARAM_WEAR)
    assert wear.source == SOURCE_OVERRIDE
    assert wear.value == 0.037


def test_season_factor_defaults_and_report() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer import params

    assert params.season_margin_factor("winter") == 1.0
    assert params.season_margin_factor("summer") == 1.0
    assert params.season_margin_factor(None) == 1.0
    assert params.season_margin_factor("autumn") == 1.0
    entry = provenance_report(None)[params.PARAM_SEASON]
    assert entry["source"] == SOURCE_DEFAULT_UNCONFIRMED
    assert set(entry) == {"value", "unit", "source", "confidence"}
    assert set(entry["value"]) == {"winter", "summer"}
