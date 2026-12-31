"""The backup reserve and its writer stay as they are under a price outage.

On ``stale_prices`` and ``no_prices`` the runner enters the inserter's own mode
and publishes no target. That stops plan-driven recovery charging, and it is
intended: a plan built on missing or old prices is not executed. It must not
touch the reserve: ``_reserve_percent_now`` reads the emergency reserve only,
so the value handed to ``BackupReserveWriter`` (and what the writer then does)
equals that of a priced round in the same emergency-reserve state.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.alpha_ems_manager.const import EMS_MAX_PRICE_AGE_MINUTES
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from tests.test_backup_reserve_failsafe import _coordinator, _writer
from tests.test_backup_reserve_writer import FakeHub
from tests.test_ems_stale_and_modelled_inputs import (
    _guard,
    _live_coord,
    _run_live,
    _step,
    confirmed_tariffs,  # noqa: F401
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")

NOW_UTC = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
# A fixed monotonic clock: the writer derives persisted deadlines from it.
MONO = 5000.0
STATES = ("off", "on_not_raised", "raised", "released")
# reason -> the reason the runner reports. ``no_prices`` reaches the runner as a
# missing plan (the bridge returns no inputs, so there is no outcome).
REASONS = {"stale_prices": "stale_prices", "no_prices": "lp_missing"}


def _live_round(state: str, reason: str | None):
    """Run the real live-target round; ``reason`` None is a priced round."""
    live_state = "off" if state == "off" else "on"
    coord = _live_coord(live_state, 30.0, (), [_step(0, 0.5), _step(1), _step(2)])
    if reason == "stale_prices":
        coord.ems_shadow.input_guard = _guard(prices_age=EMS_MAX_PRICE_AGE_MINUTES + 1)
    elif reason == "no_prices":
        coord.ems_shadow.async_run = AsyncMock(return_value=None)
    return coord, _run_live(coord, live_state)


def _wired(state: str, hub: FakeHub, live):
    """A coordinator whose reserve value and step are the real methods."""
    writer = _writer(hub)
    coord = _coordinator(writer)
    decision = (
        None
        if state == "off"
        else SimpleNamespace(
            enabled=True,
            current_reserve_frac=0.2,
            risk=SimpleNamespace(level=0, reason_code=""),
        )
    )
    coord.emergency_reserve = decision
    # Share the runner's state, so a reserve that followed it would show.
    coord.ems_live = live.ems_live
    coord.ems_shadow = live.ems_shadow
    coord._reserve_percent_now = AlphaEmsCoordinator._reserve_percent_now.__get__(coord)
    # #5361: the step reads the live SoC at dispatch; none known here.
    coord._read_soc_percent = lambda: None
    return coord, writer


def _financial(state: str) -> dict:
    if state != "raised":
        return {}
    mono = MONO
    return {
        "financial_target": 80.0,
        "financial_until": mono + 3600.0,
        "soc_pct": 90.0,
        "financial_benefit_eur": None,
    }


async def _writer_round(state: str, live):
    """Prepare the writer state, run the live round, then the real step."""
    hub = FakeHub()
    hub.value = 20
    coord, writer = _wired(state, hub, live)
    seen: list = []
    real_step = writer.async_step

    async def spy(**kw):
        seen.append(kw["reserve_pct"])
        await real_step(**kw)

    writer.async_step = spy
    mono = MONO
    day = NOW_UTC.date().isoformat()
    if state in ("raised", "released"):
        await real_step(
            now=mono,
            day=day,
            now_iso=NOW_UTC.isoformat(),
            option_on=True,
            release_enabled=True,
            hub_set=True,
            reserve_pct=20.0,
            cutoff_pct=None,
            outage_suspected=False,
            **_financial("raised"),
        )
        if state == "released":
            writer.drop_financial()
    await coord._async_run_backup_reserve_step(
        writer, NOW_UTC, **_financial(state if state == "raised" else "x")
    )
    return seen, list(hub.writes), writer.to_dict(), writer.mismatch


def _outcome_of(state: str, reason: str | None):
    live = _live_round(state, reason)  # sync: it runs its own event loop
    return (live, *asyncio.run(_writer_round(state, live[0])))


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("reason", list(REASONS))
def test_outage_leaves_reserve_pct_writer_target_and_mismatch_unchanged(
    state, reason, monkeypatch
):
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "read_discharge_cutoff_percent", lambda hass: 10.0)
    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: MONO))
    (priced_coord, priced_out), p_seen, p_writes, p_state, p_mm = _outcome_of(
        state, None
    )
    (coord, out), seen, writes, wstate, mm = _outcome_of(state, reason)

    # Control: the priced round publishes the recovery target and stays on the LP.
    assert len(priced_out) == 1 and priced_coord.ems_live.source == "lp"
    # AC-3: no target, own mode with the reason.
    assert out == ()
    assert coord.ems_live.own_mode_active
    assert coord.ems_live.reason == REASONS[reason]
    # AC-1/AC-2: the reserve value reaching the writer is the priced round's.
    assert seen == p_seen and len(seen) == 1
    assert seen[0] == (None if state == "off" else pytest.approx(20.0))
    # AC-4: the writer's registers, persisted state and mismatch are the same.
    assert writes == p_writes
    assert wstate == p_state
    assert mm == p_mm
    for _address, level in writes:
        assert level >= 10  # never below the owner's 10 % cutoff


def test_stopped_recovery_charge_is_the_intended_outage_behaviour():
    # AC-5: under an outage the plan-driven recovery grid charge is NOT
    # published, by design: the plan is built on missing or old prices and is
    # not executed. Only that stops. The reserve itself stays as is (see above).
    _, priced = _live_round("on_not_raised", None)
    assert priced and priced[0]["purchase_class"] == "reserve_recovery_buy"
    for reason in REASONS:
        coord, out = _live_round("on_not_raised", reason)
        assert out == () and coord.ems_live.own_mode_active


def test_the_real_bridge_reports_no_prices_without_prices():
    from custom_components.alpha_ems_manager import ems_bridge as bridge
    from tests.test_ems_bridge import _snap

    res = bridge.build_problem_inputs(_snap(market_prices=(), tariff=None))
    assert res.inputs is None and res.reason == bridge.NO_PRICES
