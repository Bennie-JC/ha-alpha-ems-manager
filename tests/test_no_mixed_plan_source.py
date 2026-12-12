"""Guard: under ems_lp no planning sensor mixes DP and LP fields (#545).

Every registered planning sensor is built from an LP plan view plus deliberately
different DP sentinels on every DP read path of the coordinator fake. The guard
asserts the attributes are LP-sourced and carry no sentinel and no DP-only field.
Invented data only; nothing here imports a DP module.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView

from .planning_sensor_registry import NO_PLAN_SOURCE, PLANNING_SENSORS
from .test_lp_plan_source_sensors import (
    ANCHOR,
    _roi_coord,
    _row_step,
    _sealed_day,
    fake_coordinator,
    lp_charge_target,
)

DP_PRICE = 99.0
DP_KWH = 9999.0
DP_TEXT = "dp-sentinel"
LP_BASES = {"lp_plan", "lp_ledger"}
# A sentinel number as a whole token (never a substring of another number).
SENTINEL = re.compile(rf"(?<![\d.])({DP_KWH}|{DP_PRICE})(?![\d])|{DP_TEXT}")
STEPS = 100
# Known gap (DP-removal follow-up, tracking issue number to be confirmed by the
# manager; see #638 onward). Reported with the PR: economic_value still publishes
# the DP summary's
# nested ``today_accounting`` block verbatim under ems_lp (the DP outcome is computed
# every refresh), so its four realised figures differ from the LP flat attributes.
# Only that block is excluded from the sentinel scan; every flat field is scanned.
KNOWN_DP_BLOCKS = {"economic_value": ("today_accounting",)}
NOW = ANCHOR + timedelta(minutes=5)


def _view() -> LpPlanView:
    """An LP plan of 100 quarters: charges in steps 8-9, exports in step 12."""
    rows = tuple(
        _row_step(
            i,
            import_kwh=1.5 if i in (8, 9) else 0.0,
            charge_ac_kwh=1.5 if i in (8, 9) else 0.0,
            export_kwh=2.0 if i == 12 else 0.0,
            discharge_ac_kwh=2.0 if i == 12 else 0.0,
        )
        for i in range(STEPS)
    )
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=rows, simultaneous_steps=()),
        import_price=(0.30,) * STEPS,
        export_price=(0.05,) * STEPS,
        load_kwh=(0.2,) * STEPS,
        pv_kwh=(0.0,) * STEPS,
        soc0_kwh=3.0,
    )


def _dp_battery_plan():
    """A DP battery plan whose decision disagrees with the LP in every field."""
    decision = SimpleNamespace(
        decided=True,
        action="discharge",
        published_power_kw=-DP_KWH,
        reason=DP_TEXT,
        request=SimpleNamespace(mode="discharge", power_kw=DP_KWH),
        allowed_energy_ac_kwh=DP_KWH,
        constraints=(),
        policy=DP_TEXT,
        policy_version=1,
    )
    return SimpleNamespace(decision=decision, state=None, reserve_projection=None)


def _dp_target() -> dict:
    start = ANCHOR + timedelta(hours=1)
    return {
        "intent": "net_export",
        "plan_source": "dp",
        "window_start": start.isoformat(),
        "window_end": (start + timedelta(hours=1)).isoformat(),
        "battery_target_kwh": DP_KWH,
        "price_eur_kwh": DP_PRICE,
    }


@pytest.fixture
def clock(monkeypatch):
    """A fixed clock at 2030-01-10 00:05 UTC with UTC as the local zone."""
    original = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(UTC)
    monkeypatch.setattr(dt_util, "now", lambda *a, **k: NOW)
    monkeypatch.setattr(dt_util, "utcnow", lambda: NOW)
    yield NOW
    dt_util.set_default_time_zone(original)


def _lp_coordinator():
    """An ems_lp coordinator fake: LP view and targets, DP sentinels around them."""
    view = _view()
    start = ANCHOR + timedelta(hours=2)
    lp_target = lp_charge_target(start, start + timedelta(minutes=30))
    coord = fake_coordinator(source="lp", view=view, targets=[_dp_target(), lp_target])
    coord.data = {"battery_plan": _dp_battery_plan()}
    coord.battery_plan = _dp_battery_plan()
    coord.economic_blocked_reason = "none"
    # The real coordinator method (LP branch) runs against the fake's LP view.
    coord.plan_projection.side_effect = lambda now=None: (
        AlphaEmsCoordinator.plan_projection(coord, now)
    )
    coord.insight = SimpleNamespace(
        net_today=SimpleNamespace(
            import_saving_eur=1.2, export_gain_eur=0.8, realized_eur=1.9
        )
    )
    coord.economic_value.return_value = {
        "available": True,
        "state": 0.5,
        "today_accounting": {
            "realised_self_consumption_value_eur": DP_KWH,
            "realised_export_value_eur": DP_KWH,
            "realised_load_shifting_value_eur": DP_KWH,
            "realised_energy_value_eur": DP_KWH,
            "decomposition_unavailable_reason": None,
        },
    }
    coord.today_forecast = SimpleNamespace(
        forecast_total_kwh=12.3,
        actual_so_far_kwh=1.0,
        forecast_remaining_kwh=11.3,
        adapted=False,
        adaptation_ratio=1.0,
    )
    coord.tomorrow_forecast = SimpleNamespace(
        available=True,
        total_kwh=14.5,
        source_days=5,
        day_type="weekday",
        day_type_pooled=False,
        windows_used=(),
        interval_count=96,
    )
    coord.confidence = None
    coord.ev_configured = False
    coord.data["today_baseline"] = SimpleNamespace(
        available=True, source_days=5, day_type="weekday", interval_count=96
    )
    sealed = [_sealed_day(NOW.date() - timedelta(days=d), 1.0) for d in (3, 2, 1)]
    roi = _roi_coord("ems_lp", sealed, view=view, dp_total=DP_KWH)
    coord.battery_return = lambda today: AlphaEmsCoordinator.battery_return(roi, today)
    return coord


def _description(key: str):
    return next(d for d in sensor_module.SENSORS if d.key == key)


def check_sensor(key: str, coord) -> None:
    """Assert one sensor's attributes are LP-sourced and DP-free."""
    spec = PLANNING_SENSORS[key]
    attrs = _description(key).attributes_fn(coord)
    if key in NO_PLAN_SOURCE:
        # The reserve legitimately publishes its own ``basis``, never an LP one.
        assert "plan_source" not in attrs, key
        assert attrs.get("basis") not in LP_BASES, key
    else:
        assert attrs.get("plan_source") == "lp", (key, attrs.get("plan_source"))
        assert attrs.get("basis") in LP_BASES, (key, attrs.get("basis"))
    for name in spec["lp_attributes"]:
        assert name in attrs, (key, name)
    for name in spec["dp_only_attributes"]:
        assert name not in attrs, (key, name)
    scanned = {k: v for k, v in attrs.items() if k not in KNOWN_DP_BLOCKS.get(key, ())}
    hit = SENTINEL.search(json.dumps(scanned, default=str))
    assert hit is None, (key, hit and hit.group(0))


def _all(coord) -> None:
    for key in PLANNING_SENSORS:
        check_sensor(key, coord)


@pytest.mark.parametrize("key", sorted(PLANNING_SENSORS))
def test_planning_sensor_is_lp_sourced_and_dp_free(clock, key):
    check_sensor(key, _lp_coordinator())


def test_economic_value_names_the_lp_split_gap(clock):
    attrs = _description("economic_value").attributes_fn(_lp_coordinator())
    assert (
        attrs["decomposition_unavailable_reason"]
        == "lp_basis_has_no_load_shifting_split"
    )
    assert attrs["basis"] == "lp_ledger"


def _check_registry_is_complete() -> None:
    coord = _lp_coordinator()
    publishing = set()
    for description in sensor_module.SENSORS:
        if description.attributes_fn is None:
            continue
        try:
            attrs = description.attributes_fn(coord)
        except Exception:
            continue
        if isinstance(attrs, dict) and "plan_source" in attrs:
            publishing.add(description.key)
    assert publishing == set(PLANNING_SENSORS) - NO_PLAN_SOURCE
    assert set(PLANNING_SENSORS) >= NO_PLAN_SOURCE


def test_registry_matches_the_sensors_publishing_plan_source(clock):
    _check_registry_is_complete()


def test_the_guard_passes_for_every_registered_key(clock):
    _all(_lp_coordinator())
    assert len(PLANNING_SENSORS) == 10 and len(NO_PLAN_SOURCE) == 1


# --- mutations: each DP leak must make the guard fail --------------------------


def test_mutation_next_planned_target_reads_the_dp_campaign(clock, monkeypatch):
    monkeypatch.setattr(sensor_module, "_lp_next_target", lambda _c, _v: _dp_target())
    with pytest.raises(AssertionError):
        check_sensor("next_planned_action", _lp_coordinator())


def test_mutation_economic_value_reads_a_dp_ledger(clock, monkeypatch):
    monkeypatch.setattr(
        sensor_module,
        "_insight",
        lambda _c: SimpleNamespace(
            net_today=SimpleNamespace(
                import_saving_eur=DP_KWH, export_gain_eur=DP_KWH, realized_eur=DP_KWH
            )
        ),
    )
    with pytest.raises(AssertionError):
        check_sensor("economic_value", _lp_coordinator())


def test_mutation_projection_returns_a_dp_branch(clock, monkeypatch):
    """The real coordinator.plan_projection method returns a DP-sourced result."""
    monkeypatch.setattr(
        coordinator_module,
        "lp_plan_projection",
        lambda *a, **k: {
            "reserve_floor_reached_at": None,
            "minutes_until_reserve_floor": DP_KWH,
            "reserve_floor_reason": DP_TEXT,
        },
    )
    with pytest.raises(AssertionError):
        check_sensor("minimum_soc_forecast", _lp_coordinator())


def _dp_outcome():
    return SimpleNamespace(
        available=True,
        capability_action=DP_TEXT,
        planned_kwh=DP_KWH,
        desired=SimpleNamespace(intervals=()),
    )


def test_lp_sensors_do_not_consult_the_dp_read_paths(clock, monkeypatch):
    """No LP sensor calls ``_next_planned_run``; a DP outcome is fetched but unused."""

    def boom(*_a, **_k):
        raise AssertionError("a DP read path was consulted under ems_lp")

    monkeypatch.setattr(sensor_module, "_next_planned_run", boom)
    monkeypatch.setattr(sensor_module, "_economic_outcome", lambda _c: _dp_outcome())
    _all(_lp_coordinator())


def test_mutation_next_planned_run_is_read_again(clock, monkeypatch):
    """A later edit that reads the DP run into next_planned_action is caught."""
    monkeypatch.setattr(
        sensor_module, "_next_planned_run", lambda _c: (None, _dp_target())
    )
    monkeypatch.setattr(
        sensor_module,
        "_lp_next_target",
        lambda c, _v: sensor_module._next_planned_run(c)[1],
    )
    with pytest.raises(AssertionError):
        check_sensor("next_planned_action", _lp_coordinator())


def test_mutation_economic_outcome_gate_is_read_again(clock, monkeypatch):
    """A later edit that feeds the DP outcome into economic_action is caught."""
    monkeypatch.setattr(sensor_module, "_economic_outcome", lambda _c: _dp_outcome())
    monkeypatch.setattr(
        sensor_module,
        "_executing_view",
        lambda c: {"planned_kwh": sensor_module._economic_outcome(c).planned_kwh},
    )
    with pytest.raises(AssertionError):
        check_sensor("economic_action", _lp_coordinator())


def test_known_gap_economic_value_today_accounting_is_still_dp(clock):
    """Pins the carve-out: fails once the DP block is gone, forcing its removal.

    When economic_value stops publishing the DP ``today_accounting`` block under
    the LP, delete this test and ``KNOWN_DP_BLOCKS``.
    """
    attrs = _description("economic_value").attributes_fn(_lp_coordinator())
    assert SENTINEL.search(json.dumps(attrs["today_accounting"], default=str))


def test_mutation_plan_meta_forced_to_dp(clock, monkeypatch):
    monkeypatch.setattr(
        sensor_module,
        "_plan_meta",
        lambda _c: {"plan_source": "dp", "basis": "dp_plan"},
    )
    with pytest.raises(AssertionError):
        check_sensor("next_planned_action", _lp_coordinator())
    with pytest.raises(AssertionError):
        check_sensor("lp_plan_series", _lp_coordinator())


def test_mutation_roi_on_the_dp_record(clock):
    coord = _lp_coordinator()
    sealed = [_sealed_day(NOW.date() - timedelta(days=1), 1.0)]
    dp_roi = _roi_coord("alphaess_own", sealed, view=_view(), dp_total=DP_KWH)
    coord.battery_return = lambda today: AlphaEmsCoordinator.battery_return(
        dp_roi, today
    )
    with pytest.raises(AssertionError):
        check_sensor("battery_roi", coord)


def test_an_unregistered_plan_source_sensor_is_detected(clock, monkeypatch):
    monkeypatch.delitem(PLANNING_SENSORS, "lp_plan_series")
    with pytest.raises(AssertionError):
        _check_registry_is_complete()
