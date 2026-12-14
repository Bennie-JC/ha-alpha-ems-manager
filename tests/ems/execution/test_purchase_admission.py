"""Admission: a charge row without a class or plan reason never buys."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.const import PurchaseClass
from custom_components.alpha_ems_manager.execution import (
    admit_plan,
    parse_target,
    quarter_intent_for,
)

OPENS = datetime(2026, 8, 24, 14, 0, tzinfo=UTC)


def _raw(**extra):
    row = {
        "start": OPENS.isoformat(),
        "end": (OPENS + timedelta(minutes=15)).isoformat(),
        "battery_kwh": 1.0,
        "grid_authorised_kwh": 1.1,
        "grid_export_target_kwh": 0.0,
        "grid_export_caused_kwh": 0.0,
        "desired_grid_kw": 4.0,
        "not_executable": None,
    }
    return {
        "plan_id": "p",
        "revision": 1,
        "intent": "grid_charge",
        "purpose": "grid_charge",
        "window_start": OPENS.isoformat(),
        "window_end": (OPENS + timedelta(minutes=15)).isoformat(),
        "issued_at": (OPENS - timedelta(minutes=5)).isoformat(),
        "stale_after": (OPENS + timedelta(hours=1)).isoformat(),
        "battery_target_kwh": 1.0,
        "average_power_kw": 4.0,
        "first_power_kw": 4.0,
        "reserve_floor_kwh": 1.0,
        "quarter_schedule": [row],
        **extra,
    }


def _intent(raw):
    target = parse_target(raw)
    assert target is not None
    plan = admit_plan(target, run=None, now=OPENS - timedelta(minutes=1))
    assert plan is not None
    quarter = plan.executing_quarter(OPENS + timedelta(minutes=1))
    assert quarter is not None
    return quarter, quarter_intent_for(
        quarter,
        battery_power_kw=4.0,
        floor_soc_percent=20.0,
        ceiling_soc_percent=100.0,
        horizon_minutes=20,
        target_day=OPENS.date(),
        start_index=56,
        built_at=OPENS + timedelta(minutes=1),
    )


@pytest.mark.parametrize(
    "cls", [PurchaseClass.FINANCIAL, PurchaseClass.RESERVE_RECOVERY]
)
def test_charge_row_with_a_class_is_admitted(cls):
    quarter, intent = _intent(_raw(purchase_class=str(cls)))
    assert quarter.purchase_reason == str(cls)
    assert intent is not None and intent.action == "charge"


def test_stage_b_quarter_alone_never_buys():
    quarter, intent = _intent(_raw())
    assert quarter.purchase_reason is None
    assert intent is None


@pytest.mark.parametrize(
    "value", [None, "", "precautionary_buy_blocked", "stage_b_quarter", 7]
)
def test_a_class_that_is_no_reason_to_buy_is_refused(value):
    _, intent = _intent(_raw(purchase_class=value))
    assert intent is None
