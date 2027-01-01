# ruff: noqa: F811
"""The write-budget shadow is fed by the hold gate, read only (#5630).

Real ``_financial_reserve_handover`` via ``_async_backup_reserve_step`` (the
fixture of ``test_hold_not_executed``). Synthetic numbers only.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

from .ems.integration.conftest import requires_solver
from .test_hold_not_executed import (  # noqa: F401  (env is a pytest fixture)
    START,
    _fresh_writer,
    _step,
    env,
)

pytestmark = requires_solver

KEYS = {
    "extra_financial_writes",
    "within_budget",
    "extra_value_eur",
    "reserve_or_floor_violations",
    "hold_discharge_violations",
    "night_charge_or_emergency_conflicts",
}

# (benefit, writes already spent today, expected skip reason, expected outcome)
SITES = {
    "refused": (0.0, 2, "hold_last_slot_reserved", "refused"),
    "skipped": (0.0, 0, "hold_below_min_benefit", "skipped"),
    "written": (1.0, 0, None, "financial_write"),
    "cheap_written": (0.05, 0, None, "financial_write"),
}


def _arm(env, site):
    benefit, spent, _reason, _outcome = SITES[site]
    env.coord.decision_explanation = SimpleNamespace(benefit_eur=benefit)
    _fresh_writer(env, financial_today=spent)
    env.writes.clear()


def _today(coord):
    assert len(coord.write_budget_shadow_days) == 1
    return next(iter(coord.write_budget_shadow_days.values()))


@pytest.mark.parametrize("site", list(SITES))
async def test_every_call_site_produces_a_record(env, site) -> None:
    coord = env.coord
    coord.hold_gate_comparison_store = None
    seen: list = []
    real = coord_mod.evaluate_write_budget_shadow

    def _spy(records, *a, **k):
        seen.append(list(records))
        return real(records, *a, **k)

    coord_mod.evaluate_write_budget_shadow = _spy
    try:
        _arm(env, site)
        await _step(env)
    finally:
        coord_mod.evaluate_write_budget_shadow = real
    assert set(_today(coord)) == KEYS | {"scenarios"}
    rec = seen[-1][-1]
    _b, _s, reason, outcome = SITES[site]
    assert (rec["skip_reason"], rec["outcome"]) == (reason, outcome)
    assert {"start", "window", "benefit", "hold_value", "protects"} <= set(rec)
    assert len(seen[-1]) <= coord_mod._WRITE_BUDGET_SHADOW_MAX_RECORDS


async def _run(env, monkeypatch, *, shadow: bool):
    with monkeypatch.context() as m:
        if not shadow:
            m.setattr(
                AlphaEmsCoordinator, "_note_write_budget_shadow", lambda *a, **k: None
            )
        outcomes = []
        for site in SITES:
            _arm(env, site)
            await _step(env)
            real = env.coord.backup_reserve._real
            outcomes.append(
                (
                    list(env.writes),
                    dict(real.__dict__.get("hold_skips_today", {})),
                    real.financial_today,
                    env.coord.hold_not_executed_record is not None,
                )
            )
        return outcomes


async def test_night_options_off_equals_shadow_absent(env, monkeypatch) -> None:
    assert not env.coord.config.financial_raise_min_benefit_floor
    assert not env.coord.config.release_last_slot_without_night_charge
    absent = await _run(env, monkeypatch, shadow=False)
    assert env.coord.write_budget_shadow_days == {}
    present = await _run(env, monkeypatch, shadow=True)
    assert env.coord.write_budget_shadow_days
    assert present == absent
    assert absent[2][0], "the worthy night hold writes the reserve"


async def test_evaluator_exception_is_swallowed(env, monkeypatch) -> None:
    def _boom(*a, **k):
        raise RuntimeError("boom")

    with monkeypatch.context() as m:
        m.setattr(coord_mod, "evaluate_write_budget_shadow", _boom)
        _arm(env, "written")
        await _step(env)
        writes = list(env.writes)
    assert env.coord.write_budget_shadow_days == {}
    _arm(env, "written")
    await _step(env)
    assert writes == env.writes and writes


@pytest.mark.parametrize(
    "option",
    ["financial_raise_min_benefit_floor", "release_last_slot_without_night_charge"],
)
async def test_shadow_runs_with_an_option_on(env, monkeypatch, option) -> None:
    env.coord.config = replace(env.coord.config, **{option: True})
    captured: dict = {}
    real = coord_mod.evaluate_write_budget_shadow

    def _spy(*a, **k):
        captured.update(k)
        return real(*a, **k)

    monkeypatch.setattr(coord_mod, "evaluate_write_budget_shadow", _spy)
    _arm(env, "refused")
    await _step(env)
    assert captured[
        "floor_option_on" if option.startswith("financial") else "release_option_on"
    ]
    assert set(_today(env.coord)) == KEYS | {"scenarios"}


async def test_records_are_capped(env) -> None:
    coord = env.coord
    _arm(env, "skipped")
    for _ in range(coord_mod._WRITE_BUDGET_SHADOW_MAX_RECORDS + 10):
        coord._note_write_budget_shadow(
            START, START, 0.0, True, False, "skipped", "x", env.coord.backup_reserve
        )
    (records,) = coord._write_budget_shadow_records.values()
    assert len(records) == coord_mod._WRITE_BUDGET_SHADOW_MAX_RECORDS


async def _figures(env, site, **options):
    env.coord.config = replace(env.coord.config, **options)
    _arm(env, site)
    await _step(env)
    return _today(env.coord)


async def test_cheap_financial_write_is_valued_by_the_floor_variant(env) -> None:
    off = await _figures(env, "cheap_written")
    assert env.writes, "the gate really wrote the raise"
    # 0.05 EUR is below the 0.10 floor: one write skipped, 0.05 EUR lost.
    assert off["extra_value_eur"] == -0.05
    assert off["within_budget"] is True


async def test_option_on_adds_nothing_and_the_other_figure_is_reported(env) -> None:
    # Release variant: the refused last slot would be released with the option
    # OFF and is not simulated again with it ON.
    release_off = await _figures(env, "refused")
    assert release_off["extra_financial_writes"] == 1
    release_on = await _figures(
        env, "refused", release_last_slot_without_night_charge=True
    )
    assert release_on["extra_financial_writes"] == 0
    # Floor variant: ON gives no skip figure, OFF reports the lost value.
    floor_on = await _figures(
        env, "cheap_written", financial_raise_min_benefit_floor=True
    )
    assert floor_on["extra_value_eur"] == 0.0


@pytest.fixture(autouse=True)
def _small_budget(monkeypatch, request) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)


async def test_scenario_is_fed_by_the_call_site(env) -> None:
    _arm(env, "refused")
    await _step(env)
    scen = _today(env.coord)["scenarios"]["limit_16"]
    assert set(scen) == KEYS
