"""P-2530: a same-direction revision within one SoC step keeps a charge run.

The function that ends the run with ``stage_a_hold`` is the final return of
``execution.carry_forward`` (proved by the replay in
``test_quarter_transition_grid_charge_near_full``). These tests pin that function
and its tolerance with a synthetic 20 kWh capacity, so one SoC step (0.4 %) is
0.08 kWh.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_HOLD,
    EXECUTION_STOP_STAGE_A_HOLD,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.execution import (
    admit,
    carry_forward,
    parse_target,
    within_soc_step_revision,
)

from .test_stage_b_carry_forward import BEFORE, published
from .test_stage_b_controller import CLOSES, OPENS

CAPACITY_KWH = 20.0
STEP_KWH = 0.4 / 100.0 * CAPACITY_KWH  # 0.08
ACCEPTED_KWH = 0.387
LATER = CLOSES + timedelta(minutes=15)


def _run():
    return admit(
        parse_target(published(OPENS, battery_target_kwh=ACCEPTED_KWH)), BEFORE
    )


def _moved(kwh: float, **overrides) -> dict:
    """A publication whose window moved one quarter past the run's window end."""
    return published(
        LATER, LATER + timedelta(minutes=15), battery_target_kwh=kwh, **overrides
    )


def _coordinator(**config) -> SimpleNamespace:
    return SimpleNamespace(config=SimpleNamespace(**config))


def test_ac1_without_the_option_carry_forward_itself_ends_the_run() -> None:
    """The stop is produced by ``carry_forward``'s final return, as before."""
    outcome = carry_forward(_run(), [_moved(0.29)], OPENS)
    assert outcome.carried is None
    assert outcome.ended == EXECUTION_STOP_STAGE_A_HOLD
    assert outcome.ended_run is not None


def test_option_on_a_revision_just_below_the_step_keeps_the_run() -> None:
    run = _run()
    outcome = carry_forward(
        run, [_moved(ACCEPTED_KWH - STEP_KWH + 0.001)], OPENS, soc_step_kwh=STEP_KWH
    )
    assert outcome.carried == run
    assert outcome.ended is None


def test_option_on_a_revision_at_or_above_the_step_ends_the_run() -> None:
    for kwh in (ACCEPTED_KWH - STEP_KWH, ACCEPTED_KWH - STEP_KWH - 0.01):
        outcome = carry_forward(_run(), [_moved(kwh)], OPENS, soc_step_kwh=STEP_KWH)
        assert outcome.carried is None
        assert outcome.ended == EXECUTION_STOP_STAGE_A_HOLD


def test_option_on_an_upward_revision_below_the_step_keeps_the_run() -> None:
    outcome = carry_forward(
        _run(), [_moved(ACCEPTED_KWH + STEP_KWH - 0.001)], OPENS, soc_step_kwh=STEP_KWH
    )
    assert outcome.carried is not None


def test_option_on_a_direction_change_ends_the_run() -> None:
    for payload in (
        [_moved(0.29, intent=EXECUTION_INTENT_HOLD)],
        [_moved(0.0)],
        [_moved(-0.05)],
    ):
        outcome = carry_forward(_run(), payload, OPENS, soc_step_kwh=STEP_KWH)
        assert outcome.carried is None
        assert outcome.ended == EXECUTION_STOP_STAGE_A_HOLD


def test_option_on_a_withdrawn_target_ends_the_run() -> None:
    outcome = carry_forward(_run(), [], OPENS, soc_step_kwh=STEP_KWH)
    assert outcome.carried is None
    assert outcome.ended == EXECUTION_STOP_STAGE_A_HOLD


def test_option_on_a_window_far_past_the_run_ends_the_run() -> None:
    far = published(
        CLOSES + timedelta(hours=4), CLOSES + timedelta(hours=6), battery_target_kwh=0.3
    )
    outcome = carry_forward(_run(), [far], OPENS, soc_step_kwh=STEP_KWH)
    assert outcome.ended == EXECUTION_STOP_STAGE_A_HOLD


def test_zero_tolerance_changes_nothing() -> None:
    run = _run()
    assert not within_soc_step_revision(run, [_moved(0.29)], 0.0)
    outcome = carry_forward(run, [_moved(0.29)], OPENS, soc_step_kwh=0.0)
    assert outcome.ended == EXECUTION_STOP_STAGE_A_HOLD


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({"execution_carry_within_soc_step": True, "battery_capacity_kwh": 20.0}, 0.08),
        ({"execution_carry_within_soc_step": False, "battery_capacity_kwh": 20.0}, 0.0),
        ({"battery_capacity_kwh": 20.0}, 0.0),
        ({"execution_carry_within_soc_step": True, "battery_capacity_kwh": None}, 0.0),
        ({"execution_carry_within_soc_step": True, "battery_capacity_kwh": 0.0}, 0.0),
        ({"execution_carry_within_soc_step": True, "battery_capacity_kwh": -5.0}, 0.0),
        ({"execution_carry_within_soc_step": True}, 0.0),
    ],
)
def test_coordinator_tolerance_from_configured_capacity(config, expected) -> None:
    got = AlphaEmsCoordinator._carry_soc_step_kwh(_coordinator(**config))
    assert got == pytest.approx(expected)


def test_option_defaults_off() -> None:
    from custom_components.alpha_ems_manager.const import (
        DEFAULT_EXECUTION_CARRY_WITHIN_SOC_STEP,
    )

    assert DEFAULT_EXECUTION_CARRY_WITHIN_SOC_STEP is False
    assert EXECUTION_INTENT_GRID_CHARGE
