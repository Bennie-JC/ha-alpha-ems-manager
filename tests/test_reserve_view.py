"""``reserve_view``: dynamic reserve, emergency floor and outage hours, one set."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.alpha_ems_manager import sensor_provider as sp
from custom_components.alpha_ems_manager.sensor_provider import (
    FLOOR_CONFIGURED,
    FLOOR_DYNAMIC,
    FLOOR_EMERGENCY,
    reserve_view,
    unavailable_reason,
)


def _coordinator(
    *,
    soc=(6.0, 5.0, 7.0),
    capacity=10.0,
    emergency=None,
    min_soc=10.0,
    lp=True,
    plan=None,
):
    steps = tuple(SimpleNamespace(soc_kwh=v) for v in soc)
    view = SimpleNamespace(soc0_kwh=8.0, plan=SimpleNamespace(steps=steps))
    return SimpleNamespace(
        config=SimpleNamespace(
            battery_capacity_kwh=capacity, battery_min_soc_percent=min_soc
        ),
        data={"battery_plan": plan} if plan is not None else {},
        lp_plan_view=lambda: view if lp else None,
        emergency_reserve=emergency,
    )


def _emergency(kwh, hours=12.5, enabled=True):
    return SimpleNamespace(enabled=enabled, current_reserve_kwh=kwh, backup_hours=hours)


def test_dynamic_reserve_has_a_value_whenever_an_lp_plan_exists():
    view = reserve_view(_coordinator())
    assert view["source"] == "lp_plan"
    assert view["dynamic_reserve_kwh"] == 5.0
    assert view["dynamic_reserve_percent"] == 50.0
    assert view["unavailable_reason"] is None


def test_both_reserves_active_do_not_double_count():
    view = reserve_view(_coordinator(emergency=_emergency(3.0)))
    # max of the floors, never their sum (5.0 + 3.0)
    assert view["effective_floor_kwh"] == 5.0
    assert view["effective_floor_source"] == FLOOR_DYNAMIC
    assert view["emergency_floor_kwh"] == 3.0
    assert view["outage_backup_hours"] == 12.5


def test_emergency_floor_wins_when_largest_and_zeroes_the_configured_floor():
    view = reserve_view(_coordinator(emergency=_emergency(6.5)))
    assert view["effective_floor_source"] == FLOOR_EMERGENCY
    assert view["effective_floor_kwh"] == 6.5
    assert view["effective_floor_percent"] == 65.0


def test_configured_floor_counts_only_while_emergency_is_off():
    off = reserve_view(_coordinator(soc=(0.5,), min_soc=20.0, emergency=None))
    assert off["effective_floor_source"] == FLOOR_CONFIGURED
    assert off["effective_floor_kwh"] == 2.0
    on = reserve_view(_coordinator(soc=(0.5,), min_soc=20.0, emergency=_emergency(0.1)))
    assert on["effective_floor_source"] == FLOOR_DYNAMIC


def test_effective_floor_never_exceeds_capacity():
    view = reserve_view(_coordinator(capacity=10.0, emergency=_emergency(14.0)))
    assert view["effective_floor_kwh"] == 10.0
    assert view["effective_floor_percent"] == 100.0
    assert view["effective_floor_source"] == FLOOR_EMERGENCY


def test_legacy_fallback_is_flagged_and_capped():
    projection = SimpleNamespace(required_now_dc_kwh=12.0, ceiling_energy_kwh=9.0)
    plan = SimpleNamespace(reserve_projection=projection, state=None)
    view = reserve_view(_coordinator(lp=False, plan=plan))
    assert view["source"] == "legacy_projection"
    assert view["dynamic_reserve_kwh"] == 9.0


def test_unknown_values_carry_the_reason_codes():
    no_plan = _coordinator(lp=False)
    assert reserve_view(no_plan)["dynamic_reserve_kwh"] is None
    assert unavailable_reason(no_plan, sp.DYNAMIC_RESERVE_KEY)["code"] == "no_plan_yet"
    plan = SimpleNamespace(reserve_projection=None, state=None)
    no_proj = _coordinator(lp=False, plan=plan)
    assert (
        unavailable_reason(no_proj, sp.DYNAMIC_RESERVE_KEY)["code"]
        == "no_reserve_projection"
    )


def test_missing_coordinator_never_raises():
    view = reserve_view(None)
    assert view["source"] == "none"
    assert view["effective_floor_kwh"] is None
