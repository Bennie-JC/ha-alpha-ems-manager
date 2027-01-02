# ruff: noqa: F811
"""Replay of the 1-1 new-year evening hold: the shadow figures (#5633).

Aggregate counts only, no household profile: 42 refusals
``hold_last_slot_reserved`` in one hold window (hold value EUR 1.10-1.57) and
2 financial writes worth EUR 0.32 and EUR 0.04. Budget 4, restore reserved 1,
so 3 plan slots; 2 writes spent. The floor variant skips the EUR 0.04 write
(simulated spent 1); the window is one release candidate: 1 + 0 + 1 <= 3.
Both options are OFF. Coordinator notes feed the real evaluator; the figures
are read from the diagnostics block.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.diagnostics import (
    WRITE_BUDGET_SHADOW_KEYS,
    _write_budget_shadow_block,
)

from .ems.integration.conftest import requires_solver
from .test_hold_not_executed import (  # noqa: F401  (env is a pytest fixture)
    START,
    _fresh_writer,
    _step,
    env,
)

pytestmark = requires_solver

REFUSED = "hold_last_slot_reserved"
HOLD_VALUES = [1.10 + i * (1.57 - 1.10) / 41 for i in range(42)]


def _writer(spent: int = 2):
    return SimpleNamespace(
        write_counters=lambda _day: (spent, 0, None),
        charge_ahead=False,
        day_hold_planned=False,
    )


def _note(coord, writer, until, benefit, outcome, reason, value):
    coord.holding_benefit = {"benefit_eur": value}
    coord._note_write_budget_shadow(
        START, until, benefit, True, False, outcome, reason, writer
    )


def _replay(coord) -> None:
    """2 financial writes, then 42 refusals of one window."""
    coord.write_budget_shadow_store = SimpleNamespace(
        days={}, schedule_save=lambda: None
    )
    writer = _writer()
    for n, benefit in enumerate((0.32, 0.04)):
        until = START + timedelta(hours=n)
        _note(coord, writer, until, benefit, "financial_write", None, 1.2)
    window = START + timedelta(hours=4)
    for value in HOLD_VALUES:
        _note(coord, writer, window, 0.0, "refused", REFUSED, value)


def test_fixture_has_the_replayed_aggregates() -> None:
    assert len(HOLD_VALUES) == 42
    assert round(min(HOLD_VALUES), 2) == 1.10
    assert round(max(HOLD_VALUES), 2) == 1.57


async def test_replay_shows_the_shadow_figures_in_diagnostics(env) -> None:
    assert not env.coord.config.financial_raise_min_benefit_floor
    assert not env.coord.config.release_last_slot_without_night_charge
    _replay(env.coord)
    block = _write_budget_shadow_block(env.coord)
    assert block["available"] is True and block["steers_nothing"] is True
    today = block["today"]
    assert tuple(today) == (*WRITE_BUDGET_SHADOW_KEYS, "scenarios")
    # AC-1
    assert today["extra_financial_writes"] == 1
    assert today["within_budget"] is True
    # AC-2: lowest hold value 1.10 minus the skipped 0.04 raise
    assert today["extra_value_eur"] == 1.06
    # AC-3
    assert today["reserve_or_floor_violations"] == 0
    assert today["hold_discharge_violations"] == 0
    assert today["night_charge_or_emergency_conflicts"] == 0
    # The live figure (limit 16 after D-0607) equals the fixed scenario here.
    scenario = today["scenarios"]["limit_16"]
    assert tuple(scenario) == WRITE_BUDGET_SHADOW_KEYS
    assert scenario["extra_financial_writes"] == 1
    assert scenario == {k: today[k] for k in WRITE_BUDGET_SHADOW_KEYS}


async def test_replay_refused_hold_in_the_last_plan_slot(env, default_budget) -> None:
    """AC-2: 14 written + the refused hold = 15 of 15 plan slots.

    The restore slot stays reserved. Both figures are expected to be 1: the
    live figure (live limit 16 after D-0607) and the fixed ``limit_16``
    scenario, which are equal for this fixture.
    """
    env.coord.write_budget_shadow_store = SimpleNamespace(
        days={}, schedule_save=lambda: None
    )
    _note(env.coord, _writer(spent=14), START, 0.0, "refused", REFUSED, 1.2)
    today = _write_budget_shadow_block(env.coord)["today"]
    assert today["extra_financial_writes"] == 1  # live figure
    assert today["scenarios"]["limit_16"]["extra_financial_writes"] == 1  # scenario
    assert today["within_budget"] is True
    assert today["scenarios"]["limit_16"]["within_budget"] is True


async def test_replay_over_budget_is_caught(env) -> None:
    """Sensitivity: one more spent write leaves no slot for the release."""
    _replay(env.coord)
    env.coord._note_write_budget_shadow(
        START, START + timedelta(hours=9), 0.5, True, False,
        "financial_write", None, _writer(spent=5),
    )  # fmt: skip
    today = _write_budget_shadow_block(env.coord)["today"]
    assert today["within_budget"] is False
    assert today["extra_financial_writes"] == 0


async def _live(env, monkeypatch, *, shadow: bool):
    with monkeypatch.context() as m:
        if not shadow:
            m.setattr(
                AlphaEmsCoordinator, "_note_write_budget_shadow", lambda *a, **k: None
            )
        env.coord.hold_gate_comparison_store = None
        env.coord.write_budget_shadow_store = SimpleNamespace(
            days={}, schedule_save=lambda: None
        )
        out = []
        for benefit, spent in ((0.0, 2), (0.32, 0), (0.04, 1)):
            env.coord.decision_explanation = SimpleNamespace(benefit_eur=benefit)
            _fresh_writer(env, financial_today=spent)
            env.writes.clear()
            await _step(env)
            real = env.coord.backup_reserve._real
            out.append(
                (
                    list(env.writes),
                    dict(real.__dict__.get("hold_skips_today", {})),
                    real.financial_today,
                )
            )
        return out


async def test_live_writes_and_skip_reasons_equal_run_without_shadow(
    env, monkeypatch
) -> None:
    """AC-4: the refused and written steps behave the same with and without."""
    absent = await _live(env, monkeypatch, shadow=False)
    assert env.coord.write_budget_shadow_days == {}
    present = await _live(env, monkeypatch, shadow=True)
    assert env.coord.write_budget_shadow_days
    assert present == absent
    assert REFUSED in present[0][1]  # the refusal really happened


@pytest.fixture
def default_budget() -> None:
    """Marker fixture: a test that requests it runs on the shipped budget."""


@pytest.fixture(autouse=True)
def _small_budget(monkeypatch, request) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    if "default_budget" in request.fixturenames:
        return
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
