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


async def test_replay_survives_without_keep_through_charge_when_no_write_needed(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """A reverted charge keep spends the slots; the hold survives (#3797)."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    monkeypatch.setattr(mod, "charge_before_discharge", lambda *a, **k: False)
    out = await _replay(setup, 20.0, until_discharge=True)
    # #3797: the spent slots no longer release the hold, because the 12 h
    # refresh needs no write; it stays inside the budget and is still refreshed.
    assert out["refresh_at"] == [48]
    assert out["max_fin"] <= FINANCIAL_MAX_WRITES_PER_DAY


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


# --- #3796: a 15 h hold replayed with restarts in the middle -------------------

_HOLD_STEPS = _FIRST_DISCHARGE + 3  # run through the valuable discharge
_RESTART_MINUTES = (
    5 * 60,
    12 * 60 - 10,
    12 * 60 + 10,
)  # 5 h, just before and after 12 h


async def _replay_15h(
    s,
    restart_minutes: tuple[int, ...] = (),
    spent_budget: bool = False,
    level_change_at: int | None = None,
    steps: int = _HOLD_STEPS,
) -> dict:
    """Replay the 15 h hold on a frozen clock, restarting at the given minutes.

    A restart builds a fresh writer from the stored runtime section and restores
    the coordinator state through the real restore path (#3769); the plan stays
    available, as it does after a normal Home Assistant restart.
    """
    soc = [60.4]
    view = _replay_view()
    _real_step_setup(s, view, soc, None)
    _clean_writer(s, None)
    actions = [r["action"] for r in lp_series_rows(view, None, True)]
    pending = sorted(restart_minutes)
    restarts: list[int] = []
    write_steps: list[int] = []
    end_steps: list[int] = []
    hold_states: dict[int, tuple[float | None, float | None]] = {}
    for i in range(steps):
        now = _ANCHOR + timedelta(minutes=15 * i + 1)
        with freeze_time(now):
            while pending and _ANCHOR + timedelta(minutes=pending[0]) <= now:
                at = _ANCHOR + timedelta(minutes=pending.pop(0))
                with freeze_time(at):
                    s.coord._persist_backup_reserve_section(s.coord.backup_reserve)
                    fresh = type(s.coord.backup_reserve)()
                    fresh._settle_s = 0
                    s.coord.backup_reserve = fresh
                    mod._restore_backup_reserve(s.coord)
                    assert fresh.financial_active  # the raise came back
                    assert s.coord._financial_anchor is not None
                restarts.append(i)
            s.coord.decision_explanation = SimpleNamespace(
                action=actions[i], benefit_eur=_PLAN_BENEFIT_EUR
            )
            if spent_budget and s.coord.backup_reserve.financial_raised_level:
                # The raise is in place and the daily financial budget is used.
                s.coord.backup_reserve._real.financial_today = 3
            if level_change_at == i:
                # The plan level moved away from the raised level: a write.
                s.coord.backup_reserve._fin_level += 15
            writes_before = len(s.hub.writes)
            ends_before = s.coord.backup_reserve.snapshot()[
                "writes_today_financial_end"
            ]
            await s.coord._async_backup_reserve_step(now)
        write_steps += [i] * (len(s.hub.writes) - writes_before)
        w = s.coord.backup_reserve
        hold_states[i] = (w._fin_target, w._fin_until_utc)
        if (
            s.coord.backup_reserve.snapshot()["writes_today_financial_end"]
            > ends_before
        ):
            end_steps.append(i)
        counters = s.coord.backup_reserve.snapshot()
        assert counters["writes_today"] <= MAX_WRITES_PER_DAY, i
        assert counters["writes_today_financial"] <= FINANCIAL_MAX_WRITES_PER_DAY, i
    return {
        "writes": list(s.hub.writes),
        "write_steps": write_steps,
        "end_steps": end_steps,
        "restarts": restarts,
        "hold_states": hold_states,
    }


def _assert_15h_invariants(s, out: dict) -> None:
    assert {address for address, _ in s.hub.writes} == {BACKUP_RESERVE_WRITE_REGISTER}
    assert len(s.hub.writes) <= MAX_WRITES_PER_DAY
    assert len(s.hub.writes) <= FINANCIAL_MAX_WRITES_PER_DAY
    assert out["end_steps"] == [_FIRST_DISCHARGE]  # one end, at the discharge
    assert all(step < _FIRST_DISCHARGE for step in out["write_steps"][:-1])


async def test_15h_hold_without_restart_has_one_raise_and_one_end(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-1, AC-3, AC-4: one raise, no write at the 12 h refresh, one end."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    out = await _replay_15h(s)
    assert len(s.hub.writes) == 2
    assert s.hub.writes[0][1] > s.hub.writes[1][1]  # raise, then the end
    # The 12 h refresh (quarter 48 and later) adds no entry.
    assert not [step for step in out["write_steps"] if 48 <= step < _FIRST_DISCHARGE]
    assert out["write_steps"][-1] == _FIRST_DISCHARGE
    _assert_15h_invariants(s, out)


async def test_15h_hold_with_restarts_matches_the_no_restart_baseline(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-2, AC-3, AC-4: restarts at 5 h and around 12 h change nothing."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    baseline = await _replay_15h(s)
    base_writes = list(baseline["writes"])
    s.hub.writes.clear()
    out = await _replay_15h(s, _RESTART_MINUTES)
    assert len(out["restarts"]) == 3
    assert out["end_steps"] == [_FIRST_DISCHARGE]  # none before the discharge
    assert out["writes"] == base_writes
    _assert_15h_invariants(s, out)


_REFRESH_STEP = 48  # 16:01Z, 12 h after the hold started at 04:01Z


def _assert_hold_kept_through_refresh(out: dict) -> None:
    """The writer's hold stays active in every round after the refresh."""
    from datetime import datetime as _dt

    for i in range(_REFRESH_STEP, _FIRST_DISCHARGE):
        now = _ANCHOR + timedelta(minutes=15 * i + 1)
        target, until_utc = out["hold_states"][i]
        assert target is not None, i
        assert until_utc is not None and until_utc > now.timestamp(), i
        # AC-4: never more than 12 h ahead, so the 1047 check keeps it valid.
        assert until_utc - now.timestamp() <= mod.FINANCIAL_MAX_RAISE_S, i
        assert _dt.fromtimestamp(until_utc, UTC) > now


async def test_15h_spent_budget_refresh_without_write_keeps_the_hold(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-1, AC-4, AC-5: a spent budget does not release a no-write refresh."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    out = await _replay_15h(s, spent_budget=True)
    assert out["end_steps"] == [_FIRST_DISCHARGE]
    assert not [st for st in out["write_steps"] if 1 <= st < _FIRST_DISCHARGE]
    assert len(s.hub.writes) == 2  # one raise, one end at the discharge
    _assert_hold_kept_through_refresh(out)
    assert {a for a, _ in s.hub.writes} == {BACKUP_RESERVE_WRITE_REGISTER}


async def test_15h_spent_budget_with_restarts_keeps_the_hold(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-2: the same result with restarts at 5 h and around 12 h."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    out = await _replay_15h(s, _RESTART_MINUTES, spent_budget=True)
    assert len(out["restarts"]) == 3
    assert out["end_steps"] == [_FIRST_DISCHARGE]
    assert len(s.hub.writes) == 2
    _assert_hold_kept_through_refresh(out)
    assert {a for a, _ in s.hub.writes} == {BACKUP_RESERVE_WRITE_REGISTER}


async def test_15h_spent_budget_refresh_needing_a_write_ends_the_hold(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-3: a refresh that needs a write stays bound to the spent budget."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    out = await _replay_15h(s, spent_budget=True, level_change_at=_REFRESH_STEP)
    assert out["hold_states"][_REFRESH_STEP][0] is None  # hold dropped
    assert s.coord._financial_anchor is None


# --- #3799: the reason a hold ends is recorded in the reserve decision log ------


def _hold_ends(s) -> list[dict]:
    return [d for d in s.coord._reserve_decisions if d["kind"] == "financial_hold_end"]


async def test_15h_hold_end_at_the_value_discharge_has_no_reason(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-2: the planned end logs one entry without a reason, with the anchor."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    out = await _replay_15h(s, _RESTART_MINUTES)
    assert len(out["restarts"]) == 3
    ends = _hold_ends(s)
    assert len(ends) == 1
    assert ends[0]["reason"] is None
    assert ends[0]["anchor"] is not None
    assert {a for a, _ in s.hub.writes} <= {BACKUP_RESERVE_WRITE_REGISTER}


async def test_15h_refused_cap_refresh_is_logged_with_its_anchor(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-1: a refresh with no value discharge ahead logs the refusal."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    monkeypatch.setattr(mod, "next_value_discharge", lambda *a, **k: None)
    s = setup
    out = await _replay_15h(s, _RESTART_MINUTES[:2], steps=_REFRESH_STEP + 1)
    assert len(out["restarts"]) == 2  # 5 h and just before 12 h
    ends = _hold_ends(s)
    assert [e["reason"] for e in ends] == ["cap_refresh_refused"]
    assert ends[0]["anchor"] is not None
    assert {a for a, _ in s.hub.writes} <= {BACKUP_RESERVE_WRITE_REGISTER}


async def test_15h_plan_lost_after_the_stored_end_is_logged(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-1: no plan rows and the remembered end spent: reason plan_lost."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    await _replay_15h(s, steps=_REFRESH_STEP - 2)
    assert not _hold_ends(s)
    s.coord.lp_plan_view = lambda: None  # the plan is gone
    s.coord.backup_reserve._restored_target = None  # no restored hold either
    later = _ANCHOR + timedelta(hours=13)  # past the remembered end
    with freeze_time(later):
        await s.coord._async_backup_reserve_step(later)
    ends = _hold_ends(s)
    assert [e["reason"] for e in ends] == ["plan_lost"]
    assert ends[0]["anchor"] is not None
    assert {a for a, _ in s.hub.writes} <= {BACKUP_RESERVE_WRITE_REGISTER}


_SHADOW_DAY = _ANCHOR.replace(day=20, hour=6)  # early: no midnight roll in the run


class _WithHoldValueWorthy:
    """The real config with the hold-value option set."""

    def __init__(self, inner, flag: bool) -> None:
        self._inner = inner
        self.hold_value_worthy = flag

    def __getattr__(self, name):
        return getattr(self._inner, name)


async def _last_slot_run(
    s, emergency, used_slots, shadow, monkeypatch, hold_value_worthy=False
):
    """Quarters of a plan with a hold the live rule does not call worthy.

    No charge row, no ``protects`` and no plan benefit, so the live ``worthy`` is
    False; the hold value of 0.5 EUR over many quarters makes the shadow True.
    ``used_slots`` financial writes are already spent today: from the last plan
    slot on, the live rule refuses the raise.
    """
    if not shadow:
        monkeypatch.setattr(
            mod,
            "would_be_worthy",
            lambda *a, **k: {"worthy": None, "would_be_worthy": None, "reason": "off"},
        )
    # The fixture's config is a (possibly wrapped) frozen dataclass: wrap it.
    s.coord.config = _WithHoldValueWorthy(s.coord.config, hold_value_worthy)
    anchor = _SHADOW_DAY
    view = _replay_view(anchor, charge_quarters=())
    _real_step_setup(s, view, [60.4], emergency)
    _clean_writer(s, emergency)
    writer = s.coord.backup_reserve
    writer._real.day = anchor.date().isoformat()
    writer._real.financial_today = used_slots
    s.coord._financial_anchor = None
    s.coord._financial_last = None
    s.hub.writes.clear()
    s.coord.holding_benefit = {"benefit_eur": 0.5}
    handovers: list[dict] = []
    s.coord.__dict__.pop("_financial_reserve_handover", None)  # a former wrapper
    real_handover = s.coord._financial_reserve_handover

    def recording_handover(now):
        out = real_handover(now)
        handovers.append(dict(out))
        return out

    s.coord._financial_reserve_handover = recording_handover
    actions = [r["action"] for r in lp_series_rows(view, None, True)]
    records = []
    for i in range(_FIRST_DISCHARGE):
        now = anchor + timedelta(minutes=15 * i + 1)
        s.coord.decision_explanation = SimpleNamespace(
            action=actions[i], benefit_eur=None
        )
        with freeze_time(now):
            await s.coord._async_backup_reserve_step(now)
        records.append(writer.snapshot()["would_be_worthy"])
    return list(s.hub.writes), handovers, records


@pytest.mark.parametrize("used_slots", [0, 2])
@pytest.mark.parametrize("emergency", [None, 20.0, 40.0])
async def test_shadow_worthy_leaves_the_recorded_writes_unchanged(
    setup,  # noqa: F811
    monkeypatch,
    emergency,
    used_slots,
) -> None:
    """Same handover and writes with and without the shadow (AC-2, AC-4).

    The three emergency-reserve states: off (None), on and not raised (20) and
    on and raised (40, the higher floor wins). The case is one where the live
    ``worthy`` is False and the shadow is True. With ``used_slots`` 0 the raise
    is written anyway (the write list is not empty); with 2 the live last-slot
    gate refuses it, and a shadow that leaked into the gate would allow it.
    """
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    writes, handovers, records = await _last_slot_run(
        s, emergency, used_slots, True, monkeypatch
    )
    assert any(
        r["worthy"] is False and r["would_be_worthy"] is True for r in records
    ), "the case must make the shadow differ from the live rule"
    refused = used_slots == 2
    assert bool(writes) is not refused
    assert any("financial_target" in h for h in handovers) is not refused

    monkeypatch.undo()
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, __name__)
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    writes_off, handovers_off, _ = await _last_slot_run(
        s, emergency, used_slots, False, monkeypatch
    )
    assert writes == writes_off
    assert handovers == handovers_off


@pytest.mark.parametrize("used_slots", [0, 2])
@pytest.mark.parametrize("emergency", [None, 20.0, 40.0])
async def test_option_off_matches_the_default_run(
    setup,  # noqa: F811
    monkeypatch,
    emergency,
    used_slots,
) -> None:
    """AC-2, AC-4: an explicit False equals the default, shadow on or off."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    base = await _last_slot_run(s, emergency, used_slots, True, monkeypatch)
    assert any(r["would_be_worthy"] is True for r in base[2])
    again = await _last_slot_run(
        s, emergency, used_slots, True, monkeypatch, hold_value_worthy=False
    )
    assert again == base
    assert (used_slots == 2) is not bool(base[0])


@pytest.mark.parametrize("used_slots", [2, 99])
@pytest.mark.parametrize("emergency", [None, 20.0, 40.0])
async def test_option_on_lets_a_valued_hold_take_the_last_slot(
    setup,  # noqa: F811
    monkeypatch,
    emergency,
    used_slots,
) -> None:
    """AC-3, AC-4, AC-6: on, the last slot is taken; a spent budget is not."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    writes, handovers, records = await _last_slot_run(
        s, emergency, used_slots, True, monkeypatch, hold_value_worthy=True
    )
    # The shadow record keeps running, with the live rule as ``worthy``.
    assert any(r["worthy"] is False and r["would_be_worthy"] is True for r in records)
    assert {a for a, _ in writes} <= {BACKUP_RESERVE_WRITE_REGISTER}
    real = s.coord.backup_reserve._real
    if used_slots == 2:
        # The off run refuses this case (see the shadow test above).
        assert len(writes) == 1
        assert any("financial_target" in h for h in handovers)
        assert real.financial_today == 3  # exactly the one last slot
    else:
        # The option never lifts a spent daily budget.
        assert writes == []
        assert real.financial_today == 99


async def test_record_holds_live_and_shadow_worthy_with_a_reason(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """Per decision: the live ``worthy``, the shadow and the reason (AC-1)."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    s.coord.holding_benefit = None
    await _replay(s, 20.0, until_discharge=True)
    record = s.coord.backup_reserve.snapshot()["would_be_worthy"]
    assert isinstance(record["worthy"], bool)
    assert record["would_be_worthy"] is record["worthy"]
    assert record["reason"] == "no_hold_value"
    assert record["hold_value_eur"] is None
    assert record["steers_nothing"] is True


def test_would_be_worthy_helper_cases() -> None:
    from custom_components.alpha_ems_manager.backup_reserve import would_be_worthy

    hour = 3600
    held = would_be_worthy(False, None, 0.5, hour)
    assert (held["worthy"], held["would_be_worthy"], held["reason"]) == (
        False,
        True,
        None,
    )
    assert would_be_worthy(False, None, 0.5, 899)["would_be_worthy"] is False
    assert would_be_worthy(False, None, 0.05, hour)["would_be_worthy"] is False
    none = would_be_worthy(False, None, None, hour)
    assert none["would_be_worthy"] is False
    assert none["reason"] == "no_hold_value"
    assert would_be_worthy(True, None, None, 0)["worthy"] is True


# --- #5058: hold between two charges writes the held SoC (default on) ---------


class _WithHoldBetweenCharges:
    """The real config with ``financial_hold_between_charges`` set (or absent)."""

    def __init__(self, inner, flag: bool) -> None:
        self._inner = inner
        self.financial_hold_between_charges = flag

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _WithOptions:
    """The real config with some option attributes overridden (#5363)."""

    def __init__(self, inner, **flags) -> None:
        self._inner = inner
        for name, value in flags.items():
            setattr(self, name, value)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _wrap_option(s, flag: bool | None) -> None:
    """Set the option on the step's config; ``None`` keeps the stored default."""
    if flag is not None:
        s.coord.config = _WithHoldBetweenCharges(s.coord.config, flag)


def _wrap_options(s, **flags) -> None:
    """Override several options on the step's config (``None`` values skipped)."""
    flags = {k: v for k, v in flags.items() if v is not None}
    if flags:
        s.coord.config = _WithOptions(s.coord.config, **flags)


def _levels(s) -> list[int]:
    assert {a for a, _ in s.hub.writes} == {BACKUP_RESERVE_WRITE_REGISTER}
    return [level for _, level in s.hub.writes]


def test_option_defaults_on_in_the_real_config_class() -> None:
    from custom_components.alpha_ems_manager.const import (
        DEFAULT_FINANCIAL_HOLD_BETWEEN_CHARGES,
    )

    assert DEFAULT_FINANCIAL_HOLD_BETWEEN_CHARGES is True


async def test_option_off_keeps_remembered_level_between_charges(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """Option off: the night fixture is exactly the old run (AC-2, AC-9).

    Night fixture: charge, hold x3, charge, hold x2, charge, holds to the evening
    discharge. The remembered level is kept through the
    charges: two writes in all (first hold, after the last charge), the held
    levels between the charges stay at the first one.
    """
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    _wrap_option(setup, False)
    out = await _replay(setup, None)
    assert _levels(setup) == [60, 84]  # the pre-#5058 writer calls
    assert [out["held"][i] for i in (2, 3, 4, 6, 7)] == [60] * 5
    assert out["ends"] == 0
    # the reserve rows: raised in every hold quarter up to the 12 h limit
    assert all(level is not None for level in out["held"].values())


async def test_option_on_writes_held_soc_between_charges(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """Option on (the default): each hold window between charges writes floor(SoC)."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    # #5363: slot protection (default on) suspends this write; opt out explicitly.
    _wrap_options(setup, financial_hold_slot_protection=False)
    out = await _replay(setup, None)  # hold option left at its default
    # SoC 60.4 -> 68.4 -> 76.4 -> 84.4 over the three charges
    assert _levels(setup) == [60, 68, 76, 84]
    assert [out["held"][i] for i in (2, 3, 4)] == [68, 68, 68]
    assert [out["held"][i] for i in (6, 7)] == [76, 76]
    assert out["ends"] == 0
    assert out["max_fin"] <= FINANCIAL_MAX_WRITES_PER_DAY


async def test_option_default_equals_explicit_on(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    _wrap_options(
        setup,
        financial_hold_between_charges=True,
        financial_hold_slot_protection=False,
    )
    await _replay(setup, None)
    assert _levels(setup) == [60, 68, 76, 84]


_NIGHT_ANCHOR = datetime(2026, 12, 30, 0, 0, tzinfo=UTC)
_BENEFIT = _PLAN_BENEFIT_EUR


async def _two_charge_night(
    s,
    flag: bool | None,
    steps: tuple[tuple[int, float, float | None], ...],
    charge_quarter: int = 7,
) -> None:
    """Hold quarters of a plan with one charge at ``charge_quarter`` (01:45Z).

    ``steps`` are ``(quarter, live SoC %, plan benefit)``. The reserve step
    runs through the real coordinator and writer with a fixed clock.
    """
    soc = [steps[0][1]]
    view = _replay_view(_NIGHT_ANCHOR, charge_quarters=(charge_quarter,))
    _real_step_setup(s, view, soc, None)
    _clean_writer(s, None)
    s.coord._financial_anchor = None
    s.coord._financial_last = None
    s.hub.writes.clear()
    _wrap_option(s, flag)
    actions = [r["action"] for r in lp_series_rows(view, None, True)]
    assert actions[:charge_quarter] == ["hold"] * charge_quarter
    assert actions[charge_quarter] == "charge"
    for quarter, live_soc, benefit in steps:
        soc[0] = live_soc
        now = _NIGHT_ANCHOR + timedelta(minutes=15 * quarter + 1)
        s.coord.decision_explanation = SimpleNamespace(
            action="hold", benefit_eur=benefit
        )
        with freeze_time(now):
            await s.coord._async_backup_reserve_step(now)


@pytest.mark.parametrize("flag", [None, True, False])
async def test_option_one_quarter_hold_window_keeps_remembered_level(
    setup,  # noqa: F811
    monkeypatch,
    flag,
) -> None:
    """AC-5a: the last hold quarter before a charge (window of 1 quarter)."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    await _two_charge_night(setup, flag, ((0, 45.4, _BENEFIT), (6, 59.6, _BENEFIT)))
    assert _levels(setup) == [45]
    view = setup.coord._financial_hold_between_charges_view
    assert view["held_applies"] is False and view["written_floor"] == 45


@pytest.mark.parametrize("flag", [None, False])
async def test_option_soc_not_above_remembered_level_keeps_it(
    setup,  # noqa: F811
    monkeypatch,
    flag,
) -> None:
    """AC-5b: SoC floor at the remembered level: nothing new is written."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    await _two_charge_night(setup, flag, ((0, 45.4, _BENEFIT), (2, 45.9, _BENEFIT)))
    assert _levels(setup) == [45]


async def test_option_on_budget_gate_still_refuses(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-4a: a spent daily budget refuses the held write; no writer call."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    monkeypatch.setattr(
        type(setup.coord.backup_reserve),
        "financial_hold_available",
        property(lambda self: len(setup.hub.writes) < 1),
    )
    await _two_charge_night(setup, True, ((0, 45.4, _BENEFIT), (2, 59.6, _BENEFIT)))
    # The refused held write (59) never reaches the writer; the refusal ends the
    # raise like any refused hold, which is the old release write.
    levels = _levels(setup)
    assert levels[0] == 45 and 59 not in levels


async def test_option_on_last_slot_gate_still_refuses(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-4b: only the last plan slot is left; a hold that is not worthy waits."""
    from custom_components.alpha_ems_manager import backup_reserve as br

    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    real_clean = _clean_writer

    def clean_one_slot_left(s, emergency) -> None:
        real_clean(s, emergency)
        w = s.coord.backup_reserve
        slots = br._financial_plan_slots(w.charge_ahead, w.protects_charge)
        w._real.financial_today = slots - 2  # the first write takes slot - 1

    monkeypatch.setattr(
        "tests.test_financial_reserve_replay._clean_writer", clean_one_slot_left
    )
    # No known benefit in the second step: not worthy of the last slot.
    await _two_charge_night(setup, True, ((0, 45.4, _BENEFIT), (2, 59.6, None)))
    # The refused held write (59) never reaches the writer; the refusal ends the
    # raise like any refused hold, which is the old release write.
    levels = _levels(setup)
    assert levels[0] == 45 and 59 not in levels


async def test_option_on_value_gate_still_refuses(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-4c: a hold value below the hurdle is not written, option on."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    hub = setup.hub
    monkeypatch.setattr(
        mod, "_hold_gate_benefit", lambda *a, **k: 0.5 if not hub.writes else 0.0
    )
    await _two_charge_night(setup, True, ((0, 45.4, _BENEFIT), (2, 59.6, _BENEFIT)))
    # The refused held write (59) never reaches the writer; the refusal ends the
    # raise like any refused hold, which is the old release write.
    levels = _levels(setup)
    assert levels[0] == 45 and 59 not in levels


@pytest.mark.parametrize(
    ("flag", "expected"), [(None, [45, 59]), (True, [45, 59]), (False, [45])]
)
async def test_practice_night_hold_writes_59_not_45(
    setup,  # noqa: F811
    monkeypatch,
    flag,
    expected,
) -> None:
    """AC-10: SoC 59.6 %, hold now, next charge 01:45Z, remembered 45 %.

    The default (and an explicit on) hands 59 to the writer; off keeps 45.
    """
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    # #5363: this is the #5058 behaviour, so slot protection is off here.
    _wrap_options(setup, financial_hold_slot_protection=False)
    await _two_charge_night(setup, flag, ((0, 45.4, _BENEFIT), (2, 59.6, _BENEFIT)))
    assert _levels(setup) == expected
    view = setup.coord._financial_hold_between_charges_view
    assert view["remembered_floor"] == 45
    assert view["held_floor"] == 59


# --- #5363: slot protection keeps the remembered level through a charge block ---


@pytest.mark.parametrize(
    ("between", "protect", "expected"),
    [
        (True, None, [60, 84]),  # AC-2: protection defaults ON (also when absent)
        (True, True, [60, 84]),  # AC-2: explicit ON
        (True, False, [60, 68, 76, 84]),  # AC-3: the #5058 writes, exactly as before
        (False, False, [60, 84]),  # AC-3: hold option off
        (False, True, [60, 84]),
    ],
)
async def test_slot_protection_night_fixture_writes(
    setup,  # noqa: F811
    monkeypatch,
    between,
    protect,
    expected,
) -> None:
    """AC-2/AC-3/AC-6: night fixture (charge, hold x3, charge, hold x2, charge, holds).

    With protection OFF the reserve writes equal the stored pre-change lists, so
    this is also the OFF comparison test (the default-ON run is the first row).
    """
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    _wrap_options(
        setup,
        financial_hold_between_charges=between,
        financial_hold_slot_protection=protect,
    )
    out = await _replay(setup, None)
    assert _levels(setup) == expected
    if expected == [60, 84]:
        assert [out["held"][i] for i in (2, 3, 4, 6, 7)] == [60] * 5  # no 68 or 76
        # the replay crosses local midnight, so the daily counter is not a proof
        assert len(_levels(setup)) == 2
    view = setup.coord._financial_hold_between_charges_view
    if between and view is not None:
        assert view["slot_protection"] is (protect is not False)


@pytest.mark.parametrize("between", [True, False])
@pytest.mark.parametrize("protect", [True, False])
def test_hold_between_charges_effective_helper(between, protect) -> None:
    """AC-4: the helper is the option AND NOT the protection."""
    cfg = SimpleNamespace(
        financial_hold_between_charges=between, financial_hold_slot_protection=protect
    )
    assert mod._hold_between_charges_effective(cfg) is (between and not protect)
    # absent attributes fall back to the defaults: hold on, protection on
    assert mod._hold_between_charges_effective(SimpleNamespace()) is False


@pytest.mark.parametrize("between", [True, False])
@pytest.mark.parametrize("protect", [True, False])
async def test_shadow_sites_use_the_effective_value(
    setup,  # noqa: F811
    monkeypatch,
    between,
    protect,
) -> None:
    """AC-4: both shadow sites pass the helper result into ``AssessConfig``."""
    seen: list[bool] = []
    real = mod.AssessConfig

    def _spy(**kwargs):
        seen.append(kwargs["hold_between_charges"])
        return real(**kwargs)

    monkeypatch.setattr(mod, "AssessConfig", _spy)
    _wrap_options(
        setup,
        financial_hold_between_charges=between,
        financial_hold_slot_protection=protect,
    )
    view = _replay_view()
    _real_step_setup(setup, view, [60.4], None)
    _clean_writer(setup, None)
    now = _ANCHOR
    rows = lp_series_rows(view, None, True)
    with freeze_time(now):
        mod._shadow_write_feasibility(setup.coord, rows, now)
        mod.write_budget_infeasible_steps(setup.coord, rows, now)
    assert seen
    assert set(seen) == {between and not protect}


# --- #5364: the last plan slot is kept for a day-long hold ---------------------


async def _first_hold_quarter(s, monkeypatch, *, protect, used=2, benefit=0.5):
    """Round at the first (one-quarter) hold before a charge; a long hold follows.

    ``used`` financial plan writes are already spent today. The plan benefit is
    ``benefit`` (known, above the last-slot hurdle).
    """
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    _wrap_options(s, financial_hold_slot_protection=protect)
    view = _replay_view(charge_quarters=(1,), first_discharge=60, last_discharge=66)
    _real_step_setup(s, view, [60.4], None)
    _clean_writer(s, None)
    s.coord.decision_explanation = SimpleNamespace(benefit_eur=benefit)
    writer = s.coord.backup_reserve
    writer._real.financial_today = used
    s.hub.writes.clear()
    with freeze_time(_ANCHOR):
        await s.coord._async_backup_reserve_step(_ANCHOR)
    return writer


@pytest.mark.parametrize(
    ("protect", "written"), [(None, False), (True, False), (False, True)]
)
async def test_small_protecting_raise_does_not_take_the_last_slot(
    setup,  # noqa: F811
    monkeypatch,
    protect,
    written,
) -> None:
    """AC-1/AC-2/AC-4 through the real step: ON (default) refuses, OFF writes."""
    writer = await _first_hold_quarter(setup, monkeypatch, protect=protect)
    assert (len(setup.hub.writes) == 1) is written
    snap = writer.snapshot()
    assert snap["slot_protection"] is (protect is not False)
    assert snap["day_hold_planned"] is (protect is not False)
    if not written:
        assert "hold_last_slot_reserved" in writer._real.hold_skips_today


async def test_no_day_hold_planned_keeps_the_last_slot_reachable(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-3: without a day-long hold in the plan the protecting raise is written."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    # the plan benefit is known but below the day-hold hurdle: nothing planned
    writer = await _first_hold_quarter(setup, monkeypatch, protect=True, benefit=0.05)
    assert len(setup.hub.writes) == 1
    assert writer.snapshot()["day_hold_planned"] is False


async def test_slot_attributes_are_reset_every_cycle(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-5: a True from an earlier cycle never survives a cycle without a plan."""
    writer = await _first_hold_quarter(setup, monkeypatch, protect=True)
    assert writer.day_hold_planned is True
    setup.coord.lp_plan_view = lambda: None  # no plan this cycle
    with freeze_time(_ANCHOR):
        await setup.coord._async_backup_reserve_step(_ANCHOR)
    assert writer.day_hold_planned is False
    assert writer.slot_protection is False


# --- #5365: scenario of 31-12 (reserve steps 50-71-73, then a EUR 0.52 hold) ---

_SCENARIO_ANCHOR = datetime(2026, 12, 30, 0, 0, tzinfo=UTC)
#: Charge quarters 2, 5 and 8; two hold quarters between the charges, then a long
#: hold (quarters 9 to 59) up to the afternoon discharge. Live SoC per quarter
#: (synthetic): the reserve steps are 50, 71 and 73 %, the last charge ends at 80.
_SCENARIO_SOC = {
    0: 50.4,
    1: 50.4,
    3: 71.2,
    4: 71.2,
    6: 73.3,
    7: 73.3,
    9: 80.4,
    10: 80.4,
    12: 80.4,
}
_DAY_HOLD_BENEFIT_EUR = 0.52


async def _scenario_31_12(s, monkeypatch, protect, hold_between=True):
    """Run the scenario through the real coordinator step; return per-quarter facts."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    _wrap_options(
        s,
        financial_hold_slot_protection=protect,
        financial_hold_between_charges=hold_between,
    )
    soc = [50.4]
    view = _replay_view(_SCENARIO_ANCHOR, charge_quarters=(2, 5, 8))
    _real_step_setup(s, view, soc, None)
    _clean_writer(s, None)
    s.coord._financial_anchor = None
    s.coord._financial_last = None
    s.hub.writes.clear()
    s.coord.decision_explanation = SimpleNamespace(
        action="hold", benefit_eur=_DAY_HOLD_BENEFIT_EUR
    )
    writer = s.coord.backup_reserve
    facts: dict[int, dict] = {}
    for quarter, live_soc in _SCENARIO_SOC.items():
        soc[0] = live_soc
        now = _SCENARIO_ANCHOR + timedelta(minutes=15 * quarter + 1)
        with freeze_time(now):
            await s.coord._async_backup_reserve_step(now)
        facts[quarter] = {
            "raised": writer.financial_raised_level,
            "available": writer.financial_hold_available,
            "record": s.coord._hold_not_executed_record,
            "financial_today": writer._real.financial_today,
            "skips": dict(writer._real.hold_skips_today),
        }
    return facts


@pytest.mark.parametrize("protect", [None, True])
async def test_scenario_on_executes_the_day_hold_in_two_writes(
    setup,  # noqa: F811
    monkeypatch,
    protect,
) -> None:
    """AC-1/AC-2/AC-4: default (None) and explicit ON give the same outcome."""
    facts = await _scenario_31_12(setup, monkeypatch, protect)
    assert _levels(setup) == [50, 80]  # block start, then the final hold target
    assert facts[7]["financial_today"] == 1 and facts[7]["available"] is True
    assert facts[9]["financial_today"] == 2
    assert facts[9]["available"] is True  # a plan slot is still free
    for quarter in (9, 10, 12):  # the hold is in place and executed
        assert facts[quarter]["raised"] == 80
        assert facts[quarter]["record"] is None
        assert facts[quarter]["skips"] == {}


async def test_scenario_off_refuses_the_day_hold_with_hold_budget_spent(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-3: option explicitly OFF is the 31-12 outcome: 50-71-73 spend the slots."""
    facts = await _scenario_31_12(setup, monkeypatch, False)
    # The stepwise writes of the old behaviour (the later release and re-raise
    # writes come from the restore slot and are not part of this pin).
    assert _levels(setup)[:3] == [50, 71, 73]
    assert facts[6]["financial_today"] == 3
    assert facts[9]["available"] is False
    assert facts[9]["skips"] == {"hold_budget_spent": 1}
    assert facts[9]["record"] is not None
    assert facts[9]["record"].reason == mod.HOLD_NOT_EXECUTED_WRITE_BUDGET
    assert facts[9]["raised"] is None  # refused: the raise is released, not held


# --- #5400: financial_raise_min_benefit_floor (default off) -------------------


async def _floor_round(s, monkeypatch, *, floor, benefit, charge_quarters):
    """One real step at the first hold quarter; return the writer."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    _wrap_options(s, financial_raise_min_benefit_floor=floor)
    view = _replay_view(
        charge_quarters=charge_quarters, first_discharge=60, last_discharge=66
    )
    _real_step_setup(s, view, [60.4], None)
    _clean_writer(s, None)
    s.coord.decision_explanation = SimpleNamespace(benefit_eur=benefit)
    writer = s.coord.backup_reserve
    writer._real.financial_today = 0
    s.hub.writes.clear()
    with freeze_time(_ANCHOR):
        await s.coord._async_backup_reserve_step(_ANCHOR)
    return writer


@pytest.mark.parametrize("floor", [None, False])
@pytest.mark.parametrize("benefit", [0.08, 0.02, 0.12, 0.52])
async def test_floor_off_or_absent_night_replay_unchanged(
    setup,  # noqa: F811
    monkeypatch,
    floor,
    benefit,
) -> None:
    """AC-5: night fixture, option absent/OFF: every benefit above 0.02 is written."""
    writer = await _floor_round(
        setup, monkeypatch, floor=floor, benefit=benefit, charge_quarters=()
    )
    assert _levels(setup) == [60]
    assert writer._real.financial_today == 1


@pytest.mark.parametrize("floor", [None, False])
async def test_floor_off_night_scenario_levels_and_counters_unchanged(
    setup,  # noqa: F811
    monkeypatch,
    floor,
) -> None:
    """AC-5: the night scenario, option absent/OFF, keeps its levels and counters."""
    _wrap_options(setup, financial_raise_min_benefit_floor=floor)
    facts = await _scenario_31_12(setup, monkeypatch, None)
    assert _levels(setup) == [50, 80]
    assert [facts[q]["financial_today"] for q in (1, 7, 9, 12)] == [1, 1, 2, 2]


@pytest.mark.parametrize("benefit", [0.08, 0.02, 0.0999])
async def test_floor_on_skips_a_small_raise_without_a_slot(
    setup,  # noqa: F811
    monkeypatch,
    benefit,
) -> None:
    """AC-2: ON and not protecting: skipped, no write, no slot used."""
    writer = await _floor_round(
        setup, monkeypatch, floor=True, benefit=benefit, charge_quarters=()
    )
    assert setup.hub.writes == []
    assert writer._real.financial_today == 0
    assert "hold_below_min_benefit" in writer._real.hold_skips_today


@pytest.mark.parametrize("benefit", [0.12, 0.52])
async def test_floor_on_writes_a_worthwhile_raise(
    setup,  # noqa: F811
    monkeypatch,
    benefit,
) -> None:
    """AC-3: ON, benefit at or above EUR 0.10 is written as before."""
    writer = await _floor_round(
        setup, monkeypatch, floor=True, benefit=benefit, charge_quarters=()
    )
    assert _levels(setup) == [60]
    assert writer._real.financial_today == 1


async def test_floor_on_unknown_benefit_stays_unknown_skip(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-3: a None benefit is still skipped as hold_benefit_unknown."""
    writer = await _floor_round(
        setup, monkeypatch, floor=True, benefit=None, charge_quarters=()
    )
    assert setup.hub.writes == []
    assert "hold_benefit_unknown" in writer._real.hold_skips_today


async def test_floor_on_does_not_stop_a_charge_protecting_raise(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-4: a raise that protects a planned charge is written at benefit 0.05."""
    writer = await _floor_round(
        setup, monkeypatch, floor=True, benefit=0.05, charge_quarters=(1,)
    )
    assert writer.protects_charge is True
    assert len(setup.hub.writes) == 1
    assert "hold_below_min_benefit" not in writer._real.hold_skips_today


# --- #5409: the hold-gate comparison window closes with the financial hold ----

_OPEN_WINDOW = ("2026-01-01", datetime(2099, 1, 1, tzinfo=UTC))


async def test_15h_planned_end_closes_the_hold_gate_window(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    s = setup
    s.coord._hold_gate_open = _OPEN_WINDOW
    out = await _replay_15h(s, _RESTART_MINUTES)
    assert out["end_steps"] == [_FIRST_DISCHARGE]
    assert s.coord._hold_gate_open is None


async def test_15h_refused_cap_refresh_closes_the_hold_gate_window(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    monkeypatch.setattr(mod, "next_value_discharge", lambda *a, **k: None)
    s = setup
    s.coord._hold_gate_open = _OPEN_WINDOW
    await _replay_15h(s, _RESTART_MINUTES[:2], steps=_REFRESH_STEP + 1)
    assert [d["reason"] for d in _hold_ends(s)] == ["cap_refresh_refused"]
    assert s.coord._hold_gate_open is None


@pytest.fixture
def default_budget() -> None:
    """Marker fixture: a test that requests it runs on the shipped budget."""


@pytest.fixture(autouse=True)
def _small_budget(request, monkeypatch) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    if "default_budget" in request.fixturenames:
        return
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
