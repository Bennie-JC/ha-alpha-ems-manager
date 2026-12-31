"""The runner records the per-quarter battery flow allocation (record only)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, timedelta
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    BatteryFlowMeter,
)
from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
    SECTION_BATTERY_ALLOCATION,
)
from custom_components.alpha_ems_manager.ems_purchase_value_store import (
    PurchaseValueStore,
)

from ..test_ems_shadow_runner import NOW, _coordinator, _view
from .test_plan_execution_runner_wiring import _flows, _planned, _real_step_solver

SLOT = ems_runner._quarter_floor(NOW)


class FakeEvidence:
    """In-memory stand-in with the two methods the record path uses."""

    def __init__(self, fail: bool = False) -> None:
        self.days: dict[str, dict] = {}
        self.calls: list[tuple[str, str, dict]] = []
        self.fail = fail

    def get_day(self, day):
        rec = self.days.get(day)
        return None if rec is None else dict(rec)

    def merge_section(self, day, section, payload):
        if self.fail:
            raise RuntimeError("boom")
        self.calls.append((day, section, payload))
        self.days.setdefault(day, {})[section] = payload
        return True


def _purchase_store() -> PurchaseValueStore:
    store = PurchaseValueStore(MagicMock(), "test-entry")
    store._mark_dirty = lambda: None  # no storage in this test
    return store


def _run(evidence, store=None, discharge_w=8000.0, export_w=0.0, meter_open=True):
    """Feed one planned quarter through ``feed_net_return`` and close it."""
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    meter = BatteryFlowMeter(SLOT.tzinfo)
    coord.battery_flow_meter = meter
    coord.read_soc_percent = lambda: 50.0
    flows = replace(_flows(), grid_export_w=export_w)
    coord.read_flows = lambda: flows
    coord.purchase_value_store = store if store is not None else _purchase_store()
    coord.evidence_store = evidence
    runner._pv_first_quarter = SLOT  # the run started with this quarter
    if not meter_open:
        runner._pv_first_quarter = SLOT - timedelta(hours=1)
    for minute in range(16):
        moment = SLOT + timedelta(minutes=minute)
        meter.add_sample(moment, -discharge_w)
        runner.feed_net_return(coord, moment, _view())
    return coord, runner


def _entries(evidence):
    day = SLOT.astimezone(_view().tz).date().isoformat()
    section = evidence.days.get(day, {}).get(SECTION_BATTERY_ALLOCATION) or {}
    return day, section.get("quarters", {})


def test_fed_quarter_writes_one_entry_under_its_local_day() -> None:  # AC-1
    ev = FakeEvidence()
    _run(ev, export_w=2000.0)
    day, quarters = _entries(ev)
    key = SLOT.astimezone(_view().tz).strftime("%H:%M")
    assert list(quarters) == [key]
    rec = quarters[key]
    assert rec["schema"] == "battery_flow_allocation_v1"
    assert rec["label"] == "estimated"
    assert rec["quarter_start"] == SLOT.astimezone(UTC).isoformat()
    assert rec["discharge_dc_kwh"] == pytest.approx(2.0)
    assert rec["export_kwh"] is not None and rec["export_kwh"] > 0
    assert rec["battery_to_grid_kwh"] == pytest.approx(rec["export_kwh"])
    assert rec["battery_to_house_kwh"] == pytest.approx(2.0 - rec["export_kwh"])
    assert len(ev.calls) == 1 and ev.calls[0][0] == day


def test_discharge_split_uses_the_state_before_feed_quarter() -> None:  # AC-1
    store = _purchase_store()
    store.feed_quarter(
        (SLOT - timedelta(minutes=15)).astimezone(UTC).isoformat(),
        3.0,
        0.0,
        0.30,
        0.10,
        1.0,
        5.0,
    )
    seen = []
    orig = store.feed_quarter

    def spy(*args):
        seen.append(store.buckets)
        return orig(*args)

    store.feed_quarter = spy
    ev = FakeEvidence()
    _run(ev, store=store)
    _, quarters = _entries(ev)
    rec = next(iter(quarters.values()))
    # 3 kWh grid stock before the quarter: the 2 kWh discharge is all grid
    assert rec["discharge_from_grid_kwh"] == pytest.approx(2.0)
    assert rec["discharge_from_pv_kwh"] == pytest.approx(0.0)
    assert seen and seen[0].grid.kwh_dc == pytest.approx(3.0)


def test_unknown_flow_quarter_writes_none_figures_with_reason() -> None:  # AC-2
    ev = FakeEvidence()
    coord, runner = _run(ev, meter_open=False)
    # an unmetered quarter at/after the first run quarter
    q = SLOT + timedelta(minutes=30)
    runner._pv_first_quarter = SLOT
    store = coord.purchase_value_store
    ev.days.clear()
    runner._record_battery_allocation(
        coord, q, _view().tz, store.buckets, None, None, None
    )
    _, quarters = _entries(ev)
    rec = quarters[q.astimezone(_view().tz).strftime("%H:%M")]
    assert rec["reason"] == "unknown_flow"
    for name in (
        "charge_dc_kwh",
        "grid_charge_kwh",
        "pv_charge_kwh",
        "discharge_dc_kwh",
        "discharge_from_grid_kwh",
        "discharge_from_pv_kwh",
        "battery_to_grid_kwh",
        "battery_to_house_kwh",
        "export_kwh",
    ):
        assert rec[name] is None, name


def test_mark_unknown_branch_calls_the_record_path() -> None:  # AC-2
    ev = FakeEvidence()
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    coord.battery_flow_meter = BatteryFlowMeter(SLOT.tzinfo)  # never sampled
    coord.read_flows = _flows
    coord.read_soc_percent = lambda: 50.0
    coord.purchase_value_store = _purchase_store()
    coord.evidence_store = ev
    runner._pv_first_quarter = SLOT - timedelta(hours=1)
    runner.feed_net_return(coord, SLOT + timedelta(minutes=16), _view())
    _, quarters = _entries(ev)
    assert quarters, "mark_unknown quarter must be recorded"
    assert all(r["reason"] == "unknown_flow" for r in quarters.values())
    assert coord.purchase_value_store.state.unknown_reason == "unknown_flow"


def test_failed_verify_soc_writes_no_entry() -> None:  # AC-3
    ev = FakeEvidence()
    store = _purchase_store()
    store.verify_soc = lambda soc, cap: False
    _run(ev, store=store)
    # since the skipped-quarter recording: reason-only records, never booked ones
    _, quarters = _entries(ev)
    assert quarters
    assert all(r["discharge_dc_kwh"] is None for r in quarters.values())
    assert all("soc_unverified" in r["reason"] for r in quarters.values())


def test_quarter_already_fed_writes_no_second_entry() -> None:  # AC-3
    ev = FakeEvidence()
    store = _purchase_store()
    calls = []
    store.feed_quarter = lambda *args: calls.append(args) or False  # already fed
    _run(ev, store=store)
    assert calls, "feed_quarter must be reached"
    _, quarters = _entries(ev)
    assert quarters and all(r["reason"] == "not_fed" for r in quarters.values())
    assert all(r["discharge_dc_kwh"] is None for r in quarters.values())


def test_missing_evidence_store_is_skipped() -> None:  # AC-4
    coord, _ = _run(None)
    assert coord.purchase_value_store.last_quarter is not None


def test_record_failure_leaves_purchase_value_state_unchanged() -> None:  # AC-5
    ok_coord, _ = _run(FakeEvidence())
    bad_coord, _ = _run(FakeEvidence(fail=True))
    a, b = ok_coord.purchase_value_store, bad_coord.purchase_value_store
    assert a.last_quarter == b.last_quarter is not None
    assert a.buckets == b.buckets


def test_boundary_soc_samples_give_the_quarter_loss() -> None:  # AC-3
    ev = FakeEvidence()
    _run(ev)
    _, quarters = _entries(ev)
    rec = next(iter(quarters.values()))
    assert rec["soc_start_kwh"] is not None
    assert rec["soc_end_kwh"] == pytest.approx(rec["soc_start_kwh"])
    # constant SoC: loss = charge - discharge
    expected = (rec["charge_dc_kwh"] or 0.0) - rec["discharge_dc_kwh"]
    assert rec["loss_dc_kwh"] == pytest.approx(expected)


def test_sample_is_kept_per_quarter_and_late_samples_are_ignored() -> None:  # AC-3
    runner = _planned(_coordinator(_real_step_solver(0.1, 0.0, 0.0)))
    runner._sample_allocation_soc(SLOT + timedelta(seconds=30), 4.0)
    runner._sample_allocation_soc(SLOT + timedelta(minutes=1), 9.0)  # not the first
    assert runner._boundary_soc(SLOT) == 4.0
    nxt = SLOT + timedelta(minutes=15)
    runner._sample_allocation_soc(nxt + timedelta(minutes=5), 5.0)  # too late
    assert nxt not in runner._alloc_soc  # never a boundary sample
    runner._sample_allocation_soc(nxt + timedelta(minutes=30), None)
    assert runner._boundary_soc(nxt + timedelta(minutes=30)) is None


def test_catch_up_without_boundary_samples_records_none() -> None:  # AC-3
    ev = FakeEvidence()
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    meter = BatteryFlowMeter(SLOT.tzinfo)
    coord.battery_flow_meter = meter
    coord.read_soc_percent = lambda: 50.0
    coord.read_flows = lambda: _flows()
    coord.purchase_value_store = _purchase_store()
    coord.evidence_store = ev
    runner._pv_first_quarter = SLOT
    for minute in range(16):
        meter.add_sample(SLOT + timedelta(minutes=minute), -8000.0)
    # first call only after the quarter closed: no boundary sample for SLOT
    runner.feed_net_return(coord, SLOT + timedelta(minutes=15), _view())
    _, quarters = _entries(ev)
    rec = next(iter(quarters.values()))
    assert rec["soc_start_kwh"] is None and rec["loss_dc_kwh"] is None
    assert rec["soc_source"] is None
    assert "unknown_soc_start" in rec["reason"].split(",")
    assert "unknown_soc" not in rec["reason"].split(",")  # legacy code not written


def test_failing_verify_soc_does_not_drop_the_sample() -> None:  # AC-3
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    coord.battery_flow_meter = BatteryFlowMeter(SLOT.tzinfo)
    coord.read_soc_percent = lambda: 50.0
    coord.read_flows = lambda: _flows()
    store = _purchase_store()
    store.verify_soc = lambda *a, **k: False
    coord.purchase_value_store = store
    coord.evidence_store = FakeEvidence()
    runner.feed_net_return(coord, SLOT, _view())
    assert runner._boundary_soc(SLOT) is not None


def _late_runner(first_call_minute: int):
    """Quarter SLOT metered fully; refreshes only come in the given minutes."""
    ev = FakeEvidence()
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    meter = BatteryFlowMeter(SLOT.tzinfo)
    coord.battery_flow_meter = meter
    coord.read_soc_percent = lambda: 50.0
    coord.read_flows = lambda: _flows()
    coord.purchase_value_store = _purchase_store()
    coord.evidence_store = ev
    runner._pv_first_quarter = SLOT
    for minute in range(17):
        meter.add_sample(SLOT + timedelta(minutes=minute), -8000.0)
    return coord, runner, ev


def test_late_first_call_records_loss_with_nearest_source() -> None:  # AC-1
    # Refreshes at +3 min (after the 2 minute window), +14 and +16: the old
    # code kept no sample for SLOT and recorded unknown_soc / loss None.
    coord, runner, ev = _late_runner(3)
    for minute in (3, 14, 16):
        runner.feed_net_return(coord, SLOT + timedelta(minutes=minute), _view())
    assert runner._alloc_soc.get(SLOT) is None  # old boundary logic: no sample
    _, quarters = _entries(ev)
    rec = next(iter(quarters.values()))
    assert rec["loss_dc_kwh"] is not None
    assert rec["soc_source"] == "nearest"
    assert rec["reason"] is None or "unknown_soc" not in rec["reason"]


def test_nearest_bound_is_used_at_five_minutes_and_not_beyond() -> None:  # AC-4
    assert timedelta(minutes=5) == ems_runner._ALLOC_SOC_NEAREST_BOUND
    runner = _planned(_coordinator(_real_step_solver(0.1, 0.0, 0.0)))
    runner._sample_allocation_soc(SLOT + timedelta(minutes=5), 4.0)
    assert runner._boundary_soc_source(SLOT) == (4.0, "nearest")
    far = SLOT + timedelta(minutes=60)
    runner._sample_allocation_soc(far + timedelta(minutes=5, seconds=1), 4.0)
    assert runner._boundary_soc_source(far) == (None, None)
    # a sample before the boundary counts too, within the bound only
    runner._sample_allocation_soc(far - timedelta(minutes=5), 6.0)
    assert runner._boundary_soc_source(far) == (6.0, "nearest")
    runner._sample_allocation_soc(far - timedelta(minutes=5, seconds=1), 7.0)
    assert runner._boundary_soc_source(far - timedelta(minutes=0)) == (6.0, "nearest")


def test_boundary_sample_wins_over_a_nearer_later_one() -> None:  # AC-1
    runner = _planned(_coordinator(_real_step_solver(0.1, 0.0, 0.0)))
    runner._sample_allocation_soc(SLOT + timedelta(minutes=2), 4.0)
    runner._sample_allocation_soc(SLOT - timedelta(seconds=1), 9.0)
    assert runner._boundary_soc_source(SLOT) == (4.0, "boundary")


def test_quarter_history_gives_no_independent_sample() -> None:  # AC-2
    """The quarter_history SoC is not a separate source, so it is dropped.

    ``soc_start_pct``/``soc_end_pct`` of a quarter trace come from the
    coordinator's SoC read inside the same event driven refresh flow that
    feeds ``_sample_allocation_soc``: a refresh pattern that leaves the runner
    without a sample leaves the trace without one too. The code therefore has
    no ``quarter_history`` soc_source.
    """
    import inspect

    from custom_components.alpha_ems_manager.ems.insight import (
        battery_flow_allocation as alloc,
    )

    assert "quarter_history" not in inspect.getsource(alloc)
    runner_src = inspect.getsource(ems_runner)
    assert "quarter_history" not in inspect.getsource(
        ems_runner.ShadowRunner._boundary_soc_source
    )
    # the trace SoC is read through the same coordinator reader as the sample
    assert 'soc_start_pct=opened["soc"]' in runner_src
    assert "read_soc() if callable(read_soc)" in runner_src


def test_unknown_flow_with_cleared_reason_is_stored_as_reason_missing() -> None:
    """Writer guard through the real ``_record_battery_allocation`` path."""
    ev = FakeEvidence()
    coord, runner = _run(ev, meter_open=False)
    q = SLOT + timedelta(minutes=30)
    runner._pv_first_quarter = SLOT
    ev.days.clear()
    runner._record_battery_allocation(
        coord,
        q,
        _view().tz,
        coord.purchase_value_store.buckets,
        None,
        None,
        None,
        reason=None,
    )
    _, quarters = _entries(ev)
    rec = quarters[q.astimezone(_view().tz).strftime("%H:%M")]
    assert rec["reason"] == "reason_missing"
    assert rec["loss_dc_kwh"] is None


# --- Registration invariant on one synthetic day (P-2627) --------------------


def _quarter_key(quarter) -> str:
    return quarter.astimezone(_view().tz).strftime("%H:%M")


def _synthetic_day(ev, break_reason: bool = False):
    """Write six quarters of one synthetic day through the real writer paths.

    10:00 metered and fed, 10:15 unmetered (``unknown_flow``), 10:30 skipped
    with a metered charge (``charge_only``), 10:45 metered with an unknown
    grid share, 11:00 skipped without a meter (reason only), 11:15 metered
    charge-only again. ``break_reason`` adds a 11:30 quarter written with a
    cleared reason (what the P-2625 guard has to catch).
    """
    coord, runner = _run(ev, export_w=2000.0)
    tz = _view().tz
    meter = coord.battery_flow_meter
    pre = coord.purchase_value_store.buckets
    step = timedelta(minutes=15)
    for index in (2, 3, 5):  # meter quarters 10:30, 10:45 and 11:15
        for minute in range(16):
            meter.add_sample(SLOT + index * step + timedelta(minutes=minute), 3000.0)
    meter.add_sample(SLOT + 6 * step, 0.0)
    # 10:15 unmetered quarter: default reason ``unknown_flow``
    runner._record_battery_allocation(coord, SLOT + step, tz, pre, None, None, None)
    # 10:30 skipped quarter the meter still holds: charge only
    runner._record_skipped(
        coord, SLOT + 2 * step, SLOT + 2 * step, tz, "skipped", meter
    )
    # 10:45 metered quarter whose grid share is unknown
    runner._record_battery_allocation(
        coord,
        SLOT + 3 * step,
        tz,
        pre,
        meter.closed_quarter((SLOT + 3 * step).astimezone(UTC)),
        None,
        None,
    )
    # 11:00 skipped quarter without any meter data: reason only
    runner._record_skipped(coord, SLOT + 4 * step, SLOT + 4 * step, tz, "skipped", None)
    # 11:15 catch-up of a metered quarter
    runner._record_skipped(
        coord, SLOT + 5 * step, SLOT + 5 * step, tz, "catch_up", meter
    )
    if break_reason:
        runner._record_battery_allocation(
            coord, SLOT + 6 * step, tz, pre, None, None, None, reason=None
        )
    return coord


def _invariant_violations(quarters: dict) -> list[str]:
    """Quarters with neither a booking nor a usable reason code."""
    bad = []
    for key, rec in quarters.items():
        booked = rec.get("grid_charge_kwh") is not None or (
            rec.get("pv_charge_kwh") is not None
        )
        reason = rec.get("reason")
        has_reason = (
            isinstance(reason, str)
            and bool(reason.strip())
            and reason != "reason_missing"
        )
        if not (booked or has_reason):
            bad.append(key)
    return bad


def _register_block(ev, quarters):
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _battery_flow_register_block,
    )

    day, _ = _entries(ev)
    # raw battery charge reference per quarter: 10:30 is overbooked (0.5 < 0.75
    # booked) and the booked 11:15 quarter has no reference (unreferenced)
    refs = [1.5, 0.4, 0.5, 0.2, 0.3]
    keys = sorted(quarters)
    history = {
        key: {"raw_battery_charge_kwh": ref}
        for key, ref in zip(keys, refs, strict=False)
    }
    ev.days[day]["quarter_history"] = {"quarters": history}
    local = SLOT.astimezone(_view().tz)
    now = local.replace(hour=11, minute=37, second=0, microsecond=0)
    return _battery_flow_register_block(SimpleNamespace(evidence_store=ev), now)


def test_synthetic_day_every_quarter_has_a_booking_or_a_reason() -> None:  # AC-1
    ev = FakeEvidence()
    _synthetic_day(ev)
    _, quarters = _entries(ev)
    assert sorted(quarters) == ["10:00", "10:15", "10:30", "10:45", "11:00", "11:15"]
    assert _invariant_violations(quarters) == []
    assert quarters["10:00"]["grid_charge_kwh"] is not None
    assert quarters["10:15"]["reason"] == "unknown_flow"
    assert quarters["10:30"]["grid_charge_kwh"] is not None
    assert quarters["10:30"]["reason"].startswith("skipped")
    unknown_share = quarters["10:45"]
    assert unknown_share["charge_dc_kwh"] is not None
    assert unknown_share["grid_charge_kwh"] is None
    assert unknown_share["pv_charge_kwh"] is None
    assert "unknown_grid_share" in unknown_share["reason"].split(",")
    assert quarters["11:00"]["reason"] == "skipped"
    assert quarters["11:15"]["grid_charge_kwh"] is not None
    for rec in quarters.values():
        assert rec["reason"] != "reason_missing"


def test_synthetic_day_register_has_no_unspecified_or_missing_reasons() -> None:  # AC-2
    ev = FakeEvidence()
    _synthetic_day(ev)
    _, quarters = _entries(ev)
    block = _register_block(ev, quarters)
    assert block["quarters_expected"] == 6
    assert block["quarters_recorded"] == 3
    for name in ("unrecorded_reasons", "loss_unrecorded_reasons"):
        assert "unspecified" not in block[name]
        assert "reason_missing" not in block[name]
        assert "no_record" not in block[name]
    # the explicit reason codes of the day do show up
    assert block["loss_unrecorded_reasons"].get("unknown_flow") == 1
    assert block["unrecorded_reasons"].get("unknown_grid_share") == 1


def test_synthetic_day_energy_gap_identity_holds() -> None:  # AC-3
    ev = FakeEvidence()
    _synthetic_day(ev)
    _, quarters = _entries(ev)
    block = _register_block(ev, quarters)
    assert block["energy_gap_kwh"] is not None
    assert block["energy_gap_quarters"], "the day must produce listed gap rows"
    assert block["energy_overbooked_kwh"] > 0, "the day must hold an overbooked quarter"
    assert block["energy_gap_unreferenced_kwh"] == pytest.approx(-0.75)
    explained = (
        sum(row["gap_kwh"] for row in block["energy_gap_quarters"])
        + block["energy_gap_other_kwh"]
        - block["energy_overbooked_kwh"]
        + block["energy_gap_unreferenced_kwh"]
    )
    assert explained == pytest.approx(block["energy_gap_kwh"], abs=2e-4)
    reasons = {row["reason"] for row in block["energy_gap_quarters"]}
    assert "unexplained" not in reasons


def test_invariant_check_fails_when_the_reason_guard_is_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # AC-4
    from custom_components.alpha_ems_manager.ems import insight

    # with the real guard the cleared-reason quarter is stored as reason_missing,
    # which the invariant rejects as well (it is a hole, not a reason)
    guarded = FakeEvidence()
    _synthetic_day(guarded, break_reason=True)
    _, quarters = _entries(guarded)
    assert quarters["11:30"]["reason"] == "reason_missing"
    assert _invariant_violations(quarters) == ["11:30"]

    # without the guard the same record is stored with no reason at all and the
    # register block reports it as ``unspecified``
    monkeypatch.setattr(insight.evidence_sections, "ensure_reason", lambda entry: entry)
    bare = FakeEvidence()
    _synthetic_day(bare, break_reason=True)
    _, quarters = _entries(bare)
    assert not quarters["11:30"]["reason"]
    assert _invariant_violations(quarters) == ["11:30"]
    local = SLOT.astimezone(_view().tz)
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _battery_flow_register_block,
    )

    block = _battery_flow_register_block(
        SimpleNamespace(evidence_store=bare),
        local.replace(hour=11, minute=52, second=0, microsecond=0),
    )
    assert block["loss_unrecorded_reasons"].get("unspecified") == 1
    assert block["unrecorded_reasons"].get("unspecified") == 1
