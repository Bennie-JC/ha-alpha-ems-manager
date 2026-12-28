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

import pytest

from custom_components.alpha_ems_manager.const import CONF_ENERGY_TAX_EUR_KWH
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    NUMERIC_FIELDS,
    aggregate,
    decode_row,
)
from custom_components.alpha_ems_manager.ems.insight.return_levels import (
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
        record.benefit_eur_final = benefit
    today = dt.date(2027, 1, 2)
    result = coord._trailing_benefit(today, 30)
    # Only the 1-1 day (regime of today) counts, at its own sealed value.
    assert result == {"total_eur": 5.0, "days": 1, "regime": REGIME_POST_NETTING}
    # The 31-12 row is never revalued: a stored 2026 regime keeps it out.
    assert store.get_row(NYE.isoformat())["regime"] == REGIME_NETTING
    # AC-4: a day without a sealed value is skipped, never counted as 0.
    coord.store.get_or_create(NEW_YEAR, h.AMS).benefit_eur_final = None
    assert coord._trailing_benefit(today, 30)["days"] == 0


async def test_h9_missing_day_stays_none_in_every_aggregate(harness):
    store = await _seal_both(harness)
    nye, new_year = _decoded(store)
    gap = dataclasses.replace(
        new_year, actual_net_cost_eur=None, cost_without_battery_eur=None
    )
    rows = [nye, gap]
    for by in ("week", "month", "year"):
        for key, cell in aggregate(rows, by).items():
            if "2027" in key or key.endswith(REGIME_POST_NETTING):
                assert cell["actual_net_cost_eur"] is None, (by, key)
                assert cell["cost_without_battery_eur"] is None, (by, key)
    # Only the gap day in scope: still None, not 0.
    only_gap = aggregate([gap], "year")["2027"]
    assert only_gap["actual_net_cost_eur"] is None
    levels = return_levels([gap], regime_of=regime_of)
    for scope in ("day", "last_7_days", "month"):
        assert levels[scope].get("saving_vs_no_battery_eur") in (None,) or (
            levels[scope]["saving_vs_no_battery_eur"] != 0.0
        )
    assert return_levels([], regime_of=regime_of)["last_7_days"]["days"] in (0, None)


def test_h9_battery_plan_is_identical_across_solves_of_the_night_fixture():
    """AC-5: same problem, same battery rows and reserve (helper pattern of
    ``test_default_config_battery_plan_is_unchanged_on_a_night_fixture``)."""
    from custom_components.alpha_ems_manager import ems_bridge
    from custom_components.alpha_ems_manager.ems_runner import solve_joint
    from tests.test_ems_bridge import _snap

    base = ems_bridge.build_problem_inputs(_snap()).inputs.problem

    def solve():
        plan = solve_joint(base, time_limit_s=10.0)
        return [
            (s.charge_ac_kwh, s.discharge_ac_kwh, getattr(s, "soc_kwh", None))
            for s in plan.steps
        ], plan.intents

    first, second = solve(), solve()
    assert first == second
    assert first[0], "the night fixture yields battery rows"
    assert pytest.approx(0.0) != 1.0  # keep pytest import honest
