# ruff: noqa: F811
"""Old against new hold-gate rule through the real coordinator (#5026).

Real ``_financial_reserve_handover`` via ``_async_backup_reserve_step`` (the
fixture of ``test_hold_not_executed``) and the real ``_step_mid_peak`` sample
path. Synthetic numbers only.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager import diagnostics
from custom_components.alpha_ems_manager.ems.insight import hold_gate_comparison as hgc
from custom_components.alpha_ems_manager.ems.insight.hold_settlement import (
    HoldDecision,
    encode_settlement,
    settle_hold,
)
from custom_components.alpha_ems_manager.ems_hold_gate_comparison_store import (
    HoldGateComparisonStore,
)

from .ems.integration.conftest import requires_solver
from .test_hold_not_executed import (  # noqa: F401  (env is a pytest fixture)
    START,
    _fresh_writer,
    _step,
    env,
)

pytestmark = requires_solver


class _MemStore:
    def __init__(self, data=None) -> None:
        self.data = data
        self.saves = 0

    async def async_load(self):
        return self.data

    def async_delay_save(self, func, delay) -> None:
        self.saves += 1
        self.data = func()


def _store(mem=None) -> HoldGateComparisonStore:
    store = HoldGateComparisonStore.__new__(HoldGateComparisonStore)
    store._store = mem or _MemStore()
    store.days = {}
    return store


def _setup(env, *, option=True, old=1.35, new=0.01, store=True):
    coord = env.coord
    coord.config = replace(coord.config, hold_value_cumulative=option)
    coord.decision_explanation = SimpleNamespace(benefit_eur=None)
    coord.holding_benefit = {"benefit_eur": old, "benefit_cumulative_eur": new}
    coord.hold_gate_comparison_store = _store() if store else None
    _fresh_writer(env, financial_today=0)
    return coord.hold_gate_comparison_store


def _runner_hold(env, hold_kwh=4.0, settled_kwh=1.0):
    """A hold the runner stored for today, made by the real ``settle_hold``."""
    q0, q1 = "2026-03-01T10:00:00+00:00", "2026-03-01T12:00:00+00:00"
    settlement = settle_hold(
        HoldDecision(q0, q1, 50.0, 49.0, hold_kwh),
        {q0: 0.10, q1: 0.30},
        0.02,
        90.0,
        max_dischargeable_kwh=settled_kwh,
    )
    entry = encode_settlement(settlement)
    env.coord.decision_day_store = SimpleNamespace(
        get_row=lambda _day: {"holds": [entry]}
    )
    return entry


def _today(store):
    assert len(store.days) == 1
    return next(iter(store.days.values()))


async def test_differing_outcome_is_recorded_once_per_pass(env) -> None:
    store = _setup(env, old=1.35, new=0.01)
    await _step(env)
    rec = _today(store)
    # One record per pass although the handover call below the gate also runs.
    assert rec["decisions"] == 1 and rec["differing"] == 1
    d = rec["recent"][-1]
    assert (d["old_value_eur"], d["new_value_eur"]) == (1.35, 0.01)
    assert d["threshold_eur"] == 0.02
    assert d["old"]["write"] is True and d["new"]["write"] is False
    # The live gate follows the new value (option on): skipped, nothing driven.
    assert d["driver"] == "none" and not env.writes
    # No settled hold yet: unknown, never 0.
    assert rec["settled_old_eur"] is None and rec["settled_new_eur"] is None


async def test_settled_eur_comes_from_settle_hold_for_both_rules(env) -> None:
    store = _setup(env, old=1.35, new=0.15)
    entry = _runner_hold(env)
    await _step(env)
    rec = _today(store)
    old, new = hgc.settle_rules(entry)
    assert rec["settled_old_eur"] == round(old, 6) and old > new > 0
    assert rec["settled_new_eur"] == round(new, 6)
    assert (rec["settled_holds"], rec["unsettled_holds"]) == (1, 0)


async def test_days_older_than_the_limit_are_dropped_from_memory(env) -> None:
    store = _setup(env, old=1.35, new=0.15)
    for i in range(hgc.MAX_DAYS + 5):
        key = f"2025-01-{i + 1:02d}" if i < 31 else f"2025-02-{i - 30:02d}"
        store.days[key] = hgc.new_day(key)
    await _step(env)
    assert len(store.days) == hgc.MAX_DAYS
    assert "2025-01-01" not in store.days


async def test_equal_outcome_is_not_differing_and_old_drives(env) -> None:
    store = _setup(env, old=1.35, new=0.15)
    await _step(env)
    rec = _today(store)
    assert rec["decisions"] == 1 and rec["differing"] == 0
    assert rec["recent"][-1]["driver"] == "old" and env.writes


async def test_unknown_benefit_records_none(env) -> None:
    store = _setup(env, old=None, new=None)
    await _step(env)
    d = _today(store)["recent"][-1]
    assert d["old"]["write"] is None and d["new"]["write"] is None
    assert d["old_value_eur"] is None and d["driver"] == "none"


async def test_option_off_records_nothing_and_block_unavailable(env) -> None:
    store = _setup(env, option=False)
    await _step(env)
    assert store.days == {}
    assert diagnostics._hold_gate_comparison_block(env.coord) == {"available": False}


async def test_block_absent_store_is_unavailable_and_writes_unchanged(env) -> None:
    _setup(env, old=1.35, new=0.15, store=False)
    await _step(env)
    with_none = list(env.writes)
    env.writes.clear()
    _setup(env, old=1.35, new=0.15)
    await _step(env)
    assert with_none and env.writes == with_none  # same writes with the block


async def test_physical_sample_fills_the_decision(env) -> None:
    store = _setup(env, old=1.35, new=0.15)
    coord = env.coord
    coord.config = replace(coord.config, execution_post_stop_peak_shadow=True)
    coord._applied_setpoint_kw = None
    await _step(env)
    coord._soc_and_reserve = lambda: (55.5, 50.0)
    for i in range(3):
        coord._step_mid_peak(
            START + timedelta(seconds=i + 1), lambda: (800.0, 0.0, 0.0)
        )
    rec = _today(store)
    d = rec["recent"][-1]
    assert d["reserve_readback_pct"] == 50.0 and d["discharge_w_max"] == 800.0
    assert d["soc_pct_min"] == 55.5 and rec["discharge_kwh_hold"] > 0


async def test_sampler_off_leaves_physical_fields_none(env) -> None:
    store = _setup(env, old=1.35, new=0.15)
    env.coord.config = replace(env.coord.config, execution_post_stop_peak_shadow=False)
    await _step(env)
    env.coord._step_mid_peak(START + timedelta(seconds=1), lambda: (800.0, 0.0, 0.0))
    d = _today(store)["recent"][-1]
    assert d["reserve_readback_pct"] is None and d["discharge_w_max"] is None


async def test_restart_reads_the_same_figures_from_diagnostics(env) -> None:
    store = _setup(env, old=1.35, new=0.01)
    _runner_hold(env)
    await _step(env)
    mem = store._store
    assert mem.saves >= 1
    reloaded = _store(_MemStore(mem.data))
    await reloaded.async_load()
    env.coord.hold_gate_comparison_store = reloaded
    block = diagnostics._hold_gate_comparison_block(env.coord)
    assert block["available"] is True
    assert block["recent_days"][-1]["decisions"] == 1
    assert block["recent_days"][-1]["settled_old_eur"] is not None
    assert block["recent_days"][-1]["flags"]["new_rule_worse"] is True
    assert block["latest_decisions"][-1]["old_value_eur"] == 1.35


async def test_refused_hold_is_recorded_once_with_its_reason(env) -> None:
    store = _setup(env, old=1.35, new=0.15)
    env.coord.decision_explanation = SimpleNamespace(benefit_eur=0.0)
    _fresh_writer(env, financial_today=2)
    await _step(env)
    rec = _today(store)
    assert len(rec["recent"]) == 1 and rec["decisions"] == 1
    d = rec["recent"][0]
    assert d["outcome"] == "refused"
    assert d["reason"] in ("hold_last_slot_reserved", "hold_budget_spent")
    assert d["driver"] == "none" and not env.writes
    assert getattr(env.coord, "_hold_gate_open", None) is None
    # The same decision again (next nudge) adds no row.
    for _ in range(3):
        env.coord._record_hold_gate_decision(
            START,
            datetime.fromisoformat(d["window"]),
            None,
            True,
            False,
            False,
            "refused",
            d["reason"],
        )
    assert len(_today(store)["recent"]) == 1
    block = diagnostics._hold_gate_comparison_block(env.coord)
    assert block["latest_decisions"][-1]["outcome"] == "refused"


async def test_refused_row_follows_a_changed_reason(env) -> None:
    store = _setup(env, old=1.35, new=0.15)
    until = START + timedelta(hours=2)
    for reason in ("hold_budget_spent", "hold_budget_spent", "hold_last_slot_reserved"):
        env.coord._record_hold_gate_decision(
            START, until, None, True, False, False, "refused", reason
        )
    reasons = [r["reason"] for r in _today(store)["recent"]]
    assert reasons == ["hold_budget_spent", "hold_last_slot_reserved"]


async def test_skipped_hold_carries_outcome_and_reason(env) -> None:
    store = _setup(env, old=1.35, new=0.01)
    await _step(env)
    rows = _today(store)["recent"]
    assert len(rows) == 1  # call count of the skip branch unchanged
    assert rows[0]["outcome"] == "skipped"
    assert rows[0]["reason"] in (
        "hold_too_short",
        "hold_below_min_benefit",
        "hold_benefit_unknown",
    )


async def test_written_hold_keeps_driver_and_outcome(env) -> None:
    store = _setup(env, old=1.35, new=0.15)
    await _step(env)
    d = _today(store)["recent"][-1]
    assert (d["outcome"], d["reason"], d["driver"]) == ("written", None, "old")


async def test_hold_in_place_records_no_write_needed(env) -> None:
    store = _setup(env, old=1.35, new=0.15)
    await _step(env)  # writes the raise
    assert env.writes
    env.hub.value = env.writes[-1]["value"]
    writes = len(env.writes)
    await _step(env, START + timedelta(minutes=1))
    assert len(env.writes) == writes
    rows = _today(store)["recent"]
    assert rows[-1]["outcome"] == "no_write_needed" and rows[-1]["reason"] is None
    assert rows[-1]["driver"] == "none"
    await _step(env, START + timedelta(minutes=2))
    assert len(_today(store)["recent"]) == len(rows)  # deduplicated


async def test_option_off_records_no_refused_row(env) -> None:
    store = _setup(env, option=False)
    env.coord.decision_explanation = SimpleNamespace(benefit_eur=0.0)
    _fresh_writer(env, financial_today=2)
    await _step(env)
    assert store.days == {}
