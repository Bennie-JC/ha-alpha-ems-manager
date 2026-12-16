"""The floor hold written after an HA restart, over every combination (#2113).

Synthetic values only. Three axes decide which lower bounds are known:

* the plan: unknown (no data yet), loading (data without a plan), known without
  a discharge floor, or known with one;
* the last hold: known (restored with the hold record) or unknown;
* the emergency reserve: read (a decision exists) or not read yet.

The reserve, the last hold and the plan floor all differ and all lie above the
read-back inverter cutoff, so each lower bound decides at least one case. The
written cutoff is never below ``max(rounded reserve if read, last hold if known,
rounded plan floor if known)``, and never below the read-back. With nothing
known, nothing is written below the read-back: no write at all while the plan
is unknown or loading, a hold at the read-back when the plan is known.

A restored hold is renewed (the vendor failsafe turned the dispatch off, so the
renewal writes the whole hold again); with no hold the enforce path writes one.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_ENABLE,
)

from .test_floor_enforcement_own_mode import NOW, _coordinator, _fake, _reserve
from .test_floor_enforcement_own_mode import _snapshot as _own_snapshot
from .test_floor_hold_restart_plan_floor import _cutoffs, _recording

READBACK = 10
RESERVE_FRAC = 0.154
RESERVE_CUTOFF = 17  # ceil(15.4) + 1
LAST_HOLD = 19  # a recorded hold is already a rounded cutoff
PLAN_FLOOR = 20.3
PLAN_CUTOFF = 22  # ceil(20.3) + 1
CONFIGURED_MIN = 5.0
# The hold written before the restart: a plan floor of 18 rounds to 19.
_PRE_RESTART_FLOOR = 18.0

_PLANS = ("unknown", "loading", "known-no-floor", "known-floor")


def _plan_data(plan: str):
    if plan == "unknown":
        return None
    if plan == "loading":
        return {}
    floor = None if plan == "known-no-floor" else PLAN_FLOOR
    return {"battery_plan": SimpleNamespace(reserve=_reserve(CONFIGURED_MIN, floor))}


def _expected_minimum(plan: str, hold_known: bool, reserve_read: bool) -> int | None:
    known = []
    if reserve_read:
        known.append(RESERVE_CUTOFF)
    if hold_known:
        known.append(LAST_HOLD)
    if plan == "known-floor":
        known.append(PLAN_CUTOFF)
    return max(known) if known else None


_CASES = [
    pytest.param(
        plan,
        hold_known,
        reserve_read,
        id=f"plan-{plan}-hold-{'known' if hold_known else 'unknown'}"
        f"-reserve-{'read' if reserve_read else 'not-read'}",
    )
    for plan in _PLANS
    for hold_known in (True, False)
    for reserve_read in (True, False)
]


async def _restart(hass: HomeAssistant, plan: str, hold_known: bool, reserve_read):
    fake = _fake(hass)
    fake.inverter_cutoff = float(READBACK)
    fake.publish_inverter_cutoff()
    coord = _coordinator(hass, _reserve(CONFIGURED_MIN, _PRE_RESTART_FLOOR))
    if hold_known:
        assert (
            await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
            == const.FLOOR_ENFORCE_WRITTEN
        )
        assert coord._floor_hold[0] == LAST_HOLD
        # The vendor failsafe turns the dispatch off after the restart.
        await hass.services.async_call(
            "input_boolean", "turn_off", {"entity_id": DISPATCH_ENABLE}, blocking=True
        )
    # The restart: the hold record survives (or there was none), the plan and the
    # reserve decision are in the state of this case.
    coord.data = _plan_data(plan)
    coord.entry = SimpleNamespace(
        data={}, options={const.CONF_EMERGENCY_RESERVE_ENABLED: True}
    )
    coord.emergency_reserve = (
        SimpleNamespace(enabled=True, current_reserve_frac=RESERVE_FRAC)
        if reserve_read
        else None
    )
    return fake, coord


@pytest.mark.parametrize(("plan", "hold_known", "reserve_read"), _CASES)
async def test_the_floor_written_after_a_restart(
    hass: HomeAssistant, record_property, plan, hold_known, reserve_read
) -> None:
    fake, coord = await _restart(hass, plan, hold_known, reserve_read)
    written = _recording(coord)
    later = NOW + timedelta(minutes=1)
    snapshot = _own_snapshot(hass)
    assert not snapshot.dispatch_active
    if hold_known:
        await coord._async_renew_floor_hold(later, snapshot)
    else:
        await coord._async_enforce_floor_hold(later, snapshot)
    cutoffs = _cutoffs(written)
    record_property("written", ",".join(f"{c:g}" for c in cutoffs) or "none")

    # Never below the read-back inverter cutoff, in any case.
    assert all(c >= READBACK for c in cutoffs), cutoffs
    assert all(c >= coord._discharge_cutoff_readback() for c in cutoffs), cutoffs
    expected = _expected_minimum(plan, hold_known, reserve_read)
    if expected is None:
        # Nothing known: no write while the plan is unknown or loading, and a hold
        # at the read-back once the plan is known.
        if plan in ("unknown", "loading"):
            assert cutoffs == []
        else:
            assert cutoffs == [float(READBACK)]
        return
    assert cutoffs, "a known floor must be held"
    assert min(cutoffs) >= expected, (cutoffs, expected)
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] >= expected
    assert coord._floor_hold is not None and coord._floor_hold[0] >= expected


# The three emergency-reserve states: (reserve decision present, reserve fraction).
_RELOAD_STATES = [
    pytest.param(False, None, id="off"),
    pytest.param(True, CONFIGURED_MIN / 100.0, id="on-not-raised"),
    pytest.param(True, RESERVE_FRAC, id="on-raised"),
]


@pytest.mark.parametrize(("reserve_read", "frac"), _RELOAD_STATES)
async def test_the_hold_is_unchanged_across_an_options_reload(
    hass: HomeAssistant, reserve_read, frac
) -> None:
    """A warm reload (#2249) only reclassifies the restart; the hold is as before.

    The restart is classified through the real ``_arm_restart`` with the unload
    token. The policy floor (configured minimum) differs from the plan's write
    floor; the written cutoff stays at or above the read-back and the known hold.
    """
    from .test_restart_reload_warm import T0, _arm, _coord, _marker, _token

    _fake_inverter, coord = await _restart(hass, "known-floor", True, reserve_read)
    if reserve_read:
        coord.emergency_reserve = SimpleNamespace(
            enabled=True, current_reserve_frac=frac
        )
    arm_coord, store = _coord(_token())
    live = await _arm(arm_coord, store, _marker(), T0)
    assert live.restart_source == "marker"
    cold_coord, cold_store = _coord()
    assert (await _arm(cold_coord, cold_store, _marker(), T0)).restart_source == "cold"

    written = _recording(coord)
    snapshot = _own_snapshot(hass)
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=1), snapshot)
    cutoffs = _cutoffs(written)
    assert CONFIGURED_MIN != PLAN_FLOOR
    assert cutoffs and all(c >= READBACK for c in cutoffs), cutoffs
    assert all(c >= coord._discharge_cutoff_readback() for c in cutoffs)
    assert min(cutoffs) >= PLAN_CUTOFF


@pytest.fixture(autouse=True)
def _soc_unknown(monkeypatch):
    """These tests pin the hold's floor and writes, not the release margins.

    An unreadable SoC keeps the protection (the hold is never dropped blind);
    the release and re-arm margins are pinned in test_floor_hold_release_above_floor.
    """
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    monkeypatch.setattr(AlphaEmsCoordinator, "_read_soc_percent", lambda self: None)
