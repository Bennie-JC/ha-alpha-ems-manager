# ruff: noqa: F811
"""Option ``hold_value_cumulative`` through the real coordinator call site (#5024).

Real coordinator, real ``_financial_reserve_handover`` through the real
``_async_backup_reserve_step`` (the fixture of ``test_hold_not_executed``).
Only the ``holding_benefit`` payload is set directly: old value (per-quarter
cap summed) against the corrected cumulative one. Synthetic numbers only.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.const import (
    HOLD_NOT_EXECUTED_NO_BENEFIT,
    HOLD_NOT_EXECUTED_WRITE_BUDGET,
)
from custom_components.alpha_ems_manager.coordinator import _hold_gate_benefit

from .ems.integration.conftest import requires_solver
from .test_hold_not_executed import (  # noqa: F401  (env is a pytest fixture)
    _fresh_writer,
    _step,
    env,
)

pytestmark = requires_solver

OLD_EUR = 1.35
CUMULATIVE_EUR = 0.15


def _setup(env, *, option, old=OLD_EUR, cumulative=CUMULATIVE_EUR, worthy_opt=False):
    coord = env.coord
    coord.config = replace(
        coord.config, hold_value_cumulative=option, hold_value_worthy=worthy_opt
    )
    # A hold: the plan benefit is None, so the holding value feeds the gate.
    coord.decision_explanation = SimpleNamespace(benefit_eur=None)
    coord.holding_benefit = {
        "benefit_eur": old,
        "benefit_cumulative_eur": cumulative,
        "basis": "hold_run",
    }
    _fresh_writer(env, financial_today=0)


@pytest.mark.parametrize(
    ("option", "expected"), [(False, OLD_EUR), (True, CUMULATIVE_EUR)]
)
async def test_option_on_uses_cumulative_value(env, option, expected) -> None:
    _setup(env, option=option)
    assert coord_mod._holding_value(env.coord) == expected
    assert _hold_gate_benefit(env.coord) == expected
    await _step(env)
    observed = env.coord.backup_reserve.would_be_worthy_observation
    assert observed["hold_value_eur"] == expected
    # Both values are always shown, in both option states.
    assert observed["hold_value_eur_old"] == OLD_EUR
    assert observed["hold_value_eur_corrected"] == CUMULATIVE_EUR
    assert observed["option_on"] is option
    shadow = env.coord.hold_value_shadow
    assert shadow["hold_value_eur_shadow"] == expected
    assert shadow["hold_value_eur_old"] == OLD_EUR
    assert shadow["hold_value_eur_corrected"] == CUMULATIVE_EUR
    assert shadow["option_on"] is option


async def test_option_on_gate_skips_when_corrected_value_is_below_hurdle(env) -> None:
    # Old 1.35 passes the 0.02 gate; the corrected 0.01 does not.
    _setup(env, option=False, cumulative=0.01)
    await _step(env)
    assert env.writes, "old value: the write goes through"
    assert not env.coord.backup_reserve._real.hold_skips_today

    env.writes.clear()
    _setup(env, option=True, cumulative=0.01)
    await _step(env)
    assert not env.writes
    assert env.coord.backup_reserve._real.hold_skips_today == {
        "hold_below_min_benefit": 1
    }


async def test_option_on_worthy_test_uses_corrected_value(env) -> None:
    # Hold value counts (hold_value_worthy on): the 0.10 last-slot threshold.
    _setup(env, option=False, worthy_opt=True)
    await _step(env)
    assert env.coord.backup_reserve.would_be_worthy_observation["would_be_worthy"]
    _setup(env, option=True, cumulative=0.05, worthy_opt=True)
    await _step(env)
    assert not env.coord.backup_reserve.would_be_worthy_observation["would_be_worthy"]


async def test_contradiction_22_45_shape(env) -> None:
    """Worthy is False but the write gate lets the write through (old 1.35)."""
    _setup(env, option=False)
    await _step(env)
    assert env.writes, "the reserve write is executed"
    record = env.coord.hold_not_executed_record
    # Old behaviour (option off): the contradictory record is still produced.
    assert record is not None
    assert record.reason == HOLD_NOT_EXECUTED_NO_BENEFIT

    env.writes.clear()
    _setup(env, option=True)  # corrected 0.15 still passes the 0.02 gate
    await _step(env)
    assert env.writes, "the reserve write is executed"
    assert env.coord.hold_not_executed_record is None


async def test_option_on_still_records_a_really_refused_hold(env) -> None:
    # Last slot reserved: the writer refuses the hold.
    _setup(env, option=True)
    _fresh_writer(env, financial_today=2)
    await _step(env)
    assert not env.writes
    record = env.coord.hold_not_executed_record
    assert record is not None
    assert record.reason == HOLD_NOT_EXECUTED_WRITE_BUDGET


async def test_option_on_records_when_the_write_gate_skips(env) -> None:
    _setup(env, option=True, cumulative=0.01)
    await _step(env)
    assert not env.writes
    assert env.coord.hold_not_executed_record is not None


async def test_option_on_falls_back_to_old_value_without_cumulative(env) -> None:
    _setup(env, option=True, cumulative=None)
    assert coord_mod._holding_value(env.coord) == OLD_EUR


@pytest.fixture(autouse=True)
def _small_budget(monkeypatch, request) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
