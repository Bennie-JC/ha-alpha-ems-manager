"""#2486: per-quarter campaign booking rows and the booked-versus-measured reconcile."""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import (
    BOOKING_SKIP_NO_OPEN_QUARTER,
    BOOKING_SKIP_NO_OWNERSHIP,
    BOOKING_SKIP_NOT_MEASURABLE,
    CAMPAIGN_BOUNDARY_BATTERY,
    CAMPAIGN_BOUNDARY_METER,
    MAX_CAMPAIGN_BOOKING_ROWS,
)
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    QuarterTrace,
)

Coordinator = coordinator_module.AlphaEmsCoordinator
T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
CID = "c1"


def _bare(traces=(), boundary=CAMPAIGN_BOUNDARY_BATTERY) -> Coordinator:
    c = object.__new__(Coordinator)
    c._campaign_id = CID
    c._campaign_boundary = boundary
    c._campaign_accrued_row = None
    c._campaign_realized_kwh = 0.0
    c._campaign_quarters_admitted = 0
    c._campaign_measurable = True
    c._campaign_booking_rows = []
    c._campaign_booking_dropped = 0
    c._last_campaign_booking = None
    c._quarter_progress_unknown = False
    c._completed_quarters = deque()
    c._quarter_progress_key = lambda: ("run", 0)
    c._refresh_lifecycle_evidence = lambda: None
    c._note_booking_skip = lambda *a: None
    c.ems_shadow = SimpleNamespace(
        plan_execution=SimpleNamespace(traces=deque(traces, maxlen=96))
    )
    return c


def _trace(i: int, kwh: float | None, at=None) -> QuarterTrace:
    return QuarterTrace(
        slot_start=(at or T0) + timedelta(minutes=15 * i),
        planned_battery_kwh=1.0,
        measured_battery_kwh=kwh,
        samples=10,
    )


def _complete(c: Coordinator, i: int, battery_kwh: float) -> None:
    """Record the completed row carrying the uncapped battery-side figure."""
    c._completed_quarters.append(
        {
            "quarter_start": (T0 + timedelta(minutes=15 * i)).isoformat(),
            "campaign_id": c._campaign_id,
            "realized_battery_kwh": battery_kwh,
        }
    )


def _quarter(i: int, campaign_id: str = CID):
    return SimpleNamespace(
        campaign_id=campaign_id, quarter_start=T0 + timedelta(minutes=15 * i)
    )


def test_each_accrued_quarter_and_each_skip_appends_a_row() -> None:
    c = _bare()
    c._accrue_campaign_progress(_quarter(0), 0.9)
    c._accrue_campaign_progress(_quarter(0), 0.9)  # exactly once: no second row
    c._quarter_progress_key = lambda: (None, 0)
    c._accrue_campaign_progress(_quarter(1), 0.5)
    c._campaign_measurable = False
    c._accrue_campaign_progress(_quarter(2), 0.2)
    c._accrue_campaign_progress(None, 0.3)
    reasons = [r["skip_reason"] for r in c._campaign_booking_rows]
    assert reasons == [
        None,
        None,
        BOOKING_SKIP_NO_OWNERSHIP,
        None,
        BOOKING_SKIP_NO_OWNERSHIP,
        BOOKING_SKIP_NOT_MEASURABLE,
        BOOKING_SKIP_NO_OPEN_QUARTER,
    ]
    assert c._campaign_booking_rows[0]["booked_kwh"] == 0.9
    assert c._campaign_booking_rows[0]["quarter_start"] == T0.isoformat()
    assert c._campaign_realized_kwh == pytest.approx(1.6)


def test_rows_are_bounded_and_truncation_gives_unknown() -> None:
    c = _bare()
    for i in range(MAX_CAMPAIGN_BOOKING_ROWS + 5):
        c._accrue_campaign_progress(_quarter(i), 0.1)
    assert len(c._campaign_booking_rows) == MAX_CAMPAIGN_BOOKING_ROWS
    report = c.campaign_booking_report
    assert (report["status"], report["reason"]) == ("unknown", "rows_truncated")


def test_undercounted_campaign_deviates() -> None:
    c = _bare([_trace(0, 2.15), _trace(1, 2.15)])
    c._accrue_campaign_progress(_quarter(0), 1.3)
    c._accrue_campaign_progress(_quarter(1), 1.29)
    _complete(c, 0, 1.3)
    _complete(c, 1, 1.29)
    report = c.campaign_booking_report
    assert report["status"] == "deviates"
    assert report["booked_kwh"] == 2.59
    assert report["booked_battery_kwh"] == 2.59
    assert report["measured_kwh"] == 4.3
    assert report["deviation_pct"] == 100 * abs(2.59 - 4.3) / 4.3
    assert report["campaign_id"] == CID
    assert report["basis"] == "battery_side"
    assert set(report) == {
        "campaign_id",
        "booked_kwh",
        "booked_battery_kwh",
        "basis",
        "measured_kwh",
        "deviation_pct",
        "status",
        "reason",
        "rows",
    }


def test_matching_campaign_is_ok_and_negative_measurement_is_clamped() -> None:
    c = _bare([_trace(0, 1.0), _trace(1, -0.2)])
    c._accrue_campaign_progress(_quarter(0), 1.0)
    c._accrue_campaign_progress(_quarter(1), 0.0)
    assert c.campaign_booking_report["status"] == "ok"


def test_restart_gives_unknown_restart() -> None:
    c = _bare([_trace(0, 1.0)])
    c._quarter_progress_unknown = True
    assert c.campaign_booking_report["reason"] == "restart"
    assert c.campaign_booking_report["status"] == "unknown"


def test_missing_measurement_gives_no_measurement() -> None:
    for traces in ([_trace(0, 1.0)], [_trace(0, 1.0), _trace(1, None)]):
        c = _bare(traces)
        c._accrue_campaign_progress(_quarter(0), 1.0)
        c._accrue_campaign_progress(_quarter(1), 1.0)
        report = c.campaign_booking_report
        assert (report["status"], report["reason"]) == ("unknown", "no_measurement")


def test_value_error_gives_invalid_window_and_never_raises() -> None:
    # Duplicate sample in one quarter.
    c = _bare([_trace(0, 1.0), _trace(0, 1.0)])
    c._accrue_campaign_progress(_quarter(0), 1.0)
    report = c.campaign_booking_report
    assert (report["status"], report["reason"]) == ("unknown", "invalid_window")
    # Non-quarter bound.
    c = _bare([_trace(0, 1.0)])
    c._accrue_campaign_progress(
        SimpleNamespace(campaign_id=CID, quarter_start=T0 + timedelta(minutes=5)), 1.0
    )
    assert c.campaign_booking_report["reason"] == "invalid_window"


def test_export_campaign_is_not_applicable() -> None:
    c = _bare([_trace(0, 1.0)], boundary=CAMPAIGN_BOUNDARY_METER)
    c._accrue_campaign_progress(_quarter(0), 1.0)
    report = c.campaign_booking_report
    assert report["status"] == "not_applicable"


def test_reconcile_is_read_only() -> None:
    c = _bare([_trace(0, 4.0)])
    c._accrue_campaign_progress(_quarter(0), 1.0)
    before = (
        c._campaign_realized_kwh,
        c._campaign_quarters_admitted,
        c._campaign_measurable,
        list(c._campaign_booking_rows),
    )
    _ = c.campaign_booking_report
    assert before == (
        c._campaign_realized_kwh,
        c._campaign_quarters_admitted,
        c._campaign_measurable,
        c._campaign_booking_rows,
    )


def test_energy_above_the_plan_allowance_is_judged_on_the_battery_side() -> None:
    # The objective booked 2.59 kWh (capped); the pack took 4.49 kWh and the trace
    # measured 4.5 kWh. Judged on the capped figure this would deviate.
    c = _bare([_trace(0, 2.25), _trace(1, 2.25)])
    c._accrue_campaign_progress(_quarter(0), 1.3)
    c._accrue_campaign_progress(_quarter(1), 1.29)
    _complete(c, 0, 2.25)
    _complete(c, 1, 2.24)
    report = c.campaign_booking_report
    assert report["booked_kwh"] == 2.59
    assert report["booked_battery_kwh"] == pytest.approx(4.49)
    assert report["status"] == "ok"


def test_skip_entries_add_nothing_to_the_battery_total() -> None:
    c = _bare([_trace(0, 1.0), _trace(1, 0.7)])
    c._accrue_campaign_progress(_quarter(0), 1.0)
    c._quarter_progress_key = lambda: (None, 0)
    c._accrue_campaign_progress(_quarter(1), 0.7)  # booked, plus a no-ownership entry
    c._accrue_campaign_progress(None, 0.9)  # no open quarter: skip entry only
    _complete(c, 0, 1.0)
    _complete(c, 1, 0.7)
    assert [r["skip_reason"] for r in c._campaign_booking_rows].count(None) == 2
    report = c.campaign_booking_report
    # Each quarter once: the skip entries neither double count nor add the 0.9.
    assert report["booked_battery_kwh"] == pytest.approx(1.7)


def test_other_campaigns_rows_are_not_summed() -> None:
    c = _bare([_trace(0, 1.0)])
    c._accrue_campaign_progress(_quarter(0), 1.0)
    _complete(c, 0, 1.0)
    c._completed_quarters.append(
        {
            "quarter_start": T0.isoformat(),
            "campaign_id": "other",
            "realized_battery_kwh": 9.0,
        }
    )
    assert c.campaign_booking_report["booked_battery_kwh"] == 1.0


def test_restart_keeps_unknown_with_the_battery_fields_unset() -> None:
    c = _bare([_trace(0, 1.0)])
    c._quarter_progress_unknown = True
    report = c.campaign_booking_report
    assert (report["status"], report["reason"]) == ("unknown", "restart")
    assert report["booked_battery_kwh"] is None
    assert report["basis"] == "battery_side"


def test_parity_booked_battery_kwh_matches_integral_of_battery_power() -> None:
    """Charge quarters: booked battery-side kWh equals the power integral within 2 %."""
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        PlanExecutionTrace,
    )

    trace = PlanExecutionTrace()
    c = _bare()
    integral = 0.0
    # Three charge quarters at 4.0, 6.5 and 9.8 kW, sampled every 30 s.
    for i, kw in enumerate((4.0, 6.5, 9.8)):
        start = T0 + timedelta(minutes=15 * i)
        trace.plan(start, kw * 0.25)
        for step in range(31):  # 0..900 s inclusive closes the quarter next tick
            trace.sample(start + timedelta(seconds=30 * step), kw * 1000.0, 0.0)
        integral += kw * 0.25
        _complete(c, i, kw * 0.25)  # what _record_completed_quarter stores
        c._accrue_campaign_progress(_quarter(i), min(kw * 0.25, 1.0))  # plan-capped
    trace.close(T0 + timedelta(minutes=45))
    c.ems_shadow = SimpleNamespace(plan_execution=trace)
    report = c.campaign_booking_report
    assert report["booked_battery_kwh"] == pytest.approx(integral, rel=0.02)
    assert report["status"] == "ok"
    assert report["measured_kwh"] == pytest.approx(integral, rel=0.02)
