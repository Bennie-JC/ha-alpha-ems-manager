"""The config key table covers every CONF_* key and migrates safely."""

from __future__ import annotations

from custom_components.alpha_ems_manager import const, migration
from custom_components.alpha_ems_manager.config_keymap import (
    RENAMED_KEYS,
    UNCHANGED_KEYS,
)

CONF_VALUES = {
    v for k, v in vars(const).items() if k.startswith("CONF_") and isinstance(v, str)
}


def test_every_conf_key_is_mapped_or_unchanged() -> None:
    known = set(UNCHANGED_KEYS) | set(RENAMED_KEYS.values()) - {None}
    assert CONF_VALUES - known == set()


def test_no_stale_unchanged_entries() -> None:
    assert set(UNCHANGED_KEYS) - CONF_VALUES == set()


def test_renamed_sources_are_not_also_unchanged() -> None:
    assert set(RENAMED_KEYS) & set(UNCHANGED_KEYS) == set()
    for target in RENAMED_KEYS.values():
        assert target is None or target in CONF_VALUES


def test_migration_uses_the_table_and_keeps_unknown_keys() -> None:
    assert migration.KEY_MAPPING == RENAMED_KEYS
    options = {"control_horizon_minutes": 45, "some_unknown": [1]}
    new, dropped = migration.apply_mapping(options)
    assert new == options and dropped == []


def test_mapping_keeps_all_values_and_is_idempotent() -> None:
    table = {"old": "new", "gone": None}
    first, _ = migration.apply_mapping({"old": 1, "gone": 2, "x": 3}, table)
    assert first == {"new": 1, "x": 3}
    second, dropped = migration.apply_mapping(first, table)
    assert second == first and dropped == []


def test_grid_import_energy_entity_is_an_unchanged_key() -> None:
    assert const.CONF_GRID_IMPORT_ENERGY_ENTITY == "grid_import_energy_entity"
    assert "grid_import_energy_entity" in UNCHANGED_KEYS


def test_permit_keys_are_unchanged_keys_and_start_false() -> None:
    permits = {
        const.CONF_PERMIT_BATTERY,
        const.CONF_PERMIT_EV,
        const.CONF_PERMIT_BOILER,
        const.CONF_PERMIT_AIRCO,
        const.CONF_PERMIT_PV_CURTAIL,
    }
    assert permits <= UNCHANGED_KEYS
    assert permits.isdisjoint(RENAMED_KEYS)
    assert migration.map_permit_options({}) == dict.fromkeys(permits, False)
    # Round trip: mapping again keeps every value.
    once = migration.map_permit_options({"ev_control_enabled": True})
    assert migration.map_permit_options(once) == once


def test_control_mode_round_trips_through_the_keymap() -> None:
    assert const.CONF_CONTROL_MODE == "control_mode"
    assert "control_mode" in UNCHANGED_KEYS
    assert "control_mode" not in RENAMED_KEYS
    for mode in ("off", "trial", "active"):
        options = {"control_mode": mode, "other": 1}
        new, dropped = migration.apply_mapping(options)
        assert new == options and dropped == []


def test_removed_backup_keys_are_not_mapped_and_load_unchanged() -> None:
    old = {
        "emergency_has_backup": True,
        "emergency_backup_max_kw": 5.0,
        "outage_detect_ups_bypass": "sensor.synthetic_ups",
    }
    for key in old:
        assert key not in UNCHANGED_KEYS and key not in RENAMED_KEYS
        assert key not in CONF_VALUES
    new, dropped = migration.apply_mapping(dict(old))
    assert new == old and dropped == []


def test_ev_control_stage_is_an_unchanged_key_that_migrates_to_shadow() -> None:
    assert const.CONF_EV_CONTROL_STAGE == "ev_control_stage"
    assert "ev_control_stage" in UNCHANGED_KEYS
    assert migration.map_ev_control_stage({}) == {"ev_control_stage": "shadow"}


def test_ev_car_limit_keys_are_unchanged_and_match_the_planner_constants() -> None:
    from custom_components.alpha_ems_manager.ems.ev import const as ev_const

    for name in ("CONF_EV_CHARGE_LIMIT_ENTITY", "CONF_EV_TARGET_SOC_OVERRIDE"):
        assert getattr(const, name) == getattr(ev_const, name)
        assert getattr(const, name) in UNCHANGED_KEYS


def test_room_override_minutes_is_an_unchanged_key() -> None:
    """AC-6: the duration option is in the key table."""
    assert const.CONF_ROOM_OVERRIDE_MINUTES == "room_override_minutes"
    assert "room_override_minutes" in UNCHANGED_KEYS


def test_quarter_handover_continues_is_an_unchanged_key() -> None:
    assert "quarter_handover_continues" in UNCHANGED_KEYS


def test_planned_action_follows_model_is_an_unchanged_key() -> None:
    assert "planned_action_follows_model" in UNCHANGED_KEYS


def test_quarter_start_same_tick_is_an_unchanged_key() -> None:
    assert "quarter_start_same_tick" in UNCHANGED_KEYS


def test_serialize_control_writes_is_an_unchanged_key() -> None:
    assert "serialize_control_writes" in UNCHANGED_KEYS


def test_write_budget_constraint_is_an_unchanged_key() -> None:
    assert "write_budget_constraint" in UNCHANGED_KEYS
    assert "evening_hold_probe" in UNCHANGED_KEYS
    assert "planner_variant_shadow" in UNCHANGED_KEYS


def test_ev_energy_correction_is_a_diagnostics_only_unchanged_key() -> None:
    assert const.CONF_EV_ENERGY_CORRECTION == "ev_energy_correction"
    assert "ev_energy_correction" in UNCHANGED_KEYS


def test_financial_hold_hysteresis_is_an_unchanged_key() -> None:
    assert const.CONF_FINANCIAL_HOLD_HYSTERESIS == "financial_hold_hysteresis"
    assert "financial_hold_hysteresis" in UNCHANGED_KEYS
    assert const.DEFAULT_FINANCIAL_HOLD_HYSTERESIS is True
