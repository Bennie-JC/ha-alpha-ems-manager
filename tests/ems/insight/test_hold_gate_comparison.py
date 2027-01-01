"""Pure hold-gate comparison: decision, day folding, flags, encode/decode (#5026)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.insight import hold_gate_comparison as m
from custom_components.alpha_ems_manager.ems.insight.hold_settlement import (
    HoldDecision,
    encode_settlement,
    settle_hold,
)
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    HOLD_LEAK_KWH_THRESHOLD,
)

T0 = datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC)


def _decision(old=1.0, new=0.01, actual=True, window="w1", plan=None, now=T0):
    return m.make_decision(
        now,
        plan_benefit=plan,
        value_old=old,
        value_new=new,
        threshold=0.02,
        worthy_threshold=0.10,
        window_ok=True,
        protects=False,
        actual_write=actual,
        window_key=window,
    )


def test_decision_fields_and_driver() -> None:
    d = _decision()
    assert d["old_value_eur"] == 1.0 and d["new_value_eur"] == 0.01
    assert d["threshold_eur"] == 0.02
    assert d["old"] == {
        "write": True,
        "worthy": True,
        "worthy_hypothetical": True,
    }
    assert d["new"] == {
        "write": False,
        "worthy": False,
        "worthy_hypothetical": False,
    }
    assert d["differs"] is True
    assert d["driver"] == m.DRIVER_OLD
    assert d["reserve_readback_pct"] is None and d["discharge_w_max"] is None
    assert _decision(actual=False)["driver"] == m.DRIVER_NONE
    assert _decision(old=0.0, new=0.5)["driver"] == m.DRIVER_NEW
    equal = _decision(old=0.5, new=0.5)
    assert equal["differs"] is False


def test_unknown_benefit_is_none_not_zero() -> None:
    d = _decision(old=None, new=None, actual=False)
    assert d["old"]["write"] is None and d["new"]["write"] is None
    assert d["old_value_eur"] is None


def _entry(hold_kwh=4.0, settled_kwh=1.0, start_price=0.10, end_price=0.30, wear=0.02):
    """A stored hold settlement made by the real ``settle_hold`` (capped)."""
    q0, q1 = "2026-03-01T10:00:00+00:00", "2026-03-01T12:00:00+00:00"
    decision = HoldDecision(q0, q1, 50.0, 49.0, hold_kwh)
    s = settle_hold(
        decision,
        {q0: start_price, q1: end_price},
        wear,
        90.0,
        max_dischargeable_kwh=settled_kwh,
    )
    return encode_settlement(s), decision, (q0, q1, start_price, end_price, wear)


def test_settle_rules_match_settle_hold_for_both_quantities() -> None:
    entry, decision, (q0, q1, p0, p1, wear) = _entry()
    old, new = m.settle_rules(entry)
    want_old = settle_hold(decision, {q0: p0, q1: p1}, wear, 90.0)
    want_new = settle_hold(
        decision, {q0: p0, q1: p1}, wear, 90.0, max_dischargeable_kwh=1.0
    )
    # Unit legs are fed back, so the figures match the direct settlement.
    assert old == pytest.approx(want_old.settlement_eur, abs=1e-5)
    assert new == pytest.approx(want_new.settlement_eur, abs=1e-5)
    assert old > new > 0


def test_settle_rules_handle_negative_legs_and_unsettled_entries() -> None:
    entry, decision, (q0, q1, p0, p1, wear) = _entry(
        start_price=0.0, end_price=0.0, wear=0.05
    )
    old, _new = m.settle_rules(entry)
    want = settle_hold(decision, {q0: p0, q1: p1}, wear, 90.0)
    assert old == pytest.approx(want.settlement_eur, abs=1e-5)
    assert m.settle_rules({"schema": 3, "reason": "no_wear"}) is None
    assert m.settle_rules("junk") is None
    zero, _, _ = _entry(settled_kwh=0.0)
    assert m.settle_rules(zero) is None


def test_apply_settlements_sums_the_day_and_counts_unsettled() -> None:
    rec = m.new_day("2026-03-01")
    assert rec["settled_old_eur"] is None
    entry, _, _ = _entry()
    out = m.apply_settlements(rec, [entry, entry, {"schema": 3, "reason": "x"}])
    one = m.settle_rules(entry)
    assert out["settled_old_eur"] == pytest.approx(2 * one[0], abs=1e-5)
    assert out["settled_new_eur"] == pytest.approx(2 * one[1], abs=1e-5)
    assert (out["settled_holds"], out["unsettled_holds"]) == (2, 1)
    assert m.evaluate_flags(rec)["new_rule_worse"] is None
    assert m.evaluate_flags(out)["new_rule_worse"] is True  # new far below old
    swapped = {**out, "settled_old_eur": 1.0, "settled_new_eur": 0.5}
    assert m.evaluate_flags(swapped)["new_rule_worse"] is True


def test_fold_counts_decisions() -> None:
    rec = m.new_day("2026-03-01")
    for _ in range(3):
        rec = m.fold_decision(rec, _decision())
    rec = m.fold_decision(rec, _decision(old=0.5, new=0.5, window="w2"))
    assert rec["decisions"] == 4 and rec["differing"] == 3


def test_fold_is_bounded() -> None:
    rec = m.new_day("2026-03-01")
    for i in range(m.MAX_DECISIONS_PER_DAY + 20):
        rec = m.fold_decision(rec, _decision(window=f"w{i:04d}"))
    assert rec["decisions"] == m.MAX_DECISIONS_PER_DAY + 20
    assert len(rec["recent"]) == m.MAX_DECISIONS_PER_DAY


def _sampled(rec, soc=40.5, reserve=40.0, w=1000.0, holding=True, n=1, start=T0):
    for i in range(n):
        rec = m.fold_sample(rec, start + timedelta(seconds=i), w, soc, reserve, holding)
    return rec


def test_samples_fill_the_latest_decision_and_integrate_energy() -> None:
    rec = m.fold_decision(m.new_day("d"), _decision())
    rec = _sampled(rec, n=3601, w=1000.0)
    assert rec["discharge_kwh_hold"] == pytest.approx(1.0, rel=1e-3)
    last = rec["recent"][-1]
    assert last["reserve_readback_pct"] == 40.0
    assert last["discharge_w_max"] == 1000.0 and last["soc_pct_min"] == 40.5


def test_unknown_samples_stay_none() -> None:
    rec = m.fold_decision(m.new_day("d"), _decision())
    rec = m.fold_sample(rec, T0, None, None, None, True)
    last = rec["recent"][-1]
    assert last["reserve_readback_pct"] is None
    assert last["discharge_w_max"] is None
    assert last["soc_pct_min"] is None
    assert m.evaluate_flags(rec)["below_reserve"] is None


def test_charge_and_not_holding_add_no_discharge() -> None:
    rec = _sampled(m.new_day("d"), w=-3000.0, n=5)
    assert rec["discharge_kwh_hold"] == 0.0
    rec = _sampled(m.new_day("d"), w=3000.0, n=5, holding=False)
    assert rec["discharge_kwh_hold"] == 0.0


def test_flag_below_reserve_boundary() -> None:
    at = _sampled(m.new_day("d"), soc=40.0, reserve=40.0)
    assert m.evaluate_flags(at)["below_reserve"] is False
    below = _sampled(m.new_day("d"), soc=39.9, reserve=40.0)
    assert m.evaluate_flags(below)["below_reserve"] is True
    # Samples of one minute count once.
    assert _sampled(m.new_day("d"), soc=39.0, n=30)["below_reserve_minutes"] == 1


def test_flag_soc_protection_boundary() -> None:
    above = _sampled(m.new_day("d"), soc=10.1, reserve=5.0)
    assert m.evaluate_flags(above)["soc_at_or_below_protection"] is False
    at = _sampled(m.new_day("d"), soc=10.0, reserve=5.0)
    assert m.evaluate_flags(at)["soc_at_or_below_protection"] is True


def test_flag_hold_discharge_boundary() -> None:
    rec = m.new_day("d")
    rec["last_sample_ts"] = T0.isoformat()
    rec["min_soc_pct"] = 50.0
    rec["discharge_kwh_hold_peak"] = HOLD_LEAK_KWH_THRESHOLD
    assert m.evaluate_flags(rec)["hold_discharge_above_leak"] is False
    rec["discharge_kwh_hold_peak"] = HOLD_LEAK_KWH_THRESHOLD + 0.001
    assert m.evaluate_flags(rec)["hold_discharge_above_leak"] is True


def test_flag_new_rule_worse_boundary() -> None:
    rec = m.new_day("d")
    rec.update(settled_old_eur=1.10, settled_new_eur=1.00)
    assert m.evaluate_flags(rec)["new_rule_worse"] is False
    rec.update(settled_old_eur=1.11, settled_new_eur=1.00)
    assert m.evaluate_flags(rec)["new_rule_worse"] is True


def test_encode_decode_round_trip_and_older_schema() -> None:
    rec = m.fold_decision(m.new_day("2026-03-01"), _decision())
    raw = json.loads(json.dumps(m.encode_day(rec)))
    back = m.decode_day(raw)
    assert back is not None
    assert back["decisions"] == 1 and back["settled_old_eur"] is None
    old = m.decode_day({"day": "2025-01-01", "decisions": 3})
    assert old is not None and old["differing"] == 0 and old["recent"] == []
    assert m.decode_day("junk") is None
    assert m.decode_day({"day": "d", "holds": "x", "decisions": "y"}) is not None


def test_day_key_uses_the_local_day_across_midnight_and_dst() -> None:
    ams = ZoneInfo("Europe/Amsterdam")
    # 23:30 UTC in winter is already 00:30 next day in Amsterdam.
    assert m.day_key(datetime(2026, 1, 10, 23, 30, tzinfo=UTC), ams) == "2026-01-11"
    assert m.day_key(datetime(2026, 1, 10, 22, 59, tzinfo=UTC), ams) == "2026-01-10"
    # Summer time: the offset is two hours; spring-forward day 2026-03-29.
    assert m.day_key(datetime(2026, 3, 28, 22, 30, tzinfo=UTC), ams) == "2026-03-28"
    assert m.day_key(datetime(2026, 3, 28, 23, 0, tzinfo=UTC), ams) == "2026-03-29"
    assert m.day_key(datetime(2026, 3, 29, 21, 59, tzinfo=UTC), ams) == "2026-03-29"
    assert m.day_key(datetime(2026, 3, 29, 22, 0, tzinfo=UTC), ams) == "2026-03-30"


def test_prune_days_keeps_the_newest() -> None:
    start = datetime(2026, 1, 1)
    days = {(start + timedelta(days=i)).date().isoformat(): {} for i in range(70)}
    kept = m.prune_days(days)
    assert len(kept) == m.MAX_DAYS and max(days) in kept and min(days) not in kept


def test_decision_outcome_and_reason_defaults_and_explicit() -> None:
    assert _decision(actual=True)["outcome"] == "written"
    assert _decision(actual=False)["outcome"] == "skipped"
    assert _decision(actual=False)["reason"] is None
    d = _refused_decision()
    assert (d["outcome"], d["reason"], d["driver"]) == (
        "refused",
        "hold_budget_spent",
        "none",
    )


def _refused_decision(window="w1"):
    return m.make_decision(
        T0,
        plan_benefit=None,
        value_old=1.0,
        value_new=0.5,
        threshold=0.02,
        worthy_threshold=0.10,
        window_ok=True,
        protects=False,
        actual_write=False,
        window_key=window,
        outcome=m.OUTCOME_REFUSED,
        reason="hold_budget_spent",
    )


def test_is_repeat_matches_window_outcome_reason_only() -> None:
    d = _refused_decision()
    rec = m.fold_decision(m.new_day("2026-03-01"), d)
    assert m.is_repeat(rec, _refused_decision())
    assert not m.is_repeat(rec, _refused_decision("w2"))
    assert not m.is_repeat(m.new_day("2026-03-01"), d)
    other = {**d, "reason": "hold_last_slot_reserved"}
    assert not m.is_repeat(rec, other)


def test_old_day_without_new_keys_decodes_and_folds() -> None:
    old = _decision()
    del old["outcome"], old["reason"]
    raw = {"day": "2026-03-01", "recent": [old], "decisions": 1}
    rec = m.decode_day(raw)
    assert rec is not None and rec["recent"][0].get("outcome") is None
    assert not m.is_repeat(rec, _refused_decision())
    out = m.fold_sample(rec, T0, 500.0, 50.0, 40.0, True)
    assert out["recent"][0]["samples"] == 1


def test_samples_skip_refused_and_no_write_rows() -> None:
    rec = m.fold_decision(m.new_day("2026-03-01"), _decision())
    rec = m.fold_decision(rec, _refused_decision())
    out = m.fold_sample(rec, T0, 500.0, 50.0, 40.0, True)
    assert out["recent"][0]["samples"] == 1
    assert out["recent"][1]["samples"] == 0


# --- per-hold judging and the released-reserve gap bucket (#5409) -----------


def _open_day(level=73.0, now=T0):
    d = m.make_decision(
        now,
        plan_benefit=None,
        value_old=1.0,
        value_new=1.0,
        threshold=0.02,
        worthy_threshold=0.10,
        window_ok=True,
        protects=False,
        actual_write=True,
        window_key="w1",
        hold_level_pct=level,
    )
    return m.fold_decision(m.new_day("2026-03-01"), d)


def _feed(rec, start, seconds, reserve, watts=900.0, holding=True, soc=50.0):
    """1 s samples from ``start``; the first one only sets the sample clock."""
    for i in range(seconds + 1):
        rec = m.fold_sample(
            rec, start + timedelta(seconds=i), watts, soc, reserve, holding
        )
    return rec


def test_released_reserve_after_grace_goes_to_gap_bucket() -> None:
    rec = _open_day()
    late = T0 + timedelta(seconds=120)
    rec = _feed(rec, late, 10, 40.0, watts=3_600_000.0 / 10 * 0.25 / 1.0)
    assert rec["discharge_kwh_hold"] == 0.0
    assert rec["recent"][-1]["discharge_kwh"] == 0.0
    assert rec["discharge_kwh_hold_peak"] == 0.0
    assert rec["discharge_kwh_gap"] == pytest.approx(0.25)


def test_readback_within_tolerance_unknown_or_in_grace_counts_as_hold() -> None:
    late = T0 + timedelta(seconds=120)
    near = _feed(_open_day(), late, 10, 72.5)
    unknown = _feed(_open_day(), late, 10, None)
    early = _feed(_open_day(), T0 + timedelta(seconds=5), 10, 40.0, soc=40.5)
    for rec in (near, unknown, early):
        assert rec["discharge_kwh_hold"] > 0
        assert rec["discharge_kwh_gap"] == 0.0
        assert rec["recent"][-1]["discharge_kwh"] == rec["discharge_kwh_hold"]
        assert rec["discharge_kwh_hold_peak"] == rec["discharge_kwh_hold"]


def test_decision_without_hold_level_counts_as_hold() -> None:
    rec = m.fold_decision(m.new_day("2026-03-01"), _decision())
    rec = _feed(rec, T0 + timedelta(seconds=300), 10, 40.0, soc=40.5)
    assert rec["discharge_kwh_hold"] > 0 and rec["discharge_kwh_gap"] == 0.0


def _hold_with(kwh_each: list[float]):
    """One day with a hold per entry, each discharging ``kwh_each`` kWh."""
    rec = m.new_day("2026-03-01")
    t = T0
    for i, kwh in enumerate(kwh_each):
        d = _decision(window=f"w{i}", now=t)
        d["hold_level_pct"] = 73.0
        rec = m.fold_decision(rec, d)
        watts = kwh * 3_600_000.0 / 10
        rec = _feed(rec, t, 10, 73.0, watts=watts)
        t += timedelta(hours=1)
    return rec


def test_leak_flag_is_judged_per_hold_not_on_the_day_sum() -> None:
    two = _hold_with([0.06, 0.06])
    assert two["discharge_kwh_hold"] == pytest.approx(0.12)
    assert m.evaluate_flags(two)["hold_discharge_above_leak"] is False
    one = _hold_with([0.15])
    assert m.evaluate_flags(one)["hold_discharge_above_leak"] is True


def test_peak_survives_trimming_of_recent() -> None:
    rec = _hold_with([0.15])
    for i in range(m.MAX_DECISIONS_PER_DAY + 5):
        rec = m.fold_decision(rec, _decision(window=f"x{i}"))
    assert len(rec["recent"]) == m.MAX_DECISIONS_PER_DAY
    assert rec["discharge_kwh_hold_peak"] == pytest.approx(0.15)
    assert m.evaluate_flags(rec)["hold_discharge_above_leak"] is True


def test_old_record_decodes_with_defaults_and_falls_back_to_day_sum() -> None:
    old = m.new_day("2026-03-01")
    del old["discharge_kwh_gap"], old["discharge_kwh_hold_peak"]
    del old["discharge_kwh_above_reserve"]
    old["discharge_kwh_hold"] = 0.2
    old["last_sample_ts"] = T0.isoformat()
    day = m.decode_day(json.loads(json.dumps(old)))
    assert day["discharge_kwh_gap"] == 0.0
    assert day["discharge_kwh_above_reserve"] == 0.0
    assert day["discharge_kwh_hold_peak"] is None
    assert m.evaluate_flags(day)["hold_discharge_above_leak"] is True
    assert m.SCHEMA_VERSION == 1
    again = m.decode_day(m.encode_day(m.new_day("2026-03-02")))
    assert again["discharge_kwh_hold_peak"] == 0.0


def test_discharge_above_a_non_binding_reserve_goes_to_its_own_counter() -> None:
    # Reserve 71 %, SoC 80 %: the reserve does not bind.
    rec = _feed(_open_day(), T0 + timedelta(seconds=5), 10, 72.5, soc=80.0)
    assert rec["discharge_kwh_above_reserve"] > 0
    assert rec["discharge_kwh_hold"] == 0.0
    assert rec["discharge_kwh_hold_peak"] == 0.0
    assert rec["discharge_kwh_gap"] == 0.0
    assert rec["recent"][-1]["discharge_kwh"] == 0.0
    flags = m.evaluate_flags(rec)
    assert flags["hold_discharge_above_leak"] is False


def test_binding_boundary_is_one_point_below_soc() -> None:
    start = T0 + timedelta(seconds=5)
    edge = _feed(_open_day(), start, 10, 49.0, soc=50.0)
    past = _feed(_open_day(), start, 10, 48.9, soc=50.0)
    assert edge["discharge_kwh_hold"] > 0 and edge["discharge_kwh_above_reserve"] == 0
    assert past["discharge_kwh_hold"] == 0 and past["discharge_kwh_above_reserve"] > 0


def test_released_wins_over_non_binding_and_unknown_soc_binds() -> None:
    late = T0 + timedelta(seconds=120)
    released = _feed(_open_day(), late, 10, 40.0, soc=80.0)
    assert released["discharge_kwh_gap"] > 0
    assert released["discharge_kwh_above_reserve"] == 0.0
    unknown = _feed(_open_day(), late, 10, 72.5, soc=None)
    assert unknown["discharge_kwh_hold"] > 0
    assert unknown["discharge_kwh_above_reserve"] == 0.0


def test_above_reserve_counter_round_trips() -> None:
    rec = _feed(_open_day(), T0 + timedelta(seconds=5), 10, 72.5, soc=80.0)
    again = m.decode_day(json.loads(json.dumps(m.encode_day(rec))))
    assert again["discharge_kwh_above_reserve"] == pytest.approx(
        rec["discharge_kwh_above_reserve"]
    )


def _worthy_decision(**kw):
    return m.make_decision(
        T0,
        plan_benefit=None,
        value_old=0.5,
        value_new=0.5,
        threshold=0.02,
        worthy_threshold=0.05,
        window_ok=True,
        protects=False,
        actual_write=False,
        window_key="w1",
        **kw,
    )


def test_worthy_real_replaces_worthy_and_keeps_hypothetical() -> None:
    d = _worthy_decision(worthy_real=False)
    assert d["worthy_real"] is False
    for rule in ("old", "new"):
        assert d[rule]["worthy"] is False
        assert d[rule]["worthy_hypothetical"] is True
    assert d["differs"] is False


def test_worthy_real_unknown_keeps_computed_worthy() -> None:
    d = _worthy_decision()
    assert d["worthy_real"] is None
    assert d["old"]["worthy"] is True and d["old"]["worthy_hypothetical"] is True


def test_differs_uses_hypothetical_worthy() -> None:
    d = m.make_decision(
        T0,
        plan_benefit=None,
        value_old=0.01,
        value_new=0.5,
        threshold=0.5,
        worthy_threshold=0.05,
        window_ok=True,
        protects=False,
        actual_write=False,
        window_key="w1",
        worthy_real=False,
    )
    assert d["old"]["worthy"] is d["new"]["worthy"] is False
    assert d["old"]["worthy_hypothetical"] != d["new"]["worthy_hypothetical"]
    assert d["differs"] is True


def _replay(quarters, reserve_of):
    """Fold quarterly (kWh, SoC) points as 900 one-second samples at kwh*4000 W."""
    rec = _open_day(level=71.0)
    now = T0 + timedelta(seconds=120)
    for kwh, soc in quarters:
        for _ in range(900):
            rec = m.fold_sample(rec, now, kwh * 4000.0, soc, reserve_of(soc), True)
            now += timedelta(seconds=1)
    return rec


def test_replay_reserve_below_rising_soc_does_not_fire_the_flag() -> None:
    # Reserve stays at 71 % while SoC climbs to 96 %: the battery covers the
    # house (0.163 kWh in total) without the reserve binding.
    quarters = [(0.0274, soc) for soc in (72.5, 75.0, 80.0, 88.0, 94.0, 96.0)]
    rec = _replay(quarters, lambda soc: 71.0)
    assert rec["discharge_kwh_above_reserve"] == pytest.approx(0.164, abs=0.001)
    assert rec["discharge_kwh_hold"] == 0.0
    assert rec["discharge_kwh_gap"] == 0.0
    flags = m.evaluate_flags(rec)
    assert flags["hold_discharge_above_leak"] is False


def test_replay_binding_reserve_still_fires_the_flag() -> None:
    # Reserve 71 %, SoC 71.5 %: the reserve binds, 0.15 kWh is hold discharge.
    rec = _replay([(0.05, 71.5)] * 3, lambda soc: 71.0)
    assert rec["discharge_kwh_hold"] == pytest.approx(0.15, abs=0.001)
    assert rec["discharge_kwh_hold_peak"] == pytest.approx(0.15, abs=0.001)
    assert rec["discharge_kwh_above_reserve"] == 0.0
    assert m.evaluate_flags(rec)["hold_discharge_above_leak"] is True


def test_binding_boundary_at_72_and_72_point_1() -> None:
    start = T0 + timedelta(seconds=120)
    edge = _feed(_open_day(level=71.0), start, 10, 71.0, soc=72.0)
    past = _feed(_open_day(level=71.0), start, 10, 71.0, soc=72.1)
    assert edge["discharge_kwh_hold"] > 0 and edge["discharge_kwh_above_reserve"] == 0
    assert past["discharge_kwh_hold"] == 0 and past["discharge_kwh_above_reserve"] > 0
