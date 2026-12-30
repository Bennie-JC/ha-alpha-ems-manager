# ruff: noqa: F811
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
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import live_surface  # noqa: F401
from .test_stage_b_carry_forward import BEFORE, published
from .test_stage_b_controller import CLOSES, OPENS

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")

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


# --- night fixture: default (option absent) equals the explicit off value ----------

_NIGHT_ROWS = [1.629, 0.729, 1.547, 0.097, 0.0]


@pytest.mark.parametrize("option", [None, False], ids=["absent", "explicit_off"])
async def test_night_rows_and_reserve_unchanged_with_default_option(
    option, hass, config_data, source_entities, frank, live_surface
) -> None:
    """Rule 73043559: the default configuration gives the same night plan.

    The frozen charge night (05:00 to 06:00) is replayed with the option
    ``execution_carry_within_soc_step`` untouched and with an explicit off value;
    both give the charge/hold rows and the reserve pinned for the pre-option night.
    """
    from dataclasses import replace

    from .test_execution_single_plan_authority import refresh, t
    from .test_single_plan_authority_open_row import _frozen, _idle

    c, _ = await _frozen(hass, config_data, frank, live_surface, refresh_opt=False)
    if option is not None:
        c.config = replace(c.config, execution_carry_within_soc_step=option)
    assert c.config.execution_carry_within_soc_step is False
    assert c._carry_soc_step_kwh() == 0.0
    reserve = c.backup_reserve.target_pct
    await refresh(hass, c, live_surface, t(4, 45, 5))
    seen = []
    moment = t(5, 0, 5)
    while moment <= t(6, 0, 5):
        _idle(c)
        await refresh(hass, c, live_surface, moment)
        seen.append(c._plan.row_covering(moment).battery_kwh)
        moment += timedelta(minutes=15)
    assert seen == pytest.approx(_NIGHT_ROWS)
    assert c.backup_reserve.target_pct == reserve
