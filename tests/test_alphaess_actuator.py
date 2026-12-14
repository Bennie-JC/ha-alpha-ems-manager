"""AlphaEssActuator: permission, read-back, reset and the permit_battery read."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.alphaess_adapter import (
    AlphaEssActuator,
    actuate_battery,
    battery_permission,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.execution.permission import (
    PermissionSafety,
)

ENTITY = "number.dispatch_power"


def _steps():
    return (SimpleNamespace(entity_id=ENTITY, value=-2000.0),)


def _run(mode, permit, owner, safety=None, read=None, reset=None):
    sent: list = []
    reports: list = []
    actuator = AlphaEssActuator(
        _steps(),
        sent.append,
        read or (lambda: {ENTITY: -2000.0}),
        reset,
    )
    permission = battery_permission(
        mode,
        permit,
        owner,
        safety or PermissionSafety(reserve_floor_kwh=1.0, soc_kwh=5.0),
    )
    result = actuate_battery(actuator, permission, reports.append, clock=lambda s: None)
    return result, sent, reports


def test_active_permitted_automatic_writes_and_verifies():
    result, sent, reports = _run("active", True, "automatic")
    assert result.status == "verified" and result.wrote
    assert len(sent) == 1 and reports == [result]


@pytest.mark.parametrize(
    ("mode", "permit", "owner"),
    [
        ("trial", True, "automatic"),
        ("off", True, "automatic"),
        ("active", False, "automatic"),
        ("active", True, "external"),
        ("active", True, "manual"),
    ],
)
def test_no_write_unless_active_permitted_and_owned(mode, permit, owner):
    result, sent, reports = _run(mode, permit, owner)
    assert result.status == "denied" and not result.wrote
    assert sent == [] and reports == [result]


@pytest.mark.parametrize("raised", [False, True, None])
def test_reserve_states_raised_floor_wins(raised):
    # Effective floor is the higher one when raised; soc sits between the two.
    base, higher = 2.0, 4.0
    floor = higher if raised else base
    safety = PermissionSafety(
        reserve_floor_kwh=floor, reserve_raised=bool(raised), soc_kwh=3.0
    )
    result, sent, _ = _run("active", True, "automatic", safety)
    if raised:
        assert result.status == "denied" and sent == []
    else:
        assert result.status == "verified" and len(sent) == 1


def test_unverified_write_resets_only_when_reset_supplied():
    calls: list = []
    result, sent, _ = _run(
        "active",
        True,
        "automatic",
        read=lambda: {ENTITY: 0.0},
        reset=lambda: calls.append(1),
    )
    assert result.status == "fallback" and len(sent) == 2 and calls == [1]
    result, _, _ = _run("active", True, "automatic", read=lambda: None)
    assert result.status == "fallback"


class _Entry:
    def __init__(self, data=None, options=None):
        self.data = data or {}
        self.options = options or {}


@pytest.mark.parametrize(
    ("data", "options", "expected"),
    [
        ({}, {"permit_battery": True, "control_execution_enabled": False}, True),
        ({}, {"permit_battery": False, "control_execution_enabled": True}, False),
        ({}, {"control_execution_enabled": True}, True),
        ({}, {"control_execution_enabled": False}, False),
    ],
)
def test_permit_battery_overrides_old_flag(data, options, expected):
    cfg = SourceConfig.from_entry(_Entry(data, options))
    assert cfg.control_execution_enabled is expected
