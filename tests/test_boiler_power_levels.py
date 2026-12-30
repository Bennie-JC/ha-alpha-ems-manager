"""Learned boiler heat-pump level bounds normal heating steps (synthetic data)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    BOILER_POWER_LEVELS_KEY,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_TEMPERATURE_ENTITY,
)
from custom_components.alpha_ems_manager.ems.assets import boiler_legionella as bl
from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
    BoilerBufferLoad,
)
from custom_components.alpha_ems_manager.ems.forecast import boiler_power_levels as m
from custom_components.alpha_ems_manager.ems.forecast.boiler_power_levels import (
    element_peak_kw,
    learn_boiler_power_levels,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve
from custom_components.alpha_ems_manager.ems_runtime.load_models import (
    teach_boiler_power_levels,
)
from custom_components.alpha_ems_manager.storage import DayRecord
from tests.test_ems_bridge_boiler import _boiler, _loads, _snap

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
HP = 0.55 * 0.25  # kWh per heat-pump quarter
EL = 2.4 * 0.25
OPTS = {
    CONF_BOILER_PLANNING_ENABLED: True,
    CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank",
    CONF_BOILER_POWER_MAX_KW: 4.0,
}


def _coord(levels=None, last_cycle=None, tracker=None):
    extra = {} if levels is None else {BOILER_POWER_LEVELS_KEY: levels}
    states = {"sensor.tank": SimpleNamespace(state="50.0", attributes={})}
    return SimpleNamespace(
        hass=SimpleNamespace(states=SimpleNamespace(get=states.get)),
        ems_learned=LearnedState(extra=extra),
        legionella_tracker=tracker,
    )


# --- learner (AC-2) ----------------------------------------------------------


def test_learner_levels_on_synthetic_day() -> None:
    q = [0.0] * 20 + [HP] * 30 + [EL] * 4 + [None] * 5
    lv = learn_boiler_power_levels(q)
    assert lv.heat_pump_kw == pytest.approx(0.55)
    assert lv.element_kw == pytest.approx(2.4)
    assert (lv.heat_pump_quarters, lv.element_quarters) == (30, 4)


def test_learner_standby_threshold_edge() -> None:
    at = m.STANDBY_KW * m.QUARTER_H
    lv = learn_boiler_power_levels([at] * 20)
    assert lv.heat_pump_kw is None and lv.heat_pump_quarters == 0
    above = learn_boiler_power_levels([at * 1.01] * 20)
    assert above.heat_pump_quarters == 20


def test_learner_split_threshold_edge() -> None:
    at = m.SPLIT_KW * m.QUARTER_H
    assert learn_boiler_power_levels([at] * 20).heat_pump_quarters == 20
    assert learn_boiler_power_levels([at * 1.01] * 20).element_quarters == 20


def test_learner_minimum_count_edges() -> None:
    n = m.MIN_HEAT_PUMP_QUARTERS
    assert learn_boiler_power_levels([HP] * (n - 1)).heat_pump_kw is None
    assert learn_boiler_power_levels([HP] * n).heat_pump_kw == pytest.approx(0.55)
    k = m.MIN_ELEMENT_QUARTERS
    assert learn_boiler_power_levels([EL] * (k - 1)).element_kw is None
    assert learn_boiler_power_levels([EL] * k).element_kw == pytest.approx(2.4)


def test_learner_ignores_partial_and_invalid_quarters() -> None:
    lv = learn_boiler_power_levels([None, float("nan"), -1.0] + [HP] * 8)
    assert lv.heat_pump_quarters == 8
    assert learn_boiler_power_levels([]).heat_pump_kw is None


def test_learner_median_is_robust_to_outliers() -> None:
    lv = learn_boiler_power_levels([HP] * 9 + [1.1 * 0.25])
    assert lv.heat_pump_kw == pytest.approx(0.55)


# --- teach + restart (AC-2 legionella exclusion, AC-5) ----------------------


def _record(series):
    rec = DayRecord(day=date(2027, 1, 4), tz_key="UTC", interval_count=96)
    rec.role_kwh["boiler"] = series
    return rec


def test_teach_excludes_legionella_window_quarters() -> None:
    series = [HP] * 40 + [EL] * 8 + [0.0] * 48
    tracker = SimpleNamespace(
        windows=[
            {
                "start": datetime(2027, 1, 4, 10, 0, tzinfo=UTC).isoformat(),
                "end": datetime(2027, 1, 4, 12, 0, tzinfo=UTC).isoformat(),
            }
        ]
    )
    coord = _coord(tracker=tracker)
    teach_boiler_power_levels(coord, [_record(series)], UTC)
    got = coord.ems_learned.extra[BOILER_POWER_LEVELS_KEY]
    assert got["element_quarters"] == 0 and got["element_kw"] is None
    assert got["heat_pump_kw"] == pytest.approx(0.55)
    plain = _coord()
    teach_boiler_power_levels(plain, [_record(series)], UTC)
    assert plain.ems_learned.extra[BOILER_POWER_LEVELS_KEY]["element_quarters"] == 8


def test_teach_peak_comes_from_legionella_window_quarters() -> None:
    series = [HP] * 40 + [EL, 2.9 * 0.25, EL] + [0.0] * 53
    tracker = SimpleNamespace(
        windows=[
            {
                "start": datetime(2027, 1, 4, 10, 0, tzinfo=UTC).isoformat(),
                "end": datetime(2027, 1, 4, 11, 0, tzinfo=UTC).isoformat(),
            }
        ]
    )
    coord = _coord(tracker=tracker)
    teach_boiler_power_levels(coord, [_record(series)], UTC)
    got = coord.ems_learned.extra[BOILER_POWER_LEVELS_KEY]
    assert got["element_peak_kw"] == pytest.approx(2.9)
    assert got["element_kw"] is None and got["element_quarters"] == 0
    assert got["heat_pump_kw"] == pytest.approx(0.55)
    assert got["heat_pump_quarters"] == 40


def test_teach_peak_none_without_element_quarters() -> None:
    coord = _coord()
    teach_boiler_power_levels(coord, [_record([HP] * 40 + [0.0] * 56)], UTC)
    assert coord.ems_learned.extra[BOILER_POWER_LEVELS_KEY]["element_peak_kw"] is None


def test_element_peak_is_max_with_minimum_count_three() -> None:
    assert element_peak_kw([EL] * 2) is None
    assert element_peak_kw([EL] * 3) == pytest.approx(2.4)
    assert element_peak_kw([EL, EL, 3.0 * 0.25, HP, None]) == pytest.approx(3.0)
    assert element_peak_kw([HP] * 9 + [1.2 * 0.25]) is None
    assert element_peak_kw([]) is None


def test_teach_without_boiler_series_writes_nothing() -> None:
    coord = _coord()
    teach_boiler_power_levels(
        coord, [DayRecord(day=date(2027, 1, 4), tz_key="UTC")], UTC
    )
    assert BOILER_POWER_LEVELS_KEY not in coord.ems_learned.extra


def test_levels_survive_a_restart_and_old_state_loads() -> None:
    coord = _coord()
    teach_boiler_power_levels(coord, [_record([HP] * 96)], UTC)
    again = LearnedState.from_dict(coord.ems_learned.to_dict())
    assert (
        again.extra[BOILER_POWER_LEVELS_KEY]
        == coord.ems_learned.extra[BOILER_POWER_LEVELS_KEY]
    )
    old = LearnedState.from_dict(LearnedState().to_dict())
    assert BOILER_POWER_LEVELS_KEY not in old.extra


# --- model and bridge (AC-1) -------------------------------------------------


def test_default_has_no_per_step_bound_and_identical_bounds() -> None:
    assert _boiler().power_max_kw_by_step is None
    load = _loads(_snap(boiler=_boiler())).loads[0]
    assert load.power_max_kw_by_step is None
    assert load.bounds(5)[:5] == [(0.0, 2.0)] * 5


def test_without_learned_level_inputs_are_unchanged() -> None:
    for coord in (_coord(), _coord({"heat_pump_kw": None, "element_kw": 2.4})):
        inp = r.boiler_from_options(coord, OPTS, now=T0)
        assert inp is not None and inp.power_max_kw_by_step is None
        base = dataclasses.replace(inp, power_max_kw_by_step=None)
        assert b._boiler_load(inp, 192) == b._boiler_load(base, 192)


def test_per_step_bound_validated() -> None:
    with pytest.raises(ValueError, match="power_max_kw_by_step"):
        dataclasses.replace(
            _loads(_snap(boiler=_boiler())).loads[0], power_max_kw_by_step=(1.0,)
        )


# --- feasibility property (AC-3, AC-4) ---------------------------------------


@pytest.mark.parametrize("learned", [0.55, 1.0, 4.0, 6.0])
@pytest.mark.parametrize("price", [0.05, 0.3])
@pytest.mark.parametrize("due", [False, True])
def test_no_normal_step_exceeds_learned_level(learned, price, due) -> None:
    tracker = bl.LegionellaTracker()
    if due:
        tracker.last_cycle = T0 - timedelta(days=6)
    coord = _coord({"heat_pump_kw": learned}, tracker=tracker)
    inp = r.boiler_from_options(coord, OPTS, now=T0)
    assert inp is not None and inp.power_max_kw == 4.0
    limit = min(4.0, learned)
    by = inp.power_max_kw_by_step
    assert by is not None and len(by) == 192
    due_steps = set(r._legionella_due_steps(tracker.last_cycle, T0, 192))
    if inp.legionella_by_step is not None:
        due_steps |= set(range(inp.legionella_by_step))
    for i, v in enumerate(by):
        assert v == (4.0 if i in due_steps else limit)
    problem = _loads(
        _snap(
            boiler=inp,
            import_prices=(price,) * 192,
        )
    )
    raw = build_and_solve(problem)
    assert raw.status == "Optimal"
    load = problem.loads[0]
    x = raw.load_values[load.name]
    for t, kwh in enumerate(load.contribution_kwh(x)):
        cap = 4.0 if t in due_steps else limit
        assert kwh <= cap * 0.25 + 1e-6
        assert kwh <= 4.0 * 0.25 + 1e-6


def test_legionella_unchanged_with_and_without_level() -> None:
    tracker = bl.LegionellaTracker()
    tracker.last_cycle = T0 - timedelta(days=6)
    without = r.boiler_from_options(_coord(tracker=tracker), OPTS, now=T0)
    with_lv = r.boiler_from_options(
        _coord({"heat_pump_kw": 0.55}, tracker=tracker), OPTS, now=T0
    )
    assert without is not None and with_lv is not None
    for f in ("legionella_by_step", "draw_kwh_th", "power_max_kw", "start_temp_c"):
        assert getattr(without, f) == getattr(with_lv, f)
    a = b._boiler_load(without, 192)
    c = b._boiler_load(with_lv, 192)
    assert a is not None and c is not None
    assert a.is_reachable() == c.is_reachable()


def test_reachability_uses_configured_maximum(monkeypatch) -> None:
    seen = []
    real = bl.earliest_reachable_step

    def spy(**kw):
        seen.append(kw["power_max_kw"])
        return real(**kw)

    monkeypatch.setattr(r, "earliest_reachable_step", spy)
    r.boiler_from_options(_coord({"heat_pump_kw": 0.55}), OPTS, now=T0)
    assert seen == [4.0]


def test_model_is_reachable_uses_scalar_not_per_step_bound() -> None:
    base = _loads(_snap(boiler=_boiler(legionella_by_step=None))).loads[0]
    low = dataclasses.replace(base, power_max_kw_by_step=(0.1,) * base.steps)
    assert isinstance(low, BoilerBufferLoad)
    k = dataclasses.replace(base, legionella_by_step=10)
    k_low = dataclasses.replace(k, power_max_kw_by_step=(0.1,) * k.steps)
    assert k.is_reachable() == k_low.is_reachable()


# --- measured maximum (issue 3855) -------------------------------------------


def _lv(peak, hp=0.55):
    return {"heat_pump_kw": hp, "element_kw": 2.4, "element_peak_kw": peak}


def _due_tracker():
    tracker = bl.LegionellaTracker()
    tracker.last_cycle = T0 - timedelta(days=6)
    return tracker


def test_measured_peak_below_setting_is_used_on_due_steps() -> None:
    tracker = _due_tracker()
    inp = r.boiler_from_options(_coord(_lv(2.4), tracker=tracker), OPTS, now=T0)
    assert inp is not None and inp.power_max_kw == 2.4
    due = r._legionella_due_steps(tracker.last_cycle, T0, 192)
    assert due and all(inp.power_max_kw_by_step[i] == 2.4 for i in due)


def test_measured_peak_above_setting_uses_setting() -> None:
    tracker = _due_tracker()
    inp = r.boiler_from_options(_coord(_lv(6.0), tracker=tracker), OPTS, now=T0)
    assert inp is not None and inp.power_max_kw == 4.0
    due = r._legionella_due_steps(tracker.last_cycle, T0, 192)
    assert all(inp.power_max_kw_by_step[i] == 4.0 for i in due)


def test_no_measured_peak_changes_nothing() -> None:
    inp = r.boiler_from_options(_coord(_lv(None, hp=None)), OPTS, now=T0)
    assert inp is not None and inp.power_max_kw == 4.0
    assert inp.power_max_kw_by_step is None


def test_peak_at_heat_pump_level_is_ignored() -> None:
    inp = r.boiler_from_options(_coord(_lv(0.55)), OPTS, now=T0)
    assert inp is not None and inp.power_max_kw == 4.0


def test_unreachable_with_measured_peak_falls_back_to_setting() -> None:
    coord = _coord(_lv(0.8, hp=0.5))
    coord.hass.states.get("sensor.tank").state = "10.0"
    seen = []
    real = bl.earliest_reachable_step

    def spy(**kw):
        seen.append(kw["power_max_kw"])
        return None if kw["power_max_kw"] < 1 else real(**kw)

    r.earliest_reachable_step = spy
    try:
        state, inp = r._boiler_build(coord, OPTS, 192, T0)
    finally:
        r.earliest_reachable_step = real
    assert seen == [0.8, 4.0]
    assert state == r.BOILER_STATE_ACTIVE and inp.power_max_kw == 4.0


def test_measured_peak_never_writes_options() -> None:
    opts = dict(OPTS)
    r.boiler_from_options(_coord(_lv(2.4)), opts, now=T0)
    assert opts == OPTS and opts[CONF_BOILER_POWER_MAX_KW] == 4.0


def test_diagnostics_show_configured_and_measured() -> None:
    from custom_components.alpha_ems_manager import diagnostics as d

    state = LearnedState(extra={BOILER_POWER_LEVELS_KEY: _lv(2.4)})
    rep = d._boiler_power_levels_report(state, 4.0)
    assert rep["configured_max_kw"] == 4.0 and rep["measured_max_kw"] == 2.4
    assert "2.4" in rep["advice"] and "4" in rep["advice"]
    none = d._boiler_power_levels_report(LearnedState(), 4.0)
    assert none["measured_max_kw"] is None


# --- peak from the current day, stored maximum, reason (issue 4202) ----------

Q23 = 2.3 * 0.25


def _today(series):
    rec = DayRecord(day=date(2027, 1, 5), tz_key="UTC", interval_count=96)
    rec.role_kwh["boiler"] = series
    return rec


def test_peak_learned_from_current_day_before_it_is_closed() -> None:
    coord = _coord()
    series = [HP] * 20 + [Q23, 2.0 * 0.25, Q23] + [None] * 73
    teach_boiler_power_levels(coord, [], UTC, [_today(series)])
    got = coord.ems_learned.extra[BOILER_POWER_LEVELS_KEY]
    assert got["element_peak_kw"] == pytest.approx(2.3)
    assert got["quarters_above_split"] == 3 and got["days_seen"] == 1
    assert got["quarters_seen"] == 23
    # option 4 kW capped to the learned peak; the option is untouched
    opts = dict(OPTS)
    assert r.boiler_effective_power_kw(coord, 4.0) == pytest.approx(2.3)
    assert opts == OPTS


def test_effective_power_ignores_peak_at_heat_pump_level() -> None:
    coord = _coord({"heat_pump_kw": 2.3, "element_peak_kw": 2.3})
    assert r.boiler_effective_power_kw(coord, 4.0) == 4.0


def test_two_quarters_above_split_leave_peak_unlearned() -> None:
    from custom_components.alpha_ems_manager import diagnostics as d

    coord = _coord()
    teach_boiler_power_levels(coord, [], UTC, [_today([HP] * 10 + [Q23, Q23])])
    got = coord.ems_learned.extra[BOILER_POWER_LEVELS_KEY]
    assert got["element_peak_kw"] is None and got["quarters_above_split"] == 2
    rep = d._boiler_power_levels_report(coord.ems_learned, 4.0)
    assert rep["element_peak_reason"] == "no_quarter_above_split"
    assert rep["quarters_seen"] == 12 and rep["days_seen"] == 1
    assert "sensor." not in str(rep)


def test_no_boiler_series_reason() -> None:
    from custom_components.alpha_ems_manager import diagnostics as d

    rep = d._boiler_power_levels_report(LearnedState(), 4.0)
    assert rep["element_peak_reason"] == "no_boiler_series"
    assert rep["quarters_seen"] is None


def test_stored_peak_is_not_lowered() -> None:
    coord = _coord({"heat_pump_kw": 0.55, "element_peak_kw": 2.6})
    teach_boiler_power_levels(coord, [], UTC, [_today([Q23] * 3)])
    got = coord.ems_learned.extra[BOILER_POWER_LEVELS_KEY]
    assert got["element_peak_kw"] == pytest.approx(2.6)
    assert got["heat_pump_kw"] == 0.55  # levels kept without finished days


def test_peak_cap_drop_is_noted_for_the_plan_report() -> None:
    from custom_components.alpha_ems_manager import diagnostics as d

    coord = _coord(_lv(2.4), tracker=_due_tracker())
    real = r.earliest_reachable_step

    def spy(**kw):
        return None if kw["power_max_kw"] < 3 else real(**kw)

    r.earliest_reachable_step = spy
    try:
        r._boiler_build(coord, OPTS, 192, T0)
    finally:
        r.earliest_reachable_step = real
    assert coord._boiler_peak_cap_dropped is True
    assert d._boiler_plan_report(coord)["element_peak_cap_dropped_reason"] == (
        "legionella_unreachable"
    )
    r._boiler_build(_coord(_lv(2.4), tracker=_due_tracker()), OPTS, 192, T0)


# --- effective power and source in the report (issue 4257) -------------------


@pytest.mark.parametrize(
    ("levels", "effective", "source"),
    [
        ({"heat_pump_kw": 0.55, "element_peak_kw": 2.3}, 2.3, "learned_peak"),
        ({"heat_pump_kw": 2.3, "element_peak_kw": 2.3}, 4.0, "option"),
        ({"heat_pump_kw": 0.55, "element_peak_kw": None}, 4.0, "option"),
        ({"heat_pump_kw": 0.55, "element_peak_kw": 4.0}, 4.0, "option"),
        ({"heat_pump_kw": 0.55, "element_peak_kw": 5.0}, 4.0, "option"),
    ],
)
def test_report_effective_power_matches_runner(levels, effective, source) -> None:
    import copy

    from custom_components.alpha_ems_manager import diagnostics as d

    coord = _coord(levels)
    calls: list = []
    coord.hass.services = SimpleNamespace(async_call=lambda *a, **k: calls.append(a))
    opts = dict(OPTS)
    before = copy.deepcopy(opts)
    rep = d._boiler_power_levels_report(coord.ems_learned, 4.0)
    assert rep["effective_kw"] == pytest.approx(effective)
    assert rep["source"] == source
    assert rep["effective_kw"] == pytest.approx(r.boiler_effective_power_kw(coord, 4.0))
    assert opts == before  # test_effective_power_does_not_write_options
    assert calls == []


def test_peak_at_heat_pump_level_advice_does_not_claim_measured() -> None:
    from custom_components.alpha_ems_manager import diagnostics as d

    coord = _coord({"heat_pump_kw": 2.3, "element_peak_kw": 2.3})
    rep = d._boiler_power_levels_report(coord.ems_learned, 4.0)
    assert "planning uses the measured value" not in rep["advice"]
    assert "setting" in rep["advice"] and "heat-pump" in rep["advice"]
    learned = d._boiler_power_levels_report(
        _coord({"heat_pump_kw": 0.55, "element_peak_kw": 2.3}).ems_learned, 4.0
    )
    assert "2.3" in learned["advice"] and "measured value" in learned["advice"]
    assert "consider lowering" not in learned["advice"]
    assert "quarter-hour average" in learned["advice"]
    assert "instantaneous peak can be higher" in learned["advice"]


def test_effective_power_does_not_write_options() -> None:
    import copy

    from custom_components.alpha_ems_manager import diagnostics as d

    coord = _coord({"heat_pump_kw": 0.55, "element_peak_kw": 2.3})
    calls: list = []
    coord.hass.services = SimpleNamespace(async_call=lambda *a, **k: calls.append(a))
    coord.hass.states.async_set = lambda *a, **k: calls.append(a)
    opts = dict(OPTS)
    before = copy.deepcopy(opts)
    d._boiler_power_levels_report(coord.ems_learned, opts[CONF_BOILER_POWER_MAX_KW])
    r.boiler_effective_power_kw(coord, opts[CONF_BOILER_POWER_MAX_KW])
    assert opts == before and calls == []


def test_ordered_shadow_problem_uses_the_learned_element_peak_only_when_known() -> None:
    # A learned peak (above the heat-pump level) drops the per-step heat-pump
    # bound of the ordered shadow problem; without one the bound stays (#4430).
    from dataclasses import replace

    from custom_components.alpha_ems_manager import ems_bridge as eb
    from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger

    from .test_ems_bridge_boiler import _boiler, _loads, _snap

    levels_peak = _coord({"heat_pump_kw": 0.55, "element_peak_kw": 2.3})
    levels_none = _coord({"heat_pump_kw": 0.55, "element_peak_kw": None})
    peak = r.ShadowRunner._effective_element_peak_kw(levels_peak)
    none = r.ShadowRunner._effective_element_peak_kw(levels_none)
    assert peak == pytest.approx(2.3) and none is None
    hp_only = _coord({"heat_pump_kw": 2.3, "element_peak_kw": 2.3})
    assert r.ShadowRunner._effective_element_peak_kw(hp_only) is None

    base = _loads(_snap(boiler=_boiler(power_max_kw_by_step=(0.55,) * 192)))
    ev = EvCharger(
        steps=base.steps,
        plugged_in=True,
        departure_step=40,
        required_kwh=2.0,
        power_min_kw=1.4,
        power_max_kw=4.0,
    )

    def boiler_of(p):
        return next(x for x in p.loads if x.spec.name != "ev")

    on = eb.shadow_joint_problem(base, ev, boiler_before_ev=True, element_peak_kw=peak)
    off = eb.shadow_joint_problem(base, ev, boiler_before_ev=True, element_peak_kw=none)
    assert boiler_of(on).power_max_kw_by_step is None
    assert boiler_of(off).power_max_kw_by_step == (0.55,) * 192
    assert replace(on, boiler_before_ev=False).loads != off.loads
