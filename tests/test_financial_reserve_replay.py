"""Replay of the overnight charge-and-hold sequence through the real handover.

Synthetic data only. The plan charges from the grid in three quarters with holds
between them, then holds until a valuable afternoon discharge. The replay drives
every quarter through the real coordinator reserve step
(``_financial_reserve_handover`` -> ``financial_reserve_target`` -> the real
``BackupReserveWriter``) with a fixed clock and the fake register sink of the
shared fixture.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from freezegun import freeze_time

from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.alphaess_device import (
    BACKUP_RESERVE_WRITE_REGISTER,
)
from custom_components.alpha_ems_manager.backup_reserve import (
    FINANCIAL_MAX_RAISE_S,
    FINANCIAL_MAX_WRITES_PER_DAY,
    MAX_WRITES_PER_DAY,
)
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    lp_series_rows,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_backup_reserve_startup_path import setup  # noqa: F401
from .test_financial_reserve_handover import (
    _CHARGE_AC_KWH,
    _plan_step,
    _real_step_setup,
)

_ANCHOR = datetime(2026, 12, 19, 23, 30, tzinfo=UTC)
_CHARGE_QUARTERS = (1, 5, 8)  # 23:45, 00:45 and 01:30 (dwell needs two holds)
_FIRST_DISCHARGE = 60  # 14:30
_LAST_DISCHARGE = 66  # 16:15 is the end of this row
_STEPS = 68
_PLAN_BENEFIT_EUR = 0.5  # known benefit of the hold and of the charge
_SOC_GAIN_PCT = 8.0  # per charge quarter on the 10 kWh stand-in


def _replay_view(
    anchor: datetime = _ANCHOR,
    charge_quarters: tuple[int, ...] = _CHARGE_QUARTERS,
    first_discharge: int = _FIRST_DISCHARGE,
    last_discharge: int = _LAST_DISCHARGE,
    steps_n: int = _STEPS,
    soc_gain_kwh: float = 0.8,
) -> LpPlanView:
    steps = []
    soc_kwh = 3.0
    for i in range(steps_n):
        if i in charge_quarters:
            steps.append(_plan_step(i, charge=_CHARGE_AC_KWH))
        elif first_discharge <= i <= last_discharge:
            steps.append(_plan_step(i, discharge=1.0))
        else:
            steps.append(_plan_step(i))
        if i in charge_quarters:
            soc_kwh += soc_gain_kwh
        steps[-1].soc_kwh = soc_kwh
    import_price = tuple(0.30 if i in charge_quarters else 0.28 for i in range(steps_n))
    export_price = tuple(
        0.38 if first_discharge <= i <= last_discharge else 0.05 for i in range(steps_n)
    )
    return LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=tuple(steps), simultaneous_steps=()),
        import_price=import_price,
        export_price=export_price,
        load_kwh=(0.1,) * steps_n,
        pv_kwh=(0.0,) * steps_n,
        soc0_kwh=3.0,
    )


def _clean_writer(s, emergency) -> None:
    """No raise in place, nothing written today, the inverter at the floor."""
    w = s.coord.backup_reserve
    w.drop_financial()
    w._fin_raised = False
    w._clear_released()
    w._real.today = 0
    w._real.financial_today = 0
    w._real.financial_reassert_today = 0
    w._real.financial_end_today = 0
    w._real.last_at = None
    floor = int(emergency if emergency is not None else 10)
    s.hub.value = floor
    w.readback_pct = float(floor)
    w._real.last_level = floor


async def _replay(
    s,
    emergency,
    *,
    until_discharge: bool = False,
    anchor: datetime = _ANCHOR,
    charge_quarters: tuple[int, ...] = _CHARGE_QUARTERS,
    first_discharge: int = _FIRST_DISCHARGE,
    last_discharge: int = _LAST_DISCHARGE,
    steps_n: int = _STEPS,
    soc_gain_pct: float = _SOC_GAIN_PCT,
    soc_gain_kwh: float = 0.8,
) -> dict:
    """Run every quarter; return the per-quarter evidence.

    ``until_discharge`` asserts no end and a raised reserve in every hold quarter
    up to the valuable discharge; otherwise only up to the 12 h raise limit.
    """
    soc = [60.4]
    view = _replay_view(
        anchor, charge_quarters, first_discharge, last_discharge, steps_n, soc_gain_kwh
    )
    _real_step_setup(s, view, soc, emergency)
    _clean_writer(s, emergency)
    rows = lp_series_rows(view, None, True)
    actions = [r["action"] for r in rows]
    assert [i for i, a in enumerate(actions) if a == "charge"] == list(charge_quarters)
    writer = s.coord.backup_reserve
    ends = 0
    last_end_counter = writer.snapshot()["writes_today_financial_end"]
    held = {}
    ends_in_window = 0
    cap_end = (
        datetime.max.replace(tzinfo=UTC)
        if until_discharge
        else anchor + timedelta(minutes=1, seconds=FINANCIAL_MAX_RAISE_S)
    )
    max_fin = max_total = 0
    writes_prev = len(s.hub.writes)
    anchor_prev = None
    first_cap = anchor + timedelta(seconds=FINANCIAL_MAX_RAISE_S)
    charge_fin_writes = 0
    refresh_at: list[int] = []
    until_seen: list[int] = []
    for i in range(first_discharge):
        now = anchor + timedelta(minutes=15 * i + 1)
        s.coord.decision_explanation = SimpleNamespace(
            action=actions[i], benefit_eur=_PLAN_BENEFIT_EUR
        )
        with freeze_time(now):
            await s.coord._async_backup_reserve_step(now)
        counters = writer.snapshot()
        end_counter = counters["writes_today_financial_end"]
        # A new day resets the counter: count only increases.
        ends += (
            end_counter
            if end_counter < last_end_counter
            else end_counter - last_end_counter
        )
        last_end_counter = end_counter
        max_fin = max(max_fin, counters["writes_today_financial"])
        max_total = max(max_total, counters["writes_today"])
        assert counters["writes_today_financial"] <= FINANCIAL_MAX_WRITES_PER_DAY, i
        assert counters["writes_today"] <= MAX_WRITES_PER_DAY, i
        # The daily counters reset at midnight: count the register writes.
        new_writes = len(s.hub.writes) - writes_prev
        writes_prev = len(s.hub.writes)
        if new_writes and i in charge_quarters:
            charge_fin_writes += new_writes
        # The refresh is the new anchor of the raise after the 12 h limit: the
        # level is unchanged, so no register write is needed, but the end moves
        # and stays at most FINANCIAL_MAX_RAISE_S after the refresh.
        anchor_now = s.coord._financial_anchor
        if (
            anchor_now != anchor_prev
            and anchor_now is not None
            and anchor_prev is not None
            and now >= first_cap
        ):
            refresh_at.append(i)
            until = datetime.fromisoformat(counters["financial_until"])
            assert until <= now + timedelta(seconds=FINANCIAL_MAX_RAISE_S)
            assert new_writes == 0, "the refresh needs no extra write"
        anchor_prev = anchor_now
        until_raw = counters.get("financial_until")
        if until_raw and anchor_now is not None:
            # Each raise ends at most the 12 h limit after it was written.
            assert datetime.fromisoformat(until_raw) <= anchor_now + timedelta(
                seconds=FINANCIAL_MAX_RAISE_S
            ), i
            until_seen.append(i)
        if now < cap_end:
            ends_in_window = ends
            assert ends == 0, f"financial_end written in quarter {i}"
        if actions[i] == "hold" and now < cap_end:
            held[i] = writer.financial_raised_level
            assert held[i] is not None, f"reserve not raised in quarter {i}"
        if i in charge_quarters:
            soc[0] += soc_gain_pct
    addresses = {a for a, _ in s.hub.writes}
    assert addresses <= {BACKUP_RESERVE_WRITE_REGISTER}
    return {
        "ends": ends_in_window,
        "max_fin": max_fin,
        "max_total": max_total,
        "held": held,
        "charge_fin_writes": charge_fin_writes,
        "refresh_at": refresh_at,
        "until_seen": until_seen,
    }


@pytest.mark.parametrize("emergency", [None, 20.0, 40.0])
async def test_overnight_charge_and_hold_sequence_is_never_released(
    setup,  # noqa: F811
    monkeypatch,
    emergency,
) -> None:
    """No end and a raised reserve in every hold quarter up to the 12 h limit."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    out = await _replay(setup, emergency)
    assert out["ends"] == 0
    assert out["max_fin"] <= FINANCIAL_MAX_WRITES_PER_DAY
    assert out["max_total"] <= MAX_WRITES_PER_DAY
    assert all(level is not None for level in out["held"].values())


@pytest.mark.parametrize("emergency", [None, 20.0, 40.0])
async def test_hold_lasts_until_the_valuable_discharge(
    setup,  # noqa: F811
    monkeypatch,
    emergency,
) -> None:
    """The full incident expectation: no end and a held reserve until 14:30."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    out = await _replay(setup, emergency, until_discharge=True)
    assert out["ends"] == 0
    assert all(level is not None for level in out["held"].values())
    # The write budget holds after every quarter (asserted in the replay), the
    # charge quarters spend at most one financial write and the 12 h limit is
    # followed by exactly one refresh write.
    assert out["max_fin"] <= FINANCIAL_MAX_WRITES_PER_DAY
    assert out["max_total"] <= MAX_WRITES_PER_DAY
    assert out["charge_fin_writes"] <= 1
    assert len(out["refresh_at"]) == 1


async def test_replay_fails_without_the_keep_through_charge_decision(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """Mutation: the keep-through-charge decision of #3480 reverted.

    ``_financial_keep_for_charge`` used to release a startable charge row even
    when another hold follows inside the cap; the replay must notice.
    """
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    monkeypatch.setattr(mod, "next_hold_window", lambda *a, **k: None)
    with pytest.raises(AssertionError, match="financial_end written in quarter"):
        await _replay(setup, 20.0)


async def test_replay_fails_without_keep_through_charge(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """Mutation (a): the charge-following keep reverted spends the slots."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    monkeypatch.setattr(mod, "charge_before_discharge", lambda *a, **k: False)
    with pytest.raises(AssertionError):
        await _replay(setup, 20.0, until_discharge=True)


async def test_replay_fails_without_refresh_at_the_cap(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """Mutation (b): no refresh at the cap leaves the reserve released."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    monkeypatch.setattr(mod, "next_value_discharge", lambda *a, **k: None)
    with pytest.raises(AssertionError):
        await _replay(setup, 20.0, until_discharge=True)


async def test_cap_releases_when_no_discharge_is_ahead(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """No value discharge ahead: no refresh write, the raise ends at the cap."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    monkeypatch.setattr(mod, "next_value_discharge", lambda *a, **k: None)
    out = await _replay(setup, 20.0)  # asserts no end up to the cap
    assert out["refresh_at"] == []
    writer = setup.coord.backup_reserve
    assert writer.financial_raised_level is None  # released at the cap


async def test_no_refresh_when_the_slot_is_spent(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """A spent daily slot budget gives no refresh and no extra write."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    writer = setup.coord.backup_reserve
    monkeypatch.setattr(
        type(writer), "financial_raise_allowed", lambda self, w, t: False
    )
    with pytest.raises(AssertionError):
        await _replay(setup, 20.0, until_discharge=True)
    assert writer.snapshot()["writes_today_financial"] <= 2


# Winter cycle: a 12-quarter night charge (01:00-04:00 UTC), planned holds, then
# a valuable evening discharge 15 to 17 h after the charge start.
_WINTER_ANCHOR = datetime(2026, 12, 19, 0, 45, tzinfo=UTC)
_WINTER_CHARGE = tuple(range(1, 13))  # 01:00 .. 03:45
_WINTER_SOC_PCT = 2.5  # per charge quarter on the 10 kWh stand-in
_WINTER_SOC_KWH = 0.25


@pytest.mark.parametrize("peak_h", [15, 16, 17])
@pytest.mark.parametrize("emergency", [None, 20.0, 40.0])
async def test_winter_cycle_hold_lasts_until_the_evening_peak(
    setup,  # noqa: F811
    monkeypatch,
    emergency,
    peak_h,
) -> None:
    """12 charge quarters, holds, and one refresh at the 12 h limit, no early end."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    first = _WINTER_CHARGE[0] + 4 * peak_h  # quarters after the anchor
    # The whole cycle stays inside one UTC day: no daily-budget rollover occurs,
    # so the per-day counters are never reset by midnight during the replay.
    peak_start = _WINTER_ANCHOR + timedelta(minutes=15 * first)
    assert peak_start.date() == _WINTER_ANCHOR.date()
    out = await _replay(
        setup,
        emergency,
        until_discharge=True,
        anchor=_WINTER_ANCHOR,
        charge_quarters=_WINTER_CHARGE,
        first_discharge=first,
        last_discharge=first + 3,
        steps_n=first + 6,
        soc_gain_pct=_WINTER_SOC_PCT,
        soc_gain_kwh=_WINTER_SOC_KWH,
    )
    assert out["ends"] == 0  # no financial_end before the peak
    assert out["max_fin"] <= FINANCIAL_MAX_WRITES_PER_DAY
    assert out["max_total"] <= MAX_WRITES_PER_DAY
    assert out["charge_fin_writes"] <= 1  # at most one write during the charge
    assert len(out["refresh_at"]) == 1  # exactly one refresh after 12 h
    assert out["held"]  # planned holds exist
    assert all(level is not None for level in out["held"].values())
    assert out["until_seen"]  # the 12 h bound was checked on live raises
    # Every quarter between the charge end and the peak is a raised hold.
    assert set(out["held"]) >= set(range(_WINTER_CHARGE[-1] + 1, first))


async def test_winter_cycle_fails_without_refresh_at_the_cap(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """Mutation (b): without the refresh at the cap the winter replay is red."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    monkeypatch.setattr(mod, "next_value_discharge", lambda *a, **k: None)
    first = _WINTER_CHARGE[0] + 4 * 16
    with pytest.raises(AssertionError):
        await _replay(
            setup,
            20.0,
            until_discharge=True,
            anchor=_WINTER_ANCHOR,
            charge_quarters=_WINTER_CHARGE,
            first_discharge=first,
            last_discharge=first + 3,
            steps_n=first + 6,
            soc_gain_pct=_WINTER_SOC_PCT,
            soc_gain_kwh=_WINTER_SOC_KWH,
        )
