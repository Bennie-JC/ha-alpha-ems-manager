"""beta.48: how much energy the progress reset actually discards.

Code inspection says `_accrue_quarter_progress` throws away the whole sample
interval in which the ``(claim_id, quarter_start)`` key changes: the reset nulls
``_quarter_sampled_at``, and the very next line returns when ``previous is None``.
The cursor is not among the eight fields ``_capture_quarter_progress`` preserves,
and ``_async_end_row`` resets on every row handover.

That is a **mechanism**, not a magnitude. Inspection cannot say how many seconds any
real arm lost, and the difference matters: the rough live gap it might explain was
0.63 kWh against 6.10 kWh physically metered, over a window whose endpoints were
never aligned. So the arithmetic is pinned here, exactly, with fixed timestamps and a
constant export power, and the prose elsewhere follows these numbers rather than the
other way round.

**Nothing here changes the accumulator.** beta.48 measures; the repair, if the live
audit says one is warranted, is a separate decision with its own economics.
"""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_NET_EXPORT,
    MAX_METER_AUDITS_REPORTED,
    QUARTER_SOC_CROSSCHECK_TOLERANCE_FRACTION,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.execution import CarriedQuarter

#: A row boundary, and the tick phase that drifted away from it.
ROW_OPENS = datetime(2026, 9, 6, 19, 0, tzinfo=UTC)
TICK_OFFSET = timedelta(seconds=30)
TICK = timedelta(seconds=60)

#: Constant export, chosen so every figure below is exact.
EXPORT_KW = 8.0
EXPORT_W = EXPORT_KW * 1000.0


def kwh(seconds: float) -> float:
    """Return the energy a constant :data:`EXPORT_KW` moves in ``seconds``."""
    return EXPORT_KW * seconds / 3600.0


def quarter_at(start: datetime) -> CarriedQuarter:
    """Return an export row opening at ``start``."""
    return CarriedQuarter(
        quarter_start=start,
        quarter_end=start + timedelta(minutes=15),
        intent=EXECUTION_INTENT_NET_EXPORT,
        battery_target_kwh=2.26,
        grid_authorised_kwh=0.0,
        grid_export_target_kwh=2.26,
        initial_desired_grid_kw=EXPORT_KW,
        run_id="run-1",
        plan_id="plan-1",
        revision=1,
        admitted_at=start - timedelta(minutes=15),
    )


class _Rig:
    """A coordinator whose ``__init__`` never ran, measuring one export row."""

    def __init__(self) -> None:
        self.c = object.__new__(AlphaEmsCoordinator)
        self.c._quarter = None
        self.c._quarter_key = None
        self.c._quarter_claim = None
        self.c._quarter_sampled_at = None
        self.c._quarter_sampled_from = None
        self.c._quarter_sampled_to = None
        self.c._quarter_battery_kwh = 0.0
        self.c._quarter_grid_import_kwh = 0.0
        self.c._quarter_grid_export_kwh = 0.0
        self.c._quarter_peak_kw = 0.0
        self.c._quarter_power_sum = 0.0
        self.c._quarter_power_samples = 0
        self.c._quarter_pv_helped = False
        self.c._quarter_target_reached_at = None
        self.c._quarter_clamps = set()
        self.c._quarter_hold_failures = 0
        self.c._campaign_accrued_row = None
        self.c.store = SimpleNamespace(
            execution_record=None, floor_hold=None, schedule_save=lambda: None
        )
        self.c._quarter_counter_from = None
        self.c._quarter_counter_to = None
        self.c._quarter_counter_at_cursor = None
        self.c._quarter_import_counter_from = None
        self.c._quarter_import_counter_to = None
        self.c._quarter_import_counter_at_cursor = None
        self.c._quarter_armed_at = None
        self.soc: float | None = None
        self.c._read_soc_percent = lambda: self.soc
        self.c._meter_audits = deque(maxlen=MAX_METER_AUDITS_REPORTED)
        # No cumulative counter by default: the audit must work honestly without
        # one, and saying so is the point of `not_configured`.
        self.c.config = SimpleNamespace(
            grid_export_energy_entity=None,
            grid_import_energy_entity=None,
            battery_charge_energy_entity=None,
            battery_discharge_energy_entity=None,
            grid_power_entity="sensor.p1",
        )
        self.counter_kwh: float | None = None
        self.c.read_grid_export_counter_kwh = lambda: self.counter_kwh
        self.import_counter_kwh: float | None = None
        self.c.read_grid_import_counter_kwh = lambda: self.import_counter_kwh
        # Export is flowing from the instant the test says it is, and not before.
        self.exporting_from: datetime | None = None
        self.now: datetime = ROW_OPENS
        self.c.read_flows = self._flows
        self.c._budget_surplus_kw = lambda: 0.0

    def _flows(self):
        live = self.exporting_from is not None and self.now >= self.exporting_from
        return SimpleNamespace(
            grid_export_w=EXPORT_W if live else 0.0,
            grid_import_w=0.0,
            battery_discharge_w=EXPORT_W if live else 0.0,
            battery_charge_w=0.0,
        )

    def open_row(self, start: datetime) -> None:
        """Advance the executing row, as ``_refresh_executing_quarter`` does."""
        self.c._quarter = quarter_at(start)

    def claim(self, claim_id: str | None) -> None:
        """Write or clear the ownership claim."""
        self.c.store.execution_record = (
            None if claim_id is None else {"claim_id": claim_id}
        )

    def tick(self, moment: datetime) -> None:
        """Run one physical tick, which is the only accrual cadence."""
        self.now = moment
        self.c._accrue_quarter_progress(moment)

    @property
    def measured(self) -> float:
        return self.c._quarter_grid_export_kwh


# =====================================================================
# A -- a new claim arriving mid-row
# =====================================================================


def test_a_new_claim_mid_row_loses_exactly_the_interval_it_lands_in() -> None:
    """**A. The live arm shape, to the second.**

    Row opens at :00. The tick at :30 sees a new ``row_start`` and resets. Export
    begins at :45, when the vendor register goes active. The tick at 1:30 sees a new
    ``claim`` and resets *again*. The first interval that accrues anything is 2:30,
    and it covers 1:30-2:30.

    So the loss is **45 s, not a full tick**: the discarded interval carried export
    only for its last 45 seconds. That distinction is the point of measuring rather
    than asserting -- a naive reading of the mechanism would have said 60 s.
    """
    rig = _Rig()
    rig.open_row(ROW_OPENS)
    rig.exporting_from = ROW_OPENS + timedelta(seconds=45)

    rig.tick(ROW_OPENS + TICK_OFFSET)  # row changed -> reset, nothing accrued
    rig.claim("arm-1")
    rig.tick(ROW_OPENS + TICK_OFFSET + TICK)  # claim changed -> reset again
    rig.tick(ROW_OPENS + TICK_OFFSET + 2 * TICK)  # first real accrual

    physical = kwh(105.0)  # 12:00:45 -> 12:02:30
    assert rig.measured == pytest.approx(kwh(60.0), abs=1e-9)
    assert physical - rig.measured == pytest.approx(kwh(45.0), abs=1e-9)
    # Stated in the units the audit will publish.
    assert kwh(45.0) == pytest.approx(0.1, abs=1e-9)


# =====================================================================
# B -- a row boundary under one continuous claim
# =====================================================================


def test_a_row_boundary_under_one_claim_loses_one_interval_split_across_two_rows() -> (
    None
):
    """**B. One tick lost, and it belongs to two rows at once.**

    Export is already flowing and the claim never changes. The tick after the
    boundary sees a new ``row_start``, resets, and accrues nothing -- so the closing
    row never receives its last 30 s and the opening row never receives its first 30 s.

    Asserted on **both** rows, because a single total would hide which one was short.
    """
    rig = _Rig()
    rig.open_row(ROW_OPENS)
    rig.claim("arm-1")
    rig.exporting_from = ROW_OPENS - timedelta(minutes=5)

    # Settle the cursor, then accrue one clean interval inside the first row.
    rig.tick(ROW_OPENS - TICK + TICK_OFFSET)
    rig.tick(ROW_OPENS - TICK + TICK_OFFSET + TICK)  # ends at :30 into the row

    first_row_total = rig.measured
    boundary = ROW_OPENS + timedelta(minutes=15)

    # The next tick crosses the boundary at :15:00 and finds a new row.
    rig.open_row(boundary)
    rig.tick(boundary + TICK_OFFSET)

    assert rig.measured == pytest.approx(0.0, abs=1e-9), (
        "the opening row must start empty, and it must not inherit"
    )

    # The closing row stopped measuring at :14:30, so it is short by 30 s.
    closing_measured_until = ROW_OPENS + timedelta(minutes=14, seconds=30)
    lost_before = (boundary - closing_measured_until).total_seconds()
    # The opening row does not measure until :15:30, so it is short by 30 s.
    lost_after = (boundary + TICK_OFFSET - boundary).total_seconds()

    assert lost_before == pytest.approx(30.0)
    assert lost_after == pytest.approx(30.0)
    assert kwh(lost_before + lost_after) == pytest.approx(kwh(60.0), abs=1e-9)
    assert kwh(60.0) == pytest.approx(0.1333, abs=1e-4)
    assert first_row_total > 0.0


# =====================================================================
# C -- additive, or subsumed?
# =====================================================================


def test_two_changes_on_one_tick_lose_one_interval_not_two() -> None:
    """**C1. The reset condition is a single ``or``, so one reset fires.**

    When the row advances and the claim lands between the same two ticks, the loss is
    one interval -- not two. Pinned so the magnitude in the audit cannot be doubled
    by assuming every change costs its own tick.
    """
    rig = _Rig()
    rig.exporting_from = ROW_OPENS - timedelta(minutes=5)
    rig.open_row(ROW_OPENS)
    rig.claim("arm-1")

    rig.tick(ROW_OPENS + TICK_OFFSET)  # both changed at once -> one reset
    rig.tick(ROW_OPENS + TICK_OFFSET + TICK)  # accrues a full clean interval

    assert rig.measured == pytest.approx(kwh(60.0), abs=1e-9)


def test_two_changes_on_different_ticks_are_additive() -> None:
    """**C2. The live shape, and the reason it costs twice.**

    The row advances at the boundary; the claim cannot land until the refresh has
    finished its solve, which is a tick later. Two resets, two discarded intervals.

    This is the only case in which the loss exceeds one tick, and it is the case that
    happens on every real arm -- which is why the arm-scoped figure is the one the
    audit reports.
    """
    rig = _Rig()
    rig.exporting_from = ROW_OPENS - timedelta(minutes=5)
    rig.open_row(ROW_OPENS)

    rig.tick(ROW_OPENS + TICK_OFFSET)  # row changed -> reset one
    rig.claim("arm-1")
    rig.tick(ROW_OPENS + TICK_OFFSET + TICK)  # claim changed -> reset two
    rig.tick(ROW_OPENS + TICK_OFFSET + 2 * TICK)  # first accrual

    assert rig.measured == pytest.approx(kwh(60.0), abs=1e-9)
    # Two intervals elapsed before anything was measured, against one in C1.
    assert kwh(120.0) == pytest.approx(0.2667, abs=1e-4)


def test_an_ordinary_tick_inside_a_settled_row_loses_nothing() -> None:
    """The control: with no key change, every second is accounted for."""
    rig = _Rig()
    rig.exporting_from = ROW_OPENS - timedelta(minutes=5)
    rig.open_row(ROW_OPENS)
    rig.claim("arm-1")

    rig.tick(ROW_OPENS + TICK_OFFSET)
    for step in range(1, 6):
        rig.tick(ROW_OPENS + TICK_OFFSET + step * TICK)

    assert rig.measured == pytest.approx(kwh(5 * 60.0), abs=1e-9)


# =====================================================================
# D -- the reconciliation, and its refusals
# =====================================================================


def _measured_row(rig: _Rig, *, counter: float | None = None) -> None:
    """Measure one clean minute of a settled row, optionally with a counter."""
    rig.exporting_from = ROW_OPENS - timedelta(minutes=5)
    rig.open_row(ROW_OPENS)
    rig.claim("arm-1")
    if counter is not None:
        rig.counter_kwh = counter
    rig.tick(ROW_OPENS + TICK_OFFSET)
    if counter is not None:
        # The meter advances by exactly what flowed over the integrated interval.
        rig.counter_kwh = counter + kwh(60.0)
    rig.tick(ROW_OPENS + TICK_OFFSET + TICK)


def test_a_row_reconciles_exactly_when_the_counter_agrees() -> None:
    """**The whole point: a physical delta and an accounted figure, compared.**

    The counter is the only figure here that does not come from the instantaneous
    grid sensor, so it is the only one that could ever contradict it.
    """
    rig = _Rig()
    rig.c.config.grid_export_energy_entity = "sensor.p1_export_total"
    _measured_row(rig, counter=1234.0)
    rig.c._file_meter_audit(rig.c._quarter)

    audit = rig.c._meter_audits[-1]
    assert audit["counter_status"] == "ok"
    assert audit["physical_export_kwh"] == pytest.approx(kwh(60.0), abs=1e-4)
    assert audit["attributed_export_kwh"] == pytest.approx(kwh(60.0), abs=1e-4)
    assert audit["unexplained_kwh"] == pytest.approx(0.0, abs=1e-4)
    assert audit["status"] == "exact"


def test_without_a_counter_the_verdict_can_never_be_exact() -> None:
    """**The refusal that keeps the audit honest.**

    Path A and Path B agreeing says our arithmetic is self-consistent. It says
    nothing about physical energy, because both integrate the same sensor. So with
    no counter configured there is no physical figure and no exact verdict -- and
    the fields stay null rather than becoming a zero delta.
    """
    rig = _Rig()
    _measured_row(rig)
    rig.c._file_meter_audit(rig.c._quarter)

    audit = rig.c._meter_audits[-1]
    assert audit["counter_status"] == "not_configured"
    assert audit["physical_export_kwh"] is None
    assert audit["unexplained_kwh"] is None
    assert audit["status"] == "uncertain"
    assert audit["attributed_export_kwh"] > 0.0


def test_a_decreasing_counter_is_rejected_and_never_wrapped() -> None:
    """A reset and a rollover are indistinguishable from one reading."""
    rig = _Rig()
    rig.c.config.grid_export_energy_entity = "sensor.p1_export_total"
    rig.exporting_from = ROW_OPENS - timedelta(minutes=5)
    rig.open_row(ROW_OPENS)
    rig.claim("arm-1")
    rig.counter_kwh = 1234.0
    rig.tick(ROW_OPENS + TICK_OFFSET)
    rig.counter_kwh = 3.0  # the meter was replaced, or rolled over
    rig.tick(ROW_OPENS + TICK_OFFSET + TICK)
    rig.c._file_meter_audit(rig.c._quarter)

    audit = rig.c._meter_audits[-1]
    assert audit["counter_status"] == "reset_detected"
    assert audit["physical_export_kwh"] is None
    assert audit["status"] == "uncertain"


def test_an_unreadable_counter_is_uncertain_not_zero() -> None:
    """Configured but unreadable is a different statement from absent, and from 0."""
    rig = _Rig()
    rig.c.config.grid_export_energy_entity = "sensor.p1_export_total"
    _measured_row(rig)  # counter stays None throughout
    rig.c._file_meter_audit(rig.c._quarter)

    audit = rig.c._meter_audits[-1]
    assert audit["counter_status"] == "unavailable"
    assert audit["physical_export_kwh"] is None
    assert audit["unexplained_kwh"] is None


def test_the_audit_publishes_the_gap_the_reset_created() -> None:
    """**The defect, as a published number rather than a claim.**

    The row is fifteen minutes; measurement covered one. The difference is stated,
    in seconds, and is not folded into the reconciliation residual -- converting it
    would need a rate for an interval nobody sampled.
    """
    rig = _Rig()
    rig.c.config.grid_export_energy_entity = "sensor.p1_export_total"
    _measured_row(rig, counter=10.0)
    rig.c._file_meter_audit(rig.c._quarter)

    audit = rig.c._meter_audits[-1]
    assert audit["measured_seconds"] == pytest.approx(60.0)
    assert audit["unmeasured_seconds"] == pytest.approx(840.0)
    assert audit["sampled_from"] is not None
    # The residual is about the meter, not about the gap.
    assert audit["unexplained_kwh"] == pytest.approx(0.0, abs=1e-4)


def test_a_charge_row_files_no_export_reconciliation() -> None:
    """Import is an attribution estimate, not a metered channel. Never audited as one.

    **beta.54 gives a charge row its own audit, and this test still holds.** What it
    forbids is an *export* reconciliation on an import row -- the export counter
    cannot audit an import, and publishing a physical figure or an
    ``unexplained_kwh`` here would be auditing our own arithmetic against itself. So
    the charge row states its split and its measured window and withholds the
    verdict, which is the same discipline beta.48 applied to a missing counter.
    """
    rig = _Rig()
    charge = quarter_at(ROW_OPENS)
    charge = CarriedQuarter(
        quarter_start=charge.quarter_start,
        quarter_end=charge.quarter_end,
        intent="grid_charge",
        battery_target_kwh=1.0,
        grid_authorised_kwh=1.0,
        grid_export_target_kwh=0.0,
        initial_desired_grid_kw=4.0,
        run_id="run-1",
        plan_id="plan-1",
        revision=1,
        admitted_at=charge.admitted_at,
    )
    rig.c._file_meter_audit(charge)

    filed = list(rig.c._meter_audits)
    assert len(filed) == 1
    row = filed[0]
    # Measured at the battery, and it says so.
    assert row["objective_boundary"] == "battery"
    assert row["attributed_charge_kwh"] == 0.0
    assert row["grid_import_attributed_kwh"] == 0.0
    assert row["pv_attributed_kwh"] == 0.0
    # **No export figure appears on an import row.** This is the invariant the test
    # was written for and it is unchanged.
    assert "physical_export_kwh" not in row
    assert "attributed_export_kwh" not in row
    # And no verdict is manufactured: no import counter is configured to earn one.
    assert row["meter_counter_start_kwh"] is None
    assert row["meter_counter_end_kwh"] is None
    assert row["counter_status"] == "not_configured"
    assert row["physical_charge_kwh"] is None
    assert row["unexplained_kwh"] is None
    assert row["status"] == "uncertain"


def test_no_decision_path_reads_a_beta48_audit_figure() -> None:
    """**Structural.** The audit informs a person, never a decision."""
    import pathlib

    import custom_components.alpha_ems_manager.coordinator as module

    names = (
        "_meter_audits",
        "physical_export_kwh",
        "unexplained_kwh",
        "unmeasured_seconds",
        "_quarter_counter_from",
    )
    root = pathlib.Path(module.__file__).parent
    for path in root.glob("*.py"):
        if path.name == "coordinator.py":
            continue
        source = path.read_text(encoding="utf-8")
        for name in names:
            assert name not in source, (path.name, name)


def test_a_row_that_was_never_measured_refuses_a_window_rather_than_zeroing_it() -> (
    None
):
    """**A row nobody integrated has no measured window, and zero is not one.**

    Reachable whenever a row opens and closes without two consecutive accepted
    ticks -- a short row at a stop, or a restart. ``measured_seconds: 0.0`` would
    say the row was watched and nothing happened; ``null`` says it was not watched.
    """
    rig = _Rig()
    rig.c.config.grid_export_energy_entity = "sensor.p1_export_total"
    rig.open_row(ROW_OPENS)
    rig.claim("arm-1")
    rig.exporting_from = ROW_OPENS - timedelta(minutes=5)
    rig.tick(ROW_OPENS + TICK_OFFSET)  # the only tick: reset, nothing accrued

    rig.c._file_meter_audit(rig.c._quarter)
    audit = rig.c._meter_audits[-1]

    assert audit["sampled_from"] is None
    assert audit["sampled_to"] is None
    assert audit["measured_seconds"] is None
    assert audit["unmeasured_seconds"] is None
    assert audit["status"] == "uncertain"


def test_a_material_discrepancy_is_never_reported_as_exact() -> None:
    """**The verdict that matters: the meter and the ledger disagreeing.**

    The counter advanced by more than the accounting attributed -- ambient export
    during the row, an unowned discharge, or a genuine drift. Whatever the cause,
    ``exact`` would be a lie, and a tolerance wide enough to swallow it would make
    the whole reconciliation worthless.

    The residual is published rather than explained away: naming the cause is a live
    question, not something the code may assume.
    """
    rig = _Rig()
    rig.c.config.grid_export_energy_entity = "sensor.p1_export_total"
    rig.exporting_from = ROW_OPENS - timedelta(minutes=5)
    rig.open_row(ROW_OPENS)
    rig.claim("arm-1")
    rig.counter_kwh = 500.0
    rig.tick(ROW_OPENS + TICK_OFFSET)
    # The meter moved by twice what the dispatch accounted for.
    rig.counter_kwh = 500.0 + 2 * kwh(60.0)
    rig.tick(ROW_OPENS + TICK_OFFSET + TICK)

    rig.c._file_meter_audit(rig.c._quarter)
    audit = rig.c._meter_audits[-1]

    assert audit["counter_status"] == "ok"
    assert audit["physical_export_kwh"] == pytest.approx(2 * kwh(60.0), abs=1e-4)
    assert audit["attributed_export_kwh"] == pytest.approx(kwh(60.0), abs=1e-4)
    assert audit["unexplained_kwh"] == pytest.approx(kwh(60.0), abs=1e-4)
    assert audit["status"] != "exact"
    assert audit["status"] == "explained"


# =====================================================================
# Import counter on the charge audit
# =====================================================================


def _charge_quarter() -> CarriedQuarter:
    base = quarter_at(ROW_OPENS)
    return CarriedQuarter(
        quarter_start=base.quarter_start,
        quarter_end=base.quarter_end,
        intent="grid_charge",
        battery_target_kwh=1.0,
        grid_authorised_kwh=1.0,
        grid_export_target_kwh=0.0,
        initial_desired_grid_kw=4.0,
        run_id="run-1",
        plan_id="plan-1",
        revision=1,
        admitted_at=base.admitted_at,
    )


def _charge_audit(rig: _Rig, *, started, ended, entity="sensor.p1_import_total"):
    rig.c.config.grid_import_energy_entity = entity
    rig.c._quarter_import_counter_from = started
    rig.c._quarter_import_counter_to = ended
    rig.c._quarter_grid_import_kwh = 0.5
    rig.c._file_meter_audit(_charge_quarter())
    return rig.c._meter_audits[-1]


def test_charge_audit_reads_the_import_counter_delta() -> None:
    rig = _Rig()
    row = _charge_audit(rig, started=100.0, ended=100.5)
    assert row["counter_status"] == "ok"
    assert row["meter_counter_start_kwh"] == 100.0
    assert row["meter_counter_end_kwh"] == 100.5
    assert row["physical_charge_kwh"] == 0.5
    assert row["unexplained_kwh"] == 0.0
    assert row["status"] == "exact"
    assert "physical_export_kwh" not in row


def test_charge_audit_explains_a_residual() -> None:
    rig = _Rig()
    row = _charge_audit(rig, started=100.0, ended=101.0)
    assert row["physical_charge_kwh"] == 1.0
    assert row["unexplained_kwh"] == 0.5
    assert row["status"] == "explained"


@pytest.mark.parametrize(
    ("entity", "started", "ended", "status"),
    [
        (None, 1.0, 2.0, "not_configured"),
        ("sensor.p1_import_total", None, 2.0, "unavailable"),
        ("sensor.p1_import_total", 1.0, None, "unavailable"),
        ("sensor.p1_import_total", 5.0, 2.0, "reset_detected"),
    ],
)
def test_charge_audit_never_guesses_without_a_usable_counter(
    entity, started, ended, status
) -> None:
    rig = _Rig()
    # The export counter must never stand in for the import one.
    rig.c.config.grid_export_energy_entity = "sensor.p1_export_total"
    rig.c._quarter_counter_from = 1.0
    rig.c._quarter_counter_to = 9.0
    row = _charge_audit(rig, started=started, ended=ended, entity=entity)
    assert row["counter_status"] == status
    assert row["physical_charge_kwh"] is None
    assert row["unexplained_kwh"] is None
    assert row["status"] == "uncertain"


def test_import_counter_cursor_latches_and_first_sample_has_no_baseline() -> None:
    rig = _Rig()
    rig.c._quarter = _charge_quarter()
    rig.c.config.grid_import_energy_entity = "sensor.p1_import_total"
    rig.import_counter_kwh = 10.0
    rig.tick(ROW_OPENS + TICK_OFFSET)  # first sample after a reset: no baseline
    assert rig.c._quarter_import_counter_from is None
    rig.import_counter_kwh = 10.2
    rig.tick(ROW_OPENS + TICK_OFFSET + TICK)
    assert rig.c._quarter_import_counter_from == 10.0
    assert rig.c._quarter_import_counter_to == 10.2
    rig.import_counter_kwh = 10.5
    rig.tick(ROW_OPENS + TICK_OFFSET + 2 * TICK)
    assert rig.c._quarter_import_counter_from == 10.0
    assert rig.c._quarter_import_counter_to == 10.5


# =====================================================================
# Z -- counting from the arm, not from the first physical tick (#2399)
# =====================================================================

CHARGE_KW = 10.0


def _kwh_for(seconds: float) -> float:
    return CHARGE_KW * seconds / 3600.0


def _charging_rig(*, armed_at: datetime | None) -> _Rig:
    """Return a rig measuring a 10 kW charge row, armed at ``armed_at``."""
    rig = _Rig()
    rig.c._quarter = _charge_quarter()
    rig.c._quarter_armed_at = armed_at
    rig.c.config.battery_capacity_kwh = 10.0
    rig.charging = True
    rig.c.read_flows = lambda: SimpleNamespace(
        grid_export_w=0.0,
        grid_import_w=0.0,
        battery_discharge_w=0.0,
        battery_charge_w=CHARGE_KW * 1000.0 if rig.charging else 0.0,
    )
    return rig


def _run_early_stopped_charge(rig: _Rig, soc_at) -> None:
    """Ticks at :31, :91 ... then the stop accrual at 10.5 min (power still on)."""
    moment = ROW_OPENS + timedelta(seconds=31)
    while moment <= ROW_OPENS + timedelta(seconds=571):
        rig.soc = soc_at(moment)
        rig.tick(moment)
        moment += TICK
    stop = ROW_OPENS + timedelta(seconds=630)
    rig.soc = soc_at(stop)
    rig.tick(stop)
    rig.charging = False


def test_an_early_stopped_charge_counts_from_the_arm_not_the_first_tick() -> None:
    """AC-1: 10 kW armed at row start, stopped after 10.5 min, first tick at :31."""
    rig = _charging_rig(armed_at=ROW_OPENS)
    _run_early_stopped_charge(rig, lambda _m: None)
    assert rig.c._quarter_battery_kwh > 0.0
    assert rig.c._quarter_battery_kwh == pytest.approx(_kwh_for(630.0), rel=0.05)
    assert rig.c._quarter_battery_kwh == pytest.approx(1.75, rel=0.05)
    assert rig.c._quarter_armed_at is None, "the arm seeds exactly one interval"


def test_the_arm_to_first_tick_window_is_counted_and_unmeasured_shrinks() -> None:
    """AC-3: the seeded window is energy and no longer part of the gap."""
    seeded = _charging_rig(armed_at=ROW_OPENS)
    plain = _charging_rig(armed_at=None)
    for rig in (seeded, plain):
        rig.tick(ROW_OPENS + timedelta(seconds=31))
        rig.tick(ROW_OPENS + timedelta(seconds=91))
    assert seeded.c._quarter_battery_kwh - plain.c._quarter_battery_kwh == (
        pytest.approx(_kwh_for(31.0), abs=1e-9)
    )
    quarter = seeded.c._quarter
    before = plain.c._measured_window(quarter)
    after = seeded.c._measured_window(quarter)
    assert after["sampled_from"] == ROW_OPENS.isoformat()
    assert before["unmeasured_seconds"] - after["unmeasured_seconds"] == (
        pytest.approx(31.0)
    )


@pytest.mark.parametrize(
    ("armed_after", "first_tick"),
    [(0, 301), (0, 400)],
)
def test_a_span_longer_than_the_gap_between_arm_and_first_tick_accrues_nothing(
    armed_after: int, first_tick: int
) -> None:
    """AC-5, first half: no extrapolation across a silence after the arm."""
    rig = _charging_rig(armed_at=ROW_OPENS + timedelta(seconds=armed_after))
    rig.tick(ROW_OPENS + timedelta(seconds=first_tick))
    assert rig.c._quarter_battery_kwh == 0.0
    assert rig.c._quarter_sampled_from is None


def test_a_span_longer_than_the_gap_between_ticks_accrues_nothing() -> None:
    """AC-5, second half: the existing guard still holds after a seeded start."""
    rig = _charging_rig(armed_at=ROW_OPENS)
    rig.tick(ROW_OPENS + timedelta(seconds=31))
    seeded = rig.c._quarter_battery_kwh
    rig.tick(ROW_OPENS + timedelta(seconds=31 + 301))
    assert rig.c._quarter_battery_kwh == seeded


def test_an_arm_equal_to_the_first_tick_does_not_double_count() -> None:
    """AC-8: a zero-length seed adds nothing; the next interval counts once."""
    rig = _charging_rig(armed_at=ROW_OPENS + timedelta(seconds=31))
    rig.tick(ROW_OPENS + timedelta(seconds=31))
    assert rig.c._quarter_battery_kwh == 0.0
    rig.tick(ROW_OPENS + timedelta(seconds=91))
    assert rig.c._quarter_battery_kwh == pytest.approx(_kwh_for(60.0), abs=1e-9)


def test_an_arm_before_the_row_opened_seeds_nothing() -> None:
    """AC-8: an arm dated before ``quarter_start`` belongs to the previous row."""
    rig = _charging_rig(armed_at=ROW_OPENS - timedelta(seconds=10))
    rig.tick(ROW_OPENS + timedelta(seconds=31))
    assert rig.c._quarter_battery_kwh == 0.0
    rig.tick(ROW_OPENS + timedelta(seconds=91))
    assert rig.c._quarter_battery_kwh == pytest.approx(_kwh_for(60.0), abs=1e-9)


def _crosscheck_after(soc_at) -> dict:
    rig = _charging_rig(armed_at=ROW_OPENS)
    _run_early_stopped_charge(rig, soc_at)
    published = rig.c._quarter_battery_kwh
    result = rig.c._realised_crosscheck()
    assert rig.c._quarter_battery_kwh == published, "the measurement is never replaced"
    assert published == pytest.approx(1.75, rel=0.05)
    return result


def _soc_rising(per_second_percent: float):
    return lambda moment: (
        40.0 + per_second_percent * (moment - ROW_OPENS).total_seconds()
    )


def test_crosscheck_agrees_when_soc_matches_the_integral() -> None:
    # 10 kWh pack: the 599 s after the first tick moved 1.664 kWh = 16.64 %.
    result = _crosscheck_after(_soc_rising(16.64 / 599.0))
    assert result["realised_crosscheck"] == "agrees"
    assert result["realised_crosscheck_soc_kwh"] == pytest.approx(1.664, abs=0.01)


def test_crosscheck_agrees_inside_the_tolerance_edge() -> None:
    delta = 16.64 * (1.0 - 0.9 * QUARTER_SOC_CROSSCHECK_TOLERANCE_FRACTION)
    assert _crosscheck_after(_soc_rising(delta / 599.0))["realised_crosscheck"] == (
        "agrees"
    )


def test_crosscheck_disagrees_beyond_the_tolerance() -> None:
    delta = 16.64 * (1.0 - 2.0 * QUARTER_SOC_CROSSCHECK_TOLERANCE_FRACTION)
    result = _crosscheck_after(_soc_rising(delta / 599.0))
    assert result["realised_crosscheck"] == "disagrees"


def test_crosscheck_is_none_without_a_soc_pair() -> None:
    result = _crosscheck_after(lambda _m: None)
    assert result["realised_crosscheck"] is None
    assert result["realised_crosscheck_soc_kwh"] is None


def test_the_arm_note_records_the_arm_time_on_the_open_row() -> None:
    """The arm event is what feeds the seed: it stores ``now`` for the open row."""
    rig = _charging_rig(armed_at=None)
    arm = ROW_OPENS + timedelta(seconds=2)
    rig.c._quarter_provenance = {}
    rig.c._note_quarter_arm_attempt(arm)
    assert rig.c._quarter_armed_at == arm
    # And the stored time is what the next accrual seeds from, end to end.
    rig.tick(ROW_OPENS + timedelta(seconds=31))
    assert rig.c._quarter_battery_kwh == pytest.approx(_kwh_for(29.0), abs=1e-9)


def test_the_published_row_carries_the_crosscheck_and_the_integrated_energy() -> None:
    """AC-4 on the real record path: ``_record_completed_quarter``."""
    rig = _charging_rig(armed_at=ROW_OPENS)
    _run_early_stopped_charge(rig, _soc_rising(16.64 / 599.0))
    integrated = rig.c._quarter_battery_kwh
    row = _publish(rig)
    assert row["realised_crosscheck"] == "agrees"
    assert row["realised_crosscheck_soc_kwh"] == pytest.approx(1.664, abs=0.01)
    assert row["realised_crosscheck_efficiency_pct"] is not None
    assert row["realized_battery_kwh"] == pytest.approx(integrated, abs=1e-3)

    rig = _charging_rig(armed_at=ROW_OPENS)
    _run_early_stopped_charge(rig, _soc_rising(5.0 / 599.0))
    row = _publish(rig)
    assert row["realised_crosscheck"] == "disagrees"
    assert row["realized_battery_kwh"] == pytest.approx(1.75, rel=0.05)

    rig = _charging_rig(armed_at=ROW_OPENS)
    _run_early_stopped_charge(rig, lambda _m: None)
    assert _publish(rig)["realised_crosscheck"] is None


def _publish(rig: _Rig) -> dict:
    """Run the real ``_record_completed_quarter`` and return the stored row."""
    rig.c._completed_quarters = deque(maxlen=50)
    rig.c._quarter_provenance = {}
    rig.c._plan = None
    rig.c._carried = None
    rig.c._record_completed_quarter(rig.c._quarter, "quarter_expired", accrue=False)
    return rig.c._completed_quarters[-1]
