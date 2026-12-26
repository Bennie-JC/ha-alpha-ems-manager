"""Pure EV plan view: next block, expected SoC at departure, decision reason."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.ev.plan_view import (
    DECISION_REASONS,
    STATUS_STATES,
    build_view,
    decision_reason,
    derive_status,
    expected_soc_percent,
    target_mismatch,
)

START = datetime(2027, 1, 5, 22, 0, tzinfo=UTC)


def _view(plan, **kw):
    args = {
        "start": START,
        "step_hours": 0.25,
        "departure_step": len(plan),
        "efficiency": 0.9,
        "battery_kwh": 60.0,
        "soc": 0.5,
        "reason": "charging",
    }
    args.update(kw)
    return build_view(plan, **args)


def test_next_block_and_totals_from_a_synthetic_plan():
    view = _view([0.0, 0.0, 4.0, 4.0, 0.0, 8.0])
    assert view.next_start == datetime(2027, 1, 5, 22, 30, tzinfo=UTC)
    assert view.next_kwh == 2.0
    assert view.total_kwh == 4.0


def test_expected_soc_after_planned_charging():
    # 16 kW * 0.25 h * 0.9 = 3.6 kWh of 60 kWh = +6 points.
    view = _view([16.0], soc=0.5)
    assert view.expected_soc_percent == 56.0


def test_expected_soc_is_capped_at_100():
    assert expected_soc_percent([50.0] * 8, 0.25, 1.0, 10.0, 0.9) == 100.0


@pytest.mark.parametrize(
    ("battery", "soc"),
    [(None, 0.5), (0, 0.5), (-5.0, 0.5), (True, 0.5), (60.0, None), (60.0, 1.5)],
)
def test_expected_soc_is_unknown_not_zero(battery, soc):
    view = _view([4.0, 4.0], battery_kwh=battery, soc=soc)
    assert view.expected_soc_percent is None
    assert view.next_kwh == 2.0  # the plan itself stays known


def test_empty_plan_has_no_next_block_and_keeps_the_soc():
    view = _view([0.0, 0.0])
    assert view.next_start is None
    assert view.next_kwh is None
    assert view.total_kwh == 0.0
    assert view.expected_soc_percent == 50.0


def test_only_steps_before_departure_count():
    view = _view([0.0, 4.0, 4.0, 4.0], departure_step=2)
    assert view.total_kwh == 1.0


def test_decision_reason_mapping():
    assert decision_reason(True, None, "capped") == ("charging", "capped")
    assert decision_reason(False, "below_min", None) == ("waiting", "below_min")
    assert decision_reason(False, "below_min", "capped_by_import_limit") == (
        "capped",
        "capped_by_import_limit",
    )
    assert decision_reason(False, "x", "soc_stale") == ("input_problem", "soc_stale")
    assert decision_reason(False, None, "brand_new_code")[0] == "input_problem"
    assert decision_reason(False, None, None) == ("input_problem", None)
    # 9 since #3969 (db50d70) added awaiting_authorization
    assert len(DECISION_REASONS) == 9


def test_charging_hides_next_start_and_keeps_the_charging_reason():
    since = START - timedelta(minutes=20)
    view = _view([0.0, 8.0, 8.0], charging=True, running_since=since, reason="waiting")
    assert view.next_start is None and view.next_kwh is None
    assert view.reason == "charging"
    assert view.running_since == since
    assert view.total_kwh == 4.0


def test_not_charging_view_is_unchanged_and_has_no_running_since():
    view = _view([0.0, 8.0, 8.0], running_since=START)
    assert view.next_start == START + timedelta(minutes=15)
    assert view.running_since is None


SINCE = datetime(2027, 1, 5, 21, 30, tzinfo=UTC)


@pytest.mark.parametrize("plan", [[0.0, 0.0], [0.0, 8.0, 8.0]])
def test_awaiting_authorization_is_its_own_status(plan):
    # With and without a planned start the reason maps to its own state.
    view = _view(plan, reason="awaiting_authorization")
    assert derive_status(view) == ("awaiting_authorization", "awaiting_authorization")
    with_detail = _view(
        plan, reason="awaiting_authorization", detail="awaiting_authorization"
    )
    assert derive_status(with_detail) == (
        "awaiting_authorization",
        "awaiting_authorization",
    )


def test_awaiting_authorization_state_is_listed_once():
    assert STATUS_STATES.count("awaiting_authorization") == 1


def test_real_faults_and_running_sessions_keep_their_status():
    assert derive_status(_view([0.0], reason="input_problem", detail="no_input")) == (
        "fault",
        "no_input",
    )
    assert derive_status(_view([0.0], reason="capped")) == ("fault", "capped")
    auth = _view([0.0], reason="awaiting_authorization")
    assert derive_status(auth, "failed", "service_error") == (
        "fault",
        "service_error",
    )
    assert derive_status(auth, "invalid") == ("fault", "invalid")
    running = _view(
        [8.0], reason="awaiting_authorization", charging=True, running_since=SINCE
    )
    assert derive_status(running)[0] == "charging"


def test_source_fields_default_to_none():
    from custom_components.alpha_ems_manager.ems.ev.plan_view import (
        NEED_SOURCE_ENERGY_OPTION,
        EvPlanView,
    )

    view = EvPlanView(None, None, 0.0, None, None)
    assert view.target_source is None and view.need_source is None
    assert NEED_SOURCE_ENERGY_OPTION == "energy_option"


@pytest.mark.parametrize(
    "start",
    [
        datetime(2027, 1, 5, 22, 0, tzinfo=UTC),
        datetime(2027, 1, 5, 22, 0, 33, tzinfo=UTC),
        datetime(2027, 1, 5, 22, 14, 59, 999999, tzinfo=UTC),
        datetime(2027, 1, 5, 22, 7, 30, 170000, tzinfo=UTC),
    ],
)
def test_unaligned_start_is_floored_to_the_quarter(start):
    # Gap plan: charging in quarters 2-3 and 5 -> 22:30 start, 23:15 end.
    view = _view([0.0, 0.0, 4.0, 4.0, 0.0, 8.0], start=start)
    assert view.next_start == datetime(2027, 1, 5, 22, 30, tzinfo=UTC)
    assert view.plan_end == datetime(2027, 1, 5, 23, 30, tzinfo=UTC)


def test_start_floors_to_mid_hour_quarter():
    start = datetime(2027, 1, 5, 3, 54, 33, 170000, tzinfo=UTC)
    view = _view([4.0, 0.0, 4.0], start=start)
    assert view.next_start == datetime(2027, 1, 5, 3, 45, tzinfo=UTC)
    assert view.plan_end == datetime(2027, 1, 5, 4, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("car", "plan", "expected"),
    [
        (100.0, 80.0, (True, "car_limit_above_plan")),
        (60.0, 80.0, (True, "car_limit_below_plan")),
        (80.0, 80.0, (False, None)),
        (80.5, 80.0, (False, None)),  # exactly at the tolerance is equal
        (80.6, 80.0, (True, "car_limit_above_plan")),
        (None, 80.0, (False, None)),
        (100.0, None, (False, None)),
        (None, None, (False, None)),
    ],
)
def test_target_mismatch(car, plan, expected):
    assert target_mismatch(car, plan) == expected
