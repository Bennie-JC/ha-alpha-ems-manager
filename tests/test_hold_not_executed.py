"""A planned hold that is not executed is shown as self_consume (#3893).

Real coordinator, real ``_financial_reserve_handover`` through the real
``_async_backup_reserve_step``, real ``lp_series_rows`` through the sensor memo
and the real diagnostics payload builder. Synthetic data only.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager import diagnostics as diag_mod
from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter
from custom_components.alpha_ems_manager.const import (
    CONF_MANAGED_BACKUP_RESERVE,
    CONF_PROBE_HUB,
    CONTROL_MODE_ACTIVE,
    DOMAIN,
    FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN,
    HOLD_NOT_EXECUTED_NO_BENEFIT,
    HOLD_NOT_EXECUTED_WRITE_BUDGET,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision
from custom_components.alpha_ems_manager.ems.insight.decision_text import (
    DecisionExplanation,
)
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems_plan_view import (
    HoldExecutionRecord,
    build_plan_view,
    lp_series_rows,
)
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP
from tests.test_backup_reserve_writer import FakeHub

from .ems.integration.conftest import requires_solver
from .ems.test_hold_quarter_end_to_end import _PREFER_KEEP, START, _problem

pytestmark = requires_solver

ENTITY_NEXT = "ng_next_action"


class _Reader:
    hub: FakeHub

    def __init__(self, hass, hub, unit) -> None:
        self.read_holding_registers = type(self).hub.read


@pytest.fixture
async def env(hass: HomeAssistant, freezer, monkeypatch):
    freezer.move_to(START)
    hub = FakeHub()
    hub.value = 20  # the inverter sits at the emergency level
    _Reader.hub = hub
    writes: list = []

    async def _write(call) -> None:
        writes.append(dict(call.data))

    hass.services.async_register("modbus", "write_register", _write)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={},
        options={CONF_PROBE_HUB: "hub", CONF_MANAGED_BACKUP_RESERVE: True},
    )
    entry.add_to_hass(hass)
    coord = AlphaEmsCoordinator(hass, entry)
    coord.backup_reserve._settle_s = 0
    coord.config = replace(
        coord.config,
        control_execution_enabled=True,
        battery_max_discharge_kw=5.0,
        allow_grid_charging=True,
    )
    coord.control_mode = CONTROL_MODE_ACTIVE
    coord._reserve_percent_now = lambda: 20.0
    coord._read_soc_percent = lambda: 55.5
    coord._outage_gate_open = lambda: False
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    coord.lp_plan_view = lambda: view
    coord.display_plan_view = lambda: view
    coord.ems_live = SimpleNamespace(
        source=SOURCE_LP,
        current_row_action="hold",
        current_row_start=START,
        own_mode_active=False,
        reason="x",
    )
    coord.async_update_listeners = MagicMock()
    monkeypatch.setattr(sensor_module, "_lp_not_steering", lambda _c: False)
    monkeypatch.setattr(coord_mod, "hold_window_seconds", lambda rows, now: 3600)
    monkeypatch.setattr(coord_mod, "charge_ahead", lambda *a, **k: False)
    monkeypatch.setattr(coord_mod, "hold_window_protects_charge", lambda *a: False)
    coord.decision_explanation = SimpleNamespace(benefit_eur=0.0)
    coord.backup_reserve._real.financial_today = 2  # the last slot is reserved
    with (
        patch.object(coord_mod, "HubHoldingReader", _Reader),
        patch.object(AlphaEmsCoordinator, "_start_register_probe"),
    ):
        yield SimpleNamespace(coord=coord, view=view, writes=writes, hub=hub)
    await hass.async_block_till_done()


def _rows(env):
    return sensor_module._lp_series(env.coord)


def _plain_rows(env):
    return lp_series_rows(env.view, None, True)


def _hold_starts(env):
    return [r["start"] for r in _plain_rows(env) if r["action"] == "hold"]


async def _step(env, now=START):
    await env.coord._async_backup_reserve_step(now)


def _fresh_writer(env, *, financial_today):
    """A writer that has not raised yet, so the next hold needs a write."""
    writer = BackupReserveWriter()
    writer._settle_s = 0
    writer._real.financial_today = financial_today
    env.coord.backup_reserve = writer
    env.hub.value = 20


def _worthy(env):
    env.coord.decision_explanation = SimpleNamespace(benefit_eur=1.0)
    _fresh_writer(env, financial_today=0)


def _refused(env):
    env.coord.decision_explanation = SimpleNamespace(benefit_eur=0.0)
    _fresh_writer(env, financial_today=2)


async def test_ac1_refused_hold_shows_self_consume_over_the_window(env) -> None:
    # Read once before the verdict so the sensor memo holds the plain rows.
    assert _rows(env) == _plain_rows(env)
    await _step(env)
    record = env.coord.hold_not_executed_record
    assert record is not None
    assert record.reason == HOLD_NOT_EXECUTED_WRITE_BUDGET
    assert env.coord.backup_reserve._real.hold_skips_today == {
        "hold_last_slot_reserved": 1
    }
    plain = _plain_rows(env)
    shown = _rows(env)
    window = [
        r["start"] for r in plain if record.covers(r["start"]) and r["action"] == "hold"
    ]
    assert len(window) >= 2  # a window longer than one quarter
    for p, s in zip(plain, shown, strict=True):
        if p["start"] in window:
            assert s["action"] == "self_consume"
            assert s["reason"] == HOLD_NOT_EXECUTED_WRITE_BUDGET
        else:
            assert s["action"] == p["action"]
            assert s["reason"] == p["reason"]


@pytest.mark.parametrize(
    ("financial_today", "refusal"),
    [(2, "hold_last_slot_reserved"), (3, "hold_budget_spent")],
)
async def test_5643_budget_refusal_shows_the_write_budget_reason(
    env, financial_today, refusal
) -> None:
    """A hold refused for the daily write budget is not "no benefit"."""
    coord = env.coord
    coord.decision_explanation = SimpleNamespace(benefit_eur=0.0)
    _fresh_writer(env, financial_today=financial_today)
    raw = _decision(env, "hold")
    await _step(env)
    assert coord.backup_reserve._real.hold_skips_today == {refusal: 1}
    record = coord.hold_not_executed_record
    assert record.reason == HOLD_NOT_EXECUTED_WRITE_BUDGET
    shown = coord.display_quarter_decision()
    assert (shown.action, shown.reason) == (
        "self_consume",
        HOLD_NOT_EXECUTED_WRITE_BUDGET,
    )
    assert coord.current_quarter_decision() == raw
    assert sensor_module._ng_reason_value(coord) == HOLD_NOT_EXECUTED_WRITE_BUDGET
    coord.decision_explanation = DecisionExplanation(
        action="hold",
        text_en="Now: holding",
        text_nl="Nu: vasthouden",
        benefit_eur=1.2,
        alternative="x",
        tariffs_confirmed=True,
        reasons=("no_alternative",),
    )
    found = sensor_module._decision_explanation(coord)
    assert found.action == "self_consume"
    assert HOLD_NOT_EXECUTED_WRITE_BUDGET in found.reasons
    assert HOLD_NOT_EXECUTED_NO_BENEFIT not in found.reasons
    assert HOLD_NOT_EXECUTED_WRITE_BUDGET in found.display_reasons
    assert "budget" in found.text_en and "dagbudget" in found.text_nl
    assert "€" not in found.text_en and "€" not in found.text_nl
    # The refusal changes no write and asks the gate once.
    assert env.writes == [] and env.hub.writes == []


async def test_5643_a_hold_the_gate_did_not_refuse_keeps_no_benefit(env) -> None:
    """Not worthy but the gate lets it through: the old reason stays."""
    coord = env.coord
    coord.decision_explanation = SimpleNamespace(benefit_eur=0.0)
    _fresh_writer(env, financial_today=0)
    writer = coord.backup_reserve
    writer.financial_raise_allowed = lambda *a, **k: True
    await _step(env)
    record = coord.hold_not_executed_record
    assert record is not None
    assert record.reason == HOLD_NOT_EXECUTED_NO_BENEFIT


async def test_ac2_sensors_show_self_consume_with_the_reason(env) -> None:
    coord = env.coord
    await _step(env)
    assert sensor_module._ng_next_action_value(coord) == "self_consume"
    assert sensor_module._ng_reason_value(coord) == HOLD_NOT_EXECUTED_WRITE_BUDGET
    coord.decision_explanation = DecisionExplanation(
        action="hold",
        text_en="Now: holding",
        text_nl="Nu: vasthouden",
        benefit_eur=0.0,
        alternative="x",
        tariffs_confirmed=True,
        reasons=("hold_no_spread",),
    )
    found = sensor_module._decision_explanation(coord)
    assert found.action == "self_consume"
    assert HOLD_NOT_EXECUTED_WRITE_BUDGET in found.reasons
    assert "write" in found.text_en and "budget" in found.text_en
    assert "€" not in found.text_en and "€" not in found.text_nl
    assert "dagbudget" in found.text_nl and "schrijfacties" in found.text_nl


async def test_4587_ac7_attributes_name_no_amount_and_the_alternative(
    env, monkeypatch
) -> None:
    coord = env.coord
    monkeypatch.setattr(sensor_module, "_display_quarter_decision", lambda _c: None)
    await _step(env)
    coord.decision_explanation = DecisionExplanation(
        action="hold",
        text_en="Now: holding",
        text_nl="Nu: vasthouden",
        benefit_eur=None,
        alternative="",
        tariffs_confirmed=True,
        reasons=("no_alternative",),
        display_benefit_eur=1.18,
        display_alternative="discharge_now",
        display_reasons=(),
        best_alternative="discharge_now",
        best_alternative_benefit_eur=1.18,
    )
    attrs = sensor_module._ng_decision_explanation_attributes(coord)
    assert attrs["benefit_eur"] is None
    assert attrs["alternative"] == "self_consume"
    assert HOLD_NOT_EXECUTED_WRITE_BUDGET in attrs["reasons"]
    assert "no_alternative" not in attrs["reasons"]
    assert attrs["best_alternative_benefit_eur"] is None
    assert "€" not in attrs["text_en"] and "€" not in attrs["text_nl"]
    assert "Alternative: the battery covers the house" in attrs["text_en"]
    assert "Alternatief: de batterij dekt het huis" in attrs["text_nl"]
    # the stored explanation (gate input) is untouched
    assert coord.decision_explanation.benefit_eur is None
    assert coord.decision_explanation.reasons == ("no_alternative",)


async def test_ac3_a_worthy_written_hold_stays_hold(env) -> None:
    _worthy(env)
    await _step(env)
    assert env.coord.hold_not_executed_record is None
    assert _rows(env) == _plain_rows(env)
    assert sensor_module._ng_next_action_value(env.coord) == "hold"


def _protected(env, monkeypatch):
    monkeypatch.setattr(coord_mod, "charge_ahead", lambda *a, **k: True)
    monkeypatch.setattr(coord_mod, "hold_window_protects_charge", lambda *a: True)


async def test_ac4_protected_hold_display_is_pinned(env, monkeypatch) -> None:
    # Pinned first on the unchanged code: the current quarter already shows the
    # EPS-unproven self_consume, the later quarters of the window show hold.
    _protected(env, monkeypatch)
    await _step(env)
    env.coord._refresh_explicit_hold_row(START, None)
    shown = _rows(env)
    plain = _plain_rows(env)
    assert shown[0]["action"] == "self_consume"
    assert shown[0]["reason"] == "self_consume_estimate"
    assert (
        env.coord.hold_execution_record.reason == FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    )
    later = [
        (p["action"], s["action"]) for p, s in zip(plain[1:], shown[1:], strict=True)
    ]
    assert all(s == p for p, s in later)
    assert any(p == "hold" for p, _ in later)


async def test_ac4_protected_hold_gets_no_new_record(env, monkeypatch) -> None:
    _protected(env, monkeypatch)
    await _step(env)
    assert env.coord.hold_not_executed_record is None


async def test_ac5_two_writers_either_order(env) -> None:
    coord = env.coord

    async def run(order):
        _refused(env)  # a fresh writer per run: the verdict must not drift
        coord._hold_execution_record = None
        coord._hold_not_executed_record = None
        for what in order:
            if what == "refresh":
                coord._refresh_explicit_hold_row(START, None)
            else:
                await _step(env)
        return (
            coord.hold_execution_record,
            coord.hold_not_executed_record,
            [(r["action"], r["reason"]) for r in _rows(env)],
        )

    first = await run(("refresh", "step"))
    second = await run(("step", "refresh"))
    assert first == second
    exec_rec, new_rec, rows = second
    assert exec_rec.reason == FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    assert new_rec.reason == HOLD_NOT_EXECUTED_WRITE_BUDGET
    # The current quarter keeps the existing record's reason, the rest of the
    # window carries the new one.
    assert rows[0] == ("self_consume", "self_consume_estimate")
    assert rows[1] == ("self_consume", HOLD_NOT_EXECUTED_WRITE_BUDGET)
    # An outage reason stays with the existing record; the new one is untouched.
    coord._outage_active = True
    coord._refresh_explicit_hold_row(START, None)
    assert coord.hold_execution_record.reason != FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    assert coord.hold_not_executed_record is new_rec


async def test_ac6_no_stale_record(env) -> None:
    coord = env.coord
    coord._refresh_explicit_hold_row(START, None)
    eps = coord.hold_execution_record
    await _step(env)
    assert coord.hold_not_executed_record is not None
    # Writer unbound: the reset happens before the early return.
    coord._bind_backup_reserve_writer = lambda: None
    await _step(env)
    assert coord.hold_not_executed_record is None
    assert coord.hold_execution_record is eps
    # The verdict turns false.
    del coord._bind_backup_reserve_writer
    await _step(env)
    assert coord.hold_not_executed_record is not None
    _worthy(env)
    await _step(env)
    assert coord.hold_not_executed_record is None
    assert coord.hold_execution_record is eps
    # The handover returns early (outage gate open).
    _refused(env)
    await _step(env)
    assert coord.hold_not_executed_record is not None
    coord._outage_gate_open = lambda: True
    await _step(env)
    assert coord.hold_not_executed_record is None


async def test_ac7_listeners_notified_once_per_change(env) -> None:
    coord = env.coord
    listeners = coord.async_update_listeners
    await _step(env)
    assert listeners.call_count == 1  # the record appeared
    _refused(env)  # the same verdict again (a fresh writer)
    await _step(env)
    assert listeners.call_count == 1  # unchanged
    coord._hold_not_executed_record = replace(
        coord.hold_not_executed_record, window_end="2099-01-01T00:00:00+00:00"
    )
    await _step(env)  # window changed back by the handover
    assert listeners.call_count == 2
    _worthy(env)
    await _step(env)  # record cleared
    assert listeners.call_count == 3


async def test_ac8_lp_intent_raw_keeps_the_original_action(env) -> None:
    await _step(env)
    intent = diag_mod._lp_intent(env.coord)
    assert intent["ng_next_action"] == "self_consume"
    assert intent["lp_intent_raw"] == "hold"
    assert intent["row_action"] == "hold"


async def test_ac9_refusal_leaves_skips_and_writes_unchanged(env) -> None:
    writer = env.coord.backup_reserve
    verdicts: list = []
    real = writer.financial_raise_allowed

    def spy(worthy, now_ts):
        verdicts.append((worthy, real(worthy, now_ts)))
        return verdicts[-1][1]

    writer.financial_raise_allowed = spy
    await _step(env)
    assert env.coord.hold_not_executed_record is not None
    # The gate was asked with the unchanged worthy flag and still refused.
    assert verdicts[0] == (False, False)
    assert writer._real.hold_skips_today == {"hold_last_slot_reserved": 1}
    assert env.writes == []
    assert env.hub.writes == []


async def test_ac11_sequence_worthy_not_worthy_worthy(env) -> None:
    coord = env.coord
    seen = []
    for worthy in (True, False, True):
        if worthy:
            _worthy(env)
        else:
            _refused(env)
        await _step(env)
        seen.append(
            (
                coord.hold_not_executed_record is None,
                _rows(env)[0]["action"]
                if False
                else sensor_module._ng_next_action_value(coord),
            )
        )
    assert seen == [(True, "hold"), (False, "self_consume"), (True, "hold")]
    assert _rows(env) == _plain_rows(env)


async def test_a_record_with_a_past_window_covers_nothing(env) -> None:
    record = HoldExecutionRecord(
        quarter_start="2026-01-01T00:00:00+00:00",
        decision="model_self_consume",
        reason=HOLD_NOT_EXECUTED_NO_BENEFIT,
        window_end="2026-01-01T01:00:00+00:00",
    )
    env.coord._hold_not_executed_record = record
    assert _rows(env) == _plain_rows(env)
    assert sensor_module._ng_next_action_value(env.coord) == "hold"


async def test_the_series_memo_rebuilds_when_only_the_record_changes(env) -> None:
    coord = env.coord
    plain = _rows(env)  # memoised
    coord._hold_not_executed_record = HoldExecutionRecord(
        quarter_start=plain[0]["start"],
        decision="model_self_consume",
        reason=HOLD_NOT_EXECUTED_NO_BENEFIT,
        window_end=plain[2]["start"],
    )
    shown = _rows(env)
    assert [r["action"] for r in shown[:2]] == ["self_consume", "self_consume"]
    assert shown[2:] == plain[2:] or shown[2]["action"] == plain[2]["action"]
    coord._hold_not_executed_record = None
    assert _rows(env) == plain


async def test_ac7_an_unbound_writer_clears_the_record_and_notifies(env) -> None:
    coord = env.coord
    await _step(env)
    assert coord.async_update_listeners.call_count == 1
    coord._bind_backup_reserve_writer = lambda: None
    await _step(env)
    assert coord.hold_not_executed_record is None
    assert coord.async_update_listeners.call_count == 2


def _decision(env, action="self_consume", reason="hold_not_executable"):
    decision = QuarterDecision(
        START, action, 0.0, reason, None, 0.0, "plan", hold_reason=reason
    )
    env.coord.ems_live.quarter_decisions = (decision,)
    return decision


@pytest.mark.parametrize("action", ["hold", "self_consume"])
async def test_ac2_quarter_intent_shows_the_new_reason(env, action) -> None:
    coord = env.coord
    coord.decision_explanation = DecisionExplanation(
        action="hold",
        text_en="Now: holding",
        text_nl="Nu: vasthouden",
        benefit_eur=0.0,
        alternative="x",
        tariffs_confirmed=True,
        reasons=("hold_no_spread",),
    )
    raw = _decision(env, action)
    assert coord.display_quarter_decision() == raw  # no record yet
    await _step(env)
    shown = coord.display_quarter_decision()
    assert shown.action == "self_consume"
    assert shown.reason == HOLD_NOT_EXECUTED_WRITE_BUDGET
    # Execution keeps reading the frozen decision.
    assert coord.current_quarter_decision() == raw
    attrs = sensor_module._ng_decision_explanation_attributes(coord)
    assert attrs["decision"]["action"] == "self_consume"
    assert attrs["decision"]["reason"] == HOLD_NOT_EXECUTED_WRITE_BUDGET
    # After the window the decision is the frozen one again.
    _worthy(env)
    await _step(env)
    assert coord.display_quarter_decision() == raw


async def test_ac2_a_charge_decision_is_never_rewritten(env) -> None:
    coord = env.coord
    raw = _decision(env, "charge", "cheap")
    await _step(env)
    assert coord.hold_not_executed_record is not None
    assert coord.display_quarter_decision() == raw


@pytest.fixture
def default_budget() -> None:
    """Marker fixture: a test that requests it runs on the shipped budget."""


@pytest.mark.parametrize(
    ("financial_today", "refusal"),
    [(14, "hold_last_slot_reserved"), (15, "hold_budget_spent")],
)
async def test_5655_default_budget_refusal_reason_after_14_and_15_writes(
    env, default_budget, financial_today, refusal
) -> None:
    """D-0607: on the shipped 16/day budget the refusal carries the same reason."""
    coord = env.coord
    coord.decision_explanation = SimpleNamespace(benefit_eur=0.0)
    _fresh_writer(env, financial_today=financial_today)
    _decision(env, "hold")
    await _step(env)
    assert coord.backup_reserve._real.hold_skips_today == {refusal: 1}
    assert coord.hold_not_executed_record.reason == HOLD_NOT_EXECUTED_WRITE_BUDGET


@pytest.mark.parametrize("done", [2, 13])
async def test_5655_default_budget_still_writes_a_hold_after_2_and_13_writes(
    env, default_budget, done
) -> None:
    """Two writes no longer reserve the last slot; the 14th plan write is free."""
    coord = env.coord
    coord.decision_explanation = SimpleNamespace(benefit_eur=1.0)
    _fresh_writer(env, financial_today=done)
    _decision(env, "hold")
    await _step(env)
    assert coord.backup_reserve._real.hold_skips_today == {}
    assert coord.hold_not_executed_record is None


@pytest.fixture(autouse=True)
def _small_budget(monkeypatch, request) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    if "default_budget" in request.fixturenames:
        return
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
