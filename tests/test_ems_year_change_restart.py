"""Restart just after the year change: plan, reserve floor, regime, tax, day row.

A plan is stored at 2026-12-31T22:50Z and the integration restarts at 00:05
local on 1-1 (23:05Z). The restored plan steers from the first cycle with the
write floor, the regime is the post-netting one, the energy tax switches at
local midnight and the sealed 31-12 day row exists exactly once. Every value is
synthetic and the clock is the injected one of the harness.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    TariffOptions,
    tax_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import netting_active_at
from tests.ems.test_tariffs_calculator import AMS, BASE, calc, profile, registry
from tests.test_ems_finance_day_store import KEY, _restart, _row
from tests.test_ems_live_steering import (
    RESERVE_STATES,
    _outcome,
    _step,
)
from tests.test_restart_scenarios import FakeStore, run_rounds

STORED_AT = datetime(2026, 12, 31, 22, 50, tzinfo=UTC)
RESTART_AT = datetime(2027, 1, 1, 0, 5, tzinfo=AMS)  # 23:05Z
POLICY_FLOOR_PERCENT = 15.0
# Anchored at the 22:45Z quarter: the first charge starts at 23:00Z.
PLAN = _outcome(
    [_step(0), _step(1, 0.5), _step(2, 0.5), _step(3), _step(4), _step(5, 0.4)]
)


def _write_floor_kwh(state: str) -> float:
    return 4.0 if state == "on_raised" else 2.0


def _split_floors(coord: Any) -> None:
    """Policy floor 15 % next to the real write floor (lesson 9f4c9193)."""
    coord.data["battery_plan"].reserve.effective_min_soc_percent = POLICY_FLOOR_PERCENT


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_plan_reserve_floor_and_regime_survive_a_restart_past_new_year(state):
    store = FakeStore(None)
    # Three rounds end at 22:50Z, where the plan is persisted.
    before = run_rounds(
        store,
        [PLAN] * 3,
        state=state,
        start=STORED_AT - 2 * timedelta(minutes=15),
        mutate=_split_floors,
    )
    assert before.end == STORED_AT
    assert store.raw["solved_at"] == STORED_AT.isoformat()
    assert store.raw["plan_anchor"] == "2026-12-31T22:45:00+00:00"
    assert store.raw["battery_kwh"] == [0.0, 0.5, 0.5, 0.0, 0.0, 0.4]
    before_floor = before.rounds[-1].targets[0]["reserve_floor_kwh"]
    assert before_floor == _write_floor_kwh(state)  # never the 15 % policy value

    # Restart at 00:05 local on 1-1; the planner has no fresh plan yet.
    after = run_rounds(
        store, [None, PLAN], state=state, start=RESTART_AT, mutate=_split_floors
    )
    assert after.live.restart_source == "plan"
    assert after.steered == [True, True]
    assert after.live.source == "lp"
    assert after.rounds[0].targets[0]["plan_source"] == "lp"
    assert after.rounds[0].targets[0]["reserve_floor_kwh"] == before_floor
    assert after.rounds[0].targets[0]["reserve_floor_kwh"] == _write_floor_kwh(state)
    # The floor is read live: the policy value is not what the plan carries.
    reserve = after.coord.data["battery_plan"].reserve
    assert reserve.effective_min_soc_percent == POLICY_FLOOR_PERCENT
    assert reserve.rounded_write_floor_percent != POLICY_FLOOR_PERCENT

    block = _tariff_gate_block(after.coord, RESTART_AT.date())
    assert block["regime_today"] == "post_netting_2027"
    assert netting_active_at(date(2026, 12, 31))


def test_energy_tax_switches_at_local_midnight_of_the_year_change():
    assert tax_at(TariffOptions(), date(2026, 12, 31)) == 0.09161
    assert tax_at(TariffOptions(), date(2027, 1, 1)) == 0.08802

    reg = registry(profile(BASE))
    last_2026 = datetime(2026, 12, 31, 22, 45, tzinfo=UTC)  # 23:45 local
    first_2027 = datetime(2026, 12, 31, 23, 0, tzinfo=UTC)  # 00:00 local 1-1
    assert last_2026.astimezone(AMS).date() == date(2026, 12, 31)
    assert first_2027.astimezone(AMS).date() == date(2027, 1, 1)
    prices = []
    for start in (last_2026, first_2027):
        tax = tax_at(TariffOptions(), start.astimezone(AMS).date())
        (t,) = calc(reg, [0.1], [start], tax=tax)
        prices.append(t.import_price)
    assert prices[0] - prices[1] == pytest.approx((0.09161 - 0.08802) * 1.21)
    assert prices[0] - prices[1] == pytest.approx(0.004344, abs=1e-6)


async def test_the_sealed_year_end_day_row_exists_once_after_a_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = await _restart(hass)
    row = _row("2026-12-31", 3.0)
    assert store.put_row("2026-12-31", row) is True
    await store.async_flush()
    assert KEY in hass_storage

    again = await _restart(hass)
    assert again.days().count("2026-12-31") == 1
    assert again.get_row("2026-12-31") == row
    assert again.put_row("2026-12-31", _row("2026-12-31", 9.0)) is False
    assert again.days().count("2026-12-31") == 1
    assert again.get_row("2026-12-31") == row
