"""Unconfirmed supplier + market prices: a display-only self-consumption plan."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from datetime import UTC, date
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge, ems_runner
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.reserve_model import rounded_cutoff_percent
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    UserTerms,
)
from custom_components.alpha_ems_manager.ems.tariffs.timeline import ProfileTimeline
from custom_components.alpha_ems_manager.ems_bridge import build_problem_inputs
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from custom_components.alpha_ems_manager.price_forecast import PriceForecast
from tests import test_lp_recovery_charge as lp_recovery
from tests.test_ems_price_fill import TARIFF, _view_with_supplier
from tests.test_ems_shadow_runner import (
    CONFIG_FIELDS,
    NOW,
    TZ,
    _coordinator,
    _snapshot,
    _view,
    no_registry_cache,  # noqa: F401
)

pytestmark = pytest.mark.usefixtures("no_registry_cache", "announced_tax")


@pytest.fixture
def announced_tax(monkeypatch):
    """The bundled 2027 tax is confirmed since #3390: plan against announced."""
    from tests.announced_rules import ANNOUNCED_RULES

    monkeypatch.setattr(registry_notice, "effective_rules", lambda: ANNOUNCED_RULES)


def _market_only_view(market: bool = True):
    view = _view()
    forecasts = {}
    for day, fc in view.price_forecasts.items():
        ivs = tuple(
            dataclasses.replace(
                iv,
                import_price_eur_kwh=None,
                export_price_eur_kwh=None,
                market_price_eur_kwh=(0.1 + 0.001 * (iv.index % 7)) if market else None,
            )
            for iv in fc.intervals
        )
        forecasts[day] = dataclasses.replace(fc, intervals=ivs)
    assert all(isinstance(f, PriceForecast) for f in forecasts.values())
    return dataclasses.replace(view, price_forecasts=forecasts)


def test_snapshot_carries_market_prices_and_stays_blocked():
    snap = _snapshot(_market_only_view())
    assert snap.market_prices and snap.prices_start is not None
    assert snap.tariff is ems_runner._UNCONFIRMED_PLACEHOLDER_RULES
    assert snap.import_prices is None and snap.export_prices is None
    assert snap.tariffs_confirmed is False
    assert snap.tariff_global_block is True


def test_no_market_prices_is_unchanged():
    snap = _snapshot(_market_only_view(market=False))
    assert snap.market_prices == () and snap.prices_start is None
    assert snap.tariff is None
    assert build_problem_inputs(snap).reason == ems_bridge.NO_PRICES


def test_all_in_prices_path_is_unchanged():
    snap = _snapshot(_view())
    assert snap.market_prices == () and snap.tariff is None
    assert snap.import_prices


def test_bridge_builds_inputs_and_blocks_arbitrage():
    snap = _snapshot(_market_only_view())
    result = build_problem_inputs(snap)
    assert result.inputs is not None
    inputs = result.inputs
    assert inputs.problem.block_arbitrage is True
    assert inputs.problem.terminal_basis == "none_unconfirmed_tariffs"


def test_run_solves_a_self_consumption_plan_without_grid_charge():
    seen = []

    def solver(problem, limit):
        seen.append(problem)
        return SimpleNamespace(steps=problem.steps)

    coord = _coordinator(solver)
    out = asyncio.run(coord.ems_shadow.async_run(coord, NOW, _market_only_view()))
    assert out is not None and out.status == "ok"
    assert len(seen) == 1
    problem = seen[0]
    # Placeholder rules: import = export = market, never a supplier price.
    assert problem.import_price[0] == pytest.approx(problem.export_price[0])
    assert coord.ems_shadow.last_plan_view is not None


@pytest.mark.parametrize("low", [0.02, -0.05])
def test_real_solve_has_no_grid_charge_and_no_export_beyond_pv_surplus(low):
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    # A wide market spread that would invite arbitrage if it were allowed.
    view = _market_only_view()
    view = dataclasses.replace(
        view,
        price_forecasts={
            d: dataclasses.replace(
                f,
                intervals=tuple(
                    dataclasses.replace(
                        iv, market_price_eur_kwh=low if iv.index % 8 < 4 else 0.5
                    )
                    for iv in f.intervals
                ),
            )
            for d, f in view.price_forecasts.items()
        },
    )
    snap = _snapshot(view)
    assert snap.tariff_global_block is True
    problem = build_problem_inputs(snap).inputs.problem
    # The placeholder never rewards grid import: no negative plan price.
    assert min(problem.import_price) >= 0.0 and min(problem.export_price) >= 0.0
    plan = solve_plan(problem, time_limit_s=30)
    assert plan.steps
    for i, step in enumerate(plan.steps):
        # The LP's block: only PV leaves the house (export <= pv_used <= pv).
        assert step.grid_charge_kwh == pytest.approx(0.0, abs=1e-6)
        assert step.export_kwh <= step.pv_used_kwh + 1e-6
        assert step.export_kwh <= float(problem.pv_kwh[i]) + 1e-6


def test_confirmed_assessment_never_gets_the_placeholder_plan(monkeypatch):
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        StepAssessment,
        TariffAssessment,
    )

    monkeypatch.setattr(
        ems_runner, "assess_tariffs", lambda *a, **k: TariffAssessment(True)
    )
    monkeypatch.setattr(
        ems_runner,
        "assess_tariffs_by_step",
        lambda o, r, starts, *a, **k: StepAssessment(
            (False,) * len(starts), ((),) * len(starts)
        ),
    )
    snap = _snapshot(_market_only_view())
    assert snap.tariffs_confirmed is True
    assert snap.market_prices == () and snap.tariff is None
    assert snap.prices_start is None
    assert build_problem_inputs(snap).reason == ems_bridge.NO_PRICES


def test_controller_does_not_execute_the_market_plan():
    from datetime import timedelta

    from custom_components.alpha_ems_manager.const import STEERING_EMS_LP
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    coord = _coordinator(lambda p, s: solve_plan(p, time_limit_s=s))
    outcome = asyncio.run(coord.ems_shadow.async_run(coord, NOW, _market_only_view()))
    assert outcome is not None and outcome.plan is not None
    assert coord.ems_shadow.tariff_assessment.confirmed is False
    selector = ems_runner.LiveSelector()
    targets = selector.select(
        STEERING_EMS_LP,
        outcome,
        NOW + timedelta(minutes=1),
        reserve_floor_kwh=0.0,
        allow_grid_charging=True,
        guard=coord.ems_shadow.input_guard,
        tariffs=coord.ems_shadow.tariff_assessment,
    )
    # Display-only: nothing is published and the blocked reason is recorded.
    assert targets == ()
    assert selector.blocked_reason == "blocked_unconfirmed_tariffs"
    assert selector.own_mode_active


# --- Chain: unconfirmed purchase markup, per catalogue supplier (#2649) ---

_REGISTRY_JSON = (
    Path(ems_runner.__file__).parent / "ems" / "tariffs" / "data" / "registry.json"
)
_NOW_DATE = NOW.date()


def _catalogue_profiles() -> list[dict]:
    """One catalogue profile per supplier/contract that is valid on ``NOW``."""
    out = []
    for p in json.loads(_REGISTRY_JSON.read_text())["profiles"]:
        starts = date.fromisoformat(p["valid_from"]) <= _NOW_DATE
        ends = p.get("valid_to")
        if starts and (ends is None or date.fromisoformat(ends) > _NOW_DATE):
            out.append(p)
    return out


def _with_unconfirmed_markup(profile: dict) -> dict:
    """The catalogue profile with a synthetic, unconfirmed ``purchase_markup``."""
    markup = {
        "kind": "purchase_markup",
        "value": 0.02,
        "unit": "eur_per_kwh",
        "incl_vat": True,
        "condition": None,
        "confirmed": False,
        "note": None,
    }
    kept = [c for c in profile["components"] if c["kind"] != "purchase_markup"]
    return {**profile, "components": [*kept, markup]}


def _prepare(options: dict, inputs):
    now = NOW.astimezone(UTC)
    coord = SimpleNamespace(hass=None, emergency_reserve=None)
    return asyncio.run(
        lp_recovery._runtime().async_prepare(coord, options, now, inputs)
    )


_PROFILES = _catalogue_profiles()
_LOW_SOC_KWH = 0.5  # 5% of the 10 kWh battery: below every reserve floor used here


def test_the_catalogue_has_suppliers_to_parametrise_over():
    assert len(_PROFILES) >= 3
    assert len({p["supplier_id"] for p in _PROFILES}) >= 3


@pytest.mark.parametrize("reserve_state", lp_recovery.STATES)
@pytest.mark.parametrize(
    "profile",
    _PROFILES,
    ids=lambda p: f"{p['supplier_id']}-{p['contract_id']}",
)
def test_unconfirmed_markup_keeps_recovery_but_blocks_arbitrage(
    profile, reserve_state, monkeypatch
):
    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    profile = _with_unconfirmed_markup(profile)
    registry = load_registry(
        {
            "schema_version": 1,
            "data_version": 1,
            "generated_at": "2026-12-01T08:00:00+00:00",
            "profiles": [profile],
        }
    )
    # The version is confirmed as a whole, but no single component is.
    terms = UserTerms(
        confirmations=(
            ProfileConfirmation(
                profile["version"],
                date.fromisoformat(profile["valid_from"]),
                frozenset(),
                frozenset(),
            ),
        )
    )
    timeline = ProfileTimeline.build(
        registry, terms, profile["supplier_id"], profile["contract_id"], TZ
    )
    monkeypatch.setattr(registry_notice, "resolve_timeline", lambda cfg, tz: timeline)
    # #3434: the window-wide assessment (resolve_supplier) must read the same
    # synthetic catalogue as the timeline. Otherwise it reads the bundled
    # registry, which an earlier test may have primed and which now confirms
    # the 2027 profile, so the assessment loses its unconfirmed reason and the
    # announced tax outranks the unconfirmed markup in the gate status.
    monkeypatch.setattr(registry_notice, "_registry", lambda: registry)

    cfg = {
        **CONFIG_FIELDS,
        **TARIFF,
        "supplier_id": profile["supplier_id"],
        "contract_id": profile["contract_id"],
        "battery_min_soc_percent": lp_recovery.MIN_SOC * 100,
    }
    snap = ems_runner.snapshot_from_refresh(
        SimpleNamespace(config=SimpleNamespace(**cfg)), NOW, _view_with_supplier(96)
    )
    snap = dataclasses.replace(snap, soc_kwh=_LOW_SOC_KWH)

    # Assessment: the markup is the reason, the tariffs are unconfirmed.
    assert snap.tariffs_confirmed is False
    assert "unconfirmed_supplier_profile:purchase_markup" in snap.tariff_reasons
    assert snap.tariff_gate.safe_behaviour == "block_arbitrage"

    inputs = build_problem_inputs(snap).inputs
    assert inputs is not None and inputs.problem.block_arbitrage is True
    # NOW is in the default winter window: pin the winter target to the state's
    # normal target so that "not raised" really means no raised step.
    options = lp_recovery._options(reserve_state)
    if options:
        options[rt.CONF_EMERGENCY_TARGET_WINTER] = lp_recovery._NORMAL[reserve_state]
    out = _prepare(options, inputs)
    problem = out.problem
    # The reserve (and its higher floor when raised) owns the recovery target.
    floor = max(lp_recovery.MIN_SOC, lp_recovery._NORMAL[reserve_state] or 0.0)
    # The LP plans against the rounded write floor (#3627).
    floor = rounded_cutoff_percent(round(floor * 100.0, 6)) / 100.0
    if problem.emergency_floor_frac is not None:
        # The level target is a floor: the expected load can only raise it.
        assert problem.emergency_floor_frac[0] >= floor
        floor = problem.emergency_floor_frac[0]
    shortfall = floor * 10.0 - _LOW_SOC_KWH
    assert problem.recovery_grid_charge_kwh == pytest.approx(shortfall)

    plan = solve_plan(problem, time_limit_s=60)
    assert plan.steps
    grid = sum(s.grid_charge_kwh for s in plan.steps)
    # Recovery charges from the grid, but never beyond the shortfall (no arbitrage).
    # The grid kWh may be below the shortfall: PV in the first steps and the charge
    # efficiency (stored kWh = grid kWh * efficiency) cover the rest, so the
    # reserve is judged on the resulting state of charge, not on the grid energy.
    assert grid > 0.0
    assert grid <= shortfall + 1e-4
    soc = [s.soc_kwh for s in plan.steps]
    assert soc[0] > _LOW_SOC_KWH
    assert soc[-1] >= floor * 10.0 - 1e-4  # the reserve is refilled to the floor
    for i, step in enumerate(plan.steps):
        assert step.export_kwh <= step.pv_used_kwh + 1e-6
        assert step.export_kwh <= float(problem.pv_kwh[i]) + 1e-6

    # Diagnostics: the gate of the same snapshot, as the sensor dump shows it.
    coord = SimpleNamespace(
        ems_shadow=SimpleNamespace(tariff_gate=snap.tariff_gate),
        config=SimpleNamespace(
            supplier_id=profile["supplier_id"], contract_id=profile["contract_id"]
        ),
    )
    block = _tariff_gate_block(coord, _NOW_DATE)
    # The gate has no literal "unconfirmed": an unconfirmed markup yields no
    # usable terms, so the status is "missing" (never "confirmed"/"announced").
    assert block["tariff_status"] in ("assumed", "missing")
    assert "unconfirmed_supplier_profile:purchase_markup" in block["reasons"]
    assert block["safe_behaviour"]
    assert block["supplier_id"] == profile["supplier_id"]
