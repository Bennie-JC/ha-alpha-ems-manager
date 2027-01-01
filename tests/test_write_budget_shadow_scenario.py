"""The fixed limit-16 scenario of the write-budget shadow (pure evaluator)."""

from __future__ import annotations

from custom_components.alpha_ems_manager.diagnostics import (
    WRITE_BUDGET_SHADOW_KEYS,
    _write_budget_shadow_block,
)
from custom_components.alpha_ems_manager.ems.insight import write_budget_shadow as wbs

REFUSED_HOLD = [
    {"start": "w1", "skip_reason": "hold_last_slot_reserved", "hold_value": 1.2}
]


def _run(spent, **kw):
    return wbs.evaluate_write_budget_scenarios(REFUSED_HOLD, spent, 1, 0.1, **kw)[
        "limit_16"
    ]


def test_scenario_one_extra_write_with_one_plan_slot_left() -> None:
    # 14 of the 15 plan slots spent: the refused hold gets the last one.
    fig = _run(14)
    assert tuple(fig) == WRITE_BUDGET_SHADOW_KEYS
    assert fig["extra_financial_writes"] == 1
    assert fig["within_budget"] is True
    assert fig["extra_value_eur"] == 1.2


def test_scenario_all_plan_slots_spent_gives_no_extra() -> None:
    fig = _run(15)
    assert fig["extra_financial_writes"] == 0
    assert fig["within_budget"] is False


def test_scenario_limit_is_the_fixed_constant(monkeypatch) -> None:
    assert wbs.SCENARIO_DAILY_BUDGET == 16
    # Counter-proof: the figure follows the scenario constant only.
    monkeypatch.setattr(wbs, "SCENARIO_DAILY_BUDGET", 15)
    assert _run(14)["extra_financial_writes"] == 0


def test_scenario_ignores_live_limit() -> None:
    live = wbs.evaluate_write_budget_shadow(REFUSED_HOLD, 14, 4, 1, 0.1)
    assert live["extra_financial_writes"] == 0
    assert _run(14)["extra_financial_writes"] == 1


def test_malformed_input_gives_empty_result_and_never_raises() -> None:
    empty = wbs._result()
    out = wbs.evaluate_write_budget_scenarios(object(), "x", None, None)
    assert out == {"limit_16": empty}
    out = wbs.evaluate_write_budget_scenarios([None, 3, {"start": []}], None, 1, 0.1)
    assert out["limit_16"]["extra_financial_writes"] == 0


def test_block_exposes_scenario_and_stays_unavailable_without_store() -> None:
    from types import SimpleNamespace

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager import diagnostics as diag

    assert _write_budget_shadow_block(SimpleNamespace()) == {"available": False}
    fig = dict.fromkeys(WRITE_BUDGET_SHADOW_KEYS, 0)
    coord = SimpleNamespace(
        write_budget_shadow_store=object(),
        write_budget_shadow_days={
            "2020-01-01": {**fig, "scenarios": {"limit_16": {**fig, "extra": 9}}},
            "2020-01-02": {**fig, "scenarios": "bad"},
        },
        config=SimpleNamespace(),
    )
    block = diag._write_budget_shadow_block(coord)
    assert block["recent_days"]["2020-01-01"]["scenarios"] == {"limit_16": fig}
    assert block["recent_days"]["2020-01-02"]["scenarios"] == {}
    assert dt_util is not None
