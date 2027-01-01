"""The ``eps_safe`` constant of the ``backup_reserve`` diagnostics block."""

from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter
from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block


def test_eps_safe_is_never_true_and_unproven() -> None:
    for writer in (None, BackupReserveWriter()):
        block = backup_reserve_block(writer)
        assert block["eps_safe"] is False
        assert block["eps_safe_state"] == "unproven"


def test_the_unarmed_shape_has_the_financial_keys_as_none() -> None:
    block = backup_reserve_block(None)
    for key in (
        "financial_target",
        "financial_target_capped",
        "financial_until",
        "emergency_level",
        "effective_level",
        "last_decision_reason",
        "last_return_to_emergency_at",
        "release_failed_at",
        "last_unload_path",
        "last_start_path",
        "release_withheld",
    ):
        assert block[key] is None
    assert block["restored_hold_state"] == "none"
    assert block["post_write_peak"] == {
        "peak_kw": None,
        "window_start_at": None,
        "write_level": None,
        "ceiling_kw": None,
        "above_ceiling": False,
        "window_closed": False,
        "write_kind": None,
        "previous_level": None,
        "direction": None,
        "first_above_ceiling_after_s": None,
        "peak_export_kw": None,
        "samples_above_ceiling": 0,
        "seconds_above_ceiling": 0.0,
    }
    assert block["release_failed"] is False
    assert block["raised_reserve_active"] is False
    assert block["raised_reserve_until"] is None
    assert block["raised_reserve_stays_if_ha_down"] is False
    assert set(BackupReserveWriter().snapshot()) <= set(block)


def test_the_unarmed_block_carries_the_reserved_restore_slots() -> None:
    from custom_components.alpha_ems_manager.backup_reserve import (
        FINANCIAL_CHARGE_PROTECT_WRITES,
        FINANCIAL_RESTORE_RESERVED_WRITES,
    )

    block = backup_reserve_block(None)
    assert block["financial_slots_reserved"] == FINANCIAL_RESTORE_RESERVED_WRITES
    assert block["financial_charge_slots_reserved"] == FINANCIAL_CHARGE_PROTECT_WRITES


def test_release_withheld_is_pinned_in_the_block() -> None:
    writer = BackupReserveWriter()
    assert backup_reserve_block(writer)["release_withheld"] is None
    writer.release_withheld = {
        "reason": "below_min_benefit",
        "benefit_eur": 0.0,
        "at": "2026-12-19T12:16:00+00:00",
    }
    block = backup_reserve_block(writer)
    assert block["release_withheld"] == {
        "reason": "below_min_benefit",
        "benefit_eur": 0.0,
        "at": "2026-12-19T12:16:00+00:00",
    }
    assert set(block["release_withheld"]) == {"reason", "benefit_eur", "at"}


def test_the_unarmed_shape_has_the_readback_difference_keys() -> None:
    block = backup_reserve_block(None)
    assert block["readback_target_differs"] is False
    assert block["readback_target_differs_since_s"] is None


def test_the_unarmed_block_has_the_same_keys_as_the_writer_snapshot() -> None:
    from custom_components.alpha_ems_manager.backup_reserve import (
        FINANCIAL_MAX_WRITES_PER_DAY,
        FINANCIAL_RESTORE_RESERVED_WRITES,
        BackupReserveWriter,
    )

    block = backup_reserve_block(None)
    assert block["financial_charge_ahead"] is False
    assert block["financial_protects_charge"] is False
    assert block["slot_protection"] is False
    assert block["day_hold_planned"] is False
    assert block["last_slot_released_no_night_charge"] is False
    assert block["financial_plan_slots"] == (
        FINANCIAL_MAX_WRITES_PER_DAY - FINANCIAL_RESTORE_RESERVED_WRITES
    )
    snap = BackupReserveWriter().snapshot()
    for key in (
        "financial_charge_ahead",
        "financial_protects_charge",
        "slot_protection",
        "day_hold_planned",
        "last_slot_released_no_night_charge",
        "financial_plan_slots",
    ):
        assert key in snap
        assert block[key] == snap[key]
