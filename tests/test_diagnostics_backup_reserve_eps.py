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
    ):
        assert block[key] is None
    assert block["release_failed"] is False
    assert block["raised_reserve_active"] is False
    assert block["raised_reserve_until"] is None
    assert block["raised_reserve_stays_if_ha_down"] is False
    assert set(BackupReserveWriter().snapshot()) <= set(block)


def test_the_unarmed_block_carries_the_reserved_restore_slots() -> None:
    from custom_components.alpha_ems_manager.backup_reserve import (
        FINANCIAL_RESTORE_RESERVED_WRITES,
    )

    block = backup_reserve_block(None)
    assert block["financial_slots_reserved"] == FINANCIAL_RESTORE_RESERVED_WRITES
