"""Per-dispatch diagnostics (issue #3078): mode, eps_safe and the dead-man applied.

Synthetic only. D-0387: no dispatch mode is proven emergency-power-safe, so
``eps_safe`` is False everywhere; ``deadman_s`` is the read-back duration and
``None`` without one, never an invented value. Each publish site has its own test.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_MODE_MAP,
    EPS_SAFE_SOURCE_UNPROVEN,
)
from custom_components.alpha_ems_manager.diagnostics import _execution_block

from .test_beta23_lifecycle_reporting import report_at, stage_b_coordinator
from .test_floor_enforcement_own_mode import NOW

FIELDS = {
    "dispatch_mode",
    "eps_safe",
    "eps_safe_source",
    "deadman_s",
    "deadman_applied",
}
SOURCE = "unproven: docs/ems-ng/ALPHAESS_DISPATCH.md"


def _assert_unproven(block: dict) -> None:
    assert set(block) >= FIELDS
    assert block["eps_safe"] is False
    assert block["eps_safe_source"] == SOURCE


@pytest.mark.parametrize("mode", sorted(DISPATCH_MODE_MAP))
def test_every_mode_is_unproven_emergency_power_safe(mode: int) -> None:
    info = DISPATCH_MODE_MAP[mode]
    assert info.eps_safe is False
    assert info.eps_safe_source == SOURCE == EPS_SAFE_SOURCE_UNPROVEN


# --- publish site: _build_control_report safety block (deadman_duration_minutes)
async def test_safety_block_carries_the_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry, freezer
) -> None:
    freezer.move_to(NOW)
    coordinator = await stage_b_coordinator(hass, setup_integration)
    safety = report_at(coordinator, NOW, [])["safety"]
    _assert_unproven(safety)
    assert safety["deadman_s"] is None and safety["deadman_applied"] is None
    coordinator._deadman_fallback_since = NOW
    assert report_at(coordinator, NOW, [])["safety"]["deadman_applied"] is False


# --- publish site: the Off report's write_boundary
async def test_off_report_write_boundary_carries_the_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry, freezer
) -> None:
    freezer.move_to(NOW)
    coordinator = await stage_b_coordinator(hass, setup_integration)
    boundary = coordinator._off_report(NOW)["write_boundary"]
    _assert_unproven(boundary)
    assert boundary["deadman_s"] is None and boundary["deadman_applied"] is None


# --- publish site: diagnostics.py execution block
def test_diagnostics_execution_block_carries_the_fields() -> None:
    coordinator = SimpleNamespace(
        control_report={"execution": {"available": True}},
        last_stop=None,
        recent_stops=[],
        dispatch_diagnostics=lambda: {
            "dispatch_mode": 2,
            "eps_safe": False,
            "eps_safe_source": SOURCE,
            "deadman_s": 180.0,
            "deadman_applied": True,
        },
    )
    block = _execution_block(coordinator)
    _assert_unproven(block)
    assert block["dispatch_mode"] == 2
    assert block["deadman_s"] == 180.0 and block["deadman_applied"] is True
    assert block["available"] is True


def _clamp_fake(decision, tracker, raises=False):
    """A coordinator stand-in on the fallback path of ``_dispatch_setpoint``."""
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    if raises:

        def note(*_a, **_k):
            raise RuntimeError("boom")

        tracker = SimpleNamespace(note_dispatch=note)
    fake = SimpleNamespace(
        _quarter=None,
        _carried=None,
        ems_shadow=SimpleNamespace(plan_execution=tracker),
        _setpoint_for=lambda _target, _now: decision,
    )
    fake._note_dispatch_diagnostics = lambda d, n: (
        AlphaEmsCoordinator._note_dispatch_diagnostics(fake, d, n)
    )
    return fake, AlphaEmsCoordinator._dispatch_setpoint


def test_dispatch_setpoint_hands_the_clamp_to_history_and_returns_the_decision() -> (
    None
):
    from custom_components.alpha_ems_manager.const import DISPATCH_LIMIT_GRID_LIMIT
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        PlanExecutionTrace,
    )

    tracker = PlanExecutionTrace()
    decision = SimpleNamespace(limited_by=DISPATCH_LIMIT_GRID_LIMIT, calculated_kw=-8.4)
    fake, fn = _clamp_fake(decision, tracker)
    assert fn(fake, NOW) is decision  # the setpoint is returned untouched
    assert list(tracker._dispatch.values()) == [(DISPATCH_LIMIT_GRID_LIMIT, -8.4)]


def test_a_failing_history_note_never_changes_the_returned_setpoint() -> None:
    decision = SimpleNamespace(limited_by="grid_limit", calculated_kw=-8.4)
    fake, fn = _clamp_fake(decision, None, raises=True)
    assert fn(fake, NOW) is decision


def test_no_setpoint_leaves_the_history_untouched() -> None:
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        PlanExecutionTrace,
    )

    tracker = PlanExecutionTrace()
    fake, fn = _clamp_fake(None, tracker)
    assert fn(fake, NOW) is None
    assert tracker._dispatch == {}


# --- issue #4512: written versus read-back duration and the tolerance verdict
def _review_fake(readback_s: float, minutes: float = 2.5):
    from datetime import timedelta

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    fake = SimpleNamespace(
        _deadman_pending=(minutes, NOW),
        _deadman_unlanded=False,
        _deadman_fallback_since=None,
        _deadman_last_check=None,
        _deadman_write_times=__import__("collections").deque(maxlen=240),
        _deadman_readback=AlphaEmsCoordinator._deadman_readback,
    )
    fake._deadman_check = AlphaEmsCoordinator._deadman_check
    fake._deadman_not_applied = AlphaEmsCoordinator._deadman_not_applied
    snapshot = SimpleNamespace(dispatch_time_s=readback_s)
    AlphaEmsCoordinator._deadman_review(fake, snapshot, NOW + timedelta(minutes=2))
    return fake, AlphaEmsCoordinator.dispatch_diagnostics(fake)


@pytest.mark.parametrize(
    ("readback_s", "delta_s", "inside", "applied"),
    [(180.0, 30.0, True, True), (240.0, 90.0, False, False)],
)
def test_the_judged_write_shows_written_readback_delta_and_verdict(
    readback_s: float, delta_s: float, inside: bool, applied: bool
) -> None:
    _fake, block = _review_fake(readback_s)
    assert block["written_duration_min"] == 2.5
    assert block["readback_duration_min"] == readback_s / 60
    assert block["delta_s"] == delta_s
    assert block["delta_within_tolerance"] is inside
    assert block["deadman_applied"] is (applied if inside else False)


def test_no_judged_write_leaves_the_fields_empty() -> None:
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    block = AlphaEmsCoordinator.dispatch_diagnostics(SimpleNamespace())
    assert block["written_duration_min"] is None
    assert block["delta_within_tolerance"] is None
    assert block["dispatch_writes_last_hour"] == 0


def test_dispatch_writes_in_the_last_hour_are_counted(freezer) -> None:
    from datetime import timedelta

    from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_DURATION
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    freezer.move_to(NOW)
    fake, _ = _review_fake(150.0)
    old = NOW - timedelta(minutes=90)
    for when in (old, NOW - timedelta(minutes=10), NOW):
        AlphaEmsCoordinator._deadman_write_landed(
            fake, [SimpleNamespace(entity_id=DISPATCH_DURATION, value=3.0)], when
        )
    other = [SimpleNamespace(entity_id="number.other", value=1.0)]
    AlphaEmsCoordinator._deadman_write_landed(fake, other, NOW)
    assert (
        AlphaEmsCoordinator.dispatch_diagnostics(fake)["dispatch_writes_last_hour"] == 2
    )


# --- the named balance block of the controller diagnostics (issue #4499)
BALANCE_KEYS = {"battery_kw", "pv_kw", "house_kw", "net_grid_kw", "limit_reason"}
PRE_EXISTING = (
    "controller_refresh_at",
    "house_load_kw",
    "pv_kw",
    "actual_grid_kw",
    "dispatch_power_deadband_kw",
    "last_tick",
    "refresh_decision",
    "desired_grid_kw",
    "dispatch_limited_by",
    "update_needed",
)


@pytest.mark.parametrize(
    ("house", "pv", "grid"),
    [(1.2, 0.0, 0.2), (0.8, 3.1, -2.3), (2.0, 0.5, -0.4), (0.0, 0.0, 0.0)],
)
async def test_controller_block_carries_the_named_balance(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    freezer,
    house: float,
    pv: float,
    grid: float,
) -> None:
    freezer.move_to(NOW)
    coordinator = await stage_b_coordinator(hass, setup_integration)
    coordinator._live_kw = lambda: (house, pv, grid)
    block = coordinator._controller_block(None, NOW)
    balance = block["balance"]
    assert set(balance) == BALANCE_KEYS
    assert balance["limit_reason"] == block["dispatch_limited_by"]
    assert balance["house_kw"] == pytest.approx(house, abs=1e-3)
    assert balance["pv_kw"] == pytest.approx(pv, abs=1e-3)
    assert balance["net_grid_kw"] == pytest.approx(grid, abs=1e-3)
    total = balance["battery_kw"] + balance["pv_kw"] - balance["house_kw"]
    assert total == pytest.approx(-balance["net_grid_kw"], abs=0.001)
    # Golden: every pre-existing key and value is unchanged.
    assert block["house_load_kw"] == round(house, 3)
    assert block["pv_kw"] == round(pv, 3)
    assert block["actual_grid_kw"] == round(grid, 3)
    for key in PRE_EXISTING:
        assert key in block, key
    assert block["desired_grid_kw"] is None
    assert block["update_needed"] is False


async def test_balance_is_none_without_a_live_reading(
    hass: HomeAssistant, setup_integration: MockConfigEntry, freezer
) -> None:
    freezer.move_to(NOW)
    coordinator = await stage_b_coordinator(hass, setup_integration)
    coordinator._live_kw = lambda: None
    block = coordinator._controller_block(None, NOW)
    assert block["balance"] is None
    assert block["actual_grid_kw"] is None
