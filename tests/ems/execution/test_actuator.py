"""Tests for the pure actuator contract."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.execution.actuator import (
    Capabilities,
    Command,
    run_actuation,
)
from custom_components.alpha_ems_manager.ems.execution.permission import (
    PermissionSafety,
    decide_permission,
)


class FakeClock:
    def __init__(self):
        self.sleeps = []

    def __call__(self, seconds):
        self.sleeps.append(seconds)


class FakeActuator:
    def __init__(self, observed=(10.0,), apply_exc=None, read_exc=None, caps=None):
        self.observed = list(observed)  # one read-back value per read
        self.apply_exc = apply_exc
        self.read_exc = read_exc
        self.caps = caps or Capabilities(0.0, 100.0)
        self.applied = []
        self.fallbacks = 0
        self.reads = 0

    def capabilities(self):
        return self.caps

    def read_state(self):
        self.reads += 1
        if self.read_exc:
            raise self.read_exc
        i = min(self.reads - 1, len(self.observed) - 1)
        return self.observed[i]

    def plan_commands(self, intent):
        return [Command("p", intent)]

    def apply(self, commands):
        self.applied.append(list(commands))
        if self.apply_exc:
            raise self.apply_exc

    def verify(self, commands, state):
        return [state]

    def fallback(self):
        self.fallbacks += 1


ALLOW = decide_permission("active", True, PermissionSafety(), "automatic")


def run(act, intent=10.0, permission=ALLOW, clock=None, **kw):
    clock = clock or FakeClock()
    return run_actuation(act, intent, permission, clock=clock, **kw), clock


def test_defaults_and_boundary_tolerance():
    r, clk = run(FakeActuator(observed=(10.5,)))
    assert r.verified and r.wrote and not clk.sleeps
    r, clk = run(FakeActuator(observed=(10.5001, 10.5001)))
    assert not r.verified and r.reason == "verify_failed"
    assert clk.sleeps == [5.0]


def test_custom_tolerance():
    r, _ = run(FakeActuator(observed=(12.0,)), tolerance=2.0)
    assert r.verified


def test_mismatch_retries_once_then_fallback():
    act = FakeActuator(observed=(0.0, 0.0, 10.0))
    r, clk = run(act, retry_interval_s=7.0)
    assert (r.status, r.reason, r.wrote, r.verified) == (
        "fallback",
        "verify_failed",
        True,
        False,
    )
    assert clk.sleeps == [7.0]
    assert len(act.applied) == 2 and act.fallbacks == 1


def test_retry_can_succeed():
    act = FakeActuator(observed=(0.0, 10.0))
    r, clk = run(act)
    assert r.verified and clk.sleeps == [5.0] and act.fallbacks == 0


def test_clamped_to_hard_limits():
    act = FakeActuator(observed=(100.0,))
    r, _ = run(act, intent=250.0)
    assert act.applied[0][0].value == 100.0 and r.verified


@pytest.mark.parametrize("exc", [TimeoutError(), RuntimeError("x")])
def test_apply_exception_never_raises(exc):
    act = FakeActuator(apply_exc=exc)
    r, _ = run(act)
    assert r.reason == "apply_failed" and not r.verified and act.fallbacks == 1


@pytest.mark.parametrize("exc", [TimeoutError(), RuntimeError("x")])
def test_read_exception_never_raises(exc):
    r, _ = run(FakeActuator(read_exc=exc))
    assert r.reason == "read_failed" and r.wrote and not r.verified


def test_fallback_exception_swallowed():
    act = FakeActuator(apply_exc=RuntimeError())
    act.fallback = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    r, _ = run(act)
    assert r.status == "fallback"


@pytest.mark.parametrize(
    ("raised", "floor", "soc", "allowed"),
    [
        (False, 0.0, 0.0, True),  # emergency reserve off
        (False, 2.0, 3.0, True),  # on, not raised
        (True, 5.0, 3.0, False),  # on, raised, below floor
    ],
)
def test_permission_reserve_states(raised, floor, soc, allowed):
    perm = decide_permission(
        "active",
        True,
        PermissionSafety(reserve_floor_kwh=floor, reserve_raised=raised, soc_kwh=soc),
        "automatic",
    )
    act = FakeActuator()
    r, _ = run(act, permission=perm)
    assert perm.allowed is allowed
    if allowed:
        assert r.verified
    else:
        assert act.applied == [] and r.status == "denied"
        assert r.reason == perm.blocker_code and not r.wrote


@pytest.mark.parametrize("owner", ["external", "other"])
def test_denied_owner_zero_apply(owner):
    perm = decide_permission("active", True, PermissionSafety(), owner)
    act = FakeActuator()
    r, _ = run(act, permission=perm)
    assert act.applied == [] and act.reads == 0 and r.reason == perm.blocker_code


def test_ledger_keeps_last_result_per_device():
    from custom_components.alpha_ems_manager.ems.execution.actuator import (
        WriteResult,
    )
    from custom_components.alpha_ems_manager.ems.execution.ledger import (
        ActuatorLedger,
    )

    ledger = ActuatorLedger()
    assert ledger.last("ev") is None
    first = WriteResult("denied", "x")
    second = WriteResult("verified", None, True, True)
    ledger.record("ev", first)
    ledger.record("boiler", first)
    ledger.record("ev", second)
    assert ledger.last("ev") is second
    assert ledger.last("boiler") is first
    assert set(ledger.snapshot()) == {"ev", "boiler"}
