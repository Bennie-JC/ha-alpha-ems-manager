"""Plan residual explain block (#4511): synthetic data only."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.diagnostics import (
    _plan_residual_explain_block,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.insight import plan_residual
from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan

# 21:00 UTC = 22:00 CET, the local start of the night window.
ANCHOR = datetime(2027, 1, 5, 21, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _amsterdam_zone():
    from homeassistant.util import dt as dt_util

    previous = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Amsterdam"))
    yield
    dt_util.set_default_time_zone(previous)


def _step(i: int, soc: float, charge: float = 0.0, discharge: float = 0.0) -> StepPlan:
    return StepPlan(
        step=i,
        import_kwh=charge,
        export_kwh=0.0,
        charge_ac_kwh=charge,
        discharge_ac_kwh=discharge,
        pv_used_kwh=0.0,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=soc,
        stored_energy_value_eur_kwh=0.0,
    )


def _view(socs: list[float]):
    steps = tuple(_step(i, s) for i, s in enumerate(socs))
    plan = SimpleNamespace(steps=steps, simultaneous_steps=())
    return SimpleNamespace(anchor=ANCHOR, step_h=0.25, plan=plan)


def _row(kwh: float):
    return SimpleNamespace(battery_kwh=kwh)


HURDLE = {
    "effective_hurdle_eur_per_kwh": 0.05,
    "binding_margin": "wear",
    "inputs": {"hold_threshold_eur_per_kwh": 0.02},
}


def test_known_unused_energy_and_hurdle() -> None:
    view = _view([6.0, 5.5, 5.2, 5.4])
    block = plan_residual.build(
        view=view,
        raw_rows=[_row(1.0), _row(0.0)],
        smoothed_rows=[_row(0.0), _row(0.0)],
        reserve_kwh=2.3,
        hurdle=HURDLE,
        terminal_basis="mean_price",
        as_local=dt_util.as_local,
    )
    assert block["effective_hurdle_eur_per_kwh"] == 0.05
    assert block["binding_margin"] == "wear"
    assert block["hold_threshold_eur_per_kwh"] == 0.02
    assert block["terminal_basis"] == "mean_price"
    assert block["series_battery_kw_basis"] == "post_smoothing"
    assert block["night_min_soc_kwh"] == 5.2
    assert block["unused_above_reserve_kwh_dc"] == 2.9
    assert block["smoothing_delta"] == {
        "abs_kwh": 1.0,
        "abs_kw_sum": 4.0,
        "changed_quarters": 1,
    }


def test_missing_inputs_give_null_fields() -> None:
    block = plan_residual.build(
        view=None,
        raw_rows=[],
        smoothed_rows=[],
        reserve_kwh=None,
        hurdle=None,
        terminal_basis=None,
        as_local=dt_util.as_local,
    )
    assert block["effective_hurdle_eur_per_kwh"] is None
    assert block["hold_threshold_eur_per_kwh"] is None
    assert block["terminal_basis"] is None
    assert block["unused_above_reserve_kwh_dc"] is None
    assert block["smoothing_delta"]["abs_kwh"] is None
    # a plan without a reserve still reports no unused energy, not an error
    block = plan_residual.build(
        view=_view([5.0]),
        raw_rows=[_row(0.0)],
        smoothed_rows=[_row(0.0)],
        reserve_kwh=None,
        hurdle={},
        terminal_basis=3,
        as_local=dt_util.as_local,
    )
    assert block["unused_above_reserve_kwh_dc"] is None
    assert block["terminal_basis"] is None


def test_unused_never_negative_and_first_night_only() -> None:
    # 28 quarters = 22:00..05:00 night, then day (07:00+) which must be ignored.
    socs = [2.0] * 36 + [0.5] * 4
    out = plan_residual.unused_above_reserve(
        _view(socs).plan.steps, ANCHOR, 0.25, 2.3, dt_util.as_local
    )
    assert out["unused_above_reserve_kwh_dc"] == 0.0
    out = plan_residual.unused_above_reserve(
        _view(socs).plan.steps, ANCHOR, 0.25, 1.0, dt_util.as_local
    )
    assert out["night_min_soc_kwh"] == 2.0


def test_block_is_null_not_error_on_broken_coordinator() -> None:
    def boom() -> None:
        raise RuntimeError("no plan")

    block = _plan_residual_explain_block(SimpleNamespace(display_plan_view=boom))
    assert block["unused_above_reserve_kwh_dc"] is None
    assert block["effective_hurdle_eur_per_kwh"] is None


def test_block_does_not_change_the_plan_rows() -> None:
    """The block reads the plan; the rows the planner publishes stay identical."""
    view = _view([6.0, 5.5, 5.2, 5.4])
    before = plan_to_quarter_rows(view.plan, ANCHOR, True)
    coordinator = SimpleNamespace(
        display_plan_view=lambda: view,
        config=SimpleNamespace(allow_grid_charging=True),
        insight=SimpleNamespace(plan_terminal_basis="mean_price"),
    )
    block = _plan_residual_explain_block(coordinator)
    assert block["terminal_basis"] == "mean_price"
    assert plan_to_quarter_rows(view.plan, ANCHOR, True) == before


def _local_zone(name: str):
    from homeassistant.util import dt as dt_util

    previous = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(dt_util.get_time_zone(name))
    return previous


def _restore_zone(previous) -> None:
    from homeassistant.util import dt as dt_util

    dt_util.set_default_time_zone(previous)


def _zone_case(anchor: datetime, night_end_utc: datetime) -> float | None:
    """Plan whose only low SoC sits in the first local quarter-hour of the night."""
    from datetime import timedelta

    # Local night start is 22:00; the lowest night SoC (3.0) is its first step.
    start = anchor + timedelta(hours=1)
    socs = []
    for i in range(64):
        t = anchor + timedelta(minutes=15 * i)
        if t == start:
            socs.append(3.0)
        elif t >= night_end_utc:
            socs.append(1.0)  # daytime, must not count
        else:
            socs.append(5.0)
    previous = _local_zone("Europe/Amsterdam")
    try:
        out = plan_residual.unused_above_reserve(
            _view(socs).plan.steps, anchor, 0.25, 2.0, dt_util.as_local
        )
    finally:
        _restore_zone(previous)
    return out["unused_above_reserve_kwh_dc"]


def test_night_window_is_local_time_in_winter() -> None:
    # 20:00 UTC = 21:00 CET: local night 22:00-07:00 = 21:00-06:00 UTC.
    anchor = datetime(2027, 1, 5, 20, 0, tzinfo=UTC)
    assert _zone_case(anchor, datetime(2027, 1, 6, 6, 0, tzinfo=UTC)) == 1.0


def test_night_window_follows_dst_change() -> None:
    # 2027-03-28 is the spring change: the morning end is 05:00 UTC (07:00 CEST).
    anchor = datetime(2027, 3, 27, 20, 0, tzinfo=UTC)
    assert _zone_case(anchor, datetime(2027, 3, 28, 5, 0, tzinfo=UTC)) == 1.0


def test_planner_output_identical_with_and_without_the_block() -> None:
    """Golden: a real LP solve is equal before and after the block runs on it."""
    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )
    from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
    from custom_components.alpha_ems_manager.ems.optimizer import Problem
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    n = 96
    problem = Problem(
        steps=n,
        step_h=0.25,
        import_price=tuple(0.10 if i < 24 else 0.30 for i in range(n)),
        export_price=(0.05,) * n,
        load_kwh=(0.2,) * n,
        pv_kwh=(0.0,) * n,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.1,
            max_soc_frac=1.0,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
            wear_eur_per_dc_kwh=0.02,
        ),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=5.0,
    )
    baseline = solve_plan(problem)
    view = SimpleNamespace(anchor=ANCHOR, step_h=0.25, plan=baseline)
    coordinator = SimpleNamespace(
        display_plan_view=lambda: view,
        config=SimpleNamespace(allow_grid_charging=True),
        insight=SimpleNamespace(plan_terminal_basis="mean_price"),
        battery_plan=SimpleNamespace(
            state=SimpleNamespace(
                limits=SimpleNamespace(energy_for_soc=lambda pct: pct / 10.0)
            ),
            reserve=SimpleNamespace(write_floor_percent=10.0),
        ),
    )
    block = _plan_residual_explain_block(coordinator)
    assert block["night_min_soc_kwh"] is not None
    assert block["unused_above_reserve_kwh_dc"] is not None
    assert view.plan == baseline
    assert solve_plan(problem) == baseline
