"""Guards for the outage-management constants."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager import const as shared
from custom_components.alpha_ems_manager.ems.outage import const as oc


def _public(prefix: str, module=oc) -> dict[str, object]:
    return {k: v for k, v in vars(module).items() if k.startswith(prefix)}


def test_defaults_shadow_on_automatic_off_balance_intelligent():
    assert oc.DEFAULTS[oc.CONF_OUTAGE_SHADOW_MODE] is True
    assert oc.DEFAULTS[oc.CONF_OUTAGE_AUTOMATIC_CONTROL] is False
    assert oc.DEFAULTS[oc.CONF_OUTAGE_BALANCE_PROFILE] == oc.BALANCE_INTELLIGENT


def test_numeric_defaults():
    d = oc.DEFAULTS
    assert d[oc.CONF_OUTAGE_VOLTAGE_THRESHOLD_V] == 150
    assert d[oc.CONF_OUTAGE_CONFIRM_SECONDS] == 30
    assert d[oc.CONF_OUTAGE_PHASE_LIMIT_KW] == 3.3
    assert d[oc.CONF_OUTAGE_DURATION_P50_HOURS] == 4
    assert d[oc.CONF_OUTAGE_DURATION_P90_HOURS] == 16
    assert d[oc.CONF_OUTAGE_DURATION_MARGIN] == 0.15
    assert d[oc.CONF_OUTAGE_MIN_DWELL_MINUTES] == 20
    assert d[oc.CONF_OUTAGE_STEP_UP_MINUTES] == 60
    assert d[oc.CONF_OUTAGE_SOLAR_CREDIT] == 0


def test_defaults_are_frozen():
    with pytest.raises(TypeError):
        oc.DEFAULTS["x"] = 1  # type: ignore[index]


def test_default_keys_are_outage_option_keys():
    keys = set(_public("CONF_OUTAGE_").values())
    assert set(oc.DEFAULTS) <= keys


def test_option_keys_do_not_collide_with_existing_emergency_constants():
    outage = _public("CONF_OUTAGE_")
    assert outage
    existing = {
        **_public("CONF_EMERGENCY_", shared),
        **_public("EMERGENCY_STOP_", shared),
    }
    assert existing
    existing_values = set(existing.values())
    existing_names = set(existing)
    for name, value in outage.items():
        assert value not in existing_values, name
        assert name not in existing_names, name
    assert len(set(outage.values())) == len(outage)


@pytest.mark.parametrize(
    "values",
    [
        oc.OUTAGE_MODES,
        oc.OUTAGE_PRIORITIES,
        oc.OUTAGE_ACTIONS,
        oc.OUTAGE_BALANCE_PROFILES,
    ],
)
def test_enum_values_unique(values):
    assert len(set(values)) == len(values)


def test_enum_groups_match_named_constants():
    assert set(oc.OUTAGE_MODES) == set(_public("OUTAGE_MODE_").values()) - {None}
    assert set(oc.OUTAGE_PRIORITIES) == set(_public("PRIORITY_P").values())
    assert set(oc.OUTAGE_ACTIONS) == set(_public("ACTION_").values())
    assert set(oc.OUTAGE_BALANCE_PROFILES) == set(_public("BALANCE_").values())


def test_all_values_across_groups_distinct_within_group_only():
    # Modes, priorities, actions and profiles must not clash with each other.
    groups = [
        *oc.OUTAGE_MODES,
        *oc.OUTAGE_PRIORITIES,
        *oc.OUTAGE_ACTIONS,
        *oc.OUTAGE_BALANCE_PROFILES,
    ]
    assert len(set(groups)) == len(groups)


def test_safety_limits_are_positive_and_ordered():
    assert oc.SAFETY_FREEZER_MAX_OFF_S < oc.SAFETY_FRIDGE_MAX_OFF_S
    assert oc.SAFETY_FRIDGE_MAX_OFF_S < oc.SAFETY_BOILER_MAX_OFF_S
    assert oc.SAFETY_BOILER_MAX_OFF_S == 8 * 3600
    assert oc.SAFETY_COMPRESSOR_MIN_OFF_S > 0
    assert oc.SAFETY_COMPRESSOR_MIN_ON_S > 0


def test_sensor_keys_are_unique_and_pinned():
    assert oc.OUTAGE_SENSOR_KEYS == (
        "outage_mode",
        "outage_autonomy",
        "outage_savings",
        "outage_status",
    )
    assert len(set(oc.OUTAGE_SENSOR_KEYS)) == 4


def test_outage_executor_is_not_wired_yet():
    assert oc.OUTAGE_EXECUTOR_WIRED is False


def test_default_confirm_seconds_match_the_state_machine_default():
    from custom_components.alpha_ems_manager.ems.outage.state import DEFAULT_CONFIRM_S

    assert oc.DEFAULTS[oc.CONF_OUTAGE_CONFIRM_SECONDS] == DEFAULT_CONFIRM_S


def test_ups_is_a_default_bad_work_mode():
    assert oc.DEFAULT_OUTAGE_WORK_MODES == (
        "backup",
        "off_grid",
        "eps",
        "ups",
        "ups_mode",
    )
