"""practice_evidence builder: synthetic inputs, fixed clock."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.insight import practice_evidence as pe

NOW = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)


def _snap(**kw):
    base = {
        "restored_hold_state": "kept",
        "last_written_pct": 40,
        "readback_pct": 40,
        "readback_age_s": 30,
        "last_write_at": "2026-01-10T11:00:00+00:00",
    }
    base.update(kw)
    return base


def _kinds(block):
    return [e["kind"] for e in block["events"]]


def _trace(**kw):
    base = {
        "slot_start": "2026-01-10T11:00:00+00:00",
        "planned_action": "discharge",
        "planned_battery_kwh": -0.5,
        "measured_battery_kwh": -0.4,
        "soc_start_pct": 50.0,
        "soc_end_pct": 48.0,
        "measured_reason": None,
    }
    base.update(kw)
    return base


def test_shape_and_empty_state():
    block = pe.build_practice_evidence({}, NOW)
    assert set(block) == {
        "schema",
        "day",
        "events",
        "counts_today",
        "last_by_kind",
        "discharge_blocks",
    }
    assert block["discharge_blocks"] == []
    assert block["day"] == "2026-01-10"
    assert block["events"] == []
    assert set(block["counts_today"]) == set(pe.KINDS)


def test_hold_kept_and_readback_match():
    block = pe.build_practice_evidence(_snap(), NOW)
    assert _kinds(block) == [pe.KIND_HOLD_KEPT, pe.KIND_READBACK_MATCHES]
    assert block["counts_today"][pe.KIND_HOLD_KEPT] == 1
    assert block["last_by_kind"][pe.KIND_READBACK_MATCHES] is not None


def test_hold_not_kept_states_or_stale_or_below():
    for state in ("none", "waiting", "ended"):
        b = pe.build_practice_evidence(_snap(restored_hold_state=state), NOW)
        assert pe.KIND_HOLD_KEPT not in _kinds(b)
    stale = pe.build_practice_evidence(_snap(readback_age_s=9999), NOW)
    assert stale["events"] == []
    low = pe.build_practice_evidence(_snap(readback_pct=30), NOW)
    assert pe.KIND_HOLD_KEPT not in _kinds(low)
    assert pe.KIND_READBACK_MATCHES not in _kinds(low)
    none = pe.build_practice_evidence(_snap(readback_pct=None), NOW)
    assert none["events"] == []


def test_readback_above_write_is_hold_but_not_match():
    b = pe.build_practice_evidence(_snap(readback_pct=45), NOW)
    assert _kinds(b) == [pe.KIND_HOLD_KEPT]


def test_planned_discharge_executed_and_skips():
    ok = pe.build_practice_evidence({}, NOW, [_trace()])
    assert _kinds(ok) == [pe.KIND_DISCHARGE_EXECUTED]
    ev = ok["events"][0]["evidence"]
    assert ev["measured_kwh"] == -0.4 and ev["planned_kwh"] == -0.5
    assert ev["min_kwh"] == pe.PRACTICE_DISCHARGE_MIN_KWH
    for bad in (
        _trace(measured_reason="pending"),
        _trace(measured_battery_kwh=-0.05),
        _trace(measured_battery_kwh=None),
        _trace(planned_action="hold"),
    ):
        assert pe.build_practice_evidence({}, NOW, [bad])["events"] == []
    kw = _trace(measured_battery_kwh=None, measured_battery_kw=-2.0)
    assert _kinds(pe.build_practice_evidence({}, NOW, [kw])) == [
        pe.KIND_DISCHARGE_EXECUTED
    ]


def _partial(planned, measured, **kw):
    return pe.build_practice_evidence(
        {},
        NOW,
        [_trace(planned_battery_kwh=planned, measured_battery_kwh=measured, **kw)],
    )


def test_partial_trickle_of_a_big_planned_quarter_has_shortfall_kwh():
    b = _partial(-2.5, -0.34, planned_action="export")
    assert _kinds(b) == [pe.KIND_DISCHARGE_PARTIAL]
    ev = b["events"][0]["evidence"]
    assert ev["shortfall_kwh"] == 2.16 and ev["ratio"] == 0.136
    assert ev["planned_kwh"] == -2.5 and ev["measured_kwh"] == -0.34
    assert b["counts_today"][pe.KIND_DISCHARGE_PARTIAL] == 1
    assert b["last_by_kind"][pe.KIND_DISCHARGE_PARTIAL] is not None


def test_executed_at_half_of_planned():
    b = _partial(-2.5, -1.3)
    assert _kinds(b) == [pe.KIND_DISCHARGE_EXECUTED]
    assert b["events"][0]["evidence"]["measured_kwh"] == -1.3
    assert "shortfall_kwh" not in b["events"][0]["evidence"]
    assert _kinds(_partial(-2.5, -1.25)) == [pe.KIND_DISCHARGE_EXECUTED]
    below = _partial(-2.5, -1.2)
    assert _kinds(below) == [pe.KIND_DISCHARGE_PARTIAL]
    assert below["events"][0]["evidence"]["shortfall_kwh"] == 1.3


def test_small_plan_below_floor_books_nothing_but_zero_is_partial():
    assert _partial(-0.1, -0.05)["events"] == []
    b = _partial(-0.1, 0.0)
    assert _kinds(b) == [pe.KIND_DISCHARGE_PARTIAL]
    assert b["events"][0]["evidence"]["shortfall_kwh"] == 0.1
    assert _kinds(_partial(-0.1, -0.1)) == [pe.KIND_DISCHARGE_EXECUTED]


def test_no_planned_kwh_keeps_old_floor_rule():
    assert _kinds(_partial(None, -0.1)) == [pe.KIND_DISCHARGE_EXECUTED]
    assert _partial(None, -0.05)["events"] == []
    assert _partial(0.0, -0.05)["events"] == []
    assert _kinds(_partial(0.3, -0.2)) == [pe.KIND_DISCHARGE_EXECUTED]
    for planned in (None, 0.0, 0.3):
        assert _partial(planned, 0.0)["events"] == []
        assert _partial(planned, 0.4)["events"] == []


def test_zero_discharge_is_a_full_partial_shortfall():
    b = _partial(-2.0, 0.0, planned_action="export")
    assert _kinds(b) == [pe.KIND_DISCHARGE_PARTIAL]
    ev = b["events"][0]["evidence"]
    assert ev["ratio"] == 0.0 and ev["shortfall_kwh"] == 2.0
    assert ev["min_ratio"] == pe.PRACTICE_DISCHARGE_MIN_RATIO
    assert repr(ev["measured_kwh"]) == "0.0"


def test_wrong_sign_is_a_full_partial_shortfall():
    b = _partial(-1.0, 0.3)
    assert _kinds(b) == [pe.KIND_DISCHARGE_PARTIAL]
    ev = b["events"][0]["evidence"]
    assert ev["shortfall_kwh"] == 1.0 and ev["ratio"] == 0.0
    assert ev["measured_kwh"] == 0.3
    kw = _trace(
        planned_battery_kwh=-1.0, measured_battery_kwh=None, measured_battery_kw=1.2
    )
    b = pe.build_practice_evidence({}, NOW, [kw])
    assert _kinds(b) == [pe.KIND_DISCHARGE_PARTIAL]
    assert b["events"][0]["evidence"]["shortfall_kwh"] == 1.0


def test_no_discharge_event_for_reason_missing_or_other_actions():
    for bad in (
        _trace(measured_battery_kwh=-0.01, measured_reason="pending"),
        _trace(measured_battery_kwh=-0.01, planned_action="hold"),
        _trace(measured_battery_kwh=-0.01, planned_action="charge"),
        _trace(measured_battery_kwh=None, measured_battery_kw=None),
        _trace(measured_battery_kwh=0.0, measured_reason="no_meter"),
    ):
        assert pe.build_practice_evidence({}, NOW, [bad])["events"] == []


@pytest.mark.parametrize(
    ("planned", "measured", "kind", "ratio"),
    [
        (-2.5, -0.34, pe.KIND_DISCHARGE_PARTIAL, 0.136),
        (-2.5, -2.4, pe.KIND_DISCHARGE_EXECUTED, 0.96),
        (-0.5, -0.4, pe.KIND_DISCHARGE_EXECUTED, 0.8),
        (-1.0, -0.5, pe.KIND_DISCHARGE_EXECUTED, 0.5),
        (-1.0, -0.49, pe.KIND_DISCHARGE_PARTIAL, 0.49),
        (None, -0.2, pe.KIND_DISCHARGE_EXECUTED, None),
        (0.0, -0.2, pe.KIND_DISCHARGE_EXECUTED, None),
        (0.4, -0.2, pe.KIND_DISCHARGE_EXECUTED, None),
    ],
)
def test_discharge_ratio_rule(planned, measured, kind, ratio):
    t = _trace(planned_battery_kwh=planned, measured_battery_kwh=measured)
    block = pe.build_practice_evidence({}, NOW, [t])
    assert _kinds(block) == [kind]
    ev = block["events"][0]["evidence"]
    assert ev["planned_kwh"] == planned and ev["measured_kwh"] == measured
    assert ev["min_ratio"] == pe.PRACTICE_DISCHARGE_MIN_RATIO == 0.5
    if ratio is None:
        assert ev["ratio"] is None
    else:
        assert ev["ratio"] == pytest.approx(ratio, abs=0.001)
    assert set(block["counts_today"]) == set(pe.KINDS)
    assert block["counts_today"][kind] == 1
    assert block["last_by_kind"][kind] == t["slot_start"]


@pytest.mark.parametrize("planned", [-2.5, None, 0.0, 0.4])
def test_discharge_below_gate_or_reason_books_nothing(planned):
    for bad in (
        _trace(planned_battery_kwh=planned, measured_battery_kwh=-0.05),
        _trace(planned_battery_kwh=planned, measured_reason="pending"),
        _trace(planned_battery_kwh=planned, planned_action="hold"),
    ):
        assert pe.build_practice_evidence({}, NOW, [bad])["events"] == []


def test_sixty_partial_quarters_are_capped_newest_kept():
    traces = [
        _trace(
            slot_start=f"2026-01-09T{h:02d}:{m:02d}:00+00:00",
            planned_battery_kwh=-2.0,
            measured_battery_kwh=-0.2,
        )
        for h in range(15)
        for m in (0, 15, 30, 45)
    ]
    b = pe.build_practice_evidence({}, NOW, traces)
    assert len(b["events"]) == pe.MAX_EVENTS
    assert set(_kinds(b)) == {pe.KIND_DISCHARGE_PARTIAL}
    assert b["events"][-1]["at"] == "2026-01-09T14:45:00+00:00"
    assert b["events"][0]["at"] == "2026-01-09T02:30:00+00:00"


def test_replay_of_seven_partial_quarters():
    traces = [
        _trace(
            slot_start=f"2026-01-10T0{i}:00:00+00:00",
            planned_battery_kwh=-1.4 - 0.18 * i,
            measured_battery_kwh=-0.32 - 0.01 * i,
        )
        for i in range(7)
    ]
    counts = pe.build_practice_evidence({}, NOW, traces)["counts_today"]
    assert counts[pe.KIND_DISCHARGE_EXECUTED] == 0
    assert counts[pe.KIND_DISCHARGE_PARTIAL] == 7


def test_planned_export_quarter_counts_with_planned_action():
    ev = pe.build_practice_evidence({}, NOW, [_trace(planned_action="export")])
    assert _kinds(ev) == [pe.KIND_DISCHARGE_EXECUTED]
    assert ev["events"][0]["evidence"]["planned_action"] == "export"
    for action in ("native", "self_consume", "charge"):
        b = pe.build_practice_evidence({}, NOW, [_trace(planned_action=action)])
        assert pe.KIND_DISCHARGE_EXECUTED not in _kinds(b)


def test_charge_confirmed_by_soc():
    t = _trace(planned_action="charge", soc_start_pct=40.0, soc_end_pct=41.0)
    assert _kinds(pe.build_practice_evidence({}, NOW, [t])) == [
        pe.KIND_CHARGE_CONFIRMED
    ]
    cmd = _trace(
        planned_action=None,
        commanded_battery_kw=3.0,
        command_written=True,
        soc_start_pct=40.0,
        soc_end_pct=40.5,
    )
    assert _kinds(pe.build_practice_evidence({}, NOW, [cmd])) == [
        pe.KIND_CHARGE_CONFIRMED
    ]
    for bad in (
        {**cmd, "command_written": False},
        {**t, "soc_end_pct": 40.4},
        {**t, "soc_start_pct": None},
        {**t, "soc_end_pct": None},
    ):
        assert pe.build_practice_evidence({}, NOW, [bad])["events"] == []


def test_events_bounded_and_day_counts():
    traces = [
        _trace(slot_start=f"2026-01-09T{h:02d}:{m:02d}:00+00:00")
        for h in range(24)
        for m in (0, 15, 30, 45)
    ]
    b = pe.build_practice_evidence({}, NOW, traces)
    assert len(b["events"]) == pe.MAX_EVENTS
    # The last 50 of 96 quarters; 23:00-23:45 UTC on the 9th is local 10 Jan.
    assert b["counts_today"][pe.KIND_DISCHARGE_EXECUTED] == 4
    # 23:30 UTC on the 9th is 00:30 local on the 10th.
    late = _trace(slot_start="2026-01-09T23:30:00+00:00")
    assert (
        pe.build_practice_evidence({}, NOW, [late])["counts_today"][
            pe.KIND_DISCHARGE_EXECUTED
        ]
        == 1
    )


def test_diagnostics_block_reads_snapshot_and_trace_ring():
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import practice_evidence_block
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )

    trace = QuarterTrace(
        slot_start=datetime(2026, 1, 10, 11, tzinfo=UTC),
        planned_battery_kwh=-0.5,
        measured_battery_kwh=-0.4,
        samples=15,
        planned_action="discharge",
    )
    coordinator = SimpleNamespace(
        backup_reserve=None,
        ems_shadow=SimpleNamespace(plan_execution=SimpleNamespace(traces=[trace])),
    )
    block = practice_evidence_block(coordinator)
    assert _kinds(block) == [pe.KIND_DISCHARGE_EXECUTED]
    assert practice_evidence_block(None)["events"] == []


def _hold(**kw):
    base = {
        "slot_start": "2026-01-10T11:00:00+00:00",
        "planned_action": "hold",
        "command_written": True,
        "battery_held": True,
        "after_restart": True,
        "soc_start_pct": 40.4,
        "soc_end_pct": 40.4,
        "reserve_pct": 40.0,
    }
    base.update(kw)
    return base


def _hold_events(block):
    return [e for e in block["events"] if e["kind"] == pe.KIND_HOLD_KEPT]


def test_plan_hold_after_restart_counts_with_reason():
    block = pe.build_practice_evidence({}, NOW, [_hold()])
    (event,) = _hold_events(block)
    assert event["evidence"]["reason"] == "below_reserve"
    assert event["evidence"]["after_restart"] is True
    assert block["counts_today"][pe.KIND_HOLD_KEPT] == 1


def test_plan_hold_above_floor_is_plan_hold():
    block = pe.build_practice_evidence(
        {}, NOW, [_hold(soc_start_pct=60, soc_end_pct=60)]
    )
    assert _hold_events(block)[0]["evidence"]["reason"] == "plan_hold"
    no_reserve = pe.build_practice_evidence({}, NOW, [_hold(reserve_pct=None)])
    assert _hold_events(no_reserve)[0]["evidence"]["reason"] == "plan_hold"


def test_plan_hold_each_condition_alone_prevents_event():
    for change in (
        {"after_restart": False},
        {"command_written": False},
        {"battery_held": False},
        {"battery_held": None},
        {"soc_end_pct": 40.4 + pe.PRACTICE_HOLD_SOC_TOLERANCE_PCT + 0.1},
        {"planned_action": "charge", "soc_end_pct": 40.4},
        {"soc_end_pct": None},
    ):
        block = pe.build_practice_evidence({}, NOW, [_hold(**change)])
        assert _hold_events(block) == [], change


def test_plan_hold_soc_tolerance_boundary_counts():
    row = _hold(soc_end_pct=40.4 - pe.PRACTICE_HOLD_SOC_TOLERANCE_PCT)
    assert len(_hold_events(pe.build_practice_evidence({}, NOW, [row]))) == 1


def test_plan_hold_same_quarter_as_reserve_source_counts_once():
    snap = _snap(readback_age_s=60)  # read-back at 11:59 -> quarter 11:45
    row = _hold(slot_start="2026-01-10T11:45:00+00:00")
    block = pe.build_practice_evidence(snap, NOW, [row])
    assert len(_hold_events(block)) == 1
    other = _hold(slot_start="2026-01-10T11:30:00+00:00")
    block = pe.build_practice_evidence(snap, NOW, [other])
    assert len(_hold_events(block)) == 2


def test_plan_hold_malformed_rows_never_raise():
    rows = [
        {"planned_action": "hold", "after_restart": True},
        _hold(slot_start=None),
        _hold(soc_start_pct="x", soc_end_pct=float("nan")),
        _hold(reserve_pct="x"),
    ]
    block = pe.build_practice_evidence({}, NOW, rows)
    assert len(_hold_events(block)) == 1  # only the bad-reserve row survives
    assert _hold_events(block)[0]["evidence"]["reserve_pct"] is None


def test_reason_constant_matches_const():
    from custom_components.alpha_ems_manager.const import REASON_BELOW_RESERVE

    assert pe.REASON_BELOW_RESERVE == REASON_BELOW_RESERVE


def _q(i, start="2026-01-10T17:00:00+00:00", **kw):
    t0 = datetime.fromisoformat(start) + timedelta(minutes=15 * i)
    base = {
        "slot_start": t0.isoformat(),
        "planned_action": "export",
        "planned_battery_kwh": -1.0,
        "measured_battery_kwh": -0.2,
        "measured_reason": None,
    }
    base.update(kw)
    return base


def _price(i, value, start="2026-01-10T17:00:00+00:00"):
    t0 = datetime.fromisoformat(start) + timedelta(minutes=15 * i)
    return {pe._quarter_key(t0.isoformat()): value}


def test_block_six_export_quarters_sums_and_fails():
    block = pe.build_practice_evidence({}, NOW, [_q(i) for i in range(6)])
    (b,) = block["discharge_blocks"]
    assert (b["planned_kwh"], b["executed_kwh"], b["shortfall_kwh"]) == (6.0, 1.2, 4.8)
    assert b["ratio"] == 0.2
    assert b["passed"] is False
    assert b["partial_quarters"] == 6
    assert b["quarters"] == 6
    assert b["start"] == "2026-01-10T17:00:00+00:00"
    assert b["end"] == "2026-01-10T18:30:00+00:00"
    assert b["shortfall_eur_indicative"] is None
    assert b["price_basis"] == "export_price_unknown"


def test_block_passed_when_ratio_reached():
    t = [_q(i, measured_battery_kwh=-0.6) for i in range(2)]
    (b,) = pe.build_practice_evidence({}, NOW, t)["discharge_blocks"]
    assert b["passed"] is True
    assert b["ratio"] == 0.6
    assert b["partial_quarters"] == 0


def test_gap_and_other_action_split_blocks():
    t = [_q(0), _q(1), _q(3), _q(4, planned_action="hold"), _q(5), _q(6)]
    blocks = pe.build_practice_evidence({}, NOW, t)["discharge_blocks"]
    assert [b["quarters"] for b in blocks] == [2, 1, 2]


def test_block_euro_uses_export_price_not_import_price():
    t = [
        _q(0, planned_battery_kwh=-1.0, measured_battery_kwh=-0.2, price=9.0),
        _q(1, planned_battery_kwh=-0.5, measured_battery_kwh=0.0, price=9.0),
    ]
    prices = {**_price(0, 0.10), **_price(1, -0.02)}
    (b,) = pe.build_practice_evidence({}, NOW, t, prices)["discharge_blocks"]
    assert b["shortfall_eur_indicative"] == 0.07
    assert b["price_basis"] == "export_price_eur_kwh"


def test_block_euro_none_when_one_price_missing():
    t = [_q(0), _q(1)]
    for prices in (_price(0, 0.1), {**_price(0, 0.1), **_price(1, None)}):
        (b,) = pe.build_practice_evidence({}, NOW, t, prices)["discharge_blocks"]
        assert b["shortfall_eur_indicative"] is None
        assert b["price_basis"] == "export_price_unknown"
        assert b["shortfall_kwh"] == 1.6


def test_block_day_is_local_date_of_first_quarter_incl_dst():
    # 17:15 CET (16:15Z) to 01:00 local; winter
    (b,) = pe.build_practice_evidence(
        {}, NOW, [_q(i, start="2026-01-10T16:15:00+00:00") for i in range(31)]
    )["discharge_blocks"]
    assert b["day"] == "2026-01-10"
    # 23:30 local on 2026-03-28 (CET) runs over the DST change on 03-29
    (b,) = pe.build_practice_evidence(
        {}, NOW, [_q(i, start="2026-03-28T22:30:00+00:00") for i in range(8)]
    )["discharge_blocks"]
    assert b["day"] == "2026-03-28"
    # 00:30 local on 2026-10-25 (CEST, 22:30Z the day before) belongs to the 25th
    (b,) = pe.build_practice_evidence(
        {}, NOW, [_q(i, start="2026-10-24T22:30:00+00:00") for i in range(2)]
    )["discharge_blocks"]
    assert b["day"] == "2026-10-25"


def test_block_unmeasured_counts_zero_and_pending_block_is_left_out():
    t = [_q(0, measured_reason="no_meter", measured_battery_kwh=None), _q(1)]
    (b,) = pe.build_practice_evidence({}, NOW, t)["discharge_blocks"]
    assert (b["planned_kwh"], b["executed_kwh"]) == (2.0, 0.2)
    assert b["partial_quarters"] == 1
    t.append(_q(2, measured_reason="pending", measured_battery_kwh=None))
    assert pe.build_practice_evidence({}, NOW, t)["discharge_blocks"] == []


def test_block_wrong_sign_is_zero_executed_and_newest_eight_kept():
    t = []
    for k in range(10):
        t.append(_q(4 * k, planned_action="export", measured_battery_kwh=0.5))
    blocks = pe.build_practice_evidence({}, NOW, t)["discharge_blocks"]
    assert len(blocks) == 8
    assert blocks[0]["start"] == _q(8)["slot_start"]
    assert blocks[0]["executed_kwh"] == 0.0
    assert blocks[0]["partial_quarters"] == 1


def test_blocks_do_not_change_other_keys():
    t = [_q(i) for i in range(6)]
    plain = pe.build_practice_evidence({}, NOW, t)
    priced = pe.build_practice_evidence({}, NOW, t, _price(0, 0.1))
    for key in ("schema", "day", "events", "counts_today", "last_by_kind"):
        assert plain[key] == priced[key]
    assert plain["counts_today"]["planned_discharge_partial"] == 6
    assert len(plain["events"]) == 6


def _spec():
    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )

    return BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.10,
        max_soc_frac=0.95,
        bands=(EfficiencyBand(5.0, 0.9, 0.9),),
    )


def _planned_run(plans, socs):
    out = []
    for i, (planned, soc) in enumerate(zip(plans, socs, strict=True)):
        out.append(
            _trace(
                slot_start=f"2026-01-10T{11 + i // 4:02d}:{15 * (i % 4):02d}:00+00:00",
                planned_action="discharge" if planned < 0 else "charge",
                planned_battery_kwh=planned,
                measured_battery_kwh=None,
                measured_reason="no_samples",
                soc_start_pct=soc,
            )
        )
    return out


def test_block_planned_is_capped_on_the_infeasible_fixture():
    traces = _planned_run([-2.0] * 4, [30.0, None, None, None])
    (b,) = pe.build_practice_evidence({}, NOW, traces, None, _spec())[
        "discharge_blocks"
    ]
    assert b["planned_kwh"] == 1.8 and b["planned_raw_kwh"] == 8.0
    assert b["planned_over_feasible"] is True and b["planned_cap_unknown"] is False
    assert b["shortfall_kwh"] == 1.8


def test_block_is_not_capped_on_a_feasible_run():
    traces = _planned_run([-1.0] * 4, [60.0, None, None, None])
    (b,) = pe.build_practice_evidence({}, NOW, traces, None, _spec())[
        "discharge_blocks"
    ]
    assert b["planned_kwh"] == b["planned_raw_kwh"] == 4.0
    assert b["planned_over_feasible"] is False


def test_block_keeps_the_raw_value_without_spec_or_soc():
    traces = _planned_run([-2.0] * 4, [30.0, None, None, None])
    (b,) = pe.build_practice_evidence({}, NOW, traces)["discharge_blocks"]
    assert b["planned_kwh"] == b["planned_raw_kwh"] == 8.0
    assert b["planned_over_feasible"] is None and b["planned_cap_unknown"] is True
    no_soc = _planned_run([-2.0] * 4, [None] * 4)
    (b,) = pe.build_practice_evidence({}, NOW, no_soc, None, _spec())[
        "discharge_blocks"
    ]
    assert b["planned_kwh"] == 8.0 and b["planned_cap_unknown"] is True
