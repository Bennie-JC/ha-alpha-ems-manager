"""The dwell_smoothing diagnostics block (#4317). Invented data only."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from types import SimpleNamespace

from custom_components.alpha_ems_manager.diagnostics import _dwell_smoothing_block
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    lp_series_rows,
)

ANCHOR = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
KEYS = {
    "lp_charge_kwh",
    "published_charge_kwh",
    "smoothed_rows",
    "smoothed_charge_kwh",
    "lp_soc_peak_percent",
    "published_soc_peak_percent",
}


class _Limits:
    def soc_for_energy(self, energy_kwh: float) -> float:
        return 100.0 * energy_kwh / 10.0


def _step(i, ch=0.0, soc=5.0):
    imp = ch + 0.1 if ch else 0.0
    return StepPlan(i, imp, 0.0, ch, 0.0, 0.0, 0.0, 0.0, soc, 0.0)


def _view(steps) -> LpPlanView:
    n = len(steps)
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=PlanResult(
            "optimal",
            0.0,
            ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
            tuple(steps),
            5.0,
            0.0,
            0.0,
        ),
        import_price=(0.25,) * n,
        export_price=(0.05,) * n,
        load_kwh=(0.1,) * n,
        pv_kwh=(0.0,) * n,
        soc0_kwh=3.0,
    )


def _smoothed_view() -> LpPlanView:
    return _view(
        [
            _step(0, 1.0, 6.0),
            _step(1, 1.0, 7.0),
            _step(2, 0.0, 7.0),
            _step(3, 1.5, 8.5),
            _step(4, 1.0, 9.5),
        ]
    )


_LIMITS = _Limits()


def _coord(view, limits=_LIMITS):
    return SimpleNamespace(
        config=SimpleNamespace(allow_grid_charging=True),
        battery_plan=SimpleNamespace(state=SimpleNamespace(limits=limits)),
        lp_plan_view=lambda: view,
        data={"a": [1]},
        ems_shadow=SimpleNamespace(last_plan_view=view),
    )


def test_dwell_smoothing_block_has_the_pinned_keys():
    block = _dwell_smoothing_block(_coord(_smoothed_view()))
    assert set(block) == KEYS


def test_dwell_smoothing_counts_the_smoothed_charge_quarter():
    block = _dwell_smoothing_block(_coord(_smoothed_view()))
    assert block["smoothed_rows"] == 1
    assert abs(block["smoothed_charge_kwh"] - 1.5) < 0.001
    assert abs(block["lp_charge_kwh"] - 4.5) < 0.001
    assert abs(block["published_charge_kwh"] - 3.0) < 0.001
    assert block["lp_soc_peak_percent"] == 95.0
    assert block["published_soc_peak_percent"] < 95.0


def test_dwell_smoothing_equal_totals_without_smoothing():
    view = _view([_step(0, 1.0, 6.0), _step(1, 1.0, 7.0), _step(2, 1.0, 8.0)])
    block = _dwell_smoothing_block(_coord(view))
    assert block["smoothed_rows"] == 0
    assert abs(block["lp_charge_kwh"] - block["published_charge_kwh"]) < 0.001
    assert block["smoothed_charge_kwh"] == 0.0


def test_dwell_smoothing_is_none_without_a_plan_view():
    block = _dwell_smoothing_block(_coord(None))
    assert block == dict.fromkeys(KEYS)
    assert _dwell_smoothing_block(SimpleNamespace()) == dict.fromkeys(KEYS)


def test_dwell_smoothing_soc_peaks_are_none_without_limits():
    block = _dwell_smoothing_block(_coord(_smoothed_view(), limits=None))
    assert block["lp_soc_peak_percent"] is None
    assert block["published_soc_peak_percent"] is None
    assert block["smoothed_rows"] == 1


def test_dwell_smoothing_does_not_mutate_plan_or_coordinator():
    view = _smoothed_view()
    coord = _coord(view)
    steps, data, shadow_view = (
        view.plan.steps,
        coord.data,
        coord.ems_shadow.last_plan_view,
    )
    before = (copy.deepcopy(view.plan.steps), copy.deepcopy(coord.data))
    _dwell_smoothing_block(coord)
    assert view.plan.steps is steps and coord.data is data
    assert coord.ems_shadow.last_plan_view is shadow_view
    assert (view.plan.steps, coord.data) == before


def test_dwell_smoothing_soc_peak_matches_lp_series_rows():
    view = _smoothed_view()
    block = _dwell_smoothing_block(_coord(view))
    rows = lp_series_rows(view, _Limits(), True)
    assert block["published_soc_peak_percent"] == max(r["soc_pct"] for r in rows)
    assert not ({"price", "address", "capacity_kwh"} & set(block))


# --- dwell_run_shift wiring (#4577) ------------------------------------------


def _shift_coord(view, on):
    coord = _coord(view)
    coord.config = SimpleNamespace(allow_grid_charging=True, dwell_run_shift=on)
    return coord


def test_dwell_smoothing_default_config_matches_the_option_off():
    """AC-1: no option on the config and the option off give the same block."""
    default = _dwell_smoothing_block(_coord(_smoothed_view()))
    off = _dwell_smoothing_block(_shift_coord(_smoothed_view(), False))
    assert default == off
    assert default["published_charge_kwh"] == 3.0
    assert default["lp_charge_kwh"] == 4.5
    assert default["smoothed_rows"] == 1
    assert default["lp_soc_peak_percent"] == 95.0


def test_dwell_smoothing_with_the_option_publishes_the_lp_charge():
    """AC-3 (rows at diagnostics.py _dwell_smoothing_block pub_rows)."""
    block = _dwell_smoothing_block(_shift_coord(_smoothed_view(), True))
    assert set(block) == KEYS
    assert block["published_charge_kwh"] == block["lp_charge_kwh"] == 4.5
    assert block["smoothed_rows"] == 0
    assert block["smoothed_charge_kwh"] == 0.0


def test_dwell_smoothing_soc_peak_series_follows_the_option():
    """The published SoC peak comes from lp_series_rows with the option."""
    view = _smoothed_view()
    on = _dwell_smoothing_block(_shift_coord(view, True))
    off = _dwell_smoothing_block(_shift_coord(view, False))
    shifted = lp_series_rows(view, _Limits(), True, dwell_run_shift=True)
    assert on["published_soc_peak_percent"] == max(r["soc_pct"] for r in shifted)
    assert on["published_soc_peak_percent"] != off["published_soc_peak_percent"]


def _ceiling_coord(on):
    return SimpleNamespace(
        config=SimpleNamespace(allow_grid_charging=True, dwell_run_shift=on),
        lp_plan_view=lambda: _smoothed_view(),
    )


def test_charge_ceiling_report_follows_the_option():
    """The 1.5 kWh (6 kW) quarter counts only when it is published as charge."""
    from custom_components.alpha_ems_manager.ems_plan_view import (
        charge_ceiling_report,
    )

    view = _smoothed_view()
    off = charge_ceiling_report(view, 6.0)
    on = charge_ceiling_report(view, 6.0, dwell_run_shift=True)
    assert off["quarters_at_ceiling"] == 0
    assert on["quarters_at_ceiling"] == 1


def test_charge_ceiling_block_passes_the_option(monkeypatch):
    from custom_components.alpha_ems_manager import diagnostics

    monkeypatch.setattr(
        diagnostics, "_planner_power_limits", lambda *a, **k: (6.0, 6.0)
    )
    off = diagnostics._charge_ceiling_block(_ceiling_coord(False))
    on = diagnostics._charge_ceiling_block(_ceiling_coord(True))
    assert off["quarters_at_ceiling"] == 0
    assert on["quarters_at_ceiling"] == 1


def test_plan_residual_block_publishes_shifted_rows_and_keeps_raw_rows(monkeypatch):
    """The #4511 block: smoothed rows follow the option, raw rows never do."""
    from custom_components.alpha_ems_manager import diagnostics

    def run(on):
        seen = {}

        def spy(**kw):
            seen.update(kw)
            return {}

        monkeypatch.setattr(diagnostics, "build_plan_residual", spy)
        monkeypatch.setattr(diagnostics, "hurdle_report", lambda *a, **k: None)
        coord = SimpleNamespace(
            display_plan_view=lambda: _smoothed_view(),
            config=SimpleNamespace(allow_grid_charging=True, dwell_run_shift=on),
        )
        diagnostics._plan_residual_explain_block(coord)
        return (
            sum(r.battery_kwh for r in seen["raw_rows"] if r.action == "charge"),
            sum(
                r.battery_kwh
                for r in seen["smoothed_rows"]
                if r.action == "charge" and r.not_executable is None
            ),
        )

    assert run(False) == (4.5, 3.0)
    assert run(True) == (4.5, 4.5)
