"""Truth table and runtime fallback of the automatic-control validation gate."""

from __future__ import annotations

import itertools

import pytest

from custom_components.alpha_ems_manager.ems.outage.validation_gate import (
    can_enable_auto_control,
    effective_auto_control,
    gate_open,
)


@pytest.mark.parametrize(
    ("export", "approved"), list(itertools.product([False, True], repeat=2))
)
def test_gate_is_open_only_with_both_pieces_of_evidence(
    export: bool, approved: bool
) -> None:
    expected = export and approved
    assert gate_open(shadow_export_present=export, simulation_approved=approved) is (
        expected
    )
    assert (
        can_enable_auto_control(
            shadow_export_present=export, simulation_approved=approved
        )
        is expected
    )


@pytest.mark.parametrize("stored", [True, False, None, "yes", 1])
@pytest.mark.parametrize(
    ("export", "approved"), list(itertools.product([False, True], repeat=2))
)
def test_effective_value_needs_stored_true_and_an_open_gate(
    stored: object, export: bool, approved: bool
) -> None:
    got = effective_auto_control(
        stored, shadow_export_present=export, simulation_approved=approved
    )
    assert got is (stored is True and export and approved)


def test_cleared_approval_turns_a_stored_true_off() -> None:
    assert effective_auto_control(
        True, shadow_export_present=True, simulation_approved=True
    )
    assert not effective_auto_control(
        True, shadow_export_present=True, simulation_approved=False
    )


def test_runtime_reads_a_stale_true_as_off_when_approval_is_cleared() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems.outage.state import OutageStateMachine
    from custom_components.alpha_ems_manager.ems_runtime.outage_shadow import (
        OutageShadow,
        shadow_export_present,
    )

    shadow = OutageShadow(OutageStateMachine())
    assert shadow_export_present(shadow) is False
    shadow.summary.cycles = 3
    assert shadow_export_present(shadow) is True
    coord = SimpleNamespace(outage_approval={"simulation_approved": False})
    assert not effective_auto_control(
        True,
        shadow_export_present=shadow_export_present(shadow),
        simulation_approved=coord.outage_approval["simulation_approved"] is True,
    )


@pytest.mark.parametrize(
    ("export", "approved"), list(itertools.product([False, True], repeat=2))
)
def test_shadow_forced_closes_the_gate_whatever_else_holds(
    export: bool, approved: bool
) -> None:
    assert not gate_open(
        shadow_export_present=export, simulation_approved=approved, shadow_forced=True
    )
    assert not can_enable_auto_control(
        shadow_export_present=export, simulation_approved=approved, shadow_forced=True
    )
    assert not effective_auto_control(
        True,
        shadow_export_present=export,
        simulation_approved=approved,
        shadow_forced=True,
    )


def test_shadow_forced_false_keeps_the_normal_gate() -> None:
    assert gate_open(
        shadow_export_present=True, simulation_approved=True, shadow_forced=False
    )
