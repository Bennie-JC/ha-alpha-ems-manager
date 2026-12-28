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


# --- option battery_investment_require_configured (default off) -------------------

from datetime import date  # noqa: E402

import pytest  # noqa: E402

from custom_components.alpha_ems_manager.coordinator import (  # noqa: E402
    AlphaEmsCoordinator,
    SourceConfig,
)
from custom_components.alpha_ems_manager.sensor_provider import (  # noqa: E402
    battery_investment_unknown_reason,
    payback_reading,
)

REASON = "battery_investment_not_configured"


def _opt_coordinator(require, gross=None, subsidy=None):
    coordinator = _coordinator(gross, subsidy, 0.0)
    coordinator.config.battery_investment_require_configured = require
    return coordinator


def test_option_default_is_off_in_the_config_dataclass() -> None:
    assert (
        SourceConfig.__dataclass_fields__[
            "battery_investment_require_configured"
        ].default
        is False
    )


def test_device_investments_option_off_keeps_the_default() -> None:
    got = device_investments(_opt_coordinator(False))
    assert got["battery"] == 9750.0
    assert battery_investment_unknown_reason(_opt_coordinator(False)) is None


def test_device_investments_option_on_unset_is_unknown() -> None:
    coordinator = _opt_coordinator(True)
    assert device_investments(coordinator)["battery"] is None
    assert battery_investment_unknown_reason(coordinator) == REASON


def test_device_investments_option_on_with_value_changes_nothing() -> None:
    assert device_investments(_opt_coordinator(True, 8000.0, 0.0))["battery"] == 8000.0
    assert battery_investment_unknown_reason(_opt_coordinator(True, 8000.0)) is None
    # An owner value of 0 is a set value, not unknown.
    zero = _opt_coordinator(True, 0.0, 0.0)
    assert battery_investment_unknown_reason(zero) is None
    assert device_investments(zero)["battery"] == 0.0


def test_payback_sensors_show_the_reason_not_a_default_amount() -> None:
    coordinator = _opt_coordinator(True)
    for key in ("payback_battery", "payback_total"):
        reading = payback_reading(coordinator, key, date(2026, 9, 1))
        assert (reading.value, reading.reason) == (None, REASON)


class _Reached(Exception):
    """Raised by the fake coordinator once the gate let the call through."""


def _lifetime_self(require, gross):
    def start(today):
        raise _Reached

    return SimpleNamespace(
        config=SimpleNamespace(
            battery_investment_eur=gross,
            battery_subsidy_eur=None,
            other_one_time_credit_eur=None,
            battery_investment_require_configured=require,
        ),
        _accounting_start=start,
    )


def test_lifetime_method_option_on_unset_is_unavailable_with_reason() -> None:
    got = AlphaEmsCoordinator.battery_return(
        _lifetime_self(True, None), date(2026, 9, 1)
    )
    assert got["available"] is False
    assert got["unavailable_reason"] == REASON
    assert got["gross_investment_eur"] is None
    assert got["net_investment_eur"] is None


@pytest.mark.parametrize(
    ("require", "gross"), [(False, None), (True, 8000.0), (True, 0.0)]
)
def test_lifetime_method_gate_lets_other_cases_through(require, gross) -> None:
    with pytest.raises(_Reached):
        AlphaEmsCoordinator.battery_return(
            _lifetime_self(require, gross), date(2026, 9, 1)
        )
