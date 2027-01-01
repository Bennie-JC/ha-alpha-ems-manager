"""Unit tests of ``admit_campaign_boundary_open_row`` (option
``open_row_after_campaign_boundary``, P-2770)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager.const import (
    ACTION_CHARGE,
    EXECUTION_INTENT_GRID_CHARGE,
)
from custom_components.alpha_ems_manager.execution import (
    AdmittedPlan,
    admit_campaign_boundary_open_row,
    admit_plan,
    parse_target,
)

TZ = ZoneInfo("Europe/Amsterdam")
START = datetime(2027, 1, 1, 12, 30, tzinfo=TZ)
NOW = START + timedelta(seconds=7)
END_AT = START + timedelta(seconds=5)
INTENTS = frozenset({EXECUTION_INTENT_GRID_CHARGE})


def _lp_row(**changes):
    row = {
        "start": START,
        "end": START + timedelta(minutes=15),
        "action": ACTION_CHARGE,
        "not_executable": None,
        "battery_kwh": 2.375,
        "grid_authorised_kwh": 2.375,
        "grid_export_target_kwh": 0.0,
        "grid_export_caused_kwh": 0.0,
        "desired_grid_kw": 9.5,
    }
    row.update(changes)
    return SimpleNamespace(**row)


def _published(start=START, kwh=1.0, plan_id="pub-1"):
    end = start + timedelta(minutes=15)
    row = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "battery_kwh": kwh,
        "grid_authorised_kwh": kwh,
        "desired_grid_kw": kwh * 4,
    }
    return {
        "plan_id": plan_id,
        "revision": 1,
        "intent": EXECUTION_INTENT_GRID_CHARGE,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "battery_target_kwh": kwh,
        "purchase_class": "financial",
        "quarter_schedule": [row],
    }


def _admit(lp_row=None, targets=(), **overrides):
    args = {
        "current": None,
        "previous_ends_at": None,
        "campaign_end_at": END_AT,
        "lp_row": _lp_row() if lp_row is None else lp_row,
        "targets": targets,
        "now": NOW,
    }
    args.update(overrides)
    return admit_campaign_boundary_open_row(
        args.pop("current"),
        args.pop("previous_ends_at"),
        args.pop("campaign_end_at"),
        args.pop("lp_row"),
        args.pop("targets"),
        args.pop("now"),
        executable_intents=INTENTS,
        frozen_remaining_kwh=None,
        max_gap_s=75.0,
    )


def test_admits_the_lp_row_when_no_target_exists() -> None:
    plan = _admit(previous_ends_at=START)
    assert isinstance(plan, AdmittedPlan)
    assert plan.intent == EXECUTION_INTENT_GRID_CHARGE
    row = plan.row_covering(NOW)
    assert row is not None and row.executable
    assert row.battery_kwh == 2.375
    assert plan.purchase_reason == "financial"


def test_published_target_is_preferred_over_the_lp_row() -> None:
    plan = _admit(targets=[_published(kwh=1.0)])
    assert plan is not None
    assert plan.plan_id == "pub-1"
    assert plan.row_covering(NOW).battery_kwh == 1.0


def test_published_target_not_covering_now_falls_back_to_the_lp_row() -> None:
    later = _published(start=START + timedelta(minutes=15), plan_id="later")
    plan = _admit(targets=[later])
    assert plan is not None
    assert plan.plan_id.startswith("lp-boundary-")


def test_refuses_a_row_that_is_not_grid_charge() -> None:
    assert _admit(lp_row=_lp_row(action="hold")) is None


def test_refuses_a_row_that_is_not_executable() -> None:
    assert _admit(lp_row=_lp_row(not_executable="grid_charging_disabled")) is None


def test_refuses_non_positive_energy() -> None:
    assert _admit(lp_row=_lp_row(battery_kwh=0.0)) is None
    assert _admit(lp_row=_lp_row(battery_kwh=-1.0)) is None


def test_refuses_an_lp_row_that_does_not_cover_now() -> None:
    later = _lp_row(
        start=START + timedelta(minutes=15), end=START + timedelta(minutes=30)
    )
    assert _admit(lp_row=later) is None


def test_refuses_without_an_lp_row_or_target() -> None:
    assert (
        admit_campaign_boundary_open_row(
            None, None, END_AT, None, (), NOW, executable_intents=INTENTS
        )
        is None
    )


def test_refuses_when_an_executable_row_already_covers_now() -> None:
    current = admit_plan(
        parse_target(_published(plan_id="held")),
        run=None,
        now=NOW,
        frozen_remaining_kwh=None,
    )
    assert current is not None
    assert _admit(current=current) is None


def test_refuses_when_grid_charge_is_not_executable() -> None:
    assert (
        admit_campaign_boundary_open_row(
            None, None, END_AT, _lp_row(), (), NOW, executable_intents=frozenset()
        )
        is None
    )


def test_campaign_end_guards() -> None:
    assert _admit(campaign_end_at=None) is None
    # Older than the restart window after the quarter start.
    assert _admit(campaign_end_at=START + timedelta(seconds=76)) is None
    # Before this quarter's start.
    assert _admit(campaign_end_at=START - timedelta(seconds=1)) is None
    # Exactly on the edges.
    assert _admit(campaign_end_at=START) is not None
    assert _admit(campaign_end_at=START + timedelta(seconds=75)) is not None


def test_previous_plan_must_end_on_the_quarter_start() -> None:
    assert _admit(previous_ends_at=START) is not None
    assert _admit(previous_ends_at=START - timedelta(minutes=15)) is None
    assert _admit(previous_ends_at=START + timedelta(minutes=15)) is None
    assert _admit(previous_ends_at=None) is not None
