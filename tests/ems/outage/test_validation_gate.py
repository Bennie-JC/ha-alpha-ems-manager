"""Truth table and runtime fallback of the automatic-control validation gate."""

from __future__ import annotations

import itertools

import pytest

from custom_components.alpha_ems_manager.ems.outage.validation_gate import (
    can_enable_auto_control,
    effective_auto_control,
    gate_open,
    required_shadow_days,
    shadow_day_count,
)

_OK = {"shadow_export_present": True, "simulation_approved": True}


@pytest.mark.parametrize(
    ("export", "approved"), list(itertools.product([False, True], repeat=2))
)
def test_gate_is_open_only_with_both_pieces_of_evidence(
    export: bool, approved: bool
) -> None:
    expected = export and approved
    assert gate_open(
        shadow_export_present=export, simulation_approved=approved, shadow_days=7
    ) is (expected)
    assert (
        can_enable_auto_control(
            shadow_export_present=export, simulation_approved=approved, shadow_days=7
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
        stored,
        shadow_export_present=export,
        simulation_approved=approved,
        shadow_days=7,
    )
    assert got is (stored is True and export and approved)


def test_cleared_approval_turns_a_stored_true_off() -> None:
    assert effective_auto_control(True, shadow_days=7, **_OK)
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
        shadow_days=7,
    )


@pytest.mark.parametrize(
    ("export", "approved"), list(itertools.product([False, True], repeat=2))
)
def test_shadow_forced_closes_the_gate_whatever_else_holds(
    export: bool, approved: bool
) -> None:
    assert not gate_open(
        shadow_export_present=export,
        simulation_approved=approved,
        shadow_forced=True,
        shadow_days=30,
    )
    assert not can_enable_auto_control(
        shadow_export_present=export,
        simulation_approved=approved,
        shadow_forced=True,
        shadow_days=30,
    )
    assert not effective_auto_control(
        True,
        shadow_export_present=export,
        simulation_approved=approved,
        shadow_forced=True,
        shadow_days=30,
    )


def test_shadow_forced_false_keeps_the_normal_gate() -> None:
    assert gate_open(
        shadow_export_present=True,
        simulation_approved=True,
        shadow_forced=False,
        shadow_days=7,
    )


@pytest.mark.parametrize(
    ("days", "expected"), [(0, False), (6, False), (7, True), (9, True)]
)
def test_gate_needs_the_required_distinct_days(days: int, expected: bool) -> None:
    assert gate_open(shadow_days=days, **_OK) is expected
    assert can_enable_auto_control(shadow_days=days, **_OK) is expected
    assert effective_auto_control(True, shadow_days=days, **_OK) is expected


def test_no_days_given_keeps_the_gate_closed() -> None:
    assert not gate_open(**_OK)
    assert not effective_auto_control(True, **_OK)


def test_required_days_cannot_go_below_the_fixed_minimum() -> None:
    assert not gate_open(shadow_days=2, required_days=1, **_OK)
    assert gate_open(shadow_days=3, required_days=1, **_OK)
    assert not gate_open(shadow_days=3, required_days=0, shadow_forced=True, **_OK)
    assert required_shadow_days({"outage_shadow_days_required": 1}) == 3
    assert required_shadow_days({"outage_shadow_days_required": 10}) == 10
    for bad in (None, "x", True, 2.5):
        assert required_shadow_days({"outage_shadow_days_required": bad}) == 7
    assert required_shadow_days(None) == 7


def test_missing_approval_closes_the_gate_even_with_many_days() -> None:
    assert not gate_open(
        shadow_export_present=True, simulation_approved=False, shadow_days=60
    )


def test_shadow_day_count_reads_distinct_days_only() -> None:
    assert shadow_day_count({"shadow_days": ["a", "a", "b"]}) == 2
    assert shadow_day_count({}) == 0
    assert shadow_day_count(None) == 0
    assert shadow_day_count({"shadow_days": "x"}) == 0
