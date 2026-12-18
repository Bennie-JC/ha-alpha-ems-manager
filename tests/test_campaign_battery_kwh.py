"""#2576: the measured battery-side campaign figure through the real row recorder."""

from __future__ import annotations

from collections import deque
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import CAMPAIGN_BOUNDARY_BATTERY
from custom_components.alpha_ems_manager.execution import CarriedQuarter

from .test_beta48_reset_arithmetic import (
    ROW_OPENS,
    _charge_quarter,
    _Rig,
    quarter_at,
)

CID = "camp-1"
CHARGE_W = 10_000.0
NET_EXPORT_W = 8_000.0


def _rig(quarter: CarriedQuarter, *, charging: bool) -> _Rig:
    """Return a rig whose open row carries campaign ``CID`` and runs flat out."""
    rig = _Rig()
    rig.c._quarter = replace(quarter, campaign_id=CID)
    rig.c.config.battery_capacity_kwh = 10.0
    rig.c._quarter_armed_at = ROW_OPENS
    rig.c.read_flows = lambda: SimpleNamespace(
        grid_export_w=0.0 if charging else NET_EXPORT_W,
        grid_import_w=CHARGE_W if charging else 0.0,
        battery_discharge_w=0.0 if charging else NET_EXPORT_W,
        battery_charge_w=CHARGE_W if charging else 0.0,
    )
    c = rig.c
    c._completed_quarters = deque(maxlen=50)
    c._quarter_provenance = {}
    c._plan = None
    c._carried = None
    c._campaign_id = CID
    c._campaign_boundary = CAMPAIGN_BOUNDARY_BATTERY
    c._campaign_realized_kwh = 0.0
    c._campaign_quarters_admitted = 0
    c._campaign_measurable = True
    c._campaign_booking_rows = []
    c._campaign_booking_dropped = 0
    c._quarter_progress_unknown = False
    c._refresh_lifecycle_evidence = lambda: None
    c._note_booking_skip = lambda *a: None
    c._campaign_run_id = "r1"
    c._campaign_objective_rows = 0
    return rig


def _run_row(rig: _Rig, seconds: int = 600) -> None:
    moment = ROW_OPENS + timedelta(seconds=31)
    while moment <= ROW_OPENS + timedelta(seconds=seconds):
        rig.tick(moment)
        moment += timedelta(seconds=60)


def _successor(rig: _Rig, allowance: float) -> CarriedQuarter:
    start = ROW_OPENS + timedelta(minutes=15)
    return replace(
        quarter_at(start),
        intent="grid_charge",
        battery_target_kwh=allowance,
        grid_authorised_kwh=allowance,
        grid_export_target_kwh=0.0,
        campaign_id=CID,
    )


def test_catch_up_row_contributes_its_own_kwh_not_the_successors() -> None:
    """#2576/AC-4: recorded after the slot advanced, via the real recorder."""
    rig = _rig(_charge_quarter(), charging=True)
    c = rig.c
    finished = c._quarter
    _run_row(rig)
    own = c._quarter_battery_kwh
    assert own > 1.0, "the row moved energy above its 1.0 kWh allowance"
    # The between-ticks catch-up: the slot already moved to a successor row with a
    # much larger allowance, and the accumulators still hold the finished row.
    c._quarter = _successor(rig, 5.0)
    c._record_completed_quarter(finished, "quarter_expired")
    c._reset_quarter_progress(c._quarter)

    rows = c._campaign_row_records(CID)
    assert [r["quarter_start"] for r in rows] == [finished.quarter_start.isoformat()]
    assert rows[0]["realized_battery_kwh"] == pytest.approx(own, abs=1e-3)
    assert c._campaign_measured_now() == pytest.approx(own, abs=1e-3)
    status_figure = round(c._campaign_measured_now(), 3)
    assert status_figure == pytest.approx(own, abs=1e-3)


@pytest.mark.parametrize(
    ("intent", "quarter", "charging"),
    [
        ("grid_charge", _charge_quarter(), True),
        ("net_export", quarter_at(ROW_OPENS), False),
    ],
)
def test_row_contributes_its_throughput_in_the_intent_direction(
    intent: str, quarter: CarriedQuarter, charging: bool
) -> None:
    """#2576/AC-5: grid-charge counts charge, net-export counts discharge."""
    rig = _rig(quarter, charging=charging)
    c = rig.c
    assert c._quarter.intent == intent
    finished = c._quarter
    _run_row(rig)
    own = c._quarter_battery_kwh
    assert own > 1.0
    c._record_completed_quarter(finished, "quarter_expired")
    c._reset_quarter_progress(None)
    assert c._campaign_measured_now() == pytest.approx(own, abs=1e-3)
    assert c._campaign_measured_now() > 0.0


def test_restart_flags_the_figure_as_not_measurable_and_pins_the_rest() -> None:
    """#2576/AC-6 and AC-7: restart flag, objective and closing figure unchanged."""
    rig = _rig(_charge_quarter(), charging=True)
    c = rig.c
    finished = c._quarter
    _run_row(rig)
    own = c._quarter_battery_kwh
    c._record_completed_quarter(finished, "quarter_expired")
    c._reset_quarter_progress(None)
    c._campaign_frozen_target_kwh = 5.0
    c._campaign_opening_target_kwh = 5.0
    c._campaign_started_at = ROW_OPENS
    c._campaign_end_utc = ROW_OPENS + timedelta(hours=1)
    c._campaign_planned_end_utc = ROW_OPENS + timedelta(hours=1)
    c._campaign_instance_id = "i1"
    c._campaign_accrued_row = None

    before = c._open_campaign_block()
    # Objective: the plan allowance (1.0 kWh), never the measured throughput.
    assert before["campaign_realized_kwh"] == pytest.approx(1.0)
    assert before["campaign_committed_kwh"] == pytest.approx(1.0)
    assert before["campaign_battery_kwh"] == pytest.approx(own, abs=1e-3)
    assert before["campaign_battery_measurable"] is True

    # A simulated restart: the quarter progress is unknown.
    c._quarter_progress_unknown = True
    c._campaign_measurable = False
    after = c._open_campaign_block()
    assert after["campaign_battery_measurable"] is False
    # The figure is a lower bound, never presented as complete; the objective
    # fields are untouched by the new keys.
    assert after["campaign_realized_kwh"] == before["campaign_realized_kwh"]
    assert after["campaign_committed_kwh"] == before["campaign_committed_kwh"]
    assert c._campaign_measured_now() == pytest.approx(own, abs=1e-3)


def test_sensor_output_ignores_the_battery_total_keys() -> None:
    """#2576/AC-7: the Activity execution view reads the objective pair only."""
    from custom_components.alpha_ems_manager.sensor import _execution_view

    rig = _rig(_charge_quarter(), charging=True)
    c = rig.c
    finished = c._quarter
    _run_row(rig)
    c._record_completed_quarter(finished, "quarter_expired")
    c._reset_quarter_progress(None)
    c._campaign_frozen_target_kwh = 5.0
    c._campaign_opening_target_kwh = 5.0
    c._campaign_started_at = ROW_OPENS
    c._campaign_end_utc = ROW_OPENS + timedelta(hours=1)
    c._campaign_planned_end_utc = ROW_OPENS + timedelta(hours=1)
    c._campaign_instance_id = "i1"
    c._campaign_accrued_row = None
    block = c._open_campaign_block()
    assert block["campaign_battery_kwh"] > block["campaign_realized_kwh"]
    legacy = {
        k: v
        for k, v in block.items()
        if k not in ("campaign_battery_kwh", "campaign_battery_measurable")
    }

    def view(open_campaign: dict):
        report = {
            "intent": "grid_charge",
            "target": {"battery_target_kwh": 5.0},
            "open_campaign": open_campaign,
        }
        coordinator = SimpleNamespace(
            data={"control": {"execution": report}}, activation_confirmed=False
        )
        return _execution_view(coordinator)

    with_keys = view(block)
    assert with_keys is not None
    assert with_keys == view(legacy)
    assert with_keys.objective_realized_kwh == pytest.approx(1.0)


# --- #2904: the close judges on the measured battery counter as a fallback ---


def _closing(*, objective: float, start: float | None, end: float | None, reason: str):
    """Return a coordinator ready for ``_close_campaign`` with counter readings."""
    from types import SimpleNamespace as NS
    from unittest.mock import MagicMock

    c = object.__new__(coordinator_module.AlphaEmsCoordinator)
    c._campaign_id = CID
    c._campaign_instance_id = "i1"
    c._campaign_boundary = CAMPAIGN_BOUNDARY_BATTERY
    c._campaign_started_at = ROW_OPENS
    c._campaign_counter_start_kwh = start
    c._campaign_frozen_target_kwh = 2.38
    c._campaign_realized_kwh = objective
    c._campaign_quarters_admitted = 1
    c._campaign_measurable = True
    c._campaign_accrued_row = None
    c._campaign_objective_rows = 1
    c._campaign_booking_rows = []
    c._campaign_booking_dropped = 0
    c._campaign_opened_at = ROW_OPENS
    c._campaign_run_id = "r1"
    c._campaign_end_utc = ROW_OPENS
    c._campaign_planned_end_utc = ROW_OPENS
    c._closed_instances = []
    c._quarter = None
    c._completed_quarters = deque(maxlen=10)
    c._instance_closed = lambda _i: False
    c._campaign_objective_kwh = lambda _c: 2.38
    c._read_soc_percent = lambda: None
    c.data = {}
    c._lifecycle_removed = MagicMock()
    c._remember_final_campaign = MagicMock()
    c._last_campaign_booking = None
    c.config = NS(
        battery_charge_energy_entity="sensor.charge", battery_capacity_kwh=10.0
    )
    c.read_battery_charge_counter_kwh = lambda: end
    return c


@pytest.mark.parametrize("reason", ["campaign_complete", "stage_a_hold"])
def test_zero_objective_with_measured_energy_is_not_canceled(reason) -> None:
    """AC-1: 0.00 objective, 2.23 kWh on the pack: not Canceled, measured source."""
    c = _closing(objective=0.0, start=100.0, end=102.23, reason=reason)
    c._close_campaign(ROW_OPENS, reason)
    rec = c._closed_campaign
    assert rec["outcome"] != "canceled"
    assert rec["objective_realized_kwh"] == pytest.approx(2.23)
    assert rec["realized_source"] == "battery_counter_fallback"
    assert rec["counter_flag"] is None


def test_zero_objective_and_zero_delta_still_closes_canceled() -> None:
    """AC-2: both counters show nothing, so the existing Canceled stays."""
    c = _closing(objective=0.0, start=100.0, end=100.0, reason="x")
    c._close_campaign(ROW_OPENS, "stage_a_hold")
    rec = c._closed_campaign
    assert rec["outcome"] == "canceled"
    assert rec["realized_source"] == "objective_counter"


def test_canceled_precedence_is_kept_when_only_the_objective_has_energy() -> None:
    c = _closing(objective=1.0, start=100.0, end=100.0, reason="x")
    c._close_campaign(ROW_OPENS, "stage_a_hold")
    assert c._closed_campaign["outcome"] == "canceled"


@pytest.mark.parametrize(
    ("start", "end", "flag"),
    [
        (100.0, 50.0, "counter_reset"),
        (None, 100.0, "counter_missing"),
        (100.0, None, "counter_missing"),
    ],
)
def test_counter_reset_or_missing_falls_back_and_flags(start, end, flag) -> None:
    """AC-4: no exception, the objective counter is used, the flag is set."""
    c = _closing(objective=0.5, start=start, end=end, reason="x")
    c._close_campaign(ROW_OPENS, "stage_a_hold")
    rec = c._closed_campaign
    assert rec["objective_realized_kwh"] == pytest.approx(0.5)
    assert rec["realized_source"] == "objective_counter"
    assert rec["counter_flag"] == flag


def test_same_energy_on_both_counters_is_not_double_counted() -> None:
    """AC-6: max, never sum."""
    c = _closing(objective=2.23, start=100.0, end=102.23, reason="x")
    c._close_campaign(ROW_OPENS, "window_ended")
    rec = c._closed_campaign
    assert rec["objective_realized_kwh"] == pytest.approx(2.23)
    assert rec["realized_source"] == "objective_counter"
