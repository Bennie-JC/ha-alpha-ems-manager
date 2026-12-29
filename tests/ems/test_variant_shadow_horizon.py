"""Shadow variant ``horizon_48h``: the bridge's 192-step fallback against a longer live plan.

Mode: shadow. Synthetic data only; the fallback comes from the real bridge.
"""

from __future__ import annotations

from dataclasses import fields, replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.insight import variant_shadow
from custom_components.alpha_ems_manager.ems.insight.variant_shadow import (
    EURO_BASIS_DIFFERENT_HORIZON,
    HORIZON_48H_STEPS,
    VARIANTS,
    VariantContext,
    run_variants,
)

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
LIVE_STEPS = 384
ONLY = {"horizon_48h": VARIANTS["horizon_48h"]}


def _fc(n: int, v: float) -> ForecastSeries:
    p = (v,) * n
    return ForecastSeries(T0, T0, 15, p, p, p)


def _prices(n: int) -> tuple[float, ...]:
    # Cheap first half of every day, expensive second half: the battery trades.
    return tuple(0.10 if (i // 48) % 2 == 0 else 0.35 for i in range(n))


def _boiler(n: int) -> b.BoilerInputs:
    return b.BoilerInputs(
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=40.0,
        t_max_c=60.0,
        start_temp_c=50.0,
        loss_per_step=0.001,
        t_amb_c=(18.0,) * n,
        draw_kwh_th=(0.05,) * n,
        legionella_min_c=60.0,
        legionella_by_step=None,
        power_max_kw_by_step=(2.0,) * n,
    )


def _snap(n: int = LIVE_STEPS, **kw: Any) -> b.BridgeSnapshot:
    base: dict[str, Any] = {
        "now": T0,
        "soc_kwh": 5.0,
        "battery_capacity_kwh": 10.0,
        "battery_min_soc_percent": 10.0,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 90.0,
        "prices_start": T0,
        "import_prices": _prices(n),
        "export_prices": (0.05,) * n,
        "load_forecast": _fc(n, 0.2),
        "pv_forecast": _fc(n, 0.1),
        "horizon_steps": b.MAX_STEPS_EXTENDED,
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def _inputs(**kw: Any) -> b.PlannerInputs:
    inputs = b.build_problem_inputs(_snap(**kw)).inputs
    assert inputs is not None
    return inputs


def _solve(p):
    return b.solve_joint_gated(p, time_limit_s=30.0)


def _ctx(inputs: b.PlannerInputs) -> VariantContext:
    return VariantContext(0.0, 0.02, "winter", 1.0, inputs.fallback_problem)


def test_registered_and_constant_matches_bridge() -> None:
    assert "horizon_48h" in VARIANTS
    assert HORIZON_48H_STEPS == b.MAX_STEPS == 192


def test_live_not_longer_is_skipped_without_a_solve_ac1() -> None:
    inputs = _inputs()
    live = inputs.fallback_problem  # a 192-step live problem
    assert live is not None and live.steps == 192
    base = _solve(live)
    calls: list[Any] = []
    record = run_variants(
        live,
        base,
        VariantContext(fallback_problem=live),
        lambda p: calls.append(p),
        ONLY,
    )["variants"]["horizon_48h"]
    assert record["status"] == "skipped"
    assert record["reason"] == "live_horizon_not_longer"
    assert calls == []


def test_long_live_without_fallback_is_skipped_ac1() -> None:
    inputs = _inputs()
    base = _solve(inputs.problem)
    calls: list[Any] = []
    record = run_variants(
        inputs.problem,
        base,
        VariantContext(fallback_problem=None),
        lambda p: calls.append(p),
        ONLY,
    )["variants"]["horizon_48h"]
    assert record["reason"] == "live_horizon_not_longer" and calls == []


def test_solves_the_fallback_object_and_records_numbers_ac2_ac3_ac5() -> None:
    inputs = _inputs()
    assert inputs.problem.steps == LIVE_STEPS
    live_plan = _solve(inputs.problem)
    seen: list[Any] = []

    def solve(p):
        seen.append(p)
        return _solve(p)

    record = run_variants(inputs.problem, live_plan, _ctx(inputs), solve, ONLY)
    entry = record["variants"]["horizon_48h"]
    assert len(seen) == 1 and seen[0] is inputs.fallback_problem  # AC-3
    assert entry["status"] == "ok"
    assert entry["steps_live"] == 384 and entry["steps_variant"] == 192
    assert entry["end_soc_live_kwh"] == live_plan.steps[191].soc_kwh
    variant_plan = _solve(inputs.fallback_problem)
    assert entry["end_soc_variant_kwh"] == variant_plan.end_soc_kwh
    # AC-5: no euro for plans of different length
    assert entry["euro"] is None
    assert entry["euro_basis"] == EURO_BASIS_DIFFERENT_HORIZON
    # quarters over the shared 192 only
    expected = sum(
        abs(
            (x.charge_ac_kwh - x.discharge_ac_kwh)
            - (y.charge_ac_kwh - y.discharge_ac_kwh)
        )
        > variant_shadow.NET_TOLERANCE_KWH
        for x, y in zip(live_plan.steps[:192], variant_plan.steps, strict=True)
    )
    assert entry["quarters_differing"] == expected
    assert all(row[0] < 192 for row in entry["differing_quarters"])
    assert entry["fallback_differs"] == []


def test_no_truncation_helper_was_added_ac3() -> None:
    names = [n for n in dir(variant_shadow) if not n.startswith("__")]
    assert not [n for n in names if "trunc" in n.lower() or "slice" in n.lower()]


def test_fields_set_after_the_bridge_are_named_not_hidden() -> None:
    inputs = _inputs()
    live = replace(inputs.problem, no_hold_steps=(False,) * LIVE_STEPS)
    entry = run_variants(live, _solve(live), _ctx(inputs), _solve, ONLY)["variants"][
        "horizon_48h"
    ]
    assert entry["fallback_differs"] == ["no_hold_steps"]


def _step_lengths(problem: Any) -> dict[str, int]:
    names = (
        "import_price",
        "export_price",
        "load_kwh",
        "pv_kwh",
        "export_margin_eur_kwh",
        "block_arbitrage_steps",
        "pv_only_charge",
        "phase_limit_kw",
        "phase_base_kw",
        "discharge_house_only_steps",
        "no_hold_steps",
        "all_in_import_price",
        "exclusive_relax_steps",
        "emergency_floor_frac",
        "recovery_floor_frac",
    )
    out: dict[str, int] = {}
    for name in names:
        value = getattr(problem, name)
        if value is None or isinstance(value, int | float):
            continue
        out[name] = len(value)
    for load in problem.loads:
        for f in fields(load):
            value = getattr(load, f.name)
            if f.name in {
                "allowed",
                "heat_allowed",
                "cool_allowed",
                "t_amb_c",
                "draw_kwh_th",
                "power_max_kw_by_step",
            } and isinstance(value, tuple):
                out[f"{type(load).__name__}.{f.name}"] = len(value)
    return out


def test_bridge_fallback_has_every_per_step_field_at_192_ac4() -> None:
    cap = SimpleNamespace(
        max_power_kw=5.0,
        uncommandable_actions=(),
        executable_row_kinds=(b.PV_ONLY_CHARGE_ROW_KIND,),
    )
    mask = (False,) * 380 + (True,) * 4
    inputs = _inputs(
        boiler=_boiler(LIVE_STEPS),
        tariffs_confirmed=False,
        tariff_reasons=("no_profile",),
        tariff_blocked_steps=mask,
        actuator_capability=cap,
        extended_dispatch_open=True,
    )
    fallback = inputs.fallback_problem
    assert fallback is not None and fallback.steps == 192
    # the long live problem carries the masks, so the check is not vacuous
    assert inputs.problem.pv_only_charge is not None
    lengths = _step_lengths(fallback)
    for name in (
        "import_price",
        "export_price",
        "load_kwh",
        "pv_kwh",
        "pv_only_charge",
        "BoilerBufferLoad.t_amb_c",
        "BoilerBufferLoad.draw_kwh_th",
        "BoilerBufferLoad.power_max_kw_by_step",
    ):
        assert name in lengths, name
    assert set(lengths.values()) == {192}


def test_bridge_fallback_blocked_quarters_mask_has_length_192_ac4() -> None:
    mask = (False,) * 100 + (True,) * 92 + (False,) * 192
    inputs = _inputs(
        tariffs_confirmed=False,
        tariff_reasons=("no_profile",),
        tariff_blocked_steps=mask,
    )
    live = inputs.problem
    # the mask is per live step (384): the fallback must not carry a 384 mask
    lengths = _step_lengths(inputs.fallback_problem)
    assert lengths.get("block_arbitrage_steps", 192) == 192
    assert live.steps == LIVE_STEPS


def test_export_margin_sequence_is_192_ac4() -> None:
    inputs = _inputs(grid_charge_margin_eur_per_kwh=0.02)
    lengths = _step_lengths(inputs.fallback_problem)
    assert set(lengths.values()) == {192}
