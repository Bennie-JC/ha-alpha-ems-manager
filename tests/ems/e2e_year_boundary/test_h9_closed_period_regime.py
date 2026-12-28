"""H9 of the year-boundary e2e proof: a closed 2026 day never changes.

Seals 31-12-2026 and 1-1-2027 through the real integration (harness run), then
proves that nothing of the 2026 day moves: the stored row (every field and its
regime), the week split, ``last_7_days`` per regime and the trailing window, also
after a changed 2027 energy tax, a restart and a registry reload. A missing day
stays ``None``, never 0. A last test pins that the battery plan of a fixed night
problem is identical across two solves (the finance modules never feed the planner).

Inputs are public prices and the seeded synthetic profile; nothing in
``custom_components/`` is patched.
"""

from __future__ import annotations

import copy
import dataclasses
import datetime as dt

from custom_components.alpha_ems_manager.const import CONF_ENERGY_TAX_EUR_KWH
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    NUMERIC_FIELDS,
    aggregate,
    decode_row,
)
from custom_components.alpha_ems_manager.ems.insight.return_levels import (
    _BASELINE,
    _LEVELS,
    return_levels,
)
from custom_components.alpha_ems_manager.ems.tariffs.gate import (
    REGIME_NETTING,
    REGIME_POST_NETTING,
)
from custom_components.alpha_ems_manager.ems_runtime.missed import regime_of

from . import harness as h

NYE = dt.date(2026, 12, 31)
NEW_YEAR = dt.date(2027, 1, 1)
WEEK = "2026-W53"
_LEVEL_NAMES = tuple(name for name, _ in _LEVELS)
_LEVEL_ATTRS = tuple(attr for _, attr in _LEVELS)
_LEVEL_ATTRS += (_BASELINE, "cash_saving_eur", "planned_net_cost_eur")


async def _seal_both(harness):
    """Run until both days are sealed (the 2-1 00:00 round) and return the store."""
    await harness.run_rounds(h.ROUNDS + 2)
    store = harness.coordinator.finance_day_store
    assert store.days() == [NYE.isoformat(), NEW_YEAR.isoformat()]
    return store


def _decoded(store):
    return [decode_row(r) for r in store.rows()]


async def test_h9_closed_day_keeps_row_regime_and_aggregates(harness, hass):
    store = await _seal_both(harness)
    nye_before = copy.deepcopy(store.get_row(NYE.isoformat()))
    rows_before = _decoded(store)
    week_before = aggregate(rows_before, "week")
    levels_before = return_levels(rows_before, regime_of=regime_of)

    # AC-2: the stored regime of each day.
    assert nye_before["regime"] == REGIME_NETTING
    assert store.get_row(NEW_YEAR.isoformat())["regime"] == REGIME_POST_NETTING

    # AC-3: the ISO week is split per regime, one cell each, summed per regime.
    assert set(week_before) == {
        f"{WEEK}:{REGIME_NETTING}",
        f"{WEEK}:{REGIME_POST_NETTING}",
    }
    nye, new_year = rows_before
    for regime, row in ((REGIME_NETTING, nye), (REGIME_POST_NETTING, new_year)):
        cell = week_before[f"{WEEK}:{regime}"]
        assert cell["days"] == 1
        for name in NUMERIC_FIELDS:
            assert cell[name] == getattr(row, name)
    assert levels_before["last_7_days"]["regime"] == REGIME_POST_NETTING
    assert levels_before["last_7_days"]["days"] == 1
    assert levels_before["last_7_days"]["excluded_other_regime_days"] == 1
    by_regime = levels_before["last_7_days_by_regime"]
    assert set(by_regime) == {REGIME_NETTING, REGIME_POST_NETTING}
    assert [by_regime[r]["days"] for r in (REGIME_NETTING, REGIME_POST_NETTING)] == [
        1,
        1,
    ]
    assert by_regime[REGIME_NETTING]["window"] == f"{NYE}/{NYE}"

    # AC-1: a changed 2027 energy tax, a restart and a registry reload (the entry
    # reload re-resolves the tariff registry) leave the 31-12 row untouched.
    entry = harness.entry
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_ENERGY_TAX_EUR_KWH: 0.25}
    )
    await harness.restart_ha()
    await harness.run_rounds(8)
    store = harness.coordinator.finance_day_store
    assert store.get_row(NYE.isoformat()) == nye_before
    assert store.get_row(NYE.isoformat())["regime"] == REGIME_NETTING
    rows_after = _decoded(store)
    assert rows_after[0] == rows_before[0]
    # AC-2 after the restart: the 1-1 row still stores its own regime.
    assert store.get_row(NEW_YEAR.isoformat())["regime"] == REGIME_POST_NETTING
    assert (
        aggregate(rows_after, "week")[f"{WEEK}:{REGIME_NETTING}"]
        == week_before[f"{WEEK}:{REGIME_NETTING}"]
    )
    assert (
        return_levels(rows_after, regime_of=regime_of)["last_7_days_by_regime"][
            REGIME_NETTING
        ]
        == by_regime[REGIME_NETTING]
    )


async def test_h9_trailing_window_uses_sealed_values_of_the_current_regime(harness):
    store = await _seal_both(harness)
    coord = harness.coordinator
    sealed = {NYE: 3.0, NEW_YEAR: 5.0}
    for day, benefit in sealed.items():
        record = coord.store.get_or_create(day, h.AMS)
        record.final_benefit = {"v": benefit}
    today = dt.date(2027, 1, 2)
    result = coord._trailing_benefit(today, 30)
    # Only the 1-1 day (regime of today) counts, at its own sealed value.
    assert result == {"total_eur": 5.0, "days": 1, "regime": REGIME_POST_NETTING}
    # The 31-12 row is never revalued: a stored 2026 regime keeps it out.
    assert store.get_row(NYE.isoformat())["regime"] == REGIME_NETTING
    # AC-4: a day without a sealed value is skipped, never counted as 0.
    coord.store.get_or_create(NEW_YEAR, h.AMS).final_benefit = None
    assert coord._trailing_benefit(today, 30)["days"] == 0


async def test_h9_missing_day_stays_none_in_every_aggregate(harness):
    store = await _seal_both(harness)
    nye, new_year = _decoded(store)
    # The 1-1 day lost every money figure: a missing day, not a day worth 0.
    blank = dict.fromkeys((*NUMERIC_FIELDS, *_LEVEL_ATTRS))
    gap = dataclasses.replace(new_year, **blank)
    rows = [nye, gap]
    expected_keys = {
        "week": {f"{WEEK}:{REGIME_NETTING}", f"{WEEK}:{REGIME_POST_NETTING}"},
        "month": {"2026-12", "2027-01"},
        "year": {"2026", "2027"},
    }
    gap_cell = {"week": f"{WEEK}:{REGIME_POST_NETTING}", "month": "2027-01"}
    gap_cell["year"] = "2027"
    for by, keys in expected_keys.items():
        cells = aggregate(rows, by)
        assert set(cells) == keys, by  # the cells under test really exist
        for name in NUMERIC_FIELDS:
            assert cells[gap_cell[by]][name] is None, (by, name)
        # The sealed 2026 day is untouched by the gap next to it.
        old_cell = next(c for k, c in cells.items() if "2026" in k)
        assert old_cell["actual_net_cost_eur"] == nye.actual_net_cost_eur
        assert old_cell["actual_net_cost_eur"] is not None

    # Only the gap day in scope: every level, saving and gap stays exactly None.
    levels = return_levels([gap], regime_of=regime_of)
    for scope in ("day", "last_7_days", "month"):
        block = levels[scope]
        assert block["days"] == 1, scope
        for key in (
            *(f"{name}_cost_eur" for name in _LEVEL_NAMES),
            *(f"{name}_saving_eur" for name in _LEVEL_NAMES),
            "plan_gap_eur",
            "saving_vs_no_battery_eur",
            "saving_vs_plain_self_consumption_eur",
        ):
            assert key in block, (scope, key)
            assert block[key] is None, (scope, key)
    for scope in levels["last_7_days_by_regime"].values():
        assert scope["plan_gap_eur"] is None
    # No day at all: nothing is published as 0 either.
    empty = return_levels([], regime_of=regime_of)
    assert empty["last_7_days"]["days"] == 0
    assert empty["last_7_days"]["plan_gap_eur"] is None


def _plan_signature(problem):
    """Battery rows, hold rows, reserve and device intents of one real solve."""
    from custom_components.alpha_ems_manager.ems_runner import solve_joint

    plan = solve_joint(problem, time_limit_s=10.0)
    rows = [(s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh) for s in plan.steps]
    hold = [
        s.step for s in plan.steps if s.charge_ac_kwh == 0 and s.discharge_ac_kwh == 0
    ]
    reserve = (problem.battery.min_soc_frac, min(s.soc_kwh for s in plan.steps))
    return rows, hold, reserve, plan.intents


def test_h9_battery_plan_is_unchanged_by_the_finance_modules(monkeypatch):
    """AC-5: same night problem, finance modules on (with the regime forced)
    versus off: identical charge, discharge, hold rows, reserve and intents.

    Pattern of ``test_default_config_battery_plan_is_unchanged_on_a_night_fixture``.
    The finance side really varies: "off" makes every finance reader raise, "on"
    runs them over sealed rows under a forced regime first.
    """
    from custom_components.alpha_ems_manager import ems_bridge
    from custom_components.alpha_ems_manager.ems.insight import (
        day_history,
    )
    from custom_components.alpha_ems_manager.ems.insight import (
        return_levels as levels_module,
    )
    from custom_components.alpha_ems_manager.ems_runtime import missed
    from tests.test_ems_bridge import _snap

    def problem():
        return ems_bridge.build_problem_inputs(_snap()).inputs.problem

    baseline = _plan_signature(problem())
    assert any(r[0] > 0 or r[1] > 0 for r in baseline[0]), "fixture has battery rows"
    assert baseline[1], "fixture has hold rows"

    def forbidden(*_a, **_k):
        raise AssertionError("the planner must not read a finance module")

    # Off: the finance readers are unreachable while the plan is built and solved.
    for owner, name in (
        (day_history, "aggregate"),
        (day_history, "decode_row"),
        (levels_module, "return_levels"),
        (missed, "regime_of"),
    ):
        monkeypatch.setattr(owner, name, forbidden)
    assert _plan_signature(problem()) == baseline
    monkeypatch.undo()

    # On: finance runs over sealed-looking rows with the regime forced, then plan.
    monkeypatch.setattr(missed, "_regime_of", lambda d: REGIME_NETTING)
    day = dt.date(2026, 12, 31)
    row = day_history.FinanceDay(date=day.isoformat(), regime=REGIME_POST_NETTING)
    aggregate([row], "week")
    return_levels([row], regime_of=lambda d: REGIME_NETTING)
    assert _plan_signature(problem()) == baseline

    # Sensitivity: the comparison itself goes red when a value leaks into the plan.
    base = problem()
    # A finance value leaking into the plan inputs (here: the start SoC).
    leaky = dataclasses.replace(base, soc0_kwh=base.soc0_kwh + 1.0)
    assert _plan_signature(leaky) != baseline
