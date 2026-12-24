"""The reserve-floor projection, and the plan the retired reserve left alone.

The first half proves that removing the diagnostics-only reserve projection
(``reserve.authoritative``, the ``dynamic_battery_reserve`` sensor) changed
nothing the planner or the dispatch reads, for every emergency-reserve state:
off, on and not raised, on and raised. The second half is the reserve-floor
projection that is read off the LP plan.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.api import LoadForecast
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems_plan_view import (
    PROJECTION_UNAVAILABLE_NO_PLAN,
    LpPlanView,
)
from custom_components.alpha_ems_manager.plan import (
    BatteryPlan,
    build_plan,
    plan_as_dict,
)
from custom_components.alpha_ems_manager.sensor import _minimum_soc_forecast_value

# --- the plan is the same in every emergency-reserve state -------------------

PLAN_DAY = date(2027, 1, 6)


def _forecast(day: date, load_kwh: float) -> LoadForecast:
    return LoadForecast(
        day=day,
        tz_key="Europe/Amsterdam",
        interval_count=96,
        intervals=(load_kwh,) * 96,
        filled=(False,) * 96,
        available=True,
        unavailable_reason=None,
        model_days=14,
        confidence_percent=80.0,
    )


def _pv_curve() -> tuple[float, ...]:
    """A bell between 08:00 and 16:00, in kWh per quarter hour."""
    return tuple(0.6 if 32 <= index < 64 else 0.0 for index in range(96))


def _plan_for(floor_percent: float | None) -> BatteryPlan:
    return build_plan(
        soc_percent=60.0,
        capacity_kwh=10.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        round_trip_efficiency_percent=90.0,
        configured_min_soc_percent=10.0,
        today_forecast=_forecast(PLAN_DAY, 0.15),
        tomorrow_forecast=_forecast(PLAN_DAY + timedelta(days=1), 0.2),
        elapsed_intervals=40,
        today=PLAN_DAY,
        today_pv=_pv_curve(),
        tomorrow_pv=_pv_curve(),
        discharge_floor_percent=floor_percent,
    )


def _fingerprint(plan: BatteryPlan) -> str:
    """Hash everything the plan publishes and everything dispatch reads from it."""
    document = {
        "published": plan_as_dict(plan),
        "reserve": asdict(plan.reserve),
        "decision": asdict(plan.decision),
        "usable_energy_kwh": plan.usable_energy_kwh,
        "candidate_end_soc_percent": plan.candidate.end_soc_percent,
        "reference_end_soc_percent": plan.reference.end_soc_percent,
    }
    encoded = json.dumps(document, sort_keys=True, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


#: Re-pinned in #2243 when the diagnostics decision block was moved out of the
#: plan (the plan itself and the dispatch input are unchanged).
#: Re-pinned in #2499: the published block lost battery_recommendation and
#: planned_battery_power_kw, and legacy_decision was removed (plan unchanged).
#: Re-pinned in #2404: the published forecast.today block gained the reporting
#: keys baseline_total_kwh, total_source and adapted_total_kwh (without them the
#: previous hashes are reproduced; the plan, reserve and decision are unchanged).
#: Captured from the plan before the projection was removed. A change to any of
#: these means the planner or the dispatch input moved.
EXPECTED_FINGERPRINTS = {
    "off": "2d0746f427d3cbdf98b94aa814e4e165ea80bbdf34ed982e320375af100e843d",
    "on_not_raised": (
        "293b59cd3b7f392e929f196b16f25c5067547083bac5710647bc78a8f88f6ac1"
    ),
    "on_raised": "1d3933354afe0ba7303b62df0ee50f2f7f7c632edc526b4eb778afb0f1668a98",
}


@pytest.mark.parametrize(
    ("state", "floor"),
    [("off", None), ("on_not_raised", 4.0), ("on_raised", 33.4)],
)
def test_the_plan_is_unchanged_in_every_emergency_reserve_state(state, floor) -> None:
    plan = _plan_for(floor)
    for removed in (
        "reserve_projection",
        "reserve_same_interval_only",
        "reserve_pv_blind",
        "reserve_comparison",
    ):
        assert not hasattr(plan, removed)
    assert "authoritative" not in json.dumps(plan_as_dict(plan), default=str)
    assert _fingerprint(plan) == EXPECTED_FINGERPRINTS[state]


# --- the reserve-floor projection is read off the plan (#744) ----------------

MIDNIGHT = datetime(2027, 1, 6, 0, 0, tzinfo=UTC)
#: The head sits half an hour before midnight, so the horizon crosses the day.
HEAD = MIDNIGHT - timedelta(minutes=30)


def _lp_view(soc_after: tuple[float, ...], *, soc0: float = 5.0) -> LpPlanView:
    """Return a view whose steps end at the stated energies, anchored at HEAD."""
    return LpPlanView(
        anchor=HEAD,
        step_h=0.25,
        plan=SimpleNamespace(
            steps=tuple(SimpleNamespace(soc_kwh=energy) for energy in soc_after)
        ),
        import_price=(),
        export_price=(),
        load_kwh=(),
        pv_kwh=(),
        soc0_kwh=soc0,
    )


def _limits() -> SimpleNamespace:
    return SimpleNamespace(
        max_soc_percent=100.0,
        soc_for_energy=lambda energy: energy * 10.0,
        energy_for_soc=lambda pct: pct / 10.0,
    )


def _fake_coordinator(
    view: LpPlanView, targets=(), floor: float = 2.0, write_floor_pct=None
):
    """Return the minimum a real ``plan_projection`` call reads from ``self``."""
    fake = SimpleNamespace(
        battery_plan=SimpleNamespace(
            state=SimpleNamespace(limits=_limits(), floor_energy_kwh=floor),
            reserve=(
                None
                if write_floor_pct is None
                else SimpleNamespace(
                    write_floor_percent=write_floor_pct,
                    rounded_write_floor_percent=math.ceil(write_floor_pct) + 1,
                )
            ),
        ),
        execution_targets=targets,
        lp_plan_view=lambda: view,
    )
    fake.plan_projection = lambda now=None: AlphaEmsCoordinator.plan_projection(
        fake, now
    )
    return fake


def test_the_floor_instant_is_read_from_the_plan_and_never_recomputed() -> None:
    """Move the plan's own trajectory and the published instant moves with it.

    The trajectory carries energies no recomputation from the house inputs could
    produce (the view holds no load, PV or price series at all), so the only source
    of the instant is the plan's steps. A projection that re-derived the floor
    crossing itself would not follow the edit below.

    *Mutation: replace the scan over ``steps`` with a recomputed trajectory and the
    first assertion fails.*
    """
    view = _lp_view((4.0, 3.0, 2.0, 1.0))
    fake = _fake_coordinator(view)

    first = fake.plan_projection(HEAD)
    # The third step ends at HEAD + 3 quarters = 00:15, across midnight.
    assert first["reserve_floor_reached_at"] == "2027-01-06T00:15:00+00:00"
    assert first["minutes_until_reserve_floor"] == 45

    # Asking twice changes nothing, and an edited trajectory moves the instant.
    assert fake.plan_projection(HEAD) == first
    moved = _fake_coordinator(_lp_view((4.0, 2.0, 2.0, 1.0)))
    assert moved.plan_projection(HEAD)["reserve_floor_reached_at"] == (
        "2027-01-06T00:00:00+00:00"
    )
    # The sensor reads the coordinator's projection and does nothing else to it.
    assert _minimum_soc_forecast_value(fake) == datetime(2027, 1, 6, 0, 15, tzinfo=UTC)


def test_a_floor_reached_after_midnight_resolves_into_the_next_day() -> None:
    view = _lp_view((4.0, 3.5, 3.0, 2.0, 1.5))
    projection = _fake_coordinator(view).plan_projection(HEAD)

    # Index 3 ends at HEAD + 4 quarters = 00:30 on the following day.
    assert projection["reserve_floor_reached_at"] == "2027-01-06T00:30:00+00:00"
    assert projection["minutes_until_reserve_floor"] == 60


def test_a_campaign_opening_across_midnight_takes_the_energy_before_its_index() -> None:
    view = _lp_view((4.5, 4.0, 3.2, 3.0, 2.8))
    # Opens at 00:00, which is index 2: the energy before it is step 1's end.
    row = {
        "start": MIDNIGHT.isoformat(),
        "end": (MIDNIGHT + timedelta(minutes=15)).isoformat(),
        "not_executable": None,
    }
    targets = (
        {
            "campaign_id": "c-midnight",
            "intent": "grid_charge",
            "quarter_schedule": [row],
        },
    )
    projection = _fake_coordinator(view, targets).plan_projection(HEAD)

    assert projection["next_charge_projection_at"] == MIDNIGHT.isoformat()
    assert projection["battery_before_next_charge_dc_kwh"] == pytest.approx(4.0)
    assert projection["next_charge_campaign_id"] == "c-midnight"


def test_the_projection_publishes_no_array_and_no_mapping() -> None:
    view = _lp_view((4.0, 3.0, 2.0, 1.0))
    projection = _fake_coordinator(view).plan_projection(HEAD)

    assert projection
    for key, value in projection.items():
        assert value is None or isinstance(value, str | int | float | bool), key


def _window_target(intent: str, campaign: str, *quarters: int, refused=()) -> dict:
    """Return a target whose rows start at ``MIDNIGHT`` plus the given quarters."""
    rows = []
    for quarter in quarters:
        begins = MIDNIGHT + timedelta(minutes=15 * quarter)
        rows.append(
            {
                "start": begins.isoformat(),
                "end": (begins + timedelta(minutes=15)).isoformat(),
                "not_executable": "refused" if quarter in refused else None,
            }
        )
    return {"campaign_id": campaign, "intent": intent, "quarter_schedule": rows}


def test_the_floor_is_reached_at_or_below_and_never_by_crossing() -> None:
    # 2.5 -> 1.9 crosses the 2.0 floor inside step 2; the instant is that step's end.
    projection = _fake_coordinator(_lp_view((4.0, 2.5, 1.9, 1.0))).plan_projection(HEAD)

    assert projection["reserve_floor_reached_at"] == "2027-01-06T00:15:00+00:00"


def test_a_pack_already_on_its_floor_reports_the_head_and_zero_minutes() -> None:
    # Exactly ON the floor. A start below it follows recovery semantics instead
    # (#1689, tests/test_ems_plan_view_below_floor.py).
    projection = _fake_coordinator(
        _lp_view((2.0, 2.0), soc0=2.0), floor=2.0
    ).plan_projection(HEAD)

    assert projection["reserve_floor_reached_at"] == HEAD.isoformat()
    assert projection["minutes_until_reserve_floor"] == 0


def test_minutes_never_go_negative_when_the_head_is_behind_the_clock() -> None:
    projection = _fake_coordinator(_lp_view((4.0, 1.0))).plan_projection(
        HEAD + timedelta(hours=2)
    )

    assert projection["minutes_until_reserve_floor"] == 0


def test_a_horizon_that_never_reaches_the_floor_names_why_and_no_zero() -> None:
    projection = _fake_coordinator(_lp_view((4.0, 3.5, 3.0))).plan_projection(HEAD)

    assert projection["reserve_floor_reached_at"] is None
    assert projection["minutes_until_reserve_floor"] is None
    assert projection["reserve_floor_reason"] == "not_reached_within_horizon"


def test_an_empty_horizon_refuses_with_a_named_reason() -> None:
    projection = _fake_coordinator(_lp_view(())).plan_projection(HEAD)

    assert projection["projection_unavailable_reason"] == PROJECTION_UNAVAILABLE_NO_PLAN
    assert projection["reserve_floor_reached_at"] is None


def test_the_energy_before_the_first_row_is_the_plans_own_start_state() -> None:
    view = _lp_view((4.5, 4.0), soc0=5.0)
    target = _window_target("grid_charge", "c-head", -2)
    # Row at HEAD itself (index 0): the energy before it is ``soc0_kwh``.
    target["quarter_schedule"][0]["start"] = HEAD.isoformat()
    projection = _fake_coordinator(view, (target,)).plan_projection(HEAD)

    assert projection["battery_before_next_charge_dc_kwh"] == pytest.approx(5.0)


def test_a_refused_first_quarter_moves_the_projection_to_the_armable_one() -> None:
    view = _lp_view((4.5, 4.0, 3.5, 3.0))
    target = _window_target("grid_charge", "c-armable", 0, 1, refused={0})
    projection = _fake_coordinator(view, (target,)).plan_projection(HEAD)

    assert (
        projection["next_charge_projection_at"]
        == (MIDNIGHT + timedelta(minutes=15)).isoformat()
    )
    # MIDNIGHT is index 2, so quarter 1 is index 3: the energy after step 2.
    assert projection["battery_before_next_charge_dc_kwh"] == pytest.approx(3.5)


def test_a_campaign_with_no_armable_row_is_not_projected_to() -> None:
    view = _lp_view((4.5, 4.0, 3.5))
    target = _window_target("grid_charge", "c-refused", 0, 1, refused={0, 1})
    projection = _fake_coordinator(view, (target,)).plan_projection(HEAD)

    assert projection["next_charge_projection_at"] is None
    assert projection["next_charge_campaign_id"] is None


def test_the_export_projection_is_the_same_read_at_the_meter_boundary() -> None:
    view = _lp_view((4.5, 4.0, 3.5, 3.0))
    target = _window_target("net_export", "e-1", 1)
    projection = _fake_coordinator(view, (target,)).plan_projection(HEAD)

    assert projection["next_export_campaign_id"] == "e-1"
    assert projection["battery_before_next_export_dc_kwh"] == pytest.approx(3.5)


# --- the effective floor is the larger of the hard minimum and the reserve ----


def _reserve_target(reserve_floor_kwh: float | None) -> dict:
    """Return an actionable target (window around HEAD) with a reserve floor."""
    target = {
        "plan_id": "p-1",
        "intent": "grid_charge",
        "window_start": HEAD.isoformat(),
        "window_end": (HEAD + timedelta(hours=1)).isoformat(),
        "battery_target_kwh": 5.0,
        "quarter_schedule": [],
    }
    if reserve_floor_kwh is not None:
        target["reserve_floor_kwh"] = reserve_floor_kwh
    return target


@pytest.mark.parametrize(
    ("state", "reserve_floor", "expected_at"),
    [
        # off: no raised floor on the target, the hard minimum (2.0) decides.
        ("off", None, "2027-01-06T00:15:00+00:00"),
        # on, not raised: the target floor sits below the hard minimum.
        ("on_not_raised", 1.0, "2027-01-06T00:15:00+00:00"),
        # on, raised: the plan stops at 3.0 and 2.0 is never reached.
        ("on_raised", 3.0, "2027-01-06T00:00:00+00:00"),
    ],
)
def test_the_effective_floor_is_the_larger_of_hard_and_reserve(
    state, reserve_floor, expected_at
) -> None:
    # The plan holds at 3.0 (a raised reserve) and only dips to 2.0 at step 3.
    view = _lp_view((4.0, 3.0, 2.0, 3.0))
    targets = (_reserve_target(reserve_floor),)
    # The single resolved floor is the plan's write floor (never the target's).
    write_pct = 20.0 if reserve_floor is None else max(reserve_floor, 2.0) * 10.0
    projection = _fake_coordinator(
        view, targets, floor=2.0, write_floor_pct=write_pct
    ).plan_projection(HEAD)

    assert projection["reserve_floor_reached_at"] == expected_at, state


def test_a_raised_floor_that_is_never_reached_stays_not_reached() -> None:
    view = _lp_view((4.0, 3.8, 3.6, 3.5))
    targets = (_reserve_target(3.0),)
    projection = _fake_coordinator(view, targets, floor=2.0).plan_projection(HEAD)

    assert projection["reserve_floor_reached_at"] is None
    assert projection["reserve_floor_reason"] == "not_reached_within_horizon"


def test_a_start_below_the_raised_floor_uses_the_below_floor_branch() -> None:
    # Start 2.5 is above the hard floor 2.0 but below the raised floor 3.0; it
    # recovers to the rounded 3.1 at step 2, so the instant is that step's end.
    view = _lp_view((2.8, 3.1, 3.2), soc0=2.5)
    targets = (_reserve_target(3.0),)
    projection = _fake_coordinator(
        view, targets, floor=2.0, write_floor_pct=30.0
    ).plan_projection(HEAD)

    assert projection["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"
