"""Default battery investment: 11,000 EUR gross minus 1,250 EUR subsidy."""

from types import SimpleNamespace

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_INVESTMENT_EUR,
    CONF_BATTERY_SUBSIDY_EUR,
    DEFAULT_BATTERY_INVESTMENT_EUR,
    DEFAULT_BATTERY_SUBSIDY_EUR,
    resolve_battery_investment,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    resolve_wear_dc,
)
from custom_components.alpha_ems_manager.sensor_provider import device_investments


def _coordinator(gross=None, subsidy=None, credit=None, boiler=None):
    return SimpleNamespace(
        config=SimpleNamespace(
            battery_investment_eur=gross,
            battery_subsidy_eur=subsidy,
            other_one_time_credit_eur=credit,
            boiler_investment_eur=boiler,
        )
    )


def _net(options):
    got = resolve_wear_dc(options, 10.0, "system", 1.0, 1.0)
    return got.inputs["net_investment_eur"]


def test_helper_applies_defaults_only_for_unset_values() -> None:
    assert resolve_battery_investment(None, None) == (
        DEFAULT_BATTERY_INVESTMENT_EUR,
        DEFAULT_BATTERY_SUBSIDY_EUR,
    )
    assert resolve_battery_investment(8000.0, None) == (8000.0, 1250.0)
    assert resolve_battery_investment(None, 0.0) == (11000.0, 0.0)


def test_default_net_investment_is_9750() -> None:
    assert _net({}) == 9750.0
    assert device_investments(_coordinator())["battery"] == 9750.0


def test_explicit_subsidy_zero_is_kept() -> None:
    options = {CONF_BATTERY_INVESTMENT_EUR: 8000.0, CONF_BATTERY_SUBSIDY_EUR: 0.0}
    assert _net(options) == 8000.0
    assert device_investments(_coordinator(8000.0, 0.0))["battery"] == 8000.0
    assert _net({CONF_BATTERY_SUBSIDY_EUR: 0.0}) == 11000.0


def test_boiler_investment_is_not_in_the_battery_net() -> None:
    got = device_investments(_coordinator(boiler=5000.0))
    assert got["battery"] == 9750.0


def test_unset_pv_and_boiler_are_none_not_a_default() -> None:
    got = device_investments(_coordinator())
    assert got["pv"] is None
    assert got["boiler"] is None


def test_const_has_no_numeric_default_for_the_pv_amount() -> None:
    from custom_components.alpha_ems_manager import const

    names = [n for n in dir(const) if "PV_INVESTMENT" in n and n.startswith("DEFAULT")]
    assert names == []
