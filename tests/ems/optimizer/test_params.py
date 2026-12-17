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
    FALLBACK_WEAR_EUR_PER_DC_KWH,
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
        assert got[PARAM_MIN_TRADE_GAIN].value == 0.10
        assert got[PARAM_GRID_CHARGE_MARGIN].value == 0.0
        assert {s.source for s in got.values()} == {SOURCE_DEFAULT_UNCONFIRMED}
        assert all(s.confidence is None for s in got.values())


def test_stored_options_are_overrides_including_zero() -> None:
    options = {
        CONF_MINIMUM_TRADE_GAIN_EUR: 0.25,
        CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH: 0.02,
    }
    got = resolve_parameters(options)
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
    assert PARAM_WEAR not in PARAMETERS
    report = provenance_report({CONF_MINIMUM_TRADE_GAIN_EUR: 0.3})
    assert set(report) == set(PARAMETERS) | {"season", PARAM_WEAR}
    assert report[PARAM_MIN_TRADE_GAIN] == {
        "value": 0.3,
        "unit": "EUR/run",
        "source": SOURCE_OVERRIDE,
        "confidence": None,
    }
    assert report[PARAM_WEAR]["source"] == "fallback"
    assert report[PARAM_WEAR]["unit"] == "EUR/kWh throughput"


def _migrate(options: dict) -> dict:
    hass = MagicMock()
    entry = SimpleNamespace(options=options, minor_version=5)
    _migrate_2_5_to_2_6(hass, entry)
    return dict(hass.config_entries.async_update_entry.call_args.kwargs["options"])


def test_an_old_stored_zero_is_dropped_and_wear_is_resolved() -> None:
    migrated = _migrate({CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0})
    wear = provenance_report(migrated)[PARAM_WEAR]
    assert wear["source"] == "fallback"
    assert wear["value"] == FALLBACK_WEAR_EUR_PER_DC_KWH / 2


def test_a_deliberate_stored_value_survives_the_migration() -> None:
    migrated = _migrate({CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.037})
    wear = provenance_report(migrated)[PARAM_WEAR]
    assert wear["source"] == "floor"
    assert wear["value"] == pytest.approx(0.037)
    assert wear["inputs"]["floor_binding"] is True
    assert wear["inputs"]["override_eur_per_ac_kwh"] == 0.037


def test_a_stored_value_below_the_derived_one_is_not_applied() -> None:
    options = {"battery_investment_eur": 10000.0}
    plain = provenance_report(options)[PARAM_WEAR]
    low = provenance_report(
        {**options, CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.01}
    )[PARAM_WEAR]
    assert plain["source"] == "fallback"
    assert (low["value"], low["source"]) == (plain["value"], plain["source"])
    assert low["inputs"]["floor_binding"] is False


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
