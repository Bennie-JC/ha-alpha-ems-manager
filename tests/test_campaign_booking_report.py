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
    EXECUTION_INTENT_GRID_CHARGE,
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
    c._completed_quarters = deque(maxlen=96)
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
        campaign_id=campaign_id,
        quarter_start=T0 + timedelta(minutes=15 * i),
        intent=EXECUTION_INTENT_GRID_CHARGE,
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


def _complete(c: Coordinator, i: int, battery_kwh: float, cid: str = CID) -> None:
    """File the completed row the recorder would have written for quarter ``i``."""
    c._completed_quarters.append(
        {
            "quarter_start": (T0 + timedelta(minutes=15 * i)).isoformat(),
            "campaign_id": cid,
            "realized_battery_kwh": battery_kwh,
        }
    )


def test_quarter_above_its_allowance_is_judged_on_the_battery_side() -> None:
    """#2577/AC-1 and AC-3: plan-bounded 2.59 booked, 4.3 moved and measured."""
    c = _bare([_trace(0, 2.15), _trace(1, 2.15)])
    c._accrue_campaign_progress(_quarter(0), 1.3)
    c._accrue_campaign_progress(_quarter(1), 1.29)
    _complete(c, 0, 2.15)
    _complete(c, 1, 2.15)
    report = c.campaign_booking_report
    assert report["status"] == "ok"
    assert report["basis"] == "battery_side"
    assert report["booked_kwh"] == 2.59  # the plan-bounded meaning is kept
    assert report["booked_battery_kwh"] == 4.3
    assert report["measured_kwh"] == 4.3
    assert report["deviation_pct"] == 0.0
    assert report["campaign_id"] == CID
    assert set(report) == {
        "campaign_id",
        "basis",
        "booked_kwh",
        "booked_battery_kwh",
        "measured_kwh",
        "deviation_pct",
        "status",
        "reason",
        "rows",
    }


def test_battery_side_disagreement_still_deviates() -> None:
    c = _bare([_trace(0, 2.15), _trace(1, 2.15)])
    c._accrue_campaign_progress(_quarter(0), 1.3)
    c._accrue_campaign_progress(_quarter(1), 1.29)
    _complete(c, 0, 1.3)
    _complete(c, 1, 1.29)
    report = c.campaign_booking_report
    assert report["status"] == "deviates"
    assert report["booked_battery_kwh"] == 2.59
    assert report["deviation_pct"] == 100 * abs(2.59 - 4.3) / 4.3


@pytest.mark.parametrize("power_kw", [2.0, 6.0, 10.0])
def test_charge_quarters_match_the_integral_of_the_measured_power(
    power_kw: float,
) -> None:
    """#2577/AC-2: constant power, booked battery side within 2 % of the integral."""
    quarters = 3
    step_s = 10
    c = _bare()
    traces = []
    for i in range(quarters):
        # Left-Riemann integral of the constant measured power over one quarter.
        integral = sum(power_kw * step_s / 3600.0 for _ in range(900 // step_s))
        traces.append(_trace(i, integral))
        c._accrue_campaign_progress(_quarter(i), min(1.0, integral))
        _complete(c, i, integral)
    c.ems_shadow.plan_execution.traces.extend(traces)
    expected = power_kw * 0.25 * quarters
    report = c.campaign_booking_report
    assert report["booked_battery_kwh"] == pytest.approx(expected, rel=0.02)
    assert report["measured_kwh"] == pytest.approx(expected, rel=0.02)
    assert report["status"] == "ok"


def test_skipped_rows_add_nothing_to_the_battery_side_total() -> None:
    """#2577/AC-6: skip markers keep their 0.0 entry and add no battery kWh."""
    c = _bare([_trace(0, 1.0)])
    c._accrue_campaign_progress(_quarter(0), 1.0)
    c._accrue_campaign_progress(None, 0.7)  # no open quarter: skipped
    c._quarter_progress_key = lambda: (None, 0)
    c._accrue_campaign_progress(_quarter(0), 0.4)  # same row again: no second row
    c._campaign_measurable = False
    c._accrue_campaign_progress(_quarter(1), 0.9)  # booked, plus a skip marker
    _complete(c, 0, 1.0)
    _complete(c, 1, 0.0)
    report = c.campaign_booking_report
    skipped = [r for r in report["rows"] if r["skip_reason"] is not None]
    assert skipped, "the skip markers stay in the rows"
    assert all(r["booked_kwh"] == 0.0 for r in skipped)
    assert report["booked_battery_kwh"] == 1.0


def test_booked_row_without_a_completed_record_is_unknown() -> None:
    c = _bare([_trace(0, 1.0)])
    c._accrue_campaign_progress(_quarter(0), 1.0)
    _complete(c, 0, 1.0, cid="other")
    report = c.campaign_booking_report
    assert (report["status"], report["reason"]) == ("unknown", "no_battery_record")
    assert report["booked_battery_kwh"] is None


def test_matching_campaign_is_ok_and_negative_measurement_is_clamped() -> None:
    c = _bare([_trace(0, 1.0), _trace(1, -0.2)])
    c._accrue_campaign_progress(_quarter(0), 1.0)
    c._accrue_campaign_progress(_quarter(1), 0.0)
    _complete(c, 0, 1.0)
    _complete(c, 1, 0.0)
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
        _complete(c, 0, 1.0)
        _complete(c, 1, 1.0)
        report = c.campaign_booking_report
        assert (report["status"], report["reason"]) == ("unknown", "no_measurement")


def test_value_error_gives_invalid_window_and_never_raises() -> None:
    # Duplicate sample in one quarter.
    c = _bare([_trace(0, 1.0), _trace(0, 1.0)])
    c._accrue_campaign_progress(_quarter(0), 1.0)
    _complete(c, 0, 1.0)
    report = c.campaign_booking_report
    assert (report["status"], report["reason"]) == ("unknown", "invalid_window")
    # Non-quarter bound.
    c = _bare([_trace(0, 1.0)])
    c._accrue_campaign_progress(
        SimpleNamespace(campaign_id=CID, quarter_start=T0 + timedelta(minutes=5)), 1.0
    )
    c._completed_quarters.append(
        {
            "quarter_start": (T0 + timedelta(minutes=5)).isoformat(),
            "campaign_id": CID,
            "realized_battery_kwh": 1.0,
        }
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


def _counters(*readings: tuple[int, float, float]):
    """Return a quarter-counter recorder fed ``(minute_offset, charge, discharge)``."""
    from custom_components.alpha_ems_manager.ems.insight.counter_side import (
        QuarterCounterDelta,
    )

    counters = QuarterCounterDelta()
    for minutes, charge, discharge in readings:
        counters.record(T0 + timedelta(minutes=minutes), charge, discharge)
    return counters


def test_booked_row_without_a_record_uses_the_counter_delta() -> None:
    """#2904/AC-5: the counter delta replaces ``no_battery_record`` and is flagged."""
    c = _bare([_trace(0, 1.0)])
    c._accrue_campaign_progress(_quarter(0), 1.0)
    c.battery_quarter_counters = _counters(
        (-1, 10.0, 0.0), (14, 11.2, 0.0)
    )  # the quarter before ends at 10.0, this one at 11.2
    report = c.campaign_booking_report
    assert report["reason"] != "no_battery_record"
    assert report["booked_battery_kwh"] == pytest.approx(1.2)
    assert report["booked_battery_source"] == "battery_counter_fallback"


def test_booked_row_without_record_or_counter_stays_unknown() -> None:
    """#2904/AC-5: with no usable counter delta the old answer is kept."""
    c = _bare([_trace(0, 1.0)])
    c._accrue_campaign_progress(_quarter(0), 1.0)
    c.battery_quarter_counters = _counters((-1, 10.0, 0.0), (14, 9.0, 0.0))  # reset
    assert c.campaign_booking_report["reason"] == "no_battery_record"
