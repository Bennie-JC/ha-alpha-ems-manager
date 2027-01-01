"""The 14 internal status sensors sit in the Diagnostic category (#5321)."""

from __future__ import annotations

from pathlib import Path

from homeassistant.const import EntityCategory

from custom_components.alpha_ems_manager.sensor import (
    EMERGENCY_RESERVE_SENSORS,
    EXPECTATION_TOTAL_SENSORS,
    SENSORS,
)

ROOT = Path(__file__).resolve().parent.parent

DIAGNOSTIC_KEYS = (
    "battery_owner",
    "campaign_starts_today",
    "control_state",
    "ng_plan_horizon",
    "ng_plan_net_cost",
    "ng_solve_time",
    "ng_active_strategy",
    "ng_fallback_reason",
    "emergency_weather_warnings",
    "emergency_interruptions",
    "emergency_reserve_cost",
    "emergency_sources",
    "measured_load_so_far",
    "expected_remaining_load",
)

ALL = (*SENSORS, *EMERGENCY_RESERVE_SENSORS, *EXPECTATION_TOTAL_SENSORS)


def _by_key() -> dict:
    return {d.key: d for d in ALL}


def test_fourteen_keys_are_diagnostic() -> None:
    by_key = _by_key()
    assert len(set(DIAGNOSTIC_KEYS)) == 14
    for key in DIAGNOSTIC_KEYS:
        assert by_key[key].entity_category == EntityCategory.DIAGNOSTIC, key


def test_other_expectation_sensors_keep_no_category() -> None:
    for desc in EXPECTATION_TOTAL_SENSORS:
        if desc.key not in DIAGNOSTIC_KEYS:
            assert desc.entity_category is None, desc.key


def test_no_duplicate_keys_and_all_14_present() -> None:
    keys = [d.key for d in ALL]
    assert len(keys) == len(set(keys))
    assert set(DIAGNOSTIC_KEYS) <= set(keys)


def test_dashboard_and_export_script_do_not_read_the_keys() -> None:
    files = sorted(
        (ROOT / "custom_components/alpha_ems_manager/dashboard").rglob("*.py")
    )
    files.append(ROOT / "scripts/export_dashboard.py")
    assert len(files) > 2
    for path in files:
        text = path.read_text(encoding="utf-8")
        # The payback sensor has a ``control_state`` attribute that the
        # dashboard reads; it is not the diagnostic sensor key of that name.
        text = text.replace("``control_state``", "").replace(
            "state_attr('@E@', 'control_state')", ""
        )
        for key in DIAGNOSTIC_KEYS:
            assert key not in text, f"{key} appears in {path.name}"
