"""Plan residual explain block (#4511): synthetic data only."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from custom_components.alpha_ems_manager.diagnostics import (
    _plan_residual_explain_block,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.insight import plan_residual
from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan

ANCHOR = datetime(2027, 1, 5, 22, 0, tzinfo=UTC)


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
    )
    assert block["unused_above_reserve_kwh_dc"] is None
    assert block["terminal_basis"] is None


def test_unused_never_negative_and_first_night_only() -> None:
    # 28 quarters = 22:00..05:00 night, then day (07:00+) which must be ignored.
    socs = [2.0] * 36 + [0.5] * 4
    out = plan_residual.unused_above_reserve(_view(socs).plan.steps, ANCHOR, 0.25, 2.3)
    assert out["unused_above_reserve_kwh_dc"] == 0.0
    out = plan_residual.unused_above_reserve(_view(socs).plan.steps, ANCHOR, 0.25, 1.0)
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
