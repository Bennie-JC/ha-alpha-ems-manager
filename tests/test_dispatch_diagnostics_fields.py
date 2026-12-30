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
    fake._note_dispatch_diagnostics = lambda d, n, **kw: (
        AlphaEmsCoordinator._note_dispatch_diagnostics(fake, d, n, **kw)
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
    fake._deadman_review_guard_on = lambda: False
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


# -- which figure shows "2.5 kWh" after a refused start (#4804, #4808) --------
#
# On 28-12 the rows of the last started runs were 2.5 kWh (16:45, 17:15); the
# admitted rows after them were 1.74 (18:00) and 2.0 (18:15) kWh and the start
# was refused in between. The only published row-size figures that can read 2.5
# then are the history entries ``quarter.completed_quarters[].planned_battery_kwh``
# of those started rows. The figures that follow the open quarter follow the
# admitted row. This pins each checked field so a later change flips exactly one.

from custom_components.alpha_ems_manager.const import (  # noqa: E402
    EXECUTION_INTENT_NET_EXPORT,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: E402,F401

from .forecast_helpers import NORMAL as _NORMAL_DAY  # noqa: E402
from .forecast_helpers import local as _local  # noqa: E402
from .test_beta24_live_charge import LiveSurface, owned_live_charge  # noqa: E402
from .test_beta27_quarter_execution import install, quarter_at  # noqa: E402


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


@pytest.mark.usefixtures("confirmed_tariffs")
async def test_row_size_figures_after_a_refused_start_are_pinned(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    # The start of the next admitted row (1.74 kWh) is refused.
    coordinator._note_start_refusal(_local(_NORMAL_DAY, 18, 0), "deadman_not_short")
    for hour, minute, battery in ((18, 0, 1.74), (18, 15, 2.0)):
        install(
            coordinator,
            quarter_at(
                hour,
                minute,
                intent=EXECUTION_INTENT_NET_EXPORT,
                battery=battery,
                export=battery * 0.8,
            ),
        )
        # ``install`` clears the history, so the last started row closes after it.
        # The last started row (2.5 kWh) closed into the history.
        coordinator._completed_quarters.clear()
        coordinator._completed_quarters.append(
            {
                "quarter_start": _local(_NORMAL_DAY, 17, 15).isoformat(),
                "intent": EXECUTION_INTENT_NET_EXPORT,
                "planned_battery_kwh": 2.5,
                "realized_battery_kwh": 2.35,
            }
        )
        block = coordinator._quarter_block(_local(_NORMAL_DAY, hour, minute + 5))
        # Follows the current admitted row, not the last started run.
        assert block["battery_target_this_quarter_kwh"] == pytest.approx(battery)
        # History: the newest completed entry is still the last started row.
        assert [q["planned_battery_kwh"] for q in block["completed_quarters"]] == [2.5]
        assert block["completed_quarters"][-1]["quarter_start"] == (
            _local(_NORMAL_DAY, 17, 15).isoformat()
        )
        # Nothing was delivered for the refused row.
        assert block["battery_realized_this_quarter_kwh"] == 0.0


def _path_fake(progress, live, decision, tracker):
    fake, fn = _clamp_fake(decision, tracker)
    fake._quarter = SimpleNamespace(intent="net_export")
    fake._quarter_progress = lambda _now: progress
    fake._live_kw = lambda: live
    fake._charge_limits = lambda *_a: None
    fake._export_limits = lambda *_a: {}
    fake._applied_setpoint_kw = None
    fake._note_quarter_clamp = lambda *_a: None
    fake._note_grid_import_guard = lambda *_a: None
    return fake, fn


@pytest.mark.parametrize(
    ("progress", "live", "intent", "path", "reason"),
    [
        (None, (1.0, 0.0, 0.0), "x", "fallback", "no_progress"),
        (object(), None, "x", "fallback", "no_live_kw"),
        (object(), (1.0, 0.0, 0.0), None, "fallback", "no_decision"),
        (
            object(),
            (1.0, 0.0, 0.0),
            SimpleNamespace(limited_by="none", calculated_kw=0.0),
            "quarter",
            None,
        ),
    ],
)
def test_dispatch_setpoint_passes_the_path_and_fallback_reason(
    monkeypatch, progress, live, intent, path, reason
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    seen: list[tuple] = []
    tracker = SimpleNamespace(
        note_dispatch=lambda now, lim, pre, **kw: seen.append(
            (kw["path"], kw["fallback_reason"])
        )
    )
    decision = SimpleNamespace(limited_by="none", calculated_kw=0.0)
    fake, fn = _path_fake(progress, live, decision, tracker)
    monkeypatch.setattr(mod, "decide_for_intent", lambda **_k: intent)
    fn(fake, NOW)
    assert seen == [(path, reason)]


def test_dispatch_setpoint_without_a_quarter_reports_no_quarter() -> None:
    seen: list[tuple] = []
    tracker = SimpleNamespace(
        note_dispatch=lambda now, lim, pre, **kw: seen.append(
            (kw["path"], kw["fallback_reason"])
        )
    )
    fake, fn = _clamp_fake(
        SimpleNamespace(limited_by="none", calculated_kw=0.0), tracker
    )
    fn(fake, NOW)
    assert seen == [("fallback", "no_quarter")]
