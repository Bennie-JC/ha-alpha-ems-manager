# ruff: noqa: F811
"""Financial hold worthy hysteresis through the real gate (#5371).

Real coordinator and real ``BackupReserveWriter`` (fixture of
``test_hold_not_executed``): the plan benefit oscillates around EUR 0.10.
"""

from __future__ import annotations

import inspect
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager import backup_reserve
from custom_components.alpha_ems_manager import coordinator as coord_mod

from .ems.integration.conftest import requires_solver
from .test_hold_not_executed import (  # noqa: F401  (env is a pytest fixture)
    START,
    _fresh_writer,
    _step,
    env,
)

pytestmark = requires_solver

SEQUENCE = (0.12, 0.08, 0.10, 0.07, 0.11, 0.09)


async def _run(env, benefits, *, option, hold_value_worthy=False, cumulative=False):
    coord = env.coord
    coord.config = replace(
        coord.config,
        financial_hold_hysteresis=option,
        hold_value_worthy=hold_value_worthy,
        hold_value_cumulative=cumulative,
    )
    coord._hold_worthy_latch = None
    _fresh_writer(env, financial_today=2)  # the last slot is reserved
    env.writes.clear()
    worthy_seen = []
    for k, benefit in enumerate(benefits):
        coord.decision_explanation = SimpleNamespace(benefit_eur=benefit)
        await _step(env, START + timedelta(seconds=30 * k))
        obs = coord.backup_reserve.would_be_worthy_observation
        worthy_seen.append(
            (
                obs["worthy"],
                obs["would_be_worthy"],
                coord.hold_value_shadow,
                coord.backup_reserve.last_slot_worthy,
            )
        )
    return list(env.writes), worthy_seen


async def test_ac1_oscillation_gives_one_raise_and_no_release(env) -> None:
    writes, seen = await _run(env, SEQUENCE, option=True)
    assert len(writes) == 1
    assert all(s[3] for s in seen)  # last slot stays worthy all six rounds


async def test_ac4_option_off_is_the_old_rule(env) -> None:
    off, seen = await _run(env, SEQUENCE, option=False)
    assert [s[3] for s in seen] == [True, False, True, False, True, False]
    assert env.coord._hold_worthy_latch is None
    # Same as a coordinator that never heard of the option: raise on the first
    # worthy benefit only.
    assert len(off) == 1


async def test_ac2_exit_below_five_cents_and_no_carry(env) -> None:
    _, seen = await _run(env, (0.12, 0.07, 0.04, 0.07), option=True)
    assert [s[3] for s in seen] == [True, True, False, False]
    assert env.coord._hold_worthy_latch is None


async def test_ac7_observation_and_shadow_carry_the_latched_value(env) -> None:
    _, seen = await _run(env, (0.12, 0.07), option=True)
    worthy, would_be, _shadow, _slot = seen[1]
    assert worthy is True  # latched
    assert would_be is False  # keeps the enter-threshold meaning
    assert env.coord.hold_value_shadow["worthy_real"] is True


async def test_ac7_override_does_not_latch(env) -> None:
    coord = env.coord
    _, _seen = await _run(env, (0.0,), option=True, hold_value_worthy=True)
    # Hold value 1.35 makes would_be_worthy true; the override sets worthy but
    # the latch stays empty.
    coord.holding_benefit = {"benefit_eur": 1.35, "basis": "hold_run"}
    coord.decision_explanation = SimpleNamespace(benefit_eur=0.07)
    await _step(env, START + timedelta(seconds=300))
    assert coord._hold_worthy_latch is None


def test_ac9_would_be_worthy_signature_unchanged() -> None:
    params = list(inspect.signature(backup_reserve.would_be_worthy).parameters)
    assert params == [
        "protects",
        "plan_benefit",
        "hold_value",
        "window_seconds",
        "value_old_eur",
        "value_corrected_eur",
        "option_on",
    ]


def test_coordinator_uses_the_helper_before_the_override() -> None:
    src = inspect.getsource(coord_mod.AlphaEmsCoordinator._financial_reserve_handover)
    assert src.index("worthy_with_hysteresis(") < src.index(
        "if self.config.hold_value_worthy and observation"
    )


async def _hysteresis_flags(env, benefits, *, option):
    """``hysteresis_held`` of the decisions the real gate recorded."""
    from .test_hold_gate_comparison_wiring import _store

    store = _store()
    env.coord.hold_gate_comparison_store = store
    await _run(env, benefits, option=option, cumulative=True)
    (record,) = store.days.values()
    return [(d["old_value_eur"], d["hysteresis_held"]) for d in record["recent"]]


async def test_ac6_hysteresis_held_is_recorded_by_the_real_gate(env) -> None:
    # Round 1 is worthy on the benefit branch; round 2 only through the latch.
    flags = await _hysteresis_flags(env, (0.12, 0.08), option=True)
    assert flags == [(0.12, False), (0.08, True)]


async def test_ac6_hysteresis_held_is_false_with_the_option_off(env) -> None:
    flags = await _hysteresis_flags(env, (0.12, 0.08), option=False)
    assert flags == [(0.12, False), (0.08, False)]
