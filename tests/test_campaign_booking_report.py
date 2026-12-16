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
    report = c.campaign_booking_report
    assert report["status"] == "deviates"
    assert report["booked_kwh"] == 2.59
    assert report["measured_kwh"] == 4.3
    assert report["deviation_pct"] == 100 * abs(2.59 - 4.3) / 4.3
    assert report["campaign_id"] == CID
    assert set(report) == {
        "campaign_id",
        "booked_kwh",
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
