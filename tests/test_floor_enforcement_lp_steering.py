"""LP-steered hold step: the volatile floor hold is written and renewed (#2126).

Synthetic values only; same fake-inverter harness as the own-mode tests.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_POWER,
)
from custom_components.alpha_ems_manager.ems.execution.lp_floor_hold import (
    HOLD_EPSILON_KW,
    REASON_ABOVE_FLOOR,
    REASON_STEP_NOT_HOLD,
)
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP, _commanded_kw

from .test_floor_enforcement_own_mode import (
    _STATES,
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
)
from .test_floor_hold_gap import _arm_own_charge


def _lp(hass, reserve=None, *, kw=0.0, soc=11.0):
    coord = _coordinator(hass, reserve or _reserve(10, 30))
    coord.ems_live = SimpleNamespace(
        own_mode_active=False, source=SOURCE_LP, commanded_battery_kw=kw
    )
    coord._read_soc_percent = lambda: soc
    return coord


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_lp_hold_step_at_the_floor_writes_the_hold(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _lp(hass, reserve, soc=float(floor))
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    registers = fake.read_back()
    assert registers[DISPATCH_CUTOFF_SOC] == float(coord._floor_hold_percent())
    assert registers[DISPATCH_POWER] == 0.0
    assert fake.inverter_mode() == "dispatch"


async def test_the_cutoff_is_never_below_the_readback(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    coord = _lp(hass, soc=5.0)
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] >= coord._discharge_cutoff_readback()


async def test_above_the_floor_nothing_is_written(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    coord = _lp(hass, soc=80.0)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == REASON_ABOVE_FLOOR
    assert fake.total_writes == 0


@pytest.mark.parametrize("kw", [2.0, -2.0])
async def test_a_running_own_charge_or_discharge_writes_no_hold(
    hass: HomeAssistant, kw
) -> None:
    fake = _fake(hass)
    coord = _lp(hass, kw=kw, soc=11.0)
    await _arm_own_charge(hass, -kw)
    writes = fake.total_writes
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == REASON_STEP_NOT_HOLD
    assert fake.total_writes == writes


@pytest.mark.parametrize("kw", [2.0, -2.0])
async def test_a_charge_or_discharge_step_that_does_not_run_writes_the_hold(
    hass: HomeAssistant, kw
) -> None:
    """Path A: the step is planned, its start was refused, nothing runs."""
    fake = _fake(hass)
    coord = _lp(hass, kw=kw, soc=11.0)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert fake.read_back()[DISPATCH_POWER] == 0.0
    assert fake.inverter_mode() == "dispatch"


async def test_a_charge_following_our_own_hold_is_not_foreign(
    hass: HomeAssistant,
) -> None:
    _fake(hass)
    coord = _lp(hass, soc=11.0)
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    coord.ems_live.commanded_battery_kw = 3.0
    # The in-memory hold makes the dispatch ours: the ownership rule says
    # own_hold, never foreign, so the attempt reports the hold as held.
    coord._ownership_now = lambda snapshot, now: const.OWNERSHIP_OWN_HOLD
    later = NOW + timedelta(minutes=1)
    assert (
        await coord._async_enforce_floor_hold(later, _snapshot(hass))
        == const.FLOOR_ENFORCE_HELD
    )


async def test_the_hold_is_renewed_over_several_quarters(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _lp(hass, soc=11.0)
    for minute in range(0, 61):
        now = NOW + timedelta(minutes=minute)
        snap = _snapshot(hass)
        await coord._async_enforce_floor_hold(now, snap)
        await coord._async_renew_floor_hold(now, snap)
        assert fake.inverter_mode() == "dispatch"
    assert coord.sends > 1
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(coord._floor_hold_percent())


async def test_no_readback_writes_nothing(hass: HomeAssistant, monkeypatch) -> None:
    fake = _fake(hass)
    coord = _lp(hass, soc=11.0)
    monkeypatch.setattr(coord, "_discharge_cutoff_readback", lambda: None)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_NO_READBACK == "no_cutoff_readback"
    assert fake.total_writes == 0


async def test_a_run_means_busy_and_no_write(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    coord = _lp(hass)
    await _arm_own_charge(hass)
    writes = fake.total_writes
    coord.store = SimpleNamespace(execution_record={"x": 1})
    # The run armed (its record exists): the run decides the battery.
    coord._carried = SimpleNamespace(run_id="r", actionable_at=lambda now: True)
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_BUSY
    )
    assert fake.total_writes == writes


async def test_an_open_run_without_a_record_is_not_busy(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _lp(hass)
    # Its window is open but it never armed: it commands nothing (#2113).
    coord._carried = SimpleNamespace(run_id="r", actionable_at=lambda now: True)
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )


async def test_a_foreign_dispatch_yields_no_write(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    coord = _lp(hass)
    coord._ownership_now = lambda snapshot, now: const.OWNERSHIP_FOREIGN
    snap = SimpleNamespace(dispatch_active=True, dispatch_duration_minutes=30.0)
    before = fake.total_writes
    assert (
        await coord._async_enforce_floor_hold(NOW, snap)
        == const.FLOOR_ENFORCE_NOT_OWNED
    )
    assert fake.total_writes == before


async def test_lp_without_source_lp_is_not_steering(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    coord = _lp(hass, soc=11.0)
    coord.ems_live.source = "fallback"
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_NOT_OWN_MODE
    )
    assert fake.total_writes == 0


def test_the_runners_hold_step_is_within_the_epsilon() -> None:
    step = SimpleNamespace(charge_ac_kwh=0.0, discharge_ac_kwh=0.0)
    plan = SimpleNamespace(steps=[step])
    anchor = NOW
    kw = _commanded_kw(plan, anchor, anchor)
    assert kw is not None and abs(kw) <= HOLD_EPSILON_KW
    # A real charge step is not a hold.
    plan.steps = [SimpleNamespace(charge_ac_kwh=0.5, discharge_ac_kwh=0.0)]
    assert abs(_commanded_kw(plan, anchor, anchor)) > HOLD_EPSILON_KW
