"""Tests for the pure write permission contract."""

from __future__ import annotations

import importlib

import pytest

from custom_components.alpha_ems_manager.ems.execution.permission import (
    Permission,
    PermissionSafety,
    decide_permission,
    unified_code,
)

# The package re-exports a function named like the module, so import by name.
sb = importlib.import_module(
    "custom_components.alpha_ems_manager.ems.status.steering_blockers"
)

OK = PermissionSafety()


def test_active_all_clear_allows_without_code():
    p = decide_permission("active", True, OK, "automatic")
    assert p == Permission(True, None, None)


@pytest.mark.parametrize(
    ("mode", "code"), [("off", sb.BLOCKER_MODE_OFF), ("trial", sb.BLOCKER_MODE_TRIAL)]
)
@pytest.mark.parametrize("permit", [True, False])
def test_off_and_trial_never_allow(mode, code, permit):
    p = decide_permission(mode, permit, OK, "automatic")
    assert (p.allowed, p.blocker_code) == (False, code)


def test_unknown_mode_is_denied():
    assert not decide_permission("bogus", True, OK, "automatic").allowed


def test_permit_off():
    p = decide_permission("active", False, OK, "automatic")
    assert p.blocker_code == sb.BLOCKER_NOT_PERMITTED


@pytest.mark.parametrize(
    ("owner", "code"),
    [
        ("external", sb.BLOCKER_FOREIGN_DISPATCH),
        ("manual", sb.BLOCKER_OWNER_NOT_AUTOMATIC),
        ("returning", sb.BLOCKER_OWNER_NOT_AUTOMATIC),
    ],
)
def test_owner_denials(owner, code):
    assert decide_permission("active", True, OK, owner).blocker_code == code


@pytest.mark.parametrize(
    ("safety", "code"),
    [
        (PermissionSafety(conflict=True), sb.BLOCKER_CONFLICT),
        (PermissionSafety(cooldown=True), sb.BLOCKER_COOLDOWN),
        (PermissionSafety(tariffs_confirmed=False), sb.BLOCKER_TARIFFS_UNCONFIRMED),
        (PermissionSafety(capability_available=None), sb.BLOCKER_CAPABILITY_UNKNOWN),
        (
            PermissionSafety(capability_available=False),
            sb.BLOCKER_CAPABILITY_NOT_AVAILABLE,
        ),
    ],
)
def test_safety_denials_carry_one_code(safety, code):
    p = decide_permission("active", True, safety, "automatic")
    assert (p.allowed, p.blocker_code) == (False, code)


def test_precedence_mode_permit_owner_safety():
    bad = PermissionSafety(conflict=True, cooldown=True)
    assert (
        decide_permission("trial", False, bad, "manual").blocker_code
        == sb.BLOCKER_MODE_TRIAL
    )
    assert (
        decide_permission("active", False, bad, "manual").blocker_code
        == sb.BLOCKER_NOT_PERMITTED
    )
    assert (
        decide_permission("active", True, bad, "manual").blocker_code
        == sb.BLOCKER_OWNER_NOT_AUTOMATIC
    )
    assert (
        decide_permission("active", True, bad, "automatic").blocker_code
        == sb.BLOCKER_CONFLICT
    )


@pytest.mark.parametrize(
    ("raised", "floor", "soc", "allowed"),
    [
        (False, 0.0, 0.0, True),  # reserve off: floor zero
        (False, 2.0, 2.5, True),  # on, not raised, above
        (False, 2.0, 1.5, False),  # on, not raised, below
        (True, 4.0, 4.0, True),  # raised, at floor
        (True, 4.0, 3.0, False),  # raised: between the two floors (2 < 3 < 4)
    ],
)
def test_reserve_states(raised, floor, soc, allowed):
    s = PermissionSafety(reserve_floor_kwh=floor, reserve_raised=raised, soc_kwh=soc)
    p = decide_permission("active", True, s, "automatic")
    assert p.allowed is allowed
    if not allowed:
        assert p.blocker_code.startswith(sb.BLOCKER_SAFETY_PREFIX)
    else:
        assert p.blocker_code is None


def test_verify_failed_constant_exists():
    assert sb.BLOCKER_VERIFY_FAILED == "verify_failed"


@pytest.mark.parametrize(
    ("old", "mode", "new"),
    [
        ("mode_not_active", "off", "mode_off"),
        ("mode_not_active", "trial", "mode_trial"),
        ("control_disabled", "active", "not_permitted"),
        ("execution_not_enabled", "active", "not_permitted"),
        ("execution_unavailable", "active", "execution_unavailable"),
        ("not_planned", "active", "not_planned"),
    ],
)
def test_alias_table(old, mode, new):
    assert unified_code(old, mode) == new


def test_old_code_still_resolves():
    assert sb.BLOCKER_MODE_NOT_ACTIVE == "mode_not_active"


def test_unknown_soc_denies_reserve():
    s = PermissionSafety(reserve_floor_kwh=2.0, soc_kwh=None)
    p = decide_permission("active", True, s, "automatic")
    assert p.blocker_code == "safety_reserve"


@pytest.mark.parametrize("mode", ["off", "trial", "active"])
@pytest.mark.parametrize("permit", [True, False])
@pytest.mark.parametrize("owner", ["automatic", "external", "manual"])
@pytest.mark.parametrize("safe", [True, False])
def test_truth_table(mode, permit, owner, safe):
    s = OK if safe else PermissionSafety(conflict=True)
    p = decide_permission(mode, permit, s, owner)
    should = mode == "active" and permit and owner == "automatic" and safe
    assert p.allowed is should
    assert (p.blocker_code is None) is should
