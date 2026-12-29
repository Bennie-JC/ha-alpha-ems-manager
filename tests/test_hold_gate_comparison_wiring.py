# ruff: noqa: F811
"""Old against new hold-gate rule through the real coordinator (#5026).

Real ``_financial_reserve_handover`` via ``_async_backup_reserve_step`` (the
fixture of ``test_hold_not_executed``) and the real ``_step_mid_peak`` sample
path. Synthetic numbers only.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager import diagnostics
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
    assert rec["settled_old_eur"] == 1.35 and rec["settled_new_eur"] == 0.0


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
    await _step(env)
    mem = store._store
    assert mem.saves >= 1
    reloaded = _store(_MemStore(mem.data))
    await reloaded.async_load()
    env.coord.hold_gate_comparison_store = reloaded
    block = diagnostics._hold_gate_comparison_block(env.coord)
    assert block["available"] is True
    assert block["recent_days"][-1]["decisions"] == 1
    assert block["recent_days"][-1]["settled_old_eur"] == 1.35
    assert block["recent_days"][-1]["flags"]["new_rule_worse"] is True
    assert block["latest_decisions"][-1]["old_value_eur"] == 1.35
