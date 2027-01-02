"""The coordinator hands the financial target and its end to the reserve writer."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from types import SimpleNamespace

import pytest
from freezegun import freeze_time
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.alphaess_device import (
    BACKUP_RESERVE_WRITE_REGISTER,
    NEVER_WRITE_REGISTERS,
)
from custom_components.alpha_ems_manager.backup_reserve import (
    FINANCIAL_HOLD_MIN_BENEFIT_EUR,
    FINANCIAL_HOLD_MIN_QUARTERS,
    FINANCIAL_LAST_SLOT_MIN_BENEFIT_EUR,
    FINANCIAL_MAX_RAISE_S,
    FINANCIAL_MAX_WRITES_PER_DAY,
    FINANCIAL_RELEASE_MIN_BENEFIT_EUR,
    FINANCIAL_SMALL_DROP_PCT,
    RAISE_MAX_WRITES_PER_DAY,
    BackupReserveWriter,
    _financial_plan_slots,
)
from custom_components.alpha_ems_manager.backup_reserve import (
    MIN_WRITE_INTERVAL_S as MIN_WRITE_INTERVAL_S,
)
from custom_components.alpha_ems_manager.const import (
    CHARGE_NOT_STARTED_NO_SOC_HEADROOM,
    CONTROL_MODE_ACTIVE,
)
from custom_components.alpha_ems_manager.ems.execution.financial_reserve_target import (
    financial_reserve_target,
)
from custom_components.alpha_ems_manager.ems.insight.explain import Action
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems_plan_view import (
    HoldExecutionRecord,
    LpPlanView,
    build_plan_view,
    lp_series_rows,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .ems.insight.test_decision_text import CONFIRMED, UNCONFIRMED
from .ems.insight.test_decision_text import _explain as _explain_decision
from .ems.insight.test_decision_text import _step as _decision_step
from .ems.integration.conftest import requires_solver
from .ems.test_hold_quarter_end_to_end import _PREFER_KEEP, START, _problem
from .test_backup_reserve_startup_path import setup  # noqa: F401
from .test_backup_reserve_writer import Driver, FakeHub, _fin, _writer


def _coord(
    *, active=True, outage=False, steering=True, soc=55.5, reserve=20.0, writer=None
):
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE if active else "shadow",
        _record_hold_gate_decision=lambda *a, **k: None,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        _outage_gate_open=lambda: outage,
        lp_plan_view=lambda: view if steering else None,
        _read_soc_percent=lambda: soc,
        _reserve_percent_now=lambda: reserve,
        backup_reserve=writer,
        # A known benefit above the hurdle: the hold gate fails closed without.
        decision_explanation=SimpleNamespace(benefit_eur=1.0),
    )
    return mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)


@requires_solver
def test_handover_carries_target_end_and_soc() -> None:
    handover = _coord()
    before = time.monotonic()
    out = handover(START)
    assert out["financial_target"] == 55.0
    assert out["soc_pct"] == 55.5
    assert out["financial_until"] - before == pytest.approx(3600.0, abs=5.0)


@requires_solver
async def test_handover_at_a_fractional_soc_writes_at_most_floor_soc() -> None:
    hub = FakeHub()
    writer = _writer(hub)
    out = _coord(soc=60.8, writer=writer)(START)
    assert out["financial_target"] <= 60.0
    await writer.async_step(
        now=time.monotonic(),
        day="d0",
        now_iso="2026-12-20T12:00:00+00:00",
        option_on=True,
        hub_set=True,
        reserve_pct=20.0,
        cutoff_pct=10.0,
        outage_suspected=False,
        financial_target=out["financial_target"],
        financial_until=out["financial_until"],
        soc_pct=out["soc_pct"],
    )
    assert hub.writes
    assert all(level <= 60 for _, level in hub.writes)
    assert writer.snapshot()["financial_target_capped"] <= 60


@requires_solver
@pytest.mark.parametrize(
    "kwargs",
    [
        {"active": False},
        {"outage": True},
        {"steering": False},
        {"soc": None},
        {"reserve": 80.0},
    ],
)
def test_nothing_is_handed_over_when_not_allowed(kwargs) -> None:
    handover = _coord(**kwargs)
    assert handover(START) == {}


@requires_solver
def test_nothing_is_handed_over_outside_a_hold_row() -> None:
    handover = _coord()
    assert handover(START + timedelta(minutes=30)) == {}  # the charge row
    assert handover(datetime(2027, 2, 1, tzinfo=UTC)) == {}  # beyond the plan


@requires_solver
def test_the_handover_path_makes_no_dispatch_write() -> None:
    import inspect

    src = inspect.getsource(mod.AlphaEmsCoordinator._financial_reserve_handover)
    assert "dispatch" not in src.lower()
    assert "services" not in src


@requires_solver
@pytest.mark.parametrize(
    "kwargs", [{"active": False}, {"outage": True}, {"steering": False}]
)
def test_a_restored_anchor_is_kept_on_the_stand_in_and_never_moved(kwargs) -> None:
    anchor = START - timedelta(hours=1)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE if kwargs.get("active", True) else "shadow",
        _record_hold_gate_decision=lambda *a, **k: None,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        _outage_gate_open=lambda: kwargs.get("outage", False),
        lp_plan_view=lambda: None,
        _read_soc_percent=lambda: 55.5,
        _reserve_percent_now=lambda: 20.0,
        _financial_anchor=anchor,
        _financial_anchor_restored=True,
    )
    handover = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)
    assert handover(START) == {}
    assert coord._financial_anchor == anchor
    assert coord._financial_anchor_restored


# -- a spent daily financial write budget (#3202) -----------------------------


def _spend_budget(writer: BackupReserveWriter) -> None:
    """Pretend today's financial writes are used up (the writer's own ledger)."""
    writer._real.financial_today = FINANCIAL_MAX_WRITES_PER_DAY


@requires_solver
def test_spent_budget_and_no_raise_hands_over_nothing() -> None:
    writer = BackupReserveWriter()
    _spend_budget(writer)
    handover = _coord(writer=writer)
    assert writer.financial_raised_level is None
    assert handover(START) == {}


@requires_solver
async def test_spent_budget_keeps_a_raise_already_at_target() -> None:
    hub = FakeHub()
    driver = Driver(_writer(hub))
    writer = driver.writer
    handover = _coord(writer=writer)
    await _fin(driver, 20.0, 55.0, soc=55.5)  # raise in place (one write)
    assert writer.financial_raised_level == 55
    _spend_budget(writer)
    writes = list(hub.writes)
    snap = writer.snapshot()
    out = handover(START)
    assert out["financial_target"] == 55.0
    await _fin(driver, 20.0, out["financial_target"], soc=55.5)
    after = writer.snapshot()
    assert hub.writes == writes
    assert after["writes_today_financial_end"] == snap["writes_today_financial_end"]
    assert writer.financial_raised_level == 55


@requires_solver
async def test_spent_budget_ends_a_raise_whose_target_needs_a_new_write() -> None:
    hub = FakeHub()
    driver = Driver(_writer(hub))
    writer = driver.writer
    await _fin(driver, 20.0, 55.0, soc=55.5)
    _spend_budget(writer)
    writer._real.day = START.date().isoformat()  # the handover's calendar day
    before = writer.snapshot()
    # SoC moved up: the hold row now asks for level 60, a changed raise write.
    handover = _coord(writer=writer, soc=60.5)
    assert handover(START) == {}
    await driver.writer.async_step(
        now=driver.t,
        day=START.date().isoformat(),
        now_iso=f"t{int(driver.t)}",
        option_on=True,
        hub_set=True,
        reserve_pct=20.0,
        cutoff_pct=10.0,
        outage_suspected=False,
    )
    after = writer.snapshot()
    assert after["writes_today_financial"] == before["writes_today_financial"]
    assert (
        after["writes_today_financial_end"] == before["writes_today_financial_end"] + 1
    )
    assert hub.writes[-1][1] == 20
    assert writer.financial_raised_level is None


@requires_solver
async def test_the_shadow_does_not_change_the_recorded_writes(monkeypatch) -> None:
    """Shadow worthy differs from the real one; the writer sees the same writes."""

    def one_run(with_shadow: bool):
        hub = FakeHub()
        writer = _writer(hub)
        problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
        view = build_plan_view(solve_plan(problem), problem, START)
        coord = SimpleNamespace(
            control_mode=CONTROL_MODE_ACTIVE,
            _record_hold_gate_decision=lambda *a, **k: None,
            config=SimpleNamespace(
                control_execution_enabled=True,
                hold_value_worthy=False,
                allow_grid_charging=True,
            ),
            _outage_gate_open=lambda: False,
            lp_plan_view=lambda: view,
            _read_soc_percent=lambda: 55.5,
            _reserve_percent_now=lambda: 20.0,
            backup_reserve=writer,
            decision_explanation=SimpleNamespace(benefit_eur=None),
            holding_benefit={"benefit_eur": 0.5},
        )
        monkeypatch.setattr(mod, "hold_window_seconds", lambda rows, now: 3600)
        monkeypatch.setattr(mod, "hold_window_protects_charge", lambda r, n: False)
        monkeypatch.setattr(mod, "charge_ahead", lambda *a, **k: False)
        if not with_shadow:
            monkeypatch.setattr(mod, "worthy_shadow", lambda *a, **k: None)
        out = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)(START)
        return hub, writer, coord, out

    async def drive(hub, writer, out):
        await writer.async_step(
            now=time.monotonic(),
            day="d0",
            now_iso="2026-12-20T12:00:00+00:00",
            option_on=True,
            hub_set=True,
            reserve_pct=20.0,
            cutoff_pct=10.0,
            outage_suspected=False,
            financial_target=out.get("financial_target"),
            financial_until=out.get("financial_until"),
            soc_pct=out.get("soc_pct"),
        )
        return list(hub.writes)

    hub_a, writer_a, coord_a, out_a = one_run(True)
    shadow = coord_a.hold_value_shadow
    assert shadow["worthy_with_hold_value_shadow"] is True
    assert shadow["worthy_real"] is False
    assert shadow["hold_value_eur_shadow"] == 0.5
    writes_a = await drive(hub_a, writer_a, out_a)
    hub_b, writer_b, coord_b, out_b = one_run(False)
    assert coord_b.hold_value_shadow is None
    writes_b = await drive(hub_b, writer_b, out_b)
    assert writes_a
    assert writes_a == writes_b
    assert out_a == out_b or set(out_a) == set(out_b)


@requires_solver
@pytest.mark.parametrize(
    ("benefit", "refused"),
    [
        (None, True),
        (0.0999, True),
        (FINANCIAL_LAST_SLOT_MIN_BENEFIT_EUR, False),
    ],
)
def test_last_slot_is_reserved_for_a_worthy_hold(benefit, refused, monkeypatch) -> None:
    writer = BackupReserveWriter()
    writer._real.financial_today = 2  # 3 plan slots: the third is the last
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE,
        _record_hold_gate_decision=lambda *a, **k: None,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        _outage_gate_open=lambda: False,
        lp_plan_view=lambda: view,
        _read_soc_percent=lambda: 55.5,
        _reserve_percent_now=lambda: 20.0,
        backup_reserve=writer,
        decision_explanation=SimpleNamespace(benefit_eur=benefit),
        _financial_anchor=START,
        _financial_last=(55.0, START),
    )
    monkeypatch.setattr(mod, "hold_window_seconds", lambda rows, now: 3600)
    monkeypatch.setattr(mod, "hold_window_protects_charge", lambda rows, now: False)
    monkeypatch.setattr(mod, "charge_ahead", lambda *a, **k: False)
    out = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)(START)
    if refused:
        assert out == {}
        assert coord._financial_anchor is None
        assert coord._financial_last is None
        assert writer._real.hold_skips_today == {"hold_last_slot_reserved": 1}
    else:
        assert out["financial_target"] == 55.0
        assert "hold_last_slot_reserved" not in writer._real.hold_skips_today


def _release_run(monkeypatch, option, grid_ahead, day_hold, demoted_meets=None):
    writer = BackupReserveWriter()
    writer._real.financial_today = 2  # the third plan slot is the last
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    cfg = {
        "control_execution_enabled": True,
        "hold_value_worthy": False,
        "allow_grid_charging": True,
        "financial_hold_slot_protection": True,
    }
    if option is not None:
        cfg["release_last_slot_without_night_charge"] = option
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE,
        _record_hold_gate_decision=lambda *a, **k: None,
        config=SimpleNamespace(**cfg),
        _outage_gate_open=lambda: False,
        lp_plan_view=lambda: view,
        _read_soc_percent=lambda: 55.5,
        _reserve_percent_now=lambda: 20.0,
        backup_reserve=writer,
        decision_explanation=SimpleNamespace(benefit_eur=0.1 if day_hold else 0.05),
        _financial_anchor=START,
        _financial_last=(55.0, START),
    )
    monkeypatch.setattr(
        mod, "hold_window_seconds", lambda rows, now: 2700 if day_hold else 3600
    )
    monkeypatch.setattr(mod, "hold_window_protects_charge", lambda rows, now: False)
    monkeypatch.setattr(mod, "charge_ahead", lambda *a, **k: False)
    monkeypatch.setattr(mod, "grid_charge_ahead", lambda *a, **k: grid_ahead)
    monkeypatch.setattr(mod, "day_hold_planned", lambda *a, **k: day_hold)
    out = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)(START)
    return out, writer


@requires_solver
@pytest.mark.parametrize(
    ("option", "grid_ahead", "day_hold", "released"),
    [
        (None, False, False, False),  # option absent
        (False, False, False, False),  # option off: identical to now
        (True, False, False, True),  # AC-3: nothing ahead, release
        (True, True, False, False),  # AC-4: grid-fed charge (or unknown row)
        (True, False, True, False),  # AC-5: day hold planned, hold demoted
    ],
)
def test_release_last_slot_without_night_charge_gate(
    option, grid_ahead, day_hold, released, monkeypatch
) -> None:
    out, writer = _release_run(monkeypatch, option, grid_ahead, day_hold)
    assert writer.last_slot_released_no_night_charge is released
    assert writer.last_slot_worthy is released
    skips = writer._real.hold_skips_today
    if released:
        assert "hold_last_slot_reserved" not in skips
        assert out.get("financial_target") == 55.0
    else:
        assert skips == {"hold_last_slot_reserved": 1}
        assert out == {}


@requires_solver
def test_a_spent_budget_lists_the_lost_hold_with_its_benefit(monkeypatch) -> None:
    writer = BackupReserveWriter()
    writer._real.financial_today = 3  # every plan slot is spent
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE,
        _record_hold_gate_decision=lambda *a, **k: None,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        _outage_gate_open=lambda: False,
        lp_plan_view=lambda: view,
        _read_soc_percent=lambda: 55.5,
        _reserve_percent_now=lambda: 20.0,
        backup_reserve=writer,
        decision_explanation=SimpleNamespace(benefit_eur=1.5),
    )
    run = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)
    monkeypatch.setattr(mod, "hold_window_seconds", lambda rows, now: 3600)
    monkeypatch.setattr(mod, "hold_window_protects_charge", lambda rows, now: False)
    monkeypatch.setattr(mod, "charge_ahead", lambda *a, **k: False)
    assert run(START) == {}
    run(START)
    summary = writer.snapshot()["financial_write_summary"]
    assert summary["hold_skips"] == {"hold_budget_spent": 1}
    assert [
        (e["reason"], e["estimated_loss_eur"]) for e in summary["unprotected_holds"]
    ] == [("hold_budget_spent", 1.5)]


def _skip_coord(writer, benefit, monkeypatch, window=3600):
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE,
        _record_hold_gate_decision=lambda *a, **k: None,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        _outage_gate_open=lambda: False,
        lp_plan_view=lambda: view,
        _read_soc_percent=lambda: 55.5,
        _reserve_percent_now=lambda: 20.0,
        backup_reserve=writer,
        decision_explanation=SimpleNamespace(benefit_eur=benefit),
    )
    monkeypatch.setattr(mod, "hold_window_seconds", lambda rows, now: window)
    monkeypatch.setattr(mod, "hold_window_protects_charge", lambda rows, now: False)
    monkeypatch.setattr(mod, "charge_ahead", lambda *a, **k: False)
    return coord, mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)


def _restarted_writer(used: int, benefit=2.34):
    """A writer restored from a stored section that holds a last hold benefit."""
    writer = BackupReserveWriter()
    day = START.date().isoformat()
    raw = {"day": day, "today": used, "financial_today": used, "total": used}
    if benefit is not None:
        raw["last_hold_benefit"] = {"target": 55, "benefit_eur": benefit, "at": "x"}
    writer.restore(raw, day=day, now=0.0, age_s=None, now_utc=START.timestamp())
    return writer


@requires_solver
@pytest.mark.parametrize(
    ("used", "reason"), [(2, "hold_last_slot_reserved"), (3, "hold_budget_spent")]
)
def test_restart_refusal_ignores_the_persisted_benefit(
    used, reason, monkeypatch
) -> None:
    # #5420: a refused window never takes the old persisted benefit (2.34).
    writer = _restarted_writer(used)
    assert writer.financial_target_needs_write(55, 55.5)
    _, run = _skip_coord(writer, None, monkeypatch)
    assert run(START) == {}
    entry = writer.snapshot()["financial_write_summary"]["unprotected_holds"][0]
    assert (entry["reason"], entry["estimated_loss_eur"]) == (reason, None)
    assert entry["estimated_loss_reason"] == "benefit_unknown"


@requires_solver
def test_restart_loss_for_a_too_short_hold_and_the_decision_log(monkeypatch) -> None:
    # AC-6: hold_too_short with no live benefit, figure from the store.
    writer = _restarted_writer(0)
    coord, run = _skip_coord(writer, None, monkeypatch, window=900)
    logged = []
    coord._note_reserve_decision = lambda *a, **k: logged.append((a, k))
    assert run(START) == {}
    entry = writer.snapshot()["financial_write_summary"]["unprotected_holds"][0]
    assert (entry["reason"], entry["estimated_loss_eur"]) == ("hold_too_short", 2.34)
    assert logged[0][0] == ("hold_skipped",)
    assert logged[0][1]["benefit_eur"] == 2.34


@requires_solver
def test_restart_below_min_benefit_reports_the_live_benefit(monkeypatch) -> None:
    # AC-3: the live benefit wins over the stored one.
    writer = _restarted_writer(0)
    _, run = _skip_coord(writer, 0.01, monkeypatch)
    assert run(START) == {}
    entry = writer.snapshot()["financial_write_summary"]["unprotected_holds"][0]
    assert (entry["reason"], entry["estimated_loss_eur"]) == (
        "hold_below_min_benefit",
        0.01,
    )


@requires_solver
def test_live_benefit_beats_persisted_and_none_stays_null(monkeypatch) -> None:
    writer = _restarted_writer(3)
    _, run = _skip_coord(writer, 1.5, monkeypatch)
    run(START)
    snap = writer.snapshot()["financial_write_summary"]["unprotected_holds"]
    assert snap[0]["estimated_loss_eur"] == 1.5
    writer = _restarted_writer(3, benefit=None)
    _, run = _skip_coord(writer, None, monkeypatch)
    run(START)
    snap = writer.snapshot()["financial_write_summary"]["unprotected_holds"]
    assert snap[0]["estimated_loss_eur"] is None


@requires_solver
def test_a_handed_over_hold_stores_its_benefit(monkeypatch) -> None:
    # AC-1
    writer = BackupReserveWriter()
    _, run = _skip_coord(writer, 1.2345, monkeypatch)
    assert run(START)["financial_target"] == 55.0
    assert writer.last_hold_benefit == {
        "target": 55,
        "benefit_eur": 1.23,
        "at": START.isoformat(),
    }
    assert writer.hold_benefit_unsaved is True


@requires_solver
def test_a_hold_window_of_3599_seconds_is_refused_on_the_last_slot(monkeypatch) -> None:
    writer = BackupReserveWriter()
    writer._real.financial_today = 2
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE,
        _record_hold_gate_decision=lambda *a, **k: None,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        _outage_gate_open=lambda: False,
        lp_plan_view=lambda: view,
        _read_soc_percent=lambda: 55.5,
        _reserve_percent_now=lambda: 20.0,
        backup_reserve=writer,
        decision_explanation=SimpleNamespace(benefit_eur=1.0),
    )
    run = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)
    monkeypatch.setattr(mod, "hold_window_seconds", lambda rows, now: 3599)
    monkeypatch.setattr(mod, "hold_window_protects_charge", lambda rows, now: False)
    monkeypatch.setattr(mod, "charge_ahead", lambda *a, **k: False)
    assert run(START) == {}
    assert writer._real.hold_skips_today == {"hold_last_slot_reserved": 1}
    run(START)  # same window: counted once
    assert writer._real.hold_skips_today == {"hold_last_slot_reserved": 1}
    monkeypatch.setattr(mod, "hold_window_seconds", lambda rows, now: 3600)
    assert run(START)["financial_target"] == 55.0


@requires_solver
def test_a_raise_already_in_place_is_never_refused_by_the_last_slot() -> None:
    writer = BackupReserveWriter()
    writer._real.financial_today = 2
    writer._fin_raised = True
    writer._fin_level = 55
    handover = _coord(writer=writer)
    if writer.financial_target_needs_write(55.0, 55.5):
        pytest.skip("raise state not representable without a write")
    assert handover(START)["financial_target"] == 55.0


@requires_solver
def test_available_budget_hands_over_as_before() -> None:
    writer = BackupReserveWriter()
    assert writer.financial_hold_available is True
    assert _coord(writer=writer)(START)["financial_target"] == 55.0


@requires_solver
async def test_executed_plan_rows_carry_no_hold_and_the_reserve_stays_emergency() -> (
    None
):
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    raw = lp_series_rows(view, None, True)
    assert raw[0]["action"] == "hold"
    record = HoldExecutionRecord(
        quarter_start=raw[0]["start"],
        decision="model_self_consume",
        reason="not_live",
    )
    rows = lp_series_rows(view, None, True, hold_execution=record, max_discharge_kw=3.0)
    assert rows[0]["action"] != "hold"
    assert financial_reserve_target(rows, 55.5, 20.0, START, 43200.0) is None
    # The budget-spent handover on the raw plan hands over nothing either, so
    # the writer keeps the emergency level.
    hub = FakeHub()
    driver = Driver(_writer(hub))
    _spend_budget(driver.writer)
    assert _coord(writer=driver.writer)(START) == {}
    await _fin(driver, 20.0, None, soc=55.5, until=None)
    assert driver.writer.target_pct == 20
    assert driver.writer.financial_raised_level is None


# -- keep the raise while the planned charge has no SoC headroom (#3222) ------


def _rows(*specs):
    """Plan rows from ``(minutes, action, battery_kw)`` tuples, 15 min apart."""
    return [
        {
            "start": (START + timedelta(minutes=m)).isoformat(),
            "action": a,
            "battery_kw": kw,
        }
        for m, a, kw in specs
    ]


class _Handover:
    def __init__(self, monkeypatch, *, soc=96.4, capacity=10.0, rows=None) -> None:
        self.rows = rows
        self.soc = soc
        monkeypatch.setattr(mod, "lp_series_rows", lambda *a, **k: self.rows)
        self.coord = SimpleNamespace(
            control_mode=CONTROL_MODE_ACTIVE,
            _record_hold_gate_decision=lambda *a, **k: None,
            config=SimpleNamespace(
                control_execution_enabled=True,
                hold_value_worthy=False,
                allow_grid_charging=True,
                battery_capacity_kwh=capacity,
            ),
            _outage_gate_open=lambda: False,
            lp_plan_view=lambda: None,
            _read_soc_percent=lambda: self.soc,
            _reserve_percent_now=lambda: 20.0,
            backup_reserve=None,
            _dispatch_gap_records=[],
            _note_boundary_quarter=lambda *args: None,
        )
        cls = mod.AlphaEmsCoordinator
        self.coord._note_dispatch_gap = lambda r: (
            self.coord._dispatch_gap_records.insert(0, r)
        )
        self.coord._note_charge_not_started = cls._note_charge_not_started.__get__(
            self.coord
        )
        self.run = cls._financial_reserve_handover.__get__(self.coord)


_HOLD_THEN_CHARGE = [(0, "hold", 0.0), (15, "charge", 5.12), (30, "charge", 5.12)]
_HOLD_LONG = [
    (0, "hold", 0.0),
    (15, "hold", 0.0),
    (30, "charge", 5.12),
    (45, "discharge", -3.0),
]


def test_raise_is_kept_through_a_charge_row_without_headroom(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    first = h.run(START)
    assert first["financial_target"] == 96.0
    h.rows = _rows(*_HOLD_LONG)
    # 96.4 % of 10 kWh: 0.36 kWh headroom < min(1.28, 1.0)
    out = h.run(START + timedelta(minutes=30))
    assert out["financial_target"] == 96.0
    assert out["soc_pct"] == 96.4
    assert h.coord._financial_anchor == START
    assert out["financial_until"] > time.monotonic()
    records = h.coord._dispatch_gap_records
    assert len(records) == 1
    assert records[0]["kind"] == "charge_not_started"
    assert records[0]["reason"] == "no_soc_headroom"
    assert records[0]["soc_pct"] == 96.4
    assert records[0]["quarter_start"] == (START + timedelta(minutes=30)).isoformat()
    # Repeated cycle in the same quarter: still kept, no second record.
    h.run(START + timedelta(minutes=31))
    assert len(h.coord._dispatch_gap_records) == 1


def test_raise_is_released_once_the_charge_is_startable(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    h.run(START)
    h.soc = 80.0  # 2 kWh headroom
    assert h.run(START + timedelta(minutes=30)) == {}
    assert h.coord._financial_anchor is None
    assert h.coord._financial_last is None
    assert h.coord._dispatch_gap_records == []


def test_raise_is_released_when_the_remembered_end_has_passed(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    first = h.run(START)
    assert first
    # The remembered end is the start of the discharge row (45 min).
    assert h.run(START + timedelta(minutes=46)) == {}
    assert h.coord._financial_anchor is None


@pytest.mark.parametrize("capacity", [None, 0.0])
def test_unknown_capacity_counts_as_startable(monkeypatch, capacity) -> None:
    h = _Handover(monkeypatch, capacity=capacity, rows=_rows(*_HOLD_LONG))
    h.run(START)
    assert h.run(START + timedelta(minutes=30)) == {}


def test_unknown_soc_counts_as_startable(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    h.run(START)
    h.soc = None
    assert h.run(START + timedelta(minutes=30)) == {}


def test_no_keep_without_a_remembered_raise(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_THEN_CHARGE))
    assert h.run(START + timedelta(minutes=15)) == {}
    assert h.coord._dispatch_gap_records == []


def test_keep_stops_at_the_twelve_hour_cap(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    h.run(START)
    h.coord._financial_anchor = START - timedelta(hours=11, minutes=50)
    h.coord._financial_last = (96, START + timedelta(hours=5))
    assert h.run(START + timedelta(minutes=30)) == {}


def test_a_non_charge_row_after_a_hold_releases(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    h.run(START)
    h.rows = _rows((0, "hold", 0.0), (15, "self_consume", -1.0), (60, "hold", 0.0))
    assert h.run(START + timedelta(minutes=20)) == {}


# -- keep the raise through a startable charge when a hold follows (#3469) ----

_H_C_H = [
    (0, "hold", 0.0),
    (15, "charge", 5.12),
    (30, "hold", 0.0),
    (45, "hold", 0.0),
    (60, "discharge", -3.0),
]


def test_raise_is_kept_through_a_startable_charge_before_another_hold(
    monkeypatch,
) -> None:
    h = _Handover(monkeypatch, soc=80.4, rows=_rows(*_H_C_H))
    first = h.run(START)
    assert first["financial_target"] == 80.0
    assert h.coord._financial_last[1] == START + timedelta(minutes=60)
    out = h.run(START + timedelta(minutes=15))
    assert out["financial_target"] == 80.0
    assert out["soc_pct"] == 80.4
    assert h.coord._financial_anchor == START
    assert h.coord._financial_last == (80, START + timedelta(minutes=60))
    assert h.coord._dispatch_gap_records == []  # the charge is not "not started"


def test_kept_until_is_the_next_hold_end_not_the_remembered_end(monkeypatch) -> None:
    # The remembered end is the discharge at 30 min; the later hold runs to 120.
    rows = _rows(
        (0, "hold", 0.0),
        (15, "charge", 5.12),
        (30, "hold", 0.0),
        (45, "hold", 0.0),
        (60, "hold", 0.0),
        (75, "hold", 0.0),
        (90, "hold", 0.0),
        (105, "discharge", -3.0),
    )
    h = _Handover(monkeypatch, soc=80.4, rows=rows)
    h.run(START)
    h.coord._financial_last = (80, START + timedelta(minutes=20))
    now = START + timedelta(minutes=16)
    out = h.run(now)
    expected = START + timedelta(minutes=105)
    assert h.coord._financial_last == (80, expected)
    assert expected > START + timedelta(minutes=20)
    base = time.monotonic()
    assert out["financial_until"] - base == pytest.approx(
        (expected - now).total_seconds(), abs=2.0
    )


def test_kept_until_is_capped_by_the_twelve_hour_anchor_cap(monkeypatch) -> None:
    h = _Handover(monkeypatch, soc=80.4, rows=_rows(*_H_C_H))
    h.run(START)
    anchor = START - timedelta(hours=11, minutes=50)  # cap = START + 10 min
    rows = _rows((0, "charge", 5.12), (5, "hold", 0.0), (45, "hold", 0.0))
    h.rows = rows
    h.coord._financial_anchor = anchor
    h.coord._financial_last = (80, START + timedelta(hours=1))
    out = h.run(START + timedelta(minutes=1))
    cap = anchor + timedelta(seconds=FINANCIAL_MAX_RAISE_S)
    assert h.coord._financial_last == (80, cap)
    assert out["financial_until"] - time.monotonic() == pytest.approx(
        (cap - (START + timedelta(minutes=1))).total_seconds(), abs=2.0
    )


def test_the_next_hold_at_or_after_the_cap_releases(monkeypatch) -> None:
    h = _Handover(monkeypatch, soc=80.4, rows=_rows(*_H_C_H))
    h.run(START)
    # cap = START + 20 min; the next hold starts at 30 min
    h.coord._financial_anchor = START - timedelta(hours=12) + timedelta(minutes=20)
    assert h.run(START + timedelta(minutes=15)) == {}
    assert h.coord._financial_anchor is None
    assert h.coord._financial_last is None
    # exactly at the cap: still released
    h2 = _Handover(monkeypatch, soc=80.4, rows=_rows(*_H_C_H))
    h2.run(START)
    h2.coord._financial_anchor = START - timedelta(hours=12) + timedelta(minutes=30)
    assert h2.run(START + timedelta(minutes=15)) == {}


def test_a_discharge_between_the_charge_and_the_hold_releases(monkeypatch) -> None:
    rows = _rows(
        (0, "hold", 0.0),
        (15, "charge", 5.12),
        (30, "discharge", -3.0),
        (45, "discharge", -3.0),
        (60, "hold", 0.0),
    )
    h = _Handover(monkeypatch, soc=80.4, rows=rows)
    assert h.run(START)["financial_target"] == 80.0
    assert h.run(START + timedelta(minutes=15)) == {}
    assert h.coord._financial_anchor is None
    assert h.coord._financial_last is None


def test_no_later_hold_releases_a_startable_charge(monkeypatch) -> None:
    h = _Handover(monkeypatch, soc=80.4, rows=_rows(*_HOLD_THEN_CHARGE))
    h.run(START)
    assert h.run(START + timedelta(minutes=15)) == {}
    assert h.coord._financial_anchor is None
    assert h.coord._financial_last is None


def test_a_remembered_target_above_the_soc_releases(monkeypatch) -> None:
    h = _Handover(monkeypatch, soc=80.4, rows=_rows(*_H_C_H))
    h.run(START)
    h.soc = 79.9  # floor 79 < remembered 80
    assert h.run(START + timedelta(minutes=15)) == {}
    assert h.coord._financial_anchor is None
    h2 = _Handover(monkeypatch, soc=80.4, rows=_rows(*_H_C_H))
    h2.run(START)
    h2.soc = 80.0  # floor 80 == target: kept
    assert h2.run(START + timedelta(minutes=15))["financial_target"] == 80.0


def test_unknown_soc_releases_a_charge_before_another_hold(monkeypatch) -> None:
    h = _Handover(monkeypatch, soc=80.4, rows=_rows(*_H_C_H))
    h.run(START)
    h.soc = None
    assert h.run(START + timedelta(minutes=15)) == {}


@pytest.mark.parametrize("capacity", [None, 0.0])
def test_unknown_capacity_still_keeps_before_another_hold(
    monkeypatch, capacity
) -> None:
    h = _Handover(monkeypatch, soc=80.4, capacity=capacity, rows=_rows(*_H_C_H))
    h.run(START)
    assert h.run(START + timedelta(minutes=15))["financial_target"] == 80.0


@pytest.mark.parametrize("emergency", [None, 20.0, 40.0])
async def test_hold_charge_hold_pattern_writes_no_end_with_the_real_writer(
    monkeypatch, emergency
) -> None:
    """AC-1: hold, charge, hold, charge, hold: no end, one raise per hold row."""
    hub = FakeHub()
    driver = Driver(_writer(hub))
    rows = _rows(
        (0, "hold", 0.0),
        (15, "charge", 5.12),
        (30, "hold", 0.0),
        (45, "charge", 5.12),
        (60, "hold", 0.0),
        (75, "discharge", -3.0),
    )
    h = _Handover(monkeypatch, soc=60.4, rows=rows)
    h.coord._reserve_percent_now = lambda: emergency
    floor = emergency if emergency is not None else 10.0
    ledger = driver.writer._real

    async def feed(out) -> None:
        until = driver.t + (out["financial_until"] - time.monotonic())
        await _fin(driver, floor, out["financial_target"], out["soc_pct"], until=until)

    levels = []
    for minute, soc in [(0, 60.4), (16, 61.0), (31, 66.0), (46, 67.0), (61, 72.0)]:
        h.soc = soc
        out = h.run(START + timedelta(minutes=minute))
        assert out, minute
        levels.append(out["financial_target"])
        await feed(out)
    # The raise keeps its level while another charge follows before the
    # discharge (no slot per charge quarter) and rises once after the last one.
    assert levels == [60.0, 60.0, 60.0, 60.0, 72.0]
    assert h.coord._financial_anchor == START
    assert ledger.financial_end_today == 0  # no financial_end write
    assert ledger.financial_today == 2  # the first raise and one after the charges
    assert driver.writer.financial_raised_level is not None


# -- boundary of the startability rule and the real writer (#3222) ------------


def _rows_kw(kw: float):
    return _rows(
        (0, "hold", 0.0), (15, "hold", 0.0), (30, "charge", kw), (45, "discharge", -3.0)
    )


@pytest.mark.parametrize(
    ("kw", "soc", "kept"),
    [
        # Row of 1.28 kWh: the 1.0 kWh floor is the bound (capacity 10 kWh).
        (5.12, 90.0, False),  # headroom 1.0 == bound: startable
        (5.12, 90.1, True),  # just below
        # Row of 0.5 kWh (smaller than 1.0): the row energy is the bound.
        (2.0, 95.0, False),  # headroom 0.5 == bound: startable
        (2.0, 95.1, True),  # just below
        (2.0, 92.0, False),  # 0.8 kWh headroom is enough for a 0.5 kWh row
    ],
)
def test_startability_boundary(monkeypatch, kw, soc, kept) -> None:
    h = _Handover(monkeypatch, soc=soc, rows=_rows_kw(kw))
    assert h.run(START)
    out = h.run(START + timedelta(minutes=30))
    assert bool(out) is kept


async def test_kept_raise_is_a_no_op_for_the_real_writer(
    monkeypatch,
) -> None:
    hub = FakeHub()
    driver = Driver(_writer(hub))
    h = _Handover(monkeypatch, soc=96.4, rows=_rows_kw(5.12))

    async def feed(out) -> None:
        until = driver.t + (out["financial_until"] - time.monotonic())
        await _fin(driver, 20.0, out["financial_target"], out["soc_pct"], until=until)

    await feed(h.run(START))
    ledger = driver.writer._real
    writes = list(hub.writes)
    counters = (ledger.financial_today, ledger.financial_reassert_today)
    assert writes and writes[-1][1] == 96  # the hold raised the reserve
    assert driver.writer.financial_raised_level == 96

    kept = h.run(START + timedelta(minutes=30))
    assert kept["financial_target"] == 96.0
    await feed(kept)
    await feed(h.run(START + timedelta(minutes=31)))
    assert hub.writes == writes  # no release, no new write
    assert (ledger.financial_today, ledger.financial_reassert_today) == counters
    level = driver.writer.financial_raised_level
    assert level is not None and 20 <= level <= 96  # [emergency, floor(SoC)]


# -- the same case through the real step, writer and plan rows (#3249) --------

_NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
_CHARGE_AC_KWH = 0.87  # one 15 min quarter, benefit EUR 0.00
_EMERGENCY_STATES = [
    pytest.param(15.0, id="emergency-off"),
    pytest.param(20.0, id="emergency-on-not-raised"),
    pytest.param(40.0, id="emergency-on-raised"),
]


def _plan_step(i: int, charge: float = 0.0, discharge: float = 0.0) -> SimpleNamespace:
    return SimpleNamespace(
        step=i,
        import_kwh=charge,
        export_kwh=0.0,
        charge_ac_kwh=charge,
        discharge_ac_kwh=discharge,
        pv_used_kwh=0.0,
        grid_charge_kwh=charge,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=9.6,
        stored_energy_value_eur_kwh=0.1,
    )


def _charge_view() -> LpPlanView:
    """Hold, one 0.87 kWh charge quarter (benefit 0.00), then a discharge."""
    steps = (
        _plan_step(0),
        _plan_step(1, charge=_CHARGE_AC_KWH),
        _plan_step(2, discharge=1.0),
        _plan_step(3, discharge=1.0),
    )
    return LpPlanView(
        anchor=_NOW,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=(0.2,) * 4,
        export_price=(0.05,) * 4,
        load_kwh=(0.1,) * 4,
        pv_kwh=(0.0,) * 4,
        soc0_kwh=9.64,
    )


class _Cfg:
    """The real config with the plan-related fields set."""

    control_execution_enabled = True
    allow_grid_charging = True
    battery_capacity_kwh = 10.0  # not the default capacity

    def __init__(self, inner) -> None:
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)


@pytest.fixture(autouse=True)
def _single_quarter_holds_for_real_step_tests(request, monkeypatch) -> None:
    """The real-step tests use a one-quarter hold plan: lift the #3384 minimum.

    The skip rule has its own tests (``_hold_gate``); these tests are about the
    raise, the keep and the release, not about whether a hold is long enough.
    """
    if "setup" in request.fixturenames:
        monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)


def _real_step_setup(s, view, soc, emergency) -> None:
    c = s.coord
    c._outage_gate_open = lambda: False
    c.control_mode = CONTROL_MODE_ACTIVE
    c.config = _Cfg(c.config)
    c.lp_plan_view = lambda: view
    c._read_soc_percent = lambda: soc[0]
    c._reserve_percent_now = lambda: emergency
    # A known hold benefit above the hurdle: the hold gate fails closed without.
    c.decision_explanation = SimpleNamespace(benefit_eur=1.0)


def _counters(s) -> dict:
    d = s.coord.backup_reserve.to_dict()
    return {k: d[k] for k in d if k.startswith("writes_today")}


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_real_step_keeps_a_held_raise_for_a_zero_benefit_charge_without_headroom(
    setup,  # noqa: F811
    emergency,
) -> None:
    s = setup
    soc = [96.4]
    view = _charge_view()
    _real_step_setup(s, view, soc, emergency)
    rows = lp_series_rows(view, None, True)
    assert [r["action"] for r in rows[:2]] == ["hold", "charge"]
    assert rows[1]["battery_kw"] == pytest.approx(_CHARGE_AC_KWH * 4)

    # Round 1 (hold quarter): the raise goes to floor(96.4) = 96.
    await s.coord._async_backup_reserve_step(_NOW)
    assert s.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, 96)
    writer = s.coord.backup_reserve
    assert writer.financial_raised_level == 96
    writes = list(s.hub.writes)
    calls = list(s.service_calls)
    counters = _counters(s)

    # Round 2 (charge quarter, 0.36 kWh headroom < 0.87 kWh row): keep.
    later = _NOW + timedelta(minutes=16)
    with freeze_time(later):
        out = s.coord._financial_reserve_handover(later)
        await s.coord._async_backup_reserve_step(later)
    assert out["financial_target"] == 96.0
    assert s.hub.writes == writes  # AC-1: no reserve write
    assert s.service_calls == calls
    assert _counters(s) == counters  # AC-2: nothing spent
    assert writer.financial_raised_level == 96
    gaps = [
        g for g in s.coord._dispatch_gap_records if g["kind"] == "charge_not_started"
    ]
    assert len(gaps) == 1  # AC-3
    assert gaps[0]["reason"] == CHARGE_NOT_STARTED_NO_SOC_HEADROOM
    assert gaps[0]["reason"] == "no_soc_headroom"
    assert gaps[0]["soc_pct"] == 96.4
    addresses = {a for a, _ in s.hub.writes}
    assert addresses == {BACKUP_RESERVE_WRITE_REGISTER}
    assert not addresses & set(NEVER_WRITE_REGISTERS)


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_real_step_releases_the_raise_when_the_charge_can_start(
    setup,  # noqa: F811
    emergency,
) -> None:
    s = setup
    soc = [96.4]
    _real_step_setup(s, _charge_view(), soc, emergency)
    await s.coord._async_backup_reserve_step(_NOW)
    assert s.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, 96)

    soc[0] = 80.0  # 2 kWh headroom: the charge is startable (AC-4)
    later = _NOW + timedelta(minutes=16)
    assert s.coord._financial_reserve_handover(later) == {}
    await s.coord._async_backup_reserve_step(later)
    assert s.hub.writes[-1][0] == BACKUP_RESERVE_WRITE_REGISTER
    assert s.hub.writes[-1][1] < 96  # released towards the emergency level
    assert not [
        g for g in s.coord._dispatch_gap_records if g["kind"] == "charge_not_started"
    ]


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_real_step_ignores_a_small_soc_drop_while_the_raise_holds(
    setup,  # noqa: F811
    emergency,
) -> None:
    """A SoC drop below the held level follows it; a plan-only small drop waits.

    #3254 AC-1 ignores a small lowering of the plan target, but the held level
    is never above floor(SoC): 98 -> SoC 96.4 writes 96, as before #3254.
    """
    s = setup
    soc = [98.4]
    _real_step_setup(s, _charge_view(), soc, emergency)
    await s.coord._async_backup_reserve_step(_NOW)
    assert s.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, 98)
    writer = s.coord.backup_reserve

    soc[0] = 96.4  # a 2 point drop, below FINANCIAL_SMALL_DROP_PCT
    assert FINANCIAL_SMALL_DROP_PCT > 98 - 96
    later = _NOW + timedelta(minutes=10)
    with freeze_time(later):
        out = s.coord._financial_reserve_handover(later)
        await s.coord._async_backup_reserve_step(later)
    assert out["financial_target"] == 96.0
    # The held level 98 is above floor(SoC): the target follows to 96 at once
    # (the write itself waits for the normal write interval, as before #3254).
    assert writer.target_pct == 96
    assert writer.snapshot()["target_source"] == "financial"
    assert writer.financial_target_needs_write(100.0, 100.4) is True


# -- restore a released hold when the plan-update budget is spent (#3255) -----


def _released_state(s, emergency, *, until, fin_today=3, reassert=0) -> None:
    """The hold was released (never started); plan updates spent, inverter at
    the emergency level, the released memory valid until ``until``."""
    w = s.coord.backup_reserve
    w.drop_financial()
    w._fin_raised = False
    w._clear_released()
    w._released_level = 96
    w._released_until_utc = until.timestamp()
    w._real.financial_today = fin_today
    w._real.financial_reassert_today = reassert
    w._real.last_at = None
    s.hub.value = int(emergency)
    w.readback_pct = float(emergency)
    w._real.last_level = int(emergency)


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_real_step_restores_a_released_hold_with_a_spent_plan_budget(
    setup,  # noqa: F811
    emergency,
) -> None:
    s = setup
    _real_step_setup(s, _charge_view(), [96.4], emergency)
    writer = s.coord.backup_reserve
    _released_state(s, emergency, until=_NOW + timedelta(hours=1))
    # Plan updates stop at 3 (4-cap minus the reserved restore room).
    assert writer.financial_restore_available(_NOW.timestamp()) is True
    await s.coord._async_backup_reserve_step(_NOW)
    assert s.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, 96)
    snap = writer.snapshot()
    assert snap["writes_today_financial"] == 3
    assert snap["writes_today_financial_reassert"] == 1
    assert writer.financial_raised_level == 96
    assert writer.target_pct >= 96 > emergency
    assert s.hub.writes[-1][1] >= max(int(emergency), 10)


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_real_step_restore_obeys_the_combined_cap(
    setup,  # noqa: F811
    emergency,
) -> None:
    """Restores at sums 3, 4, 5 are written; the sum-6 restore is refused."""
    s = setup
    _real_step_setup(s, _charge_view(), [96.4], emergency)
    writer = s.coord.backup_reserve
    for reassert in (0, 1, 2):
        _released_state(
            s, emergency, until=_NOW + timedelta(hours=1), reassert=reassert
        )
        before = len(s.hub.writes)
        now = _NOW + timedelta(seconds=10 * reassert)
        await s.coord._async_backup_reserve_step(now)
        assert len(s.hub.writes) == before + 1
        assert s.hub.writes[-1][1] == 96
        assert writer.snapshot()["writes_today_financial_reassert"] == reassert + 1
        assert writer.snapshot()["writes_today_financial"] == 3
    _released_state(s, emergency, until=_NOW + timedelta(hours=1), reassert=3)
    assert writer.financial_restore_available(_NOW.timestamp()) is False
    before = len(s.hub.writes)
    await s.coord._async_backup_reserve_step(_NOW + timedelta(seconds=40))
    assert len(s.hub.writes) == before
    assert writer.snapshot()["writes_today_financial_reassert"] == 3
    # The writer itself refuses a restore at the combined cap.
    await writer.async_step(
        now=time.monotonic(),
        day=_NOW.date().isoformat(),
        now_iso=_NOW.isoformat(),
        option_on=True,
        hub_set=True,
        reserve_pct=float(emergency),
        cutoff_pct=10.0,
        outage_suspected=False,
        financial_target=96.0,
        financial_until=time.monotonic() + 3600,
        soc_pct=96.4,
    )
    assert writer.last_decision_reason.endswith("pending_daily_cap")
    assert len(s.hub.writes) == before


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_real_step_an_expired_release_memory_restores_nothing(
    setup,  # noqa: F811
    emergency,
) -> None:
    s = setup
    _real_step_setup(s, _charge_view(), [96.4], emergency)
    writer = s.coord.backup_reserve
    _released_state(s, emergency, until=_NOW - timedelta(seconds=1))
    assert writer.financial_restore_available(_NOW.timestamp()) is False
    assert s.coord._financial_reserve_handover(_NOW) == {}
    before = len(s.hub.writes)
    await s.coord._async_backup_reserve_step(_NOW)
    assert len(s.hub.writes) == before
    assert writer.snapshot()["writes_today_financial_reassert"] == 0


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
@pytest.mark.parametrize("age_s", [7200.0, 5.0], ids=["old-write", "young-write"])
async def test_restart_restores_a_released_hold_with_a_spent_plan_budget(
    setup,  # noqa: F811
    emergency,
    age_s,
) -> None:
    s = setup
    _real_step_setup(s, _charge_view(), [96.4], emergency)
    writer = s.coord.backup_reserve
    s.hub.value = int(emergency)
    raw = {
        "day": _NOW.date().isoformat(),
        "today": 3,
        "total": 3,
        "financial_today": 3,
        "financial_reassert_today": 0,
        "last_at": (_NOW - timedelta(seconds=age_s)).isoformat(),
        "last_level": int(emergency),
        "released_level": 96,
        "released_until": (_NOW + timedelta(hours=1)).isoformat(),
    }
    writer.restore(
        raw,
        day=_NOW.date().isoformat(),
        now=time.monotonic(),
        age_s=age_s,
        now_utc=_NOW.timestamp(),
    )
    assert writer.financial_restore_available(_NOW.timestamp()) is True
    s.hub.writes.clear()
    today_before = writer.snapshot()["writes_today"]
    await s.coord._async_backup_reserve_step(_NOW)
    snap = writer.snapshot()
    if age_s > 3600:
        assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 96)]
        assert snap["writes_today_financial"] == 3
        assert snap["writes_today_financial_reassert"] == 1
        assert snap["writes_today"] == today_before + 1
    else:
        assert s.hub.writes == []
        assert "pending_interval" in writer.last_decision_reason
        assert snap["writes_today_financial_reassert"] == 0
        assert snap["writes_today"] == today_before
        # The next round after the interval writes the restore.
        s.hub.writes.clear()
        writer._real.last_at -= MIN_WRITE_INTERVAL_S  # the interval has passed
        await s.coord._async_backup_reserve_step(_NOW)
        assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 96)]
        assert writer.snapshot()["writes_today_financial_reassert"] == 1


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_restore_spends_no_emergency_write_and_never_blocks_one(
    setup,  # noqa: F811
    emergency,
) -> None:
    """AC-4: a restore uses the reassert budget only, also at the combined cap."""
    s = setup
    _real_step_setup(s, _charge_view(), [96.4], emergency)
    writer = s.coord.backup_reserve
    _released_state(s, emergency, until=_NOW + timedelta(hours=1), reassert=2)
    emergency_before = writer.snapshot()["writes_today_emergency"]
    await s.coord._async_backup_reserve_step(_NOW)
    snap = writer.snapshot()
    assert s.hub.writes[-1][1] == 96
    assert snap["writes_today_financial_reassert"] == 3  # combined sum is now 6
    assert snap["writes_today_emergency"] == emergency_before  # none consumed
    # The combined raise cap is spent, yet an emergency raise is still written.
    writer.drop_financial()
    writer._fin_raised = False
    writer._clear_released()
    writer.readback_pct = float(emergency)
    writer._real.last_level = int(emergency)
    writer._real.last_at = None
    s.hub.value = int(emergency)
    higher = int(emergency) + 5
    before = len(s.hub.writes)
    await writer.async_step(
        now=time.monotonic(),
        day=_NOW.date().isoformat(),
        now_iso=_NOW.isoformat(),
        option_on=True,
        hub_set=True,
        reserve_pct=float(higher),
        cutoff_pct=10.0,
        outage_suspected=False,
    )
    assert s.hub.writes[before:] == [(BACKUP_RESERVE_WRITE_REGISTER, higher)]
    assert writer.snapshot()["writes_today_emergency"] == emergency_before + 1
    assert writer.snapshot()["writes_today_financial_reassert"] == 3


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
@pytest.mark.parametrize(
    ("extra_s", "restored"), [(0, True), (1, False)], ids=["at-12h", "past-12h"]
)
async def test_restart_restore_is_bounded_by_the_twelve_hour_cap(
    setup,  # noqa: F811
    emergency,
    extra_s,
    restored,
) -> None:
    """AC-4: a stored release end beyond FINANCIAL_MAX_RAISE_S restores nothing."""
    s = setup
    _real_step_setup(s, _charge_view(), [96.4], emergency)
    writer = s.coord.backup_reserve
    s.hub.value = int(emergency)
    until = _NOW + timedelta(seconds=FINANCIAL_MAX_RAISE_S + extra_s)
    raw = {
        "day": _NOW.date().isoformat(),
        "today": 3,
        "total": 3,
        "financial_today": 3,
        "last_at": (_NOW - timedelta(hours=2)).isoformat(),
        "last_level": int(emergency),
        "released_level": 96,
        "released_until": until.isoformat(),
    }
    writer.restore(
        raw,
        day=_NOW.date().isoformat(),
        now=time.monotonic(),
        age_s=7200.0,
        now_utc=_NOW.timestamp(),
    )
    assert writer.financial_restore_available(_NOW.timestamp()) is restored
    s.hub.writes.clear()
    await s.coord._async_backup_reserve_step(_NOW)
    expected = [(BACKUP_RESERVE_WRITE_REGISTER, 96)] if restored else []
    assert s.hub.writes == expected


# -- a charge below the minimum benefit does not release the hold (#3256) -----


def _charge_explanation(
    stored_value: float, assessment=CONFIRMED, action=Action.CHARGE
):
    """The real ``explain_decision`` for a 1 kWh charge: benefit = value - 0.20."""
    step = _decision_step(
        charge_ac_kwh=1.0,
        import_kwh=1.0,
        soc_kwh=6.0,
        stored_energy_value_eur_kwh=stored_value,
    )
    return _explain_decision(step, action, assessment, import_price=0.2)


def _low_benefit_handover(monkeypatch, explanation, soc=80.4):
    """Raise during the hold quarter, then the charge quarter with headroom."""
    h = _Handover(monkeypatch, soc=soc, rows=_rows(*_HOLD_LONG))
    h.coord.backup_reserve = SimpleNamespace(
        release_withheld=None,
        financial_hold_available=True,
        financial_raise_allowed=lambda worthy, now_ts: True,
    )
    assert h.run(START)["financial_target"] == 80.0
    h.coord.decision_explanation = explanation
    return h


@pytest.mark.parametrize(
    ("stored_value", "benefit"), [(0.2, 0.0), (0.205, 0.0), (0.21, 0.01)]
)
def test_known_benefit_below_the_minimum_keeps_the_raise(
    monkeypatch, stored_value, benefit
) -> None:
    explanation = _charge_explanation(stored_value)
    assert explanation.benefit_eur == benefit
    h = _low_benefit_handover(monkeypatch, explanation)
    out = h.run(START + timedelta(minutes=30))
    assert out["financial_target"] == 80.0
    assert h.coord._financial_anchor == START
    assert out["financial_until"] > time.monotonic()
    assert h.coord.backup_reserve.release_withheld == {
        "reason": "below_min_benefit",
        "benefit_eur": benefit,
        "at": (START + timedelta(minutes=30)).isoformat(),
    }


def test_benefit_at_or_above_the_minimum_releases(monkeypatch) -> None:
    at = _charge_explanation(0.22)
    assert at.benefit_eur == FINANCIAL_RELEASE_MIN_BENEFIT_EUR
    for explanation in (at, _charge_explanation(0.4)):
        h = _low_benefit_handover(monkeypatch, explanation)
        assert h.run(START + timedelta(minutes=30)) == {}
        assert h.coord._financial_anchor is None
        assert h.coord.backup_reserve.release_withheld is None


def test_unknown_benefit_releases_but_known_zero_keeps(monkeypatch) -> None:
    unknown = _charge_explanation(0.2, UNCONFIRMED)
    assert unknown.benefit_eur is None
    h = _low_benefit_handover(monkeypatch, unknown)
    assert h.run(START + timedelta(minutes=30)) == {}
    assert h.coord.backup_reserve.release_withheld is None
    known = _charge_explanation(0.2)
    assert known.benefit_eur == 0.0
    h = _low_benefit_handover(monkeypatch, known)
    assert h.run(START + timedelta(minutes=30)) != {}


@pytest.mark.parametrize("explanation", [None, "hold"])
def test_no_explanation_or_another_action_releases(monkeypatch, explanation) -> None:
    if explanation == "hold":
        explanation = _charge_explanation(0.2, action=Action.HOLD)
    h = _low_benefit_handover(monkeypatch, explanation)
    assert h.run(START + timedelta(minutes=30)) == {}


def test_withheld_keep_stops_at_the_twelve_hour_cap(monkeypatch) -> None:
    h = _low_benefit_handover(monkeypatch, _charge_explanation(0.2))
    h.coord._financial_anchor = START - timedelta(hours=11, minutes=10)
    h.coord._financial_last = (80, START + timedelta(hours=5))
    out = h.run(START + timedelta(minutes=30))
    assert out != {}
    remaining = out["financial_until"] - time.monotonic()
    assert remaining <= 20 * 60 + 1
    assert h.run(START + timedelta(minutes=51)) == {}


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
@pytest.mark.parametrize(
    ("stored_value", "kept"), [(0.2, True), (0.21, True), (0.4, False), (None, False)]
)
async def test_real_step_low_benefit_charge_with_headroom_keeps_the_raise(
    setup,  # noqa: F811
    monkeypatch,
    emergency,
    stored_value,
    kept,
) -> None:
    """A non-default threshold of 0.15 EUR; benefit 0.00/0.01 keep, 0.20 or
    unknown releases."""
    monkeypatch.setattr(mod, "FINANCIAL_RELEASE_MIN_BENEFIT_EUR", 0.15)
    s = setup
    soc = [80.4]
    _real_step_setup(s, _charge_view(), soc, emergency)
    await s.coord._async_backup_reserve_step(_NOW)
    assert s.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, 80)
    writer = s.coord.backup_reserve
    writes = list(s.hub.writes)
    counters = _counters(s)
    if stored_value is None:
        s.coord.decision_explanation = _charge_explanation(0.4, UNCONFIRMED)
    else:
        s.coord.decision_explanation = _charge_explanation(stored_value)

    later = _NOW + timedelta(minutes=16)
    with freeze_time(later):
        out = s.coord._financial_reserve_handover(later)
        await s.coord._async_backup_reserve_step(later)
    if kept:
        assert out["financial_target"] == 80.0
        assert s.hub.writes == writes
        assert _counters(s) == counters
        assert writer.financial_raised_level == 80
        withheld = writer.snapshot()["release_withheld"]
        assert withheld["reason"] == "below_min_benefit"
        assert withheld["benefit_eur"] in (0.0, 0.01)
    else:
        assert out == {}
        assert s.hub.writes[-1][1] < 80
        assert writer.snapshot()["release_withheld"] is None


# -- skip a hold raise that is not worth a flash write (#3384) -----------------


_HOLD_ONE = [(0, "hold", 0.0), (15, "charge", 5.12), (30, "charge", 5.12)]
_HOLD_TWO = [(0, "hold", 0.0), (15, "hold", 0.0), (30, "charge", 5.12)]


def _hold_gate(monkeypatch, specs, benefit, *, needs_write=True):
    h = _Handover(monkeypatch, soc=80.4, rows=_rows(*specs))
    h.coord.backup_reserve = SimpleNamespace(
        release_withheld=None,
        financial_hold_available=True,
        financial_raise_allowed=lambda worthy, now_ts: True,
        financial_target_needs_write=lambda target, soc: needs_write,
    )
    h.coord.decision_explanation = SimpleNamespace(benefit_eur=benefit, action="hold")
    h.coord.notes = []
    h.coord._note_reserve_decision = lambda kind, **kw: h.coord.notes.append((kind, kw))
    return h


def test_hold_below_the_minimum_benefit_is_skipped_and_logged(monkeypatch) -> None:
    h = _hold_gate(monkeypatch, _HOLD_TWO, FINANCIAL_HOLD_MIN_BENEFIT_EUR - 0.005)
    assert h.run(START) == {}
    assert h.coord._financial_anchor is None
    assert h.coord._financial_last is None
    ((kind, kw),) = h.coord.notes
    assert kind == "hold_skipped"
    assert kw["reason"] == "hold_below_min_benefit"
    assert kw["benefit_eur"] == FINANCIAL_HOLD_MIN_BENEFIT_EUR - 0.005


@pytest.mark.parametrize("worthy", [False, True])
def test_zero_plan_benefit_yields_to_the_holding_value_only_when_worthy(
    monkeypatch, worthy
) -> None:
    # #4444: a zero plan benefit must not mask a holding value above the hurdle.
    h = _hold_gate(monkeypatch, _HOLD_TWO, 0.0)
    h.coord.holding_benefit = {"benefit_eur": 0.5}
    h.coord.config.hold_value_worthy = worthy
    out = h.run(START)
    reasons = [kw["reason"] for k, kw in h.coord.notes if k == "hold_skipped"]
    if worthy:
        assert reasons == []
        assert out["financial_benefit_eur"] == 0.5  # handover_benefit
        logged = [kw for k, kw in h.coord.notes if k == "financial_decision"]
        assert logged and logged[0]["benefit_eur"] == 0.5
    else:
        assert out == {}
        assert reasons == ["hold_below_min_benefit"]


def test_positive_plan_benefit_wins_with_the_option_on(monkeypatch) -> None:
    h = _hold_gate(monkeypatch, _HOLD_TWO, 0.3)
    h.coord.holding_benefit = {"benefit_eur": 0.9}
    h.coord.config.hold_value_worthy = True
    assert h.run(START)["financial_benefit_eur"] == 0.3


def _with_holding(h, value):
    h.coord.holding_benefit = {"benefit_eur": value}
    return h


def test_unknown_explanation_and_low_holding_figure_is_skipped(monkeypatch) -> None:
    # AC-1: the holding figure is the fallback and it is below the hurdle.
    h = _with_holding(_hold_gate(monkeypatch, _HOLD_TWO, None), 0.01)
    assert h.run(START) == {}
    ((kind, kw),) = h.coord.notes
    assert (kind, kw["reason"], kw["benefit_eur"]) == (
        "hold_skipped",
        "hold_below_min_benefit",
        0.01,
    )


@pytest.mark.parametrize("held", [None, "x", float("nan"), True])
def test_unknown_benefit_everywhere_is_skipped_fail_closed(monkeypatch, held) -> None:
    # AC-2
    h = _with_holding(_hold_gate(monkeypatch, _HOLD_TWO, None), held)
    assert h.run(START) == {}
    ((kind, kw),) = h.coord.notes
    assert (kind, kw["reason"]) == ("hold_skipped", "hold_benefit_unknown")
    assert h.coord._financial_last is None


@pytest.mark.parametrize(
    ("explained", "held"),
    [(0.5, None), (FINANCIAL_HOLD_MIN_BENEFIT_EUR, None), (None, 0.5), (None, 1)],
)
def test_known_benefit_at_the_hurdle_or_more_still_writes(
    monkeypatch, explained, held
) -> None:
    # AC-3 and AC-4: the write log carries the figure the gate used.
    h = _with_holding(_hold_gate(monkeypatch, _HOLD_TWO, explained), held)
    out = h.run(START)
    assert out["financial_target"]
    assert h.coord.notes == [] or h.coord.notes[0][0] != "hold_skipped"
    used = explained if explained is not None else float(held)
    assert out["financial_benefit_eur"] == used
    logged = [kw for k, kw in h.coord.notes if k == "financial_decision"]
    assert logged and logged[0]["benefit_eur"] == used


def test_a_single_quarter_hold_is_skipped_and_logged(monkeypatch) -> None:
    h = _hold_gate(monkeypatch, _HOLD_ONE, 0.5)
    assert h.run(START) == {}
    assert [(k, kw["reason"]) for k, kw in h.coord.notes] == [
        ("hold_skipped", "hold_too_short")
    ]


def test_a_skipped_window_is_counted_once_per_reason_and_stored(
    monkeypatch,
) -> None:
    from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter

    h = _hold_gate(monkeypatch, _HOLD_ONE, 0.5)
    writer = BackupReserveWriter()
    writer.financial_target_needs_write = lambda target, soc: True
    h.coord.backup_reserve = writer
    for _ in range(3):  # the same window, re-evaluated every cycle
        assert h.run(START) == {}
    summary = writer.snapshot()["financial_write_summary"]
    assert summary["hold_skips"] == {"hold_too_short": 1}
    assert writer.skips_unsaved is True


def test_the_raise_hands_the_benefit_to_the_writer_as_a_float_or_none(
    monkeypatch,
) -> None:
    assert (
        _hold_gate(monkeypatch, _HOLD_TWO, 0.5).run(START)["financial_benefit_eur"]
        == 0.5
    )
    h = _hold_gate(monkeypatch, _HOLD_TWO, None)
    assert h.run(START) == {}  # unknown: skipped, nothing handed over


def test_a_hold_step_hands_over_the_holding_benefit_when_known(monkeypatch) -> None:
    # Right after a restart the explanation can be absent or carry no figure;
    # the plan's holding benefit is the known estimate for the write log.
    h = _hold_gate(monkeypatch, _HOLD_TWO, None)
    h.coord.holding_benefit = {"benefit_eur": 0.37}
    out = h.run(START)
    assert out["financial_benefit_eur"] == 0.37
    assert h.coord.notes[-1][1]["benefit_eur"] == 0.37
    h = _hold_gate(monkeypatch, _HOLD_TWO, None)
    h.coord.decision_explanation = None
    h.coord.holding_benefit = {"benefit_eur": 0.37}
    assert h.run(START)["financial_benefit_eur"] == 0.37
    # the explanation figure still wins; an unknown one is skipped
    h = _hold_gate(monkeypatch, _HOLD_TWO, 0.5)
    h.coord.holding_benefit = {"benefit_eur": 0.37}
    assert h.run(START)["financial_benefit_eur"] == 0.5
    for held in (None, {}, {"benefit_eur": None}, {"benefit_eur": float("nan")}):
        h = _hold_gate(monkeypatch, _HOLD_TWO, None)
        h.coord.holding_benefit = held
        assert h.run(START) == {}


def test_hold_value_shadow_reads_the_hold_value_of_the_real_report(
    monkeypatch,
) -> None:
    # Real producer into the real consumer: the report of a solved plan feeds
    # the coordinator shadow, which shows the hold value, not the plan figure.
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        TariffAssessment,
    )
    from custom_components.alpha_ems_manager.ems_bridge import (
        holding_benefit_report,
        solve_joint,
    )
    from tests.ems.insight.test_decision_benefit import _hold_problem

    problem = _hold_problem(0.2)
    report = holding_benefit_report(
        problem, solve_joint(problem), TariffAssessment(True)
    )
    assert report is not None
    assert report["benefit_eur"] != report["plan_vs_self_consumption_eur"]
    h = _hold_gate(monkeypatch, _HOLD_TWO, None)
    h.coord.holding_benefit = report
    h.run(START)
    shadow = h.coord.hold_value_shadow
    assert shadow["hold_value_eur_shadow"] == report["benefit_eur"]
    assert shadow["hold_value_eur_shadow"] != report["plan_vs_self_consumption_eur"]
    assert shadow["hold_value_reason"] is None
    assert set(shadow) >= {"worthy_with_hold_value_shadow", "worthy_real", "differs"}


def test_a_window_of_the_minimum_quarters_is_raised(monkeypatch) -> None:
    assert FINANCIAL_HOLD_MIN_QUARTERS == 2
    h = _hold_gate(monkeypatch, _HOLD_TWO, 0.5)
    assert h.run(START)["financial_target"] == 80.0
    assert "hold_skipped" not in [k for k, _ in h.coord.notes]


@pytest.mark.parametrize("specs", [_HOLD_ONE, _HOLD_TWO])
def test_a_raise_already_in_place_is_never_skipped(monkeypatch, specs) -> None:
    h = _hold_gate(monkeypatch, specs, 0.0, needs_write=False)
    assert h.run(START)["financial_target"] == 80.0
    assert "hold_skipped" not in [k for k, _ in h.coord.notes]


def test_an_unknown_benefit_is_skipped_fail_closed(monkeypatch) -> None:
    h = _hold_gate(monkeypatch, _HOLD_TWO, None)
    assert h.run(START) == {}


def test_a_benefit_equal_to_the_minimum_raises(monkeypatch) -> None:
    h = _hold_gate(monkeypatch, _HOLD_TWO, FINANCIAL_HOLD_MIN_BENEFIT_EUR)
    assert h.run(START)["financial_target"] == 80.0


def test_the_hold_defaults_and_the_daily_cap(default_budget) -> None:
    assert FINANCIAL_HOLD_MIN_BENEFIT_EUR == 0.02
    assert FINANCIAL_HOLD_MIN_BENEFIT_EUR == FINANCIAL_RELEASE_MIN_BENEFIT_EUR
    assert FINANCIAL_HOLD_MIN_QUARTERS == 2
    assert FINANCIAL_MAX_WRITES_PER_DAY == 16


@pytest.mark.parametrize(
    ("specs", "ahead", "protects", "slots"),
    [
        # hold -> charge: the raise protects the charge
        ([(0, "hold", 0.0), (30, "hold", 0.0), (60, "charge", 3.0)], True, True, 3),
        # hold -> discharge, a charge later: an intraday hold
        (
            [(0, "hold", 0.0), (60, "discharge", -3.0), (120, "charge", 3.0)],
            True,
            False,
            2,
        ),
        # no charge in the horizon
        ([(0, "hold", 0.0), (60, "discharge", -3.0)], False, False, 3),
    ],
)
@pytest.mark.parametrize("reserve_state", ["off", "on-not-raised", "on-raised"])
def test_handover_flags_the_writer_and_the_gate_follows(
    monkeypatch, specs, ahead, protects, slots, reserve_state
) -> None:
    rows = _rows(*specs)
    h = _Handover(monkeypatch, soc=55.5, rows=rows)
    writer = BackupReserveWriter()
    h.coord.backup_reserve = writer
    # a worthy hold: this test is about the plan slots, not the last-slot rule
    h.coord.decision_explanation = SimpleNamespace(benefit_eur=1.0)
    monkeypatch.setattr(mod, "hold_window_seconds", lambda rows, now: 3600)
    h.coord._reserve_percent_now = lambda: {
        "off": None,
        "on-not-raised": 20.0,
        "on-raised": 40.0,
    }[reserve_state]
    writer._real.day = START.date().isoformat()  # today: no rollover reset
    writer._real.financial_today = 2  # old rule: one slot left
    out = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(h.coord)(START)
    assert (writer.charge_ahead, writer.protects_charge) == (ahead, protects)
    assert writer.financial_writes_remaining == max(0, slots - 2)
    if ahead and not protects:
        assert out == {}  # gate: no slot left for an intraday hold
    else:
        assert out["financial_target"] == 55.0
        assert out["charge_ahead"] is ahead
        assert out["protects_charge"] is protects
        assert writer.financial_hold_available is True


@requires_solver
@pytest.mark.parametrize("reserve_state", ["off", "on-not-raised", "on-raised"])
@pytest.mark.parametrize(
    ("prices", "minutes", "ahead", "protects"),
    [
        ([0.10] * 4 + [0.60] * 4, 0, True, True),  # hold -> charge
        ([0.10, 0.10, 0.60, 0.60, 0.60, 0.05, 0.05, 0.60], 15, True, False),
    ],
)
def test_handover_flags_from_real_lp_series_rows(
    prices, minutes, ahead, protects, reserve_state
) -> None:
    """Lesson dba1b7e5: real plan rows through the real handover and gate."""
    problem = _problem(prices, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    now = START + timedelta(minutes=minutes)
    writer = BackupReserveWriter()
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE,
        _record_hold_gate_decision=lambda *a, **k: None,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        _outage_gate_open=lambda: False,
        lp_plan_view=lambda: view,
        _read_soc_percent=lambda: 55.5,
        _reserve_percent_now=lambda: {
            "off": None,
            "on-not-raised": 20.0,
            "on-raised": 40.0,
        }[reserve_state],
        backup_reserve=writer,
        decision_explanation=SimpleNamespace(benefit_eur=1.0),
    )
    handover = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)
    writer._real.day = now.date().isoformat()
    writer._real.financial_today = FINANCIAL_MAX_WRITES_PER_DAY - 2
    out = handover(now)
    assert (writer.charge_ahead, writer.protects_charge) == (ahead, protects)
    # one slot left under the old rule; the reserved one blocks the intraday hold
    assert writer.financial_hold_available is protects
    assert bool(out) is protects
    if protects:
        assert out["protects_charge"] is True


# -- a blocked modelled row far ahead keeps the LP, so the hold is raised (#3406)


def _far_view() -> LpPlanView:
    """Hold for four quarters, then a charge quarter (a modelled price)."""
    steps = (
        *(_plan_step(i) for i in range(4)),
        _plan_step(4, charge=_CHARGE_AC_KWH),
        _plan_step(5, discharge=1.0),
    )
    return LpPlanView(
        anchor=_NOW,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=(0.2,) * 6,
        export_price=(0.05,) * 6,
        load_kwh=(0.1,) * 6,
        pv_kwh=(0.0,) * 6,
        soc0_kwh=9.64,
    )


def _select_live(s, blocked_step, view):
    """Run the real selector on the plan; hand its state and view to the coord."""
    from custom_components.alpha_ems_manager import ems_runner

    from .test_ems_live_steering import _outcome, _step

    steps = [_step(i) for i in range(blocked_step)] + [_step(blocked_step, 0.4)]
    first = ems_runner._quarter_floor(_NOW)
    guard = ems_runner.InputGuard(
        None, None, frozenset({first + timedelta(minutes=15 * blocked_step)}), None, 0
    )
    live = ems_runner.LiveSelector()
    out = live.select("ems_lp", _outcome(steps), _NOW, guard=guard)
    c = s.coord
    c.ems_live = live
    c.ems_shadow.last_plan_view = view
    c._outage_gate_open = lambda: False
    c.control_mode = CONTROL_MODE_ACTIVE
    c.config = _Cfg(c.config)
    c._read_soc_percent = lambda: 96.4
    return live, out


@pytest.mark.usefixtures("confirmed_tariffs")
@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_far_blocked_row_keeps_the_hold_raise_through_the_real_step(
    setup,  # noqa: F811
    emergency,
) -> None:
    s = setup
    s.coord._reserve_percent_now = lambda: emergency
    live, out = _select_live(s, 4, _far_view())
    assert out == () and live.source == "lp" and not live.own_mode_active
    assert s.coord.lp_plan_view() is not None
    await s.coord._async_backup_reserve_step(_NOW)
    assert s.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, 96)
    assert s.coord.backup_reserve.financial_raised_level == 96


@pytest.mark.usefixtures("confirmed_tariffs")
@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_near_blocked_row_enters_own_mode_and_never_raises(
    setup,  # noqa: F811
    emergency,
) -> None:
    s = setup
    s.coord._reserve_percent_now = lambda: emergency
    live, out = _select_live(s, 1, _far_view())
    assert out == () and live.own_mode_active
    assert s.coord.lp_plan_view() is None
    await s.coord._async_backup_reserve_step(_NOW)
    assert (BACKUP_RESERVE_WRITE_REGISTER, 96) not in s.hub.writes
    assert s.coord.backup_reserve.financial_raised_level != 96


# -- a night of several non-contiguous charge quarters, then a hold (#3440) ---

_NIGHT_ROWS = (
    # Three charge quarters, each pair separated by two discharge quarters. A
    # raise is kept at least FINANCIAL_MIN_HOLD_S (30 min) before it can be
    # released, so every charge follows two hold quarters. The last charge is
    # followed by a hold (index 13).
    "hold",
    "hold",
    "charge",
    "discharge",
    "discharge",
    "hold",
    "hold",
    "charge",
    "discharge",
    "discharge",
    "hold",
    "hold",
    "charge",
    "hold",
    "hold",
    "discharge",
    "discharge",
)
_NIGHT_CHARGES = [i for i, k in enumerate(_NIGHT_ROWS) if k == "charge"]
_NIGHT_FINAL_HOLD = 13


def _night_view() -> LpPlanView:
    steps = tuple(
        _plan_step(
            i,
            charge=_CHARGE_AC_KWH if kind == "charge" else 0.0,
            discharge=1.0 if kind == "discharge" else 0.0,
        )
        for i, kind in enumerate(_NIGHT_ROWS)
    )
    n = len(steps)
    return LpPlanView(
        anchor=_NOW,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=(0.2,) * n,
        export_price=(0.05,) * n,
        load_kwh=(0.1,) * n,
        pv_kwh=(0.0,) * n,
        soc0_kwh=9.64,
    )


def _night_time(i: int) -> datetime:
    """Quarter ``i`` of the night, one second in, so steps are over 15 min apart."""
    return _NOW + timedelta(minutes=15 * i, seconds=i + 1)


async def _drive_night(s, emergency, soc, *, up_to: int) -> None:
    """Step the real writer once per quarter (15 min apart) up to ``up_to``.

    The SoC is 80 in a charge quarter (the charge can start, so the raise is
    released) and 96.4 elsewhere (a hold raises to 96).
    """
    for i in range(up_to + 1):
        soc[0] = 80.0 if _NIGHT_ROWS[i] == "charge" else 96.4
        now = _night_time(i)
        with freeze_time(now):
            await s.coord._async_backup_reserve_step(now)


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_real_step_hold_after_the_last_of_several_charges_is_restored(
    setup,  # noqa: F811
    emergency,
) -> None:
    s = setup
    soc = [96.4]
    _real_step_setup(s, _night_view(), soc, emergency)
    writer = s.coord.backup_reserve
    # A clean day: the fixture's stored writer already counts one raise.
    writer._real.financial_today = 0
    writer._real.financial_reassert_today = 0
    assert len(_NIGHT_CHARGES) == 3
    assert all(b - a >= 3 for a, b in pairwise(_NIGHT_CHARGES))
    emergency_before = writer.snapshot()["writes_today_emergency"]

    # Three plan raises and three releases, up to the last release.
    await _drive_night(s, emergency, soc, up_to=_NIGHT_CHARGES[-1])
    snap = writer.snapshot()
    assert snap["writes_today_financial"] == 3
    assert snap["writes_today_financial_reassert"] == 0
    assert [lvl for _, lvl in s.hub.writes[::2]] == [96, 96, 96]
    assert len(s.hub.writes) == 6
    assert s.hub.writes[-1][1] < 96  # the last charge released the raise
    assert writer.financial_restore_available(
        _night_time(_NIGHT_FINAL_HOLD).timestamp()
    )

    # The hold after the last charge is written again, as a restore.
    await _drive_night_hold(s, soc, _NIGHT_FINAL_HOLD)
    snap = writer.snapshot()
    assert s.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, 96)
    assert snap["writes_today_financial"] == 3
    assert snap["writes_today_financial_reassert"] == 1
    assert snap["writes_today_emergency"] == emergency_before
    assert snap["writes_today_financial"] + snap["writes_today_financial_reassert"] <= (
        RAISE_MAX_WRITES_PER_DAY
    )
    assert writer.financial_raised_level == 96
    assert {a for a, _ in s.hub.writes} == {BACKUP_RESERVE_WRITE_REGISTER}
    assert not {a for a, _ in s.hub.writes} & set(NEVER_WRITE_REGISTERS)
    assert all(lvl >= max(int(emergency), 10) for _, lvl in s.hub.writes)


async def _drive_night_hold(s, soc, index: int) -> None:
    soc[0] = 96.4
    now = _night_time(index)
    with freeze_time(now):
        await s.coord._async_backup_reserve_step(now)


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_real_step_no_hold_write_after_several_charges_at_the_combined_cap(
    setup,  # noqa: F811
    emergency,
) -> None:
    """Boundary: with the combined cap spent the hold is not written again."""
    s = setup
    soc = [96.4]
    _real_step_setup(s, _night_view(), soc, emergency)
    writer = s.coord.backup_reserve
    writer._real.financial_today = 0
    writer._real.financial_reassert_today = 0
    await _drive_night(s, emergency, soc, up_to=_NIGHT_CHARGES[-1])
    writer._real.financial_reassert_today = (
        RAISE_MAX_WRITES_PER_DAY - writer.snapshot()["writes_today_financial"]
    )
    now_ts = _night_time(_NIGHT_FINAL_HOLD).timestamp()
    assert writer.financial_restore_available(now_ts) is False
    before = list(s.hub.writes)
    reassert = writer.snapshot()["writes_today_financial_reassert"]
    await _drive_night_hold(s, soc, _NIGHT_FINAL_HOLD)
    assert s.hub.writes == before
    snap = writer.snapshot()
    assert snap["writes_today_financial_reassert"] == reassert
    assert snap["writes_today_financial"] + reassert <= RAISE_MAX_WRITES_PER_DAY


@pytest.mark.parametrize(
    ("gap_s", "kind"),
    [(2 * 3600, "financial"), (60, "financial_reassert")],
)
async def test_real_step_logs_a_raise_after_a_release_by_its_gap_with_benefit(
    setup,  # noqa: F811
    gap_s,
    kind,
) -> None:
    """A restored release memory, then a real hold row through the coordinator.

    The explanation is absent: the benefit comes from the holding figure, and
    the kind follows the time since the release, not the planned end.
    """
    s = setup
    _real_step_setup(s, _charge_view(), [96.4], 20)
    s.coord.decision_explanation = None
    s.coord.holding_benefit = {"benefit_eur": 0.37}
    writer = s.coord.backup_reserve
    _released_state(s, 20, until=_NOW + timedelta(hours=3), fin_today=0)
    writer._released_at_utc = _NOW.timestamp() - gap_s
    await s.coord._async_backup_reserve_step(_NOW)
    assert s.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, 96)
    entry = writer._real.write_log[-1]
    assert (entry["kind"], entry["benefit_eur"]) == (kind, 0.37)
    snap = writer.snapshot()
    reassert = int(kind == "financial_reassert")
    assert snap["writes_today_financial_reassert"] == reassert
    assert snap["writes_today_financial"] == 1 - reassert


# -- the discharge fields of the finance row never steer (#3779 AC-6) ----------

_SEAL_OUTCOMES: dict[bool, dict] = {}


@pytest.mark.parametrize("with_value", [False, True])
async def test_the_finance_seal_with_discharge_fields_leaves_the_plan_and_writes_alone(
    setup,  # noqa: F811
    with_value,
) -> None:
    """Same plan and same recorded write sequence with and without the fields.

    One real round per variant: a reserve step, the real ``_seal_finance_row`` of
    the real coordinator (the sealed day carries a discharge value or not), and a
    second reserve step. The plan rows, the handover, the hub writes, the service
    calls and the writer counters are recorded and compared across the variants.
    """
    from datetime import date

    from custom_components.alpha_ems_manager.ems_finance_day_store import (
        FinanceDayStore,
    )

    s = setup
    c = s.coord
    soc = [96.4]
    view = _charge_view()
    _real_step_setup(s, view, soc, 20.0)
    c.finance_day_store = FinanceDayStore(c.hass, "entry")
    c.integration_version = "9.9.9"
    c._no_battery_cost = lambda r, d, lim: (None, "no_prices")
    c._no_solar_no_battery_cost = lambda r, d, lim: (None, "no_prices")
    c._conversion_loss = lambda r, d, lim: (0.5, 0.15)
    day = date(2026, 6, 1)
    sealed = SimpleNamespace(
        date=day.isoformat(),
        import_saving_eur=1.0,
        export_gain_eur=0.5,
        wear_eur=-0.4,
        soc_adjust_eur=0.1,
        total_eur=1.2,
        throughput_dc_kwh=10.0,
        wear_rate_eur_per_dc_kwh=0.1,
        discharge_dc_kwh=4.0,
        discharge_value_eur=1.5 if with_value else None,
    )
    c.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(sealed_days=lambda: (sealed,))
    )

    await c._async_backup_reserve_step(_NOW)
    # The day record carries the interval count the export revenue is matched to
    # (#4735).
    record = SimpleNamespace(interval_count=96)
    mod.AlphaEmsCoordinator._seal_finance_row(c, day, record, None)
    row = c.finance_day_store.get_row(day.isoformat())
    assert row is not None  # the real seal ran
    assert (row["discharge_value_eur"] is not None) is with_value
    later = _NOW + timedelta(minutes=16)
    with freeze_time(later):
        handover = c._financial_reserve_handover(later)
        c._financial_reserve_handover(later)
        await c._async_backup_reserve_step(later)

    _SEAL_OUTCOMES[with_value] = {
        "rows": lp_series_rows(view, None, True),
        "handover": handover,
        "writes": list(s.hub.writes),
        "calls": list(s.service_calls),
        "counters": _counters(s),
        "raised": c.backup_reserve.financial_raised_level,
    }
    assert s.hub.writes  # the reserve really wrote, so the sequence means something
    if len(_SEAL_OUTCOMES) == 2:
        assert _SEAL_OUTCOMES[True] == _SEAL_OUTCOMES[False]


@pytest.mark.parametrize("feature", [True, False], ids=["with-line", "without-line"])
async def test_real_step_write_sequence_is_the_same_with_and_without_the_tradeoff_line(
    setup,  # noqa: F811
    monkeypatch,
    feature,
) -> None:
    """#3782 AC-6: the display line never changes what the writer sends."""
    from custom_components.alpha_ems_manager import ems_runner

    from .ems.insight.test_decision_runner import _hold_setup

    s = setup
    soc = [96.4]
    view = _charge_view()
    _real_step_setup(s, view, soc, 15.0)
    runner, _, inputs, outcome, now = _hold_setup(monkeypatch)
    if not feature:
        monkeypatch.setattr(
            ems_runner, "multiday_tradeoff_net_eur", lambda *a, **k: None
        )
    s.coord.insight = SimpleNamespace(next_action=Action.HOLD)
    s.coord.holding_benefit = {"benefit_eur": 0.37}
    runner._set_decision_explanation(s.coord, inputs, outcome, None, now)
    text = s.coord.decision_explanation.text_en
    assert ("for tomorrow" in text) is feature

    await s.coord._async_backup_reserve_step(_NOW)
    # identical recorded sends in both runs: one raise to floor(96.4) = 96
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 96)]
    assert s.service_calls == [
        {"hub": "alpha_hub", "slave": 1, "address": 2128, "value": [96]}
    ]
    assert lp_series_rows(view, None, True)[0]["action"] == "hold"


# -- a restored hold passes the last-slot and minimum-benefit gates (#3805) ---


def _restore_hold(s, *, level=96, soc=80.0, today=2, reassert=1, benefit=None):
    """A stored hold restored by ``from_dict`` with 3 of 4 daily writes used."""
    _real_step_setup(s, _charge_view(), [soc], 20.0)
    s.hub.value = level
    s.coord.decision_explanation = SimpleNamespace(benefit_eur=benefit)
    raw = {
        "day": _NOW.date().isoformat(),
        "today": today + reassert,
        "total": today + reassert,
        "financial_today": today,
        "financial_reassert_today": reassert,
        "last_at": (_NOW - timedelta(hours=2)).isoformat(),
        "last_level": level,
        "financial_target": float(level),
        "financial_until": (_NOW + timedelta(hours=1)).isoformat(),
    }
    writer = s.coord.backup_reserve
    writer.restore(
        raw,
        day=_NOW.date().isoformat(),
        now=time.monotonic(),
        age_s=7200.0,
        now_utc=_NOW.timestamp(),
    )
    assert writer.financial_is_restoration(_NOW.timestamp()) is True
    s.hub.writes.clear()
    return writer


def _skips(writer) -> dict:
    return dict(writer._real.hold_skips_today)


async def test_restored_hold_needing_a_write_passes_the_last_slot_gate(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-1/AC-6: the SoC cap lowers the level; the restoration is not refused."""
    s = setup
    monkeypatch.setattr(mod, "charge_ahead", lambda *a, **k: False)
    monkeypatch.setattr(mod, "hold_window_protects_charge", lambda *a, **k: False)
    writer = _restore_hold(s, benefit=0.05)
    assert writer.financial_target_needs_write(96.0, 80.0) is True
    out = s.coord._financial_reserve_handover(_NOW)
    assert out and out["financial_target"] is not None
    assert _skips(writer) == {}
    assert s.coord._financial_anchor is not None
    # The restoration ended with the first evaluated round.
    assert writer.financial_is_restoration(_NOW.timestamp()) is False


async def test_restored_hold_with_low_benefit_passes_the_minimum_gate(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-2/AC-8: a benefit below the EUR 0.02 hurdle and a one-quarter window.

    The gate's hurdle is FINANCIAL_HOLD_MIN_BENEFIT_EUR (0.02); a benefit of
    0.05-0.10 would pass it anyway, so 0.01 is used to let the gate fire.
    """
    s = setup
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 2)
    writer = _restore_hold(s, benefit=0.01, today=1, reassert=0)
    out = s.coord._financial_reserve_handover(_NOW)
    assert out and out["financial_target"] is not None
    assert _skips(writer) == {}
    await s.coord._async_backup_reserve_step(_NOW)
    assert {a for a, _ in s.hub.writes} <= {BACKUP_RESERVE_WRITE_REGISTER}
    assert not {a for a, _ in s.hub.writes} & set(NEVER_WRITE_REGISTERS)


async def test_restored_hold_with_unknown_benefit_is_not_gated(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-5: restoration stays outside the gate, also with no live benefit."""
    s = setup
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 2)
    s.coord.decision_explanation = None
    s.coord.holding_benefit = None
    writer = _restore_hold(s, benefit=0.01, today=1, reassert=0)
    out = s.coord._financial_reserve_handover(_NOW)
    assert out and out["financial_target"] is not None
    assert _skips(writer) == {}


def test_a_stored_hold_benefit_never_lets_an_unknown_hold_write(monkeypatch) -> None:
    # AC-5: the stored figure only feeds the skip note, not the gate.
    writer = _restarted_writer(0, benefit=2.34)
    assert writer.financial_target_needs_write(55, 55.5)
    coord, run = _skip_coord(writer, None, monkeypatch)
    coord.holding_benefit = None
    assert run(START) == {}
    entry = writer.snapshot()["financial_write_summary"]["unprotected_holds"][0]
    assert (entry["reason"], entry["estimated_loss_eur"]) == (
        "hold_benefit_unknown",
        2.34,
    )


async def test_restored_hold_at_an_unchanged_level_is_a_no_write_handover(
    setup,  # noqa: F811
) -> None:
    """AC-3/AC-8: needs_write false: handed over, no write, no skip note."""
    s = setup
    writer = _restore_hold(s, soc=96.4, benefit=0.05)
    assert writer.financial_target_needs_write(96.0, 96.4) is False
    await s.coord._async_backup_reserve_step(_NOW)
    assert s.hub.writes == []
    assert _skips(writer) == {}
    assert writer.financial_raised_level == 96


async def test_new_hold_needing_a_write_is_still_refused_on_the_last_slot(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-4/AC-6: not restored -> hold_last_slot_reserved, then budget spent."""
    s = setup
    monkeypatch.setattr(mod, "charge_ahead", lambda *a, **k: False)
    monkeypatch.setattr(mod, "hold_window_protects_charge", lambda *a, **k: False)
    writer = _restore_hold(s, benefit=0.05)
    writer.end_restoration()
    s.coord._financial_reserve_handover(_NOW)
    assert _skips(writer) == {"hold_last_slot_reserved": 1}
    writer = _restore_hold(s, benefit=0.05, today=3, reassert=1)
    writer.end_restoration()
    s.coord._financial_reserve_handover(_NOW)
    assert _skips(writer).get("hold_budget_spent") == 1


async def test_new_hold_with_low_benefit_is_still_skipped_by_the_minimum_gate(
    setup,  # noqa: F811
) -> None:
    """AC-6: a later round of the same hold is judged as before."""
    s = setup
    writer = _restore_hold(s, benefit=0.01, today=1, reassert=0)
    s.coord._financial_reserve_handover(_NOW)  # first round: restoration
    assert _skips(writer) == {}
    s.coord._financial_reserve_handover(_NOW + timedelta(minutes=1))
    assert _skips(writer) == {"hold_below_min_benefit": 1}


@pytest.mark.parametrize("emergency", _EMERGENCY_STATES)
async def test_real_step_stores_a_changed_hold_benefit_once(
    setup,  # noqa: F811
    emergency,
) -> None:
    # AC-7, AC-8: one section write per changed rounded benefit, none when equal.
    s = setup
    _real_step_setup(s, _charge_view(), [96.4], emergency)
    c = s.coord
    writer = c.backup_reserve
    saved: list[dict] = []
    real_set = c.runtime_store.set_section

    def counting(key, value):
        if key == "backup_reserve":
            saved.append(value)
        return real_set(key, value)

    c.runtime_store.set_section = counting
    c.decision_explanation = SimpleNamespace(benefit_eur=1.0)
    c._financial_reserve_handover(_NOW)
    await c._async_backup_reserve_step(_NOW)  # raise write: stores benefit 1.0
    assert writer.last_hold_benefit["benefit_eur"] == 1.0
    assert writer.hold_benefit_unsaved is False
    assert saved[-1]["last_hold_benefit"]["benefit_eur"] == 1.0

    later = _NOW + timedelta(minutes=5)  # still the hold quarter
    with freeze_time(later):
        # Same rounded benefit: nothing to store.
        c.decision_explanation = SimpleNamespace(benefit_eur=1.001)
        n = len(saved)
        c._financial_reserve_handover(later)
        await c._async_backup_reserve_step(later)
        assert len(saved) == n
        # A changed benefit mid-hold, anchor unchanged: exactly one store.
        c.decision_explanation = SimpleNamespace(benefit_eur=2.5)
        c._financial_reserve_handover(later)
        await c._async_backup_reserve_step(later)
        assert len(saved) == n + 1
        assert saved[-1]["last_hold_benefit"]["benefit_eur"] == 2.5
        assert writer.hold_benefit_unsaved is False
        c._financial_reserve_handover(later)
        await c._async_backup_reserve_step(later)
        assert len(saved) == n + 1


# -- the charge look-ahead ends at the next local midnight (#4032) -------------

_AMS = "Europe/Amsterdam"


@pytest.fixture
def amsterdam():
    old = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(dt_util.get_time_zone(_AMS))
    yield dt_util.get_time_zone(_AMS)
    dt_util.set_default_time_zone(old)


def _midnight_flags(monkeypatch, now: datetime, charge_start: datetime, today=1):
    """Run the real handover with a hold now and a charge row at ``charge_start``."""
    rows = [
        {"start": now.isoformat(), "action": "hold", "battery_kw": 0.0},
        {"start": charge_start.isoformat(), "action": "charge", "battery_kw": 3.0},
    ]
    h = _Handover(monkeypatch, soc=55.5, rows=rows)
    writer = BackupReserveWriter()
    h.coord.backup_reserve = writer
    h.coord.decision_explanation = SimpleNamespace(benefit_eur=0.24)
    monkeypatch.setattr(mod, "hold_window_seconds", lambda rows, now: 3600)
    writer._real.day = now.date().isoformat()
    writer._real.financial_today = today
    out = h.run(now)
    return writer, out


@pytest.mark.usefixtures("amsterdam")
def test_a_charge_on_the_next_local_day_reserves_no_slot(
    monkeypatch,
) -> None:
    now = datetime(2026, 12, 25, 11, 46, 59, tzinfo=UTC)
    writer, out = _midnight_flags(
        monkeypatch, now, datetime(2026, 12, 26, 4, 45, tzinfo=UTC)
    )
    assert writer.charge_ahead is False
    assert writer.financial_hold_available is True
    assert out["financial_target"] == 55.0


@pytest.mark.usefixtures("amsterdam")
def test_a_charge_later_on_the_same_local_day_keeps_the_slot(
    monkeypatch,
) -> None:
    now = datetime(2026, 12, 25, 11, 46, 59, tzinfo=UTC)
    # 23:45 local = 22:45Z
    writer, _ = _midnight_flags(
        monkeypatch, now, datetime(2026, 12, 25, 22, 45, tzinfo=UTC)
    )
    assert writer.charge_ahead is True


@pytest.mark.usefixtures("amsterdam")
def test_a_charge_exactly_at_local_midnight_is_not_ahead(
    monkeypatch,
) -> None:
    now = datetime(2026, 12, 25, 11, 46, 59, tzinfo=UTC)
    writer, _ = _midnight_flags(
        monkeypatch,
        now,
        datetime(2026, 12, 25, 23, 0, tzinfo=UTC),  # 00:00 local
    )
    assert writer.charge_ahead is False


@pytest.mark.parametrize(
    ("now", "midnight_utc", "last_before_utc"),
    [
        # 2026-10-25: 25 h day, midnight 00:00 CEST = 22:00Z the day before
        (
            datetime(2026, 10, 25, 5, 0, tzinfo=UTC),
            datetime(2026, 10, 25, 23, 0, tzinfo=UTC),
            datetime(2026, 10, 25, 22, 45, tzinfo=UTC),
        ),
        # 2027-03-28: 23 h day, midnight 00:00 CET = 23:00Z the day before
        (
            datetime(2027, 3, 28, 5, 0, tzinfo=UTC),
            datetime(2027, 3, 28, 22, 0, tzinfo=UTC),
            datetime(2027, 3, 28, 21, 45, tzinfo=UTC),
        ),
    ],
)
@pytest.mark.usefixtures("amsterdam")
def test_the_midnight_boundary_holds_on_a_dst_change_day(
    monkeypatch, now, midnight_utc, last_before_utc
) -> None:
    writer, _ = _midnight_flags(monkeypatch, now, last_before_utc)
    assert writer.charge_ahead is True
    writer, _ = _midnight_flags(monkeypatch, now, midnight_utc)
    assert writer.charge_ahead is False
    writer, _ = _midnight_flags(monkeypatch, now, midnight_utc + timedelta(minutes=15))
    assert writer.charge_ahead is False


# --- option reserve_slot_requires_grid_charge (#5310) ------------------------


def _fed_rows(kind: str, protects: bool):
    """A hold, then (a hold window ending at / a discharge before) one charge row."""
    specs = (
        [(0, "hold", 0.0), (15, "hold", 0.0), (30, "charge", 3.0)]
        if protects
        else [(0, "hold", 0.0), (15, "discharge", -3.0), (30, "charge", 3.0)]
    )
    rows = _rows(*specs)
    for row in rows:
        row["house_load_kw"] = 1.0
        row["pv_kw"] = 0.0
        row["import_kw"] = 0.0
        if row["battery_kw"] > 0:
            if kind == "grid":
                row["import_kw"] = 4.0  # covers house 1.0 + charge 3.0
            elif kind == "pv":
                row["pv_kw"] = 4.0  # PV covers house and charge
                row["import_kw"] = 0.0
    if kind == "none":
        for row in rows:
            row["battery_kw"] = 0.0 if row["action"] == "charge" else row["battery_kw"]
            row["action"] = "hold" if row["battery_kw"] == 0.0 else row["action"]
    return rows


def _option_run(monkeypatch, option, kind, protects):
    h = _Handover(monkeypatch, soc=55.5, rows=_fed_rows(kind, protects))
    h.coord.config.reserve_slot_requires_grid_charge = option
    writer = BackupReserveWriter()
    h.coord.backup_reserve = writer
    h.coord.decision_explanation = SimpleNamespace(benefit_eur=1.0)
    monkeypatch.setattr(mod, "hold_window_seconds", lambda rows, now: 3600)
    writer._real.day = START.date().isoformat()
    writer._real.financial_today = 2
    out = h.run(START)
    out.pop("financial_until", None)  # monotonic clock, differs per call
    return writer, out


@pytest.mark.parametrize("protects", [False, True])
@pytest.mark.parametrize("kind", ["none", "pv", "grid"])
def test_ac2_option_off_equals_old_rule(monkeypatch, kind, protects) -> None:
    """AC-2: absent attribute, explicit False and the old rule agree."""
    results = []
    for option in ("absent", False):
        h = _Handover(monkeypatch, soc=55.5, rows=_fed_rows(kind, protects))
        if option is not False:
            assert not hasattr(h.coord.config, "reserve_slot_requires_grid_charge")
        else:
            h.coord.config.reserve_slot_requires_grid_charge = False
        writer = BackupReserveWriter()
        h.coord.backup_reserve = writer
        h.coord.decision_explanation = SimpleNamespace(benefit_eur=1.0)
        monkeypatch.setattr(mod, "hold_window_seconds", lambda rows, now: 3600)
        writer._real.day = START.date().isoformat()
        writer._real.financial_today = 2
        out = h.run(START)
        out.pop("financial_until", None)  # monotonic clock
        results.append(
            (
                writer.charge_ahead,
                writer.protects_charge,
                _financial_plan_slots(writer.charge_ahead, writer.protects_charge),
                out,
            )
        )
    assert results[0] == results[1]
    old = mod.charge_ahead(_fed_rows(kind, protects), START, 86400.0)
    assert results[0][0] is (kind != "none")
    assert old is (kind != "none")


def test_ac3_on_pv_fed_charge_gains_a_slot_and_hold_not_refused(monkeypatch) -> None:
    off_w, off_out = _option_run(monkeypatch, False, "pv", False)
    on_w, on_out = _option_run(monkeypatch, True, "pv", False)
    assert off_w.charge_ahead is True and on_w.charge_ahead is False
    assert (
        _financial_plan_slots(on_w.charge_ahead, on_w.protects_charge)
        == _financial_plan_slots(off_w.charge_ahead, off_w.protects_charge) + 1
    )
    assert off_out == {}  # refused: the last slot is held back
    assert on_out["financial_target"] == 55.0
    assert on_out["charge_ahead"] is False


def test_ac4_on_grid_fed_charge_keeps_the_slot_held_back(monkeypatch) -> None:
    off_w, off_out = _option_run(monkeypatch, False, "grid", False)
    on_w, on_out = _option_run(monkeypatch, True, "grid", False)
    assert on_w.charge_ahead is True
    assert _financial_plan_slots(
        on_w.charge_ahead, on_w.protects_charge
    ) == _financial_plan_slots(off_w.charge_ahead, off_w.protects_charge)
    assert on_out == off_out == {}


def test_ac5_on_hold_window_ending_at_grid_charge_may_use_the_slots(
    monkeypatch,
) -> None:
    off_w, off_out = _option_run(monkeypatch, False, "grid", True)
    on_w, on_out = _option_run(monkeypatch, True, "grid", True)
    assert on_w.protects_charge is True
    assert _financial_plan_slots(
        on_w.charge_ahead, on_w.protects_charge
    ) == _financial_plan_slots(off_w.charge_ahead, off_w.protects_charge)
    assert on_out == off_out
    assert on_out["financial_target"] == 55.0


def _real_view(kind: str, protects: bool) -> LpPlanView:
    """A plan view whose single charge quarter is PV-fed or grid-fed.

    The steps carry the flows the planner emits (``import_kwh``, ``pv_kwh``,
    ``load_kwh``), so ``lp_series_rows`` derives ``import_kw``, ``house_load_kw``
    and ``pv_kw`` itself.
    """
    charge = 0.75
    load = 0.25
    pv = 2.0 if kind == "pv" else 0.0
    imported = max(0.0, load + charge - pv)
    mid = _plan_step(1) if protects else _plan_step(1, discharge=1.0)
    charge_step = _plan_step(2, charge=charge)
    charge_step.import_kwh = imported
    steps = (_plan_step(0), mid, charge_step, _plan_step(3, discharge=1.0))
    return LpPlanView(
        anchor=_NOW,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=(0.2,) * 4,
        export_price=(0.05,) * 4,
        load_kwh=(load,) * 4,
        pv_kwh=(0.0, 0.0, pv, 0.0),
        soc0_kwh=5.0,
    )


def _real_rows_run(monkeypatch, option, kind, protects):
    rows = lp_series_rows(_real_view(kind, protects), None, True)
    h = _Handover(monkeypatch, soc=55.5, rows=rows)
    h.coord.config.reserve_slot_requires_grid_charge = option
    writer = BackupReserveWriter()
    h.coord.backup_reserve = writer
    h.coord.decision_explanation = SimpleNamespace(benefit_eur=1.0)
    monkeypatch.setattr(mod, "hold_window_seconds", lambda rows, now: 3600)
    writer._real.day = _NOW.date().isoformat()
    writer._real.financial_today = 2
    out = h.run(_NOW)
    out.pop("financial_until", None)  # monotonic clock
    return rows, writer.snapshot(), out


def test_real_lp_series_rows_carry_the_flow_fields(monkeypatch) -> None:
    pv_rows, *_ = _real_rows_run(monkeypatch, False, "pv", False)
    grid_rows, *_ = _real_rows_run(monkeypatch, False, "grid", False)
    pv_row, grid_row = pv_rows[2], grid_rows[2]
    assert pv_row["action"] == grid_row["action"] == "charge"
    assert pv_row["battery_kw"] == pytest.approx(3.0)
    assert pv_row["import_kw"] == pytest.approx(0.0)
    assert pv_row["pv_kw"] == pytest.approx(8.0)
    assert grid_row["import_kw"] == pytest.approx(4.0)  # house 1.0 + charge 3.0


def test_real_rows_pv_fed_charge_on_vs_off_shows_in_the_diagnostics_keys(
    monkeypatch,
) -> None:
    """AC-3 on real ``lp_series_rows`` output, asserted on the P-2641 keys."""
    _, off, off_out = _real_rows_run(monkeypatch, False, "pv", False)
    _, on, on_out = _real_rows_run(monkeypatch, True, "pv", False)
    assert off["financial_charge_ahead"] is True
    assert on["financial_charge_ahead"] is False
    assert on["financial_plan_slots"] == off["financial_plan_slots"] + 1
    assert off_out == {}  # refused: the last slot is held back
    assert on_out["financial_target"] == 55.0


def test_real_rows_grid_fed_charge_on_equals_off_in_the_diagnostics_keys(
    monkeypatch,
) -> None:
    """AC-4 and AC-5 on real rows: a grid-fed charge keeps the OFF behaviour."""
    for protects in (False, True):
        _, off, off_out = _real_rows_run(monkeypatch, False, "grid", protects)
        _, on, on_out = _real_rows_run(monkeypatch, True, "grid", protects)
        assert on["financial_charge_ahead"] is off["financial_charge_ahead"] is True
        assert on["financial_protects_charge"] is protects
        assert on["financial_plan_slots"] == off["financial_plan_slots"]
        assert on_out == off_out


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


# -- benefit basis and benefit time in the reserve log (#5699) ---------------


def _coord_with_log(benefit, writer=None):
    logged: list[tuple[tuple, dict]] = []
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE,
        _record_hold_gate_decision=lambda *a, **k: None,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        _outage_gate_open=lambda: False,
        lp_plan_view=lambda: view,
        _read_soc_percent=lambda: 55.5,
        _reserve_percent_now=lambda: 20.0,
        backup_reserve=writer,
        decision_explanation=SimpleNamespace(benefit_eur=benefit),
        _note_reserve_decision=lambda *a, **k: logged.append((a, k)),
    )
    handover = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)
    return handover, logged


@requires_solver
def test_handover_logs_the_gate_basis_and_carries_the_round_time() -> None:
    handover, logged = _coord_with_log(1.28)
    out = handover(START)
    assert out["financial_benefit_eur"] == 1.28
    assert out["financial_benefit_at"] == START.isoformat()
    args, kw = logged[0]
    assert args == ("financial_decision",)
    assert (kw["benefit_eur"], kw["benefit_basis"], kw["at"]) == (
        1.28,
        "gate",
        START.isoformat(),
    )


@requires_solver
def test_handover_without_benefit_has_no_basis_and_no_time() -> None:
    handover, logged = _coord_with_log(None)
    out = handover(START)
    assert out.get("financial_benefit_eur") is None
    assert out.get("financial_benefit_at") is None
    for _, kw in logged:
        assert kw["benefit_basis"] is None


def _decision_coord():
    c = SimpleNamespace(_reserve_decisions=[], _schedule_counters_save=lambda: None)
    return c, mod.AlphaEmsCoordinator._note_reserve_decision.__get__(c)


def test_decision_entry_carries_basis_only_when_given() -> None:
    c, note = _decision_coord()
    note(
        "financial_decision",
        value=55.0,
        source="x",
        reason="raise",
        benefit_eur=1.28,
        at="T1",
        benefit_basis="gate",
    )
    note("refusal", value=55.0, source="writer", reason="min_interval")
    assert c._reserve_decisions[0]["benefit_basis"] == "gate"
    assert c._reserve_decisions[0]["at"] == "T1"
    assert "benefit_basis" not in c._reserve_decisions[1]


@pytest.mark.parametrize(("benefit", "at"), [(1.28, "T1"), (None, "T1")])
async def test_ledger_rows_carry_the_benefit_time_of_their_round(benefit, at) -> None:
    hub = FakeHub()
    driver = Driver(_writer(hub))
    await _fin(
        driver,
        20.0,
        55.0,
        soc=55.5,
        financial_benefit_eur=benefit,
        financial_benefit_at=at,
    )
    row = driver.writer._real.write_log[-1]
    hist = driver.writer._real.write_history[-1]
    if benefit is None:
        assert row["benefit_eur"] is None
        assert row.get("benefit_at") is None
        assert hist.get("benefit_at") is None
    else:
        assert row["benefit_eur"] == 1.28
        assert row["benefit_at"] == hist["benefit_at"] == "T1"


async def test_each_round_keeps_its_own_benefit_time_and_reset() -> None:
    hub = FakeHub()
    driver = Driver(_writer(hub))
    writer = driver.writer
    await _fin(
        driver,
        20.0,
        55.0,
        soc=55.5,
        financial_benefit_eur=1.28,
        financial_benefit_at="T1",
    )
    assert writer._write_benefit_at == "T1"
    await _fin(
        driver,
        20.0,
        55.0,
        soc=55.5,
        financial_benefit_eur=1.28,
        financial_benefit_at="T2",
    )
    assert writer._write_benefit_at == "T2"
    await _fin(driver, 20.0, 55.0, soc=55.5)
    assert writer._write_benefit_eur is None
    assert writer._write_benefit_at is None
    # A timestamp without a benefit is never carried.
    await _fin(driver, 20.0, 55.0, soc=55.5, financial_benefit_at="T3")
    assert writer._write_benefit_at is None


def test_skip_row_carries_benefit_time() -> None:
    writer = _writer(FakeHub())
    writer.note_hold_skip(
        "pending_interval", "u", "d0", 1.28, now_iso="n", benefit_at="T1"
    )
    writer.note_hold_skip("other", "u", "d0", None, now_iso="n")
    rows = writer.snapshot()["financial_write_summary"]["unprotected_holds"]
    assert rows[0]["benefit_at"] == "T1"
    assert "benefit_at" not in rows[1]
