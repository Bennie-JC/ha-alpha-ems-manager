# ruff: noqa: F811
"""Building the write_budget_shadow block changes nothing (#5632, night fixture).

Same night fixture as ``test_write_budget_shadow_wiring``: reserve writes and
the coordinator state are identical with and without the block being built.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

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


def _night(env) -> None:
    env.coord.write_budget_shadow_store = SimpleNamespace(
        days={}, schedule_save=lambda: None
    )
    env.coord.decision_explanation = SimpleNamespace(benefit_eur=1.0)
    _fresh_writer(env, financial_today=0)
    env.writes.clear()


def _state(coord):
    return {
        "days": copy.deepcopy(coord.write_budget_shadow_days),
        "records": copy.deepcopy(coord._write_budget_shadow_records),
        "store": copy.deepcopy(coord.write_budget_shadow_store.days),
        "attrs": sorted(vars(coord)),
    }


async def test_block_built_or_not_gives_same_reserve_writes(env) -> None:
    _night(env)
    await _step(env)
    without = list(env.writes)
    assert without, "the worthy night hold writes the reserve"

    _night(env)
    await _step(env)
    before = _state(env.coord)
    block = _write_budget_shadow_block(env.coord)
    assert _state(env.coord) == before
    await _step(env)  # a second step after the block was built
    assert block["available"] is True
    assert block["steers_nothing"] is True
    assert block["today"] is not None or block["recent_days"]
    shown = block["today"] or next(iter(block["recent_days"].values()))
    assert tuple(shown) == (*WRITE_BUDGET_SHADOW_KEYS, "scenarios")
    assert list(env.writes[: len(without)]) == without
