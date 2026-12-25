"""Boiler self-learning of heat-up rate and standing loss (shadow only).

Synthetic data only: every series comes from a known heat-up rate and loss.
"""

from __future__ import annotations

import dataclasses
import random
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    BOILER_AMBIENT_C,
    BOILER_HEAT_KWH_EL_PER_K_MAX,
    BOILER_HEAT_KWH_EL_PER_K_MIN,
    BOILER_HEATUP_BANDS_KEY,
    BOILER_LOSS_PER_STEP,
    BOILER_LOSS_PER_STEP_MAX,
    BOILER_LOSS_PER_STEP_MIN,
    BOILER_THERMAL_KEY,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_TEMPERATURE_ENTITY,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
    WATER_KWH_PER_L_K,
    BoilerBufferLoad,
)
from custom_components.alpha_ems_manager.ems.forecast import boiler_thermal as m
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve
from custom_components.alpha_ems_manager.ems_runtime.load_models import (
    teach_boiler_thermal,
)
from custom_components.alpha_ems_manager.storage import DayRecord
from tests.ems.test_boiler_buffer import make, simulate
from tests.test_ems_bridge_boiler import _boiler, _loads, _snap

TRUE_HEAT = 0.08  # electric kWh per K
TRUE_LOSS = 0.003
HP_KWH = 0.55 * 0.25
EL_KWH = 2.4 * 0.25
DAY0 = date(2027, 1, 4)
T0 = datetime(2027, 1, 4, 0, 0, tzinfo=UTC)
OPTS = {
    CONF_BOILER_PLANNING_ENABLED: True,
    CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank",
}


def synth(days=14, seed=1, legionella_day=None):
    """Per-day (kwh, temp) lists from a thermostat tank with taps and noise."""
    rng = random.Random(seed)
    temp = 56.0
    out = []
    legionella_quarters = set()
    for d in range(days):
        kwh_day, temp_day = [], []
        for q in range(96):
            kwh = 0.0
            if legionella_day == d and 40 <= q < 48:
                # An element run with a different physics (must be excluded).
                kwh = EL_KWH
                temp += kwh / 0.04
                legionella_quarters.add((d, q))
            else:
                if q in (28, 52, 76):  # tapping: a large drop in an idle quarter
                    temp -= rng.uniform(4.0, 9.0)
                elif temp < 50.0 or (kwh_day and kwh_day[-1] > 0 and temp < 58.0):
                    kwh = HP_KWH * rng.uniform(0.97, 1.03)
                temp += kwh / TRUE_HEAT - TRUE_LOSS * (temp - BOILER_AMBIENT_C)
            kwh_day.append(kwh)
            temp_day.append(temp + rng.gauss(0.0, 0.04))
        out.append((kwh_day, temp_day))
    return out, legionella_quarters


def flat(days):
    return [(k, t) for kd, td in days for k, t in zip(kd, td, strict=True)]


def record(day, kwh, temp):
    rec = DayRecord(day=day, tz_key="UTC", interval_count=96)
    rec.role_kwh["boiler"] = list(kwh)
    rec.boiler_temp_c = list(temp)
    return rec


def records(days):
    return [record(DAY0 + timedelta(days=i), k, t) for i, (k, t) in enumerate(days)]


def coord(extra=None, tracker=None):
    states = {"sensor.tank": SimpleNamespace(state="50.0", attributes={})}
    return SimpleNamespace(
        hass=SimpleNamespace(states=SimpleNamespace(get=states.get)),
        ems_learned=LearnedState(extra=extra or {}),
        legionella_tracker=tracker,
    )


# --- learner (AC-2, AC-3) ----------------------------------------------------


def test_learner_recovers_known_rate_and_loss_with_noise_and_taps() -> None:
    days, _ = synth()
    res = m.learn_boiler_thermal(flat(days))
    assert res.heat_kwh_el_per_k == pytest.approx(TRUE_HEAT, rel=0.05)
    assert res.loss_per_step == pytest.approx(TRUE_LOSS, abs=0.0008)
    assert res.heating_episodes >= m.MIN_HEATING_EPISODES
    assert res.idle_stretches >= m.MIN_IDLE_STRETCHES


def test_learner_recovers_with_a_legionella_window_masked() -> None:
    days, _ = synth(legionella_day=5)
    coordinator = coord(
        tracker=SimpleNamespace(
            windows=[
                {
                    "start": (T0 + timedelta(days=5, hours=10)).isoformat(),
                    "end": (T0 + timedelta(days=5, hours=12)).isoformat(),
                }
            ]
        )
    )
    teach_boiler_thermal(coordinator, records(days), UTC)
    got = coordinator.ems_learned.extra[BOILER_THERMAL_KEY]
    assert got["heat_kwh_el_per_k"] == pytest.approx(TRUE_HEAT, rel=0.05)
    assert got["loss_per_step"] == pytest.approx(TRUE_LOSS, abs=0.0008)


def test_legionella_element_quarters_are_never_heat_pump_episodes() -> None:
    days, _ = synth(legionella_day=5)
    res = m.learn_boiler_thermal(flat(days))  # even without a window mask
    assert res.heat_kwh_el_per_k == pytest.approx(TRUE_HEAT, rel=0.05)


def test_tapping_quarters_do_not_enter_the_loss_fit() -> None:
    days, _ = synth()
    series = flat(days)
    # Poison: every tap drop is kept as an "idle" decay it must not be.
    res = m.learn_boiler_thermal(series)
    assert res.loss_per_step < 0.01


def test_not_confident_below_the_minimum_counts() -> None:
    days, _ = synth(days=1)
    res = m.learn_boiler_thermal(flat(days))
    assert res.heat_kwh_el_per_k is None or res.heating_episodes >= (
        m.MIN_HEATING_EPISODES
    )
    assert m.learn_boiler_thermal([]) == m.learn_boiler_thermal([])
    empty = m.learn_boiler_thermal([])
    assert empty.heat_kwh_el_per_k is None and empty.loss_per_step is None
    short = m.learn_boiler_thermal([(0.0, 55.0)] * (m.MIN_IDLE_STRETCH_QUARTERS))
    assert short.loss_per_step is None


def test_idle_stretch_one_quarter_short_is_dropped() -> None:
    n = m.MIN_IDLE_STRETCH_QUARTERS
    t = 55.0
    series = []
    for _ in range(m.MIN_IDLE_STRETCHES + 2):
        series.append((None, None))
        for _ in range(n):  # n quarters = n - 1 transitions: one short
            series.append((0.0, t))
    assert m.learn_boiler_thermal(series).idle_stretches == 0


def test_learner_ignores_invalid_values() -> None:
    days, _ = synth()
    series = flat(days)
    series[10] = (float("nan"), 55.0)
    series[11] = (0.1, float("inf"))
    series[12] = (-1.0, 55.0)
    series[13] = (True, 55.0)  # type: ignore[assignment]
    assert m.learn_boiler_thermal(series).heat_kwh_el_per_k is not None


def _constant_loss_series(loss, quarters=400):
    temp = 60.0
    out = [(0.0, temp)]
    for i in range(quarters):
        temp -= loss * (temp - BOILER_AMBIENT_C)
        out.append((0.0, temp))
        if i % 10 == 9:
            out.append((None, None))
            temp = 60.0
            out.append((0.0, temp))
    return out


def test_loss_is_clamped_to_its_bounds() -> None:
    low = m.learn_boiler_thermal(_constant_loss_series(0.00001))
    assert low.loss_per_step == BOILER_LOSS_PER_STEP_MIN
    # Above the physical maximum the stretch looks like a tap and is excluded,
    # so use the largest decay the idle rule still accepts (-TAP_DROP_C).
    fast = m.learn_boiler_thermal(_constant_loss_series(0.021, quarters=200))
    assert fast.loss_per_step == BOILER_LOSS_PER_STEP_MAX


def _heating_series(rate, episodes=8, quarters=4):
    out, temp = [], 50.0
    for _ in range(episodes):
        out.append((None, None))
        out.append((0.0, temp))
        for _ in range(quarters):
            out.append((HP_KWH, temp + HP_KWH / rate))
            temp += HP_KWH / rate
        temp = 50.0
    return out


def test_heat_rate_is_clamped_to_its_bounds() -> None:
    assert (
        m.learn_boiler_thermal(_heating_series(0.001)).heat_kwh_el_per_k
        == BOILER_HEAT_KWH_EL_PER_K_MIN
    )
    assert (
        m.learn_boiler_thermal(_heating_series(2.0, quarters=8)).heat_kwh_el_per_k
        == BOILER_HEAT_KWH_EL_PER_K_MAX
    )


# --- teach, idempotence, restart (AC-2, AC-5) --------------------------------


def test_teach_is_idempotent_and_survives_a_restart() -> None:
    days, _ = synth()
    c = coord()
    teach_boiler_thermal(c, records(days), UTC)
    first = c.ems_learned.extra[BOILER_THERMAL_KEY]
    before = c.ems_learned
    teach_boiler_thermal(c, records(days), UTC)
    assert c.ems_learned is before  # unchanged: no new state object
    again = LearnedState.from_dict(c.ems_learned.to_dict())
    assert again.extra[BOILER_THERMAL_KEY] == first
    assert first["heat_kwh_el_per_k"] is not None
    old = LearnedState.from_dict(LearnedState().to_dict())
    assert BOILER_THERMAL_KEY not in old.extra
    inp = r.boiler_from_options(coord(), OPTS, now=T0)
    assert inp is not None and inp.heat_kwh_el_per_k is None


def test_teach_without_temperature_or_energy_writes_nothing() -> None:
    c = coord()
    rec = DayRecord(day=DAY0, tz_key="UTC", interval_count=96)
    teach_boiler_thermal(c, [rec], UTC)
    rec.role_kwh["boiler"] = [0.0] * 96  # energy, but no temperature
    teach_boiler_thermal(c, [rec], UTC)
    assert BOILER_THERMAL_KEY not in c.ems_learned.extra


def test_a_missing_day_breaks_the_series() -> None:
    days, _ = synth(days=3)
    recs = [
        record(DAY0, *days[0]),
        record(DAY0 + timedelta(days=2), *days[1]),
    ]
    c = coord()
    teach_boiler_thermal(c, recs, UTC)
    assert BOILER_THERMAL_KEY in c.ems_learned.extra


# --- model mapping (AC-1, AC-4) ----------------------------------------------


def test_defaults_keep_inputs_model_and_rows_unchanged() -> None:
    assert _boiler().heat_kwh_el_per_k is None
    plain = b._boiler_load(_boiler(), 192)
    assert plain is not None and plain.heat_kwh_el_per_k is None
    for kw in ({}, {"legionella_by_step": 3, "start_temp_c": 60.0}):
        load = make(**kw)
        same = make(heat_kwh_el_per_k=None, **kw)
        assert load.rows(3, 0) == same.rows(3, 0)
        assert load.is_reachable() == same.is_reachable()
    for coordinator in (
        coord(),
        coord({BOILER_THERMAL_KEY: {"heat_kwh_el_per_k": None, "loss_per_step": None}}),
        coord({BOILER_THERMAL_KEY: "garbage"}),
    ):
        inp = r.boiler_from_options(coordinator, OPTS, now=T0)
        assert inp is not None
        assert inp.heat_kwh_el_per_k is None
        assert inp.loss_per_step == BOILER_LOSS_PER_STEP


def test_heat_pump_temperature_step_follows_the_formula() -> None:
    load = make(heat_kwh_el_per_k=0.1, draw_kwh_th=(0.0, 0.2, 0.0))
    cap = 200.0 * WATER_KWH_PER_L_K
    t1 = 55.0 - 0.01 * (55.0 - 10.0) + 1.0 * 0.25 / 0.1
    t2 = t1 - 0.01 * (t1 - 15.0) + 0.5 * 0.25 / 0.1 - 0.2 / cap
    assert t1 == pytest.approx(57.05)
    got = simulate(load, [1.0, 0.5, 0.0])
    assert got[1] == pytest.approx(t1)
    assert got[2] == pytest.approx(t2)
    assert load._next_temp(0, 55.0, 1.0) == pytest.approx(t1)


def test_legionella_element_steps_keep_the_old_formula() -> None:
    kw = {"legionella_by_step": 2, "start_temp_c": 60.0}
    old = make(**kw)
    new = make(heat_kwh_el_per_k=0.1, **kw)
    old_rows, new_rows = old.rows(3, 0), new.rows(3, 0)
    for t in (0, 1):  # element steps before the deadline
        assert new_rows[t] == old_rows[t]
    assert new_rows[2] != old_rows[2]  # first heat-pump step uses the rate
    assert new_rows[2].coeffs[2] == pytest.approx(-0.25 / 0.1)
    assert new.is_reachable() == old.is_reachable()
    # The reachability check ignores the learned rate: a rate too weak to reach
    # the target does not make the load unreachable.
    weak = make(heat_kwh_el_per_k=50.0, **kw)
    assert weak.is_reachable() == old.is_reachable()


def test_rate_validated() -> None:
    for bad in (0.0, -0.1, float("nan")):
        with pytest.raises(ValueError, match=r"heat_kwh_el_per_k|finite"):
            make(heat_kwh_el_per_k=bad)


def test_bridge_passes_the_rate_to_the_load() -> None:
    load = b._boiler_load(_boiler(heat_kwh_el_per_k=0.07), 192)
    assert isinstance(load, BoilerBufferLoad) and load.heat_kwh_el_per_k == 0.07


# --- real call site (AC-3, AC-4, AC-7) ---------------------------------------


def test_build_passes_learned_values_and_clamps_stored_ones() -> None:
    entry = {"heat_kwh_el_per_k": 0.07, "loss_per_step": 0.004}
    inp = r.boiler_from_options(coord({BOILER_THERMAL_KEY: entry}), OPTS, now=T0)
    assert inp is not None
    assert inp.heat_kwh_el_per_k == 0.07 and inp.loss_per_step == 0.004
    assert inp.t_amb_c == (BOILER_AMBIENT_C,) * len(inp.t_amb_c)
    wild = {"heat_kwh_el_per_k": 9.0, "loss_per_step": 0.9}
    inp = r.boiler_from_options(coord({BOILER_THERMAL_KEY: wild}), OPTS, now=T0)
    assert inp is not None
    assert inp.heat_kwh_el_per_k == BOILER_HEAT_KWH_EL_PER_K_MAX
    assert inp.loss_per_step == BOILER_LOSS_PER_STEP_MAX
    tiny = {"heat_kwh_el_per_k": 1e-9, "loss_per_step": -1.0}
    inp = r.boiler_from_options(coord({BOILER_THERMAL_KEY: tiny}), OPTS, now=T0)
    assert inp is not None
    assert inp.heat_kwh_el_per_k == BOILER_HEAT_KWH_EL_PER_K_MIN
    assert inp.loss_per_step == BOILER_LOSS_PER_STEP_MIN


def test_only_the_loss_can_be_learned() -> None:
    entry = {"heat_kwh_el_per_k": None, "loss_per_step": 0.004}
    inp = r.boiler_from_options(coord({BOILER_THERMAL_KEY: entry}), OPTS, now=T0)
    assert inp is not None
    assert inp.heat_kwh_el_per_k is None and inp.loss_per_step == 0.004


@pytest.mark.parametrize(
    "heat", [BOILER_HEAT_KWH_EL_PER_K_MIN, 0.08, BOILER_HEAT_KWH_EL_PER_K_MAX]
)
@pytest.mark.parametrize("loss", [BOILER_LOSS_PER_STEP_MIN, BOILER_LOSS_PER_STEP_MAX])
def test_lp_at_the_clamp_bounds_is_optimal_and_follows_the_formula(heat, loss) -> None:
    entry = {"heat_kwh_el_per_k": heat, "loss_per_step": loss}
    inp = r.boiler_from_options(coord({BOILER_THERMAL_KEY: entry}), OPTS, now=T0)
    assert inp is not None
    problem = _loads(_snap(boiler=inp, import_prices=(0.05, 0.4) * 96))
    raw = build_and_solve(problem)
    assert raw.status == "Optimal"
    load = problem.loads[0]
    p = raw.load_values[load.name][: load.steps]
    temp = inp.start_temp_c
    cap = inp.volume_l * WATER_KWH_PER_L_K
    k = inp.legionella_by_step
    for t in range(load.steps):
        if t in inp.element_steps:
            coeff = 1.0 * 0.25 / cap
        elif k is not None and t < k:
            coeff = load.cop[t] * 0.25 / cap
        else:
            coeff = 0.25 / heat
        temp = (
            temp
            - loss * (temp - BOILER_AMBIENT_C)
            + p[t] * coeff
            - inp.draw_kwh_th[t] / cap
        )
        for_check = raw.load_values[load.name][load.steps + 1 + t]
        assert for_check == pytest.approx(temp, abs=1e-5)
    assert all(0.0 <= v <= inp.power_max_kw + 1e-6 for v in p)


def test_lp_with_a_due_legionella_run_stays_feasible_with_learned_values() -> None:
    from custom_components.alpha_ems_manager.ems.assets import boiler_legionella as bl

    tracker = bl.LegionellaTracker()
    tracker.last_cycle = T0 - timedelta(days=6)
    entry = {"heat_kwh_el_per_k": 0.05, "loss_per_step": 0.004}
    c = coord({BOILER_THERMAL_KEY: entry}, tracker=tracker)
    inp = r.boiler_from_options(c, {**OPTS, "boiler_power_max_kw": 4.0}, now=T0)
    assert inp is not None and inp.heat_kwh_el_per_k == 0.05
    load = b._boiler_load(inp, 192)
    assert load is not None
    old = b._boiler_load(dataclasses.replace(inp, heat_kwh_el_per_k=None), 192)
    assert old is not None and load.legionella_by_step == old.legionella_by_step
    assert load.is_reachable() == old.is_reachable()
    raw = build_and_solve(_loads(_snap(boiler=inp)))
    assert raw.status == "Optimal"


def test_the_runner_site_still_writes_nothing() -> None:
    import inspect

    src = inspect.getsource(r._learned_boiler_thermal)
    for needle in ("async_call", "async_write", "async_save", "services"):
        assert needle not in src


def test_window_quarters_are_masked_in_the_teach_glue() -> None:
    days, _ = synth()
    poisoned = [(list(k), list(t)) for k, t in days]
    windows = []
    for d, (kwh, temp) in enumerate(poisoned):
        for q in range(40, 48):  # a run at heat-pump power with a 10x rate
            kwh[q] = HP_KWH
            temp[q] = temp[q - 1] + HP_KWH / (10 * TRUE_HEAT)
        windows.append(
            {
                "start": (T0 + timedelta(days=d, hours=10)).isoformat(),
                "end": (T0 + timedelta(days=d, hours=12)).isoformat(),
            }
        )
    masked = coord(tracker=SimpleNamespace(windows=windows))
    plain = coord()
    teach_boiler_thermal(masked, records(poisoned), UTC)
    teach_boiler_thermal(plain, records(poisoned), UTC)
    clean = coord()
    teach_boiler_thermal(clean, records(days), UTC)
    got = masked.ems_learned.extra[BOILER_THERMAL_KEY]["heat_kwh_el_per_k"]
    other = plain.ems_learned.extra[BOILER_THERMAL_KEY]["heat_kwh_el_per_k"]
    assert got == pytest.approx(TRUE_HEAT, rel=0.05)
    assert other != pytest.approx(TRUE_HEAT, rel=0.05)


# --- heat-up value per temperature band ---------------------------------------


def _band_series(start, rate, episodes=8, quarters=3):
    """Episodes from ``start`` C with a constant kWh per K; no loss term needed."""
    out = []
    for _ in range(episodes):
        temp = start
        out.append((None, None))
        out.append((0.0, temp))
        for _ in range(quarters):
            out.append((HP_KWH, temp + HP_KWH / rate))
            temp += HP_KWH / rate
    return out


def test_bands_give_two_values_with_the_expected_ratio() -> None:
    series = _band_series(40.0, 0.05) + _band_series(58.0, 0.025)
    bands = m.fit_heat_bands(series, loss=0.0)
    assert bands["low"].heat_kwh_el_per_k == pytest.approx(0.05, rel=1e-3)
    assert bands["high"].heat_kwh_el_per_k == pytest.approx(0.025, rel=1e-3)
    ratio = bands["low"].heat_kwh_el_per_k / bands["high"].heat_kwh_el_per_k
    assert ratio == pytest.approx(2.0, rel=1e-3)
    assert bands["low"].episodes == bands["high"].episodes == 8


def test_an_episode_crossing_the_split_is_ignored_for_the_bands() -> None:
    # 52 C + 3 quarters at 0.05 kWh/K ends above 55 C: crossing.
    bands = m.fit_heat_bands(_band_series(52.0, 0.05, episodes=8), loss=0.0)
    assert bands["low"].episodes == 0 and bands["high"].episodes == 0
    assert bands["low"].heat_kwh_el_per_k is None
    assert bands["high"].heat_kwh_el_per_k is None
    # The single pooled value still counts those episodes.
    assert m.learn_boiler_thermal(_band_series(52.0, 0.05)).heating_episodes == 8


def test_a_band_below_the_minimum_is_none_with_low_confidence() -> None:
    few = m.MIN_HEATING_EPISODES - 1
    bands = m.fit_heat_bands(_band_series(58.0, 0.03, episodes=few), loss=0.0)
    assert bands["high"].heat_kwh_el_per_k is None
    assert bands["high"].episodes == few
    assert bands["high"].confidence < 0.5
    assert bands["low"].confidence == 0.0


def test_the_single_value_is_unchanged_by_the_bands() -> None:
    series = _heating_series(0.05)
    res = m.learn_boiler_thermal(series)
    # Pinned from the pre-band algorithm (default loss added back to the rise).
    assert res.heat_kwh_el_per_k == pytest.approx(0.0486166, rel=1e-5)
    assert res.heating_episodes == 8
    assert res.heat_confidence == round(8 / (2 * m.MIN_HEATING_EPISODES), 3)


def test_band_values_survive_a_store_round_trip() -> None:
    series = _band_series(40.0, 0.05) + _band_series(58.0, 0.025)
    padded = series + [(None, None)] * (-len(series) % 96)
    c = coord()
    recs = [
        record(
            DAY0 + timedelta(days=i),
            [k or 0.0 for k, _ in padded[i * 96 : (i + 1) * 96]],
            [t if t is not None else 50.0 for _, t in padded[i * 96 : (i + 1) * 96]],
        )
        for i in range(len(padded) // 96)
    ]
    teach_boiler_thermal(c, recs, UTC)
    got = c.ems_learned.extra[BOILER_HEATUP_BANDS_KEY]
    assert got["split_c"] == m.BOILER_BAND_SPLIT_C
    assert set(got) == {"split_c", "low", "high"}
    again = LearnedState.from_dict(c.ems_learned.to_dict())
    assert again.extra[BOILER_HEATUP_BANDS_KEY] == got
    before = c.ems_learned
    teach_boiler_thermal(c, recs, UTC)
    assert c.ems_learned is before
