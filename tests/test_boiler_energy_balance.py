"""Boiler plan energy against the measured total (issue #4420), synthetic only."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
)
from custom_components.alpha_ems_manager.diagnostics import _boiler_plan_report
from custom_components.alpha_ems_manager.ems.assets import BoilerBufferLoad
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
    LegionellaTracker,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from tests.test_ems_load_wiring import _day
from tests.test_ems_shadow_runner import NOW

N = 96
TANK = "sensor.tank"
OPTIONS = {
    CONF_BOILER_PLANNING_ENABLED: True,
    CONF_BOILER_TEMPERATURE_ENTITY: TANK,
    CONF_BOILER_POWER_MAX_KW: 2.0,
    CONF_BOILER_VOLUME_L: 200,
}


def _days(count: int, kwh_day: float):
    out = []
    for offset in range(1, count + 1):
        day = _day(offset)
        day.role_kwh = {"boiler": [kwh_day / 96] * 96}
        out.append(day)
    return out


def _coord(days, last_cycle=NOW - timedelta(days=1), start="46.0"):
    tracker = LegionellaTracker()
    tracker.last_cycle = last_cycle
    return SimpleNamespace(
        hass=SimpleNamespace(
            states=SimpleNamespace(
                get=lambda eid: (
                    SimpleNamespace(state=start, attributes={}) if eid == TANK else None
                )
            )
        ),
        config=SimpleNamespace(boiler_kwh_day_override=None),
        ems_learned=LearnedState(extra={}),
        legionella_tracker=tracker,
        entry=SimpleNamespace(data={}, options=OPTIONS),
        store=SimpleNamespace(learned_days=lambda before=None: days),
    )


def _load_for(inp):
    return BoilerBufferLoad(
        steps=N,
        step_hours=0.25,
        power_max_kw=inp.power_max_kw,
        volume_l=inp.volume_l,
        t_min_c=inp.t_min_c,
        t_max_c=inp.t_max_c,
        start_temp_c=inp.start_temp_c,
        loss_per_step=inp.loss_per_step,
        t_amb_c=inp.t_amb_c,
        draw_kwh_th=inp.draw_kwh_th,
        legionella_min_c=inp.legionella_min_c,
        legionella_by_step=inp.legionella_by_step,
        power_max_kw_by_step=inp.power_max_kw_by_step,
        heat_kwh_el_per_k=inp.heat_kwh_el_per_k,
        element_steps=inp.element_steps,
        name="boiler_buffer",
    )


def _plan(inp):
    load = _load_for(inp)
    bat = BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        wear_eur_per_dc_kwh=0.02,
    )
    raw = build_and_solve(
        Problem(
            steps=N,
            step_h=0.25,
            import_price=[0.1] * N,
            export_price=[0.05] * N,
            load_kwh=[0.2] * N,
            pv_kwh=[0.0] * N,
            battery=bat,
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=2.0,
            loads=[load],
        )
    )
    assert raw.status.lower() == "optimal"
    return [float(v) for v in raw.load_values["boiler_buffer"][:N]]


def _planned(coord, now=NOW):
    """Build, solve the LP alone and read the plan back through the runner."""
    state, inp = r._boiler_build(coord, OPTIONS, N, now)
    assert state == r.BOILER_STATE_ACTIVE
    kw = _plan(inp)
    runner = r.ShadowRunner()
    runner._note_boiler_plan(
        now,
        SimpleNamespace(problem=SimpleNamespace(step_h=0.25)),
        SimpleNamespace(status="ok", plan=SimpleNamespace(loads={"boiler_buffer": kw})),
        coord,
    )
    coord.ems_shadow = runner
    return runner, inp, kw


def _within(planned, measured):
    return abs(planned - measured) <= 0.2 * measured


@pytest.fixture(autouse=True)
def _tracker(monkeypatch):
    monkeypatch.setattr(r, "_legionella_tracker", LegionellaTracker())


def test_ac1_normal_day_planned_kwh_matches_the_measured_week():
    coord = _coord(_days(5, 2.0))
    runner, inp, _ = _planned(coord)
    planned = runner.last_boiler_plan_summary()["planned_kwh"]
    assert _within(planned, 2.0), planned
    # The old constant planned about half of it: a flat 4 kWh_th/day.
    assert sum(inp.draw_kwh_th) != pytest.approx(r.BOILER_DAILY_DRAW_KWH_TH)


def test_median_resists_one_outlier_day_and_works_below_seven_days():
    days = [*_days(3, 2.0), _days(1, 9.0)[0]]
    days[-1].day = days[0].day - timedelta(days=5)
    coord = _coord(days)
    _, basis, used = r._boiler_draw_estimate(coord, 45.0, 60.0, 200, NOW)
    assert (basis, used) == ("median", 4)
    plain = r._boiler_draw_estimate(_coord(_days(3, 2.0)), 45.0, 60.0, 200, NOW)[0]
    assert r._boiler_draw_estimate(coord, 45.0, 60.0, 200, NOW)[0] == plain


def test_no_complete_day_keeps_the_constant():
    draw, basis, used = r._boiler_draw_estimate(_coord([]), 45.0, 60.0, 200, NOW)
    assert (draw, basis, used) == (r.BOILER_DAILY_DRAW_KWH_TH, "default", 0)


def test_thin_day_is_skipped_and_a_tiny_median_is_floored():
    thin = _days(1, 2.0)
    thin[0].role_kwh = {"boiler": [0.1] * 40 + [None] * 56}
    assert r._boiler_draw_estimate(_coord(thin), 45.0, 60.0, 200, NOW)[1] == "default"
    quiet = _coord(_days(2, 0.01))
    draw = r._boiler_draw_estimate(quiet, 45.0, 60.0, 200, NOW)[0]
    assert draw == r.BOILER_DRAW_TH_FLOOR_KWH


def test_step1_legionella_extra_was_counted_twice():
    """Result of the proof: the extra on top of the LP heat-up is a double count.

    The tank heat-up to 60 C is already in the LP (hard target). Adding the
    1.6 kWh extra to the draw as well made the plan ask for that heat twice.
    The test rebuilds the old inputs (extra in the draw, element on the whole
    due day) and shows the plan grows by the extra.
    """
    last = NOW - timedelta(days=7) + timedelta(hours=8)
    coord = _coord(_days(5, 2.0), last_cycle=last)
    _, inp = r._boiler_build(coord, OPTIONS, N, NOW)
    once = sum(_plan(inp)) * 0.25
    due = r._legionella_due_steps(last, NOW, N)
    old = tuple(
        d + (r.BOILER_LEGIONELLA_EXTRA_KWH / len(due) if i in due else 0.0)
        for i, d in enumerate(inp.draw_kwh_th)
    )
    twice = (
        sum(_plan(replace(inp, draw_kwh_th=old, element_steps=frozenset(due)))) * 0.25
    )
    assert twice - once >= r.BOILER_LEGIONELLA_EXTRA_KWH - 0.1
    assert sum(inp.draw_kwh_th) == pytest.approx(
        r._boiler_daily_draw_th(coord, 45.0, 60.0, 200, NOW)
    )


def test_ac2_legionella_day_planned_kwh_matches_the_physical_total():
    last = NOW - timedelta(days=7) + timedelta(hours=8)
    coord = _coord(_days(5, 2.0), last_cycle=last)
    runner, inp, _ = _planned(coord)
    cap = 200 * 4.186 / 3600.0
    # Measured total of the synthetic day: the normal 2.0 kWh plus the heat-up
    # from the tank temperature to 60 C on the element (efficiency 1.0).
    measured = 2.0 + (60.0 - 46.0) * cap
    planned = runner.last_boiler_plan_summary()["planned_kwh"]
    assert _within(planned, measured), (planned, measured)
    assert inp.legionella_by_step is not None
    assert inp.element_steps
    assert max(inp.element_steps) < inp.legionella_by_step


def test_legionella_guarantee_and_limits_unchanged():
    last = NOW - timedelta(days=7) + timedelta(hours=8)
    coord = _coord(_days(5, 2.0), last_cycle=last)
    _, inp, _ = _planned(coord)
    assert inp.legionella_min_c == 60.0
    assert inp.t_max_c <= 60.0
    assert inp.t_min_c == 45.0
    assert inp.legionella_by_step is not None


def test_ac3_decomposition_sums_to_planned_and_names_every_component():
    last = NOW - timedelta(days=7) + timedelta(hours=8)
    coord = _coord(_days(5, 2.0), last_cycle=last)
    runner, _, _ = _planned(coord)
    parts = runner.last_boiler_plan_summary()["energy_decomposition"]
    total = (
        parts["draw_kwh_el"]
        + parts["losses_kwh_el"]
        + parts["heat_up_kwh_el"]
        + parts["legionella_extra_kwh_el"]
    )
    assert total == pytest.approx(parts["planned_kwh"], abs=0.01)
    assert parts["planned_kwh"] == pytest.approx(
        runner.last_boiler_plan_summary()["planned_kwh"], abs=0.01
    )
    assert parts["legionella_extra_kwh_el"] > 0
    assert parts["legionella_efficiency"] == 1.0
    assert parts["draw_basis"]["basis"] == "median"
    assert parts["draw_basis"]["confident"] is False  # 5 days, below 7
    # Normal day: no legionella component.
    plain, _, _ = _planned(_coord(_days(8, 2.0)))
    normal = plain.last_boiler_plan_summary()["energy_decomposition"]
    assert normal["legionella_extra_kwh_el"] == 0
    assert normal["draw_basis"]["confident"] is True


def test_ac3_report_carries_next_24h_and_last_settled_day():
    coord = _coord(_days(8, 2.0))
    runner, _, _ = _planned(coord)
    day = NOW.date().isoformat()
    store = SimpleNamespace(
        days=lambda: [day],
        get_row=lambda iso: {
            "boiler_settlement": {
                "planned_kwh": 1.9,
                "measured_kwh": 2.0,
                "coverage": 1.0,
            }
        },
    )
    coord.finance_day_store = store
    block = _boiler_plan_report(coord)["energy_decomposition"]
    assert set(block) == {"next_24h", "last_settled_day"}
    assert block["next_24h"]["planned_kwh"] == pytest.approx(
        runner.last_boiler_plan_summary()["planned_kwh"], abs=0.01
    )
    settled = block["last_settled_day"]
    assert settled["day"] == day
    assert settled["components"]["planned_kwh"] == block["next_24h"]["planned_kwh"]
    assert settled["measured_kwh"] == 2.0
    store.days = lambda: ["2020-01-01"]
    other = _boiler_plan_report(coord)["energy_decomposition"]["last_settled_day"]
    assert other["components"] is None


def _battery_rows(coord, options):
    """Battery rows of the real joint solve on a synthetic cheap-night fixture."""
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan
    from tests.test_ems_bridge_boiler import _loads, _snap

    prices = tuple(0.10 if (i % 96) < 24 else 0.30 for i in range(192))
    inputs = r.boiler_from_options(coord, options, 192, NOW)
    problem = _loads(_snap(boiler=inputs, import_prices=prices))
    plan = solve_plan(problem)
    rows = [(s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh) for s in plan.steps]
    return inputs, problem, rows


def test_default_off_battery_rows_and_reserve_are_identical_with_or_without_history():
    """D-0479: boiler planning is off by default, so the change cannot reach the plan.

    The measured boiler days are the only new input of this change. With the
    option off (its default) the boiler adds no load, so the joint Problem
    (battery bounds and reserve included) and the battery rows are the same
    with and without that history.
    """
    from custom_components.alpha_ems_manager.const import (
        DEFAULT_BOILER_PLANNING_ENABLED,
    )

    assert DEFAULT_BOILER_PLANNING_ENABLED is False
    off = {**OPTIONS, CONF_BOILER_PLANNING_ENABLED: DEFAULT_BOILER_PLANNING_ENABLED}
    in_a, prob_a, rows_a = _battery_rows(_coord(_days(8, 2.0)), off)
    in_b, prob_b, rows_b = _battery_rows(_coord([]), off)
    assert in_a is None and in_b is None
    assert prob_a == prob_b
    assert rows_a == rows_b
    assert any(c > 0 for c, _, _ in rows_a)  # the night fixture does charge


def test_planning_on_the_boiler_is_part_of_the_joint_plan():
    """With the option on, the boiler load shapes the battery rows (by design)."""
    on_a = _battery_rows(_coord(_days(8, 2.0)), OPTIONS)
    on_b = _battery_rows(_coord([]), OPTIONS)
    assert on_a[0] is not None and on_b[0] is not None
    assert on_a[2] != on_b[2]


# --- Option boiler_draw_lp_consistent (issue #5298) ------------------------

RATE = 0.1714


def _learned(coord, rate=RATE, flag=None):
    if rate is not None:
        coord.ems_learned.extra[r.BOILER_THERMAL_KEY] = {"heat_kwh_el_per_k": rate}
    if flag is not None:
        coord.config.boiler_draw_lp_consistent = flag
    return coord


def _factor(volume=200, rate=RATE):
    return volume * r.WATER_KWH_PER_L_K / rate


def test_lp_consistent_round_trip_matches_the_measured_electric_median():
    coord = _learned(_coord(_days(5, 2.0)))
    detail = r._boiler_draw_detail(coord, 45.0, 60.0, 200, NOW)
    assert detail.conversion == "lp_consistent"
    assert detail.factor == pytest.approx(_factor())
    assert detail.kwh_el == pytest.approx(2.0)
    # What the LP spends on draw plus standing loss equals the measured value.
    assert (detail.draw_th + detail.loss_th_day) / detail.factor == pytest.approx(2.0)
    runner, inp, _ = _planned(coord)
    block = runner.last_boiler_plan_summary()["energy_decomposition"]["draw_basis"]
    assert block["conversion"] == "lp_consistent"
    assert block["learned_draw_kwh_el"] == pytest.approx(2.0)
    assert abs(block["planned_draw_kwh_el"] - 2.0) <= 0.05 * 2.0
    assert block["daily_draw_kwh_th"] == pytest.approx(
        sum(inp.draw_kwh_th[:96]), abs=1e-3
    )


def test_option_off_restores_the_reference_cop_conversion():
    plain = r._boiler_draw_estimate(_coord(_days(5, 2.0)), 45.0, 60.0, 200, NOW)
    off = _learned(_coord(_days(5, 2.0)), flag=False)
    assert r._boiler_draw_estimate(off, 45.0, 60.0, 200, NOW) == plain
    assert r._boiler_draw_detail(off, 45.0, 60.0, 200, NOW).conversion == (
        "reference_cop"
    )
    on = _learned(_coord(_days(5, 2.0)), flag=True)
    assert r._boiler_draw_estimate(on, 45.0, 60.0, 200, NOW)[0] < plain[0]


def test_mock_coordinator_without_the_attribute_takes_the_default_on():
    coord = _learned(_coord(_days(5, 2.0)))
    assert not hasattr(coord.config, "boiler_draw_lp_consistent")
    assert r._boiler_draw_detail(coord, 45.0, 60.0, 200, NOW).conversion == (
        "lp_consistent"
    )


@pytest.mark.parametrize("flag", [True, False])
def test_without_a_learned_rate_the_option_changes_nothing(flag):
    base = r._boiler_draw_estimate(_coord(_days(5, 2.0)), 45.0, 60.0, 200, NOW)
    coord = _coord(_days(5, 2.0))
    coord.config.boiler_draw_lp_consistent = flag
    assert r._boiler_draw_estimate(coord, 45.0, 60.0, 200, NOW) == base
    detail = r._boiler_draw_detail(coord, 45.0, 60.0, 200, NOW)
    assert detail.conversion == "reference_cop"
    quiet = _coord(_days(2, 0.01))
    quiet.config.boiler_draw_lp_consistent = flag
    assert r._boiler_draw_estimate(quiet, 45.0, 60.0, 200, NOW)[0] == (
        r.BOILER_DRAW_TH_FLOOR_KWH
    )
    huge = _coord(_days(2, 500.0))
    huge.config.boiler_draw_lp_consistent = flag
    assert r._boiler_draw_estimate(huge, 45.0, 60.0, 200, NOW)[0] == (
        r.BOILER_DRAW_TH_CAP_KWH
    )


def test_default_source_carries_no_learned_electric_draw():
    coord = _learned(_coord([]))
    detail = r._boiler_draw_detail(coord, 45.0, 60.0, 200, NOW)
    assert (detail.source, detail.kwh_el) == ("default", None)
    assert detail.draw_th == r.BOILER_DAILY_DRAW_KWH_TH


def test_override_source_uses_the_lp_factor_too():
    coord = _learned(_coord([]))
    coord.config.boiler_kwh_day_override = 2.5
    detail = r._boiler_draw_detail(coord, 45.0, 60.0, 200, NOW)
    assert detail.source == r.SOURCE_OVERRIDE
    assert (detail.draw_th + detail.loss_th_day) / detail.factor == pytest.approx(2.5)
