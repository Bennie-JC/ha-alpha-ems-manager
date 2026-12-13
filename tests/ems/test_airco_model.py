"""Airco comfort band and COP model as an LP asset module (synthetic values)."""

from __future__ import annotations

import ast
import random
from pathlib import Path

import highspy
import pytest

from custom_components.alpha_ems_manager.ems.assets.airco import AircoLoad
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.load import LoadModule
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.forecast.thermal import CopParams
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    build_and_solve,
)

N = 24
DT = 0.25
BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.02,
)
SRC = (
    Path(__file__).resolve().parents[2]
    / "custom_components/alpha_ems_manager/ems/assets/airco.py"
)


def airco(t_out, start=22.0, power_max=3.0, **kw) -> AircoLoad:
    return AircoLoad(
        steps=len(t_out),
        t_out_c=tuple(t_out),
        start_temp_c=start,
        a=0.9,
        b=0.5,
        c=0.1,
        power_max_kw=power_max,
        **kw,
    )


def solve(mod: AircoLoad):
    n = mod.steps
    problem = Problem(
        steps=n,
        step_h=DT,
        import_price=[0.1 + 0.3 * (t % 8 > 3) for t in range(n)],
        export_price=[0.05] * n,
        load_kwh=[0.2] * n,
        pv_kwh=[0.0] * n,
        battery=BAT,
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=2.0,
        loads=[mod],
    )
    raw = build_and_solve(problem)
    return mod.plan(raw.load_values[mod.name]), raw.load_values[mod.name]


def test_is_a_load_module() -> None:
    assert isinstance(airco([10.0] * 4), LoadModule)


def test_100_seeded_days_stay_in_band() -> None:
    for seed in range(100):
        rng = random.Random(seed)
        base = rng.uniform(-5.0, 35.0)
        t_out = [min(35.0, max(-5.0, base + rng.uniform(-8, 8))) for _ in range(N)]
        plan, _ = solve(airco(t_out, start=rng.uniform(20.0, 24.0)))
        assert all(20.0 - 1e-6 <= v <= 24.0 + 1e-6 for v in plan.temp_c), seed
        assert max(plan.slack_c) <= 1e-6, seed
        assert not plan.comfort_violated
        assert plan.infeasible_reason is None


def test_hot_day_cools_and_cold_day_heats() -> None:
    mod = airco([35.0] * N)
    plan, x = solve(mod)
    assert max(plan.temp_c) <= 24.0 + 1e-6
    assert sum(x[N : 2 * N]) > 0 and sum(x[:N]) == pytest.approx(0.0, abs=1e-6)
    mod = airco([0.0] * N)
    plan, x = solve(mod)
    assert min(plan.temp_c) >= 20.0 - 1e-6
    assert sum(x[:N]) > 0 and sum(x[N : 2 * N]) == pytest.approx(0.0, abs=1e-6)


def test_start_outside_band_reports_violation_and_no_reserve() -> None:
    plan, _ = solve(airco([20.0] * N, start=26.0))
    assert plan.slack_c[0] == pytest.approx(2.0)
    assert plan.comfort_violated
    assert plan.infeasible_reason
    assert plan.reserve_kw == (0.0,) * N


def test_underpowered_extreme_is_reported_not_infeasible() -> None:
    plan, _ = solve(airco([35.0] * N, start=24.0, power_max=0.05))
    assert max(plan.slack_c) > 0.1
    assert plan.comfort_violated
    assert plan.infeasible_reason
    assert plan.reserve_kw == (0.0,) * N


def test_higher_cop_gives_lower_energy() -> None:
    heat_q = [0.0] * (4 * 4 + 2)
    heat_q[:4] = [2.0, 1.0, 3.0, 0.5]
    cool_q = [0.0] * (4 * 4 + 2)
    cool_q[4:8] = [2.0, 1.0, 3.0, 0.5]
    t_out = [10.0] * 4

    def energy(vec, **kw):
        return sum(airco(t_out, **kw).contribution_kwh(vec))

    lo_h = energy(heat_q, cop_heating_params=CopParams(2.0, 0.05))
    hi_h = energy(heat_q, cop_heating_params=CopParams(3.0, 0.05))
    assert hi_h < lo_h
    lo_c = energy(cool_q, cop_cooling_params=CopParams(3.0, -0.05))
    hi_c = energy(cool_q, cop_cooling_params=CopParams(4.0, -0.05))
    assert hi_c < lo_c


def test_airco_plan_exposes_heat_cool_split() -> None:
    mod = airco([0.0, 30.0], power_max=3.0)
    sol = [2.0, 0.0, 0.0, 4.0, 22.0, 22.0, 22.0, 0.0, 0.0, 0.0]
    plan = mod.plan(sol)
    assert plan.heat_kw == pytest.approx((2.0 / mod.cop_heat[0], 0.0))
    assert plan.cool_kw == pytest.approx((0.0, 4.0 / mod.cop_cool[1]))
    assert tuple(
        h + c for h, c in zip(plan.heat_kw, plan.cool_kw, strict=True)
    ) == pytest.approx(plan.planned_kw)


def test_reserve_is_headroom_in_a_hand_checked_case() -> None:
    mod = airco([0.0, 0.0], power_max=3.0)  # COP heat at 0 degrees = 2.5
    sol = [2.0, 0.0, 0.0, 0.0, 22.0, 22.0, 22.0, 0.0, 0.0, 0.0]
    plan = mod.plan(sol)
    assert plan.planned_kw == pytest.approx((0.8, 0.0))
    assert plan.reserve_kw == pytest.approx((3.0 - 0.8, 3.0))
    assert not plan.comfort_violated


def test_single_solve_through_shared_lp(monkeypatch) -> None:
    calls = {"n": 0}

    class Counting(highspy.Highs):
        def run(self):
            calls["n"] += 1
            return super().run()

    monkeypatch.setattr(highspy, "Highs", Counting)
    solve(airco([30.0] * 8))
    assert calls["n"] == 1


def test_invalid_input_rejected() -> None:
    with pytest.raises(ValueError, match="t_min_c"):
        airco([10.0] * 4, t_min_c=25.0)
    with pytest.raises(ValueError, match="t_out_c"):
        AircoLoad(4, (1.0,), 22.0, 0.9, 0.5, 0.1, 3.0)


def test_module_makes_no_service_call() -> None:
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mod = getattr(node, "module", None) or ""
            names = [mod] + [a.name for a in node.names]
            assert not any("homeassistant" in x for x in names)
        if isinstance(node, ast.Attribute):
            assert "service" not in node.attr.lower()
        if isinstance(node, ast.Name):
            assert node.id not in {"hass", "async_call"}


def test_fitted_rc_solves_in_airco_load() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.rc_fit import fit_rc

    rng = random.Random(7)
    n = 384
    out = [15.0 + 8.0 * ((i // 48) % 2) + rng.gauss(0, 0.3) for i in range(n)]
    ind = [22.0]
    for i in range(n - 1):
        ind.append(0.93 * ind[i] + 0.07 * out[i])
    fit = fit_rc(ind, out, [1.0 if i % 96 < 4 else 0.0 for i in range(n)], DT)
    assert fit is not None
    mod = AircoLoad(
        steps=8,
        t_out_c=(30.0,) * 8,
        start_temp_c=22.0,
        a=fit.a,
        b=0.5,
        c=fit.c,
        power_max_kw=3.0,
    )
    plan, _ = solve(mod)
    assert plan.infeasible_reason is None
    assert max(plan.temp_c) <= 24.0 + 1e-6


def test_aircoplan_docstring_says_informational():
    from custom_components.alpha_ems_manager.ems.assets.airco import AircoPlan

    assert "informational" in (AircoPlan.__doc__ or "")


def test_reserve_kw_has_no_reader():
    """No production module reads ``AircoPlan.reserve_kw``.

    Scans every ``*.py`` under the integration package (including
    ``dispatch.py``), except ``ems/assets/airco.py`` which defines and fills
    the field. ``tests/`` is out of scope: this file legitimately reads
    ``plan.reserve_kw``.
    """
    root = SRC.parents[2]
    skip = SRC
    readers = []
    for path in sorted(root.rglob("*.py")):
        if path == skip:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "reserve_kw":
                readers.append(f"{path.relative_to(root)}:{node.lineno}")
    assert not readers, (
        f"reserve_kw is read in {readers}. If this is a genuine reader, update "
        "the AircoPlan docstring and decide the LP semantics with the owner."
    )


def test_no_gain_golden() -> None:
    n = 4
    t_out = (10.0, 12.0, 30.0, -3.0)
    mod = airco(t_out)
    assert mod.gain_c is None
    rows = mod.rows(n, 5)
    # Golden built from the old formula: rhs = c * t_out[t].
    for t in range(n):
        r = rows[t]
        assert r.columns == (5 + 2 * n + t + 1, 5 + 2 * n + t, 5 + t, 5 + n + t)
        assert r.coeffs == (1.0, -0.9, -0.5, 0.5)
        assert r.lower == r.upper == 0.1 * t_out[t]
    assert len(rows) == n + 2 * (n + 1)
    assert mod.costs(n) == [0.0] * (3 * n + 1) + [1000.0] * (n + 1)
    assert mod.bounds(n)[2 * n] == (22.0, 22.0)
    explicit = airco(t_out, gain_c=(0.0,) * n)
    assert [r.lower for r in explicit.rows(n, 5)[:n]] == [r.lower for r in rows[:n]]


def test_gain_raises_temperature() -> None:
    t_out = [10.0] * N
    wide = {"t_min_c": -100.0, "t_max_c": 100.0}
    base, _ = solve(airco(t_out, **wide))
    gained, _ = solve(airco(t_out, gain_c=(0.3,) * N, **wide))
    assert gained.temp_c[0] == base.temp_c[0]
    assert all(g > b for g, b in zip(gained.temp_c[1:], base.temp_c[1:], strict=True))


def test_gain_length_validated() -> None:
    with pytest.raises(ValueError, match="gain_c"):
        airco([10.0] * 4, gain_c=(0.1,))
    with pytest.raises(ValueError, match="gain_c"):
        airco([10.0] * 4, gain_c=(0.1, 0.1, float("nan"), 0.1))
    with pytest.raises(ValueError, match="gain_c"):
        airco([10.0] * 4, gain_c=(0.1, float("inf"), 0.1, 0.1))


def test_models_taught_from_new_and_old_store_are_equal() -> None:
    from datetime import datetime

    from custom_components.alpha_ems_manager.ems_runtime import load_models
    from tests.ems.test_base_load import _teach_coord
    from tests.test_storage_reader import TZ, VERIFIED, _healthy

    records = _healthy()  # both DST days, a partial day, an in-progress day
    now = datetime(2027, 1, 8, 12, 0, tzinfo=TZ)
    taught = []
    for marker in (None, VERIFIED):
        coord = _teach_coord(records, marker)
        load_models.teach_load_models(coord, now, TZ)
        taught.append(coord.ems_learned.thermal)
    assert taught[0] == taught[1]
    assert "base" in taught[0]


# --- COP samples feed the gate (#891) ---------------------------------------------


def _load_day(day, temp, airco):
    from custom_components.alpha_ems_manager.ems.forecast.signature_features import (
        DailyRow,
    )
    from custom_components.alpha_ems_manager.ems.forecast.signature_roles import (
        LoadDay,
    )

    return LoadDay(DailyRow(day, 10.0, temp, 0.0, 0.0), 5.0, airco)


def test_cop_samples_one_per_complete_day_and_skips_gaps() -> None:
    from datetime import date

    from custom_components.alpha_ems_manager.ems_runtime.load_models import (
        cop_samples,
    )

    days = [
        _load_day(date(2026, 1, 1), 1.0, 4.0),
        _load_day(date(2026, 1, 2), 2.0, None),
        _load_day(date(2026, 1, 3), float("nan"), 3.0),
        _load_day(date(2026, 1, 4), 3.0, float("inf")),
        _load_day(date(2026, 1, 5), 4.0, 6.0),
    ]
    got = cop_samples(days)
    assert [(s.day, s.mean_temp_c, s.electricity_kwh) for s in got] == [
        (date(2026, 1, 1), 1.0, 4.0),
        (date(2026, 1, 5), 4.0, 6.0),
    ]
    assert cop_samples([]) == ()


def _synthetic_days(count, span_k):
    from datetime import date, timedelta

    return [
        _load_day(
            date(2026, 1, 1) + timedelta(days=i),
            -4.0 + span_k * (i % 12) / 11.0,
            5.0,
        )
        for i in range(count)
    ]


def _teach_with(monkeypatch, days):
    from datetime import datetime
    from unittest.mock import MagicMock

    from custom_components.alpha_ems_manager.ems_runtime import load_models
    from tests.ems.test_base_load import _teach_coord
    from tests.test_storage_reader import TZ, _healthy

    coord = _teach_coord(_healthy(), None)
    coord.ems_store = MagicMock()
    monkeypatch.setattr(load_models, "load_days", lambda *a: days)
    monkeypatch.setattr(
        load_models,
        "learn_load_models",
        lambda d, flex, thermal: {**thermal, "base": {"last_day": "x"}},
    )
    load_models.teach_load_models(coord, datetime(2027, 1, 8, 12, 0, tzinfo=TZ), TZ)
    return coord


def test_teach_load_models_learns_cop_and_persists_both(monkeypatch) -> None:
    coord = _teach_with(monkeypatch, _synthetic_days(120, 12.0))
    assert len(coord.ems_cop_samples) == 120
    thermal = coord.ems_learned.thermal
    assert thermal["cop"]["heating"]["status"] == "learned"
    assert thermal["base"] == {"last_day": "x"}
    saved = coord.ems_store.async_save.call_args.args[0]
    assert saved.thermal["cop"] == thermal["cop"]
    assert saved.thermal["base"] == {"last_day": "x"}


def test_teach_load_models_short_evidence_keeps_cop_prior(monkeypatch) -> None:
    coord = _teach_with(monkeypatch, _synthetic_days(6, 12.0))
    assert len(coord.ems_cop_samples) == 6
    assert coord.ems_learned.thermal["cop"]["status"] == "default"
    coord = _teach_with(monkeypatch, [])
    assert coord.ems_cop_samples == ()
    assert coord.ems_learned.thermal["cop"]["status"] == "default"


# --- daily RC fit writes thermal["rc"] (#896) --------------------------------------


def _rc_coord(monkeypatch, true_a, hours=14 * 24, existing=None):
    import dataclasses
    from datetime import UTC, datetime, timedelta
    from unittest.mock import MagicMock

    from custom_components.alpha_ems_manager.ems.forecast.indoor_obs import (
        IndoorBuffer,
    )
    from custom_components.alpha_ems_manager.ems.forecast.weather_obs import ObsBuffer
    from custom_components.alpha_ems_manager.ems_runtime import load_models
    from tests.ems.test_base_load import _teach_coord
    from tests.test_storage_reader import _healthy

    coord = _teach_coord(_healthy(), None)
    coord.ems_store = MagicMock()
    monkeypatch.setattr(load_models, "load_days", lambda *a: [])
    monkeypatch.setattr(
        load_models,
        "learn_load_models",
        lambda d, flex, thermal: {**thermal, "base": {"last_day": "x"}},
    )
    out_buf, in_buf = ObsBuffer(), IndoorBuffer()
    start = datetime(2026, 12, 1, tzinfo=UTC)
    indoor = 22.0
    for h in range(hours):
        t_out = 8.0 + 6.0 * ((h // 5) % 3) + 3.0 * ((h // 7) % 2)
        airco = 1.0 if h % 24 in (13, 14) else 0.0
        for q in range(4):
            moment = start + timedelta(hours=h, minutes=15 * q)
            out_buf.add(moment, t_out)
            in_buf.add(moment, indoor, airco)
        indoor = true_a * indoor + (1 - true_a) * t_out
    # close the last hour
    out_buf.add(start + timedelta(hours=hours), 0.0)
    in_buf.add(start + timedelta(hours=hours), indoor, 0.0)
    thermal = {"rc_obs": in_buf.to_state(), **({"rc": existing} if existing else {})}
    coord.ems_learned = dataclasses.replace(
        coord.ems_learned, thermal=thermal, weather={"obs": out_buf.to_state()}
    )
    return coord


def _teach_rc(coord):
    from datetime import datetime

    from custom_components.alpha_ems_manager.ems_runtime import load_models
    from tests.test_storage_reader import TZ

    load_models.teach_load_models(coord, datetime(2027, 1, 8, 12, 0, tzinfo=TZ), TZ)


def test_teach_load_models_learns_rc_and_reader_accepts_it(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.const import AIRCO_THERMAL_B
    from custom_components.alpha_ems_manager.ems_runner import learned_airco_params

    coord = _rc_coord(monkeypatch, 0.93)
    _teach_rc(coord)
    rc = coord.ems_learned.thermal["rc"]
    assert rc["status"] == "learned"
    assert abs(rc["a"] - 0.93) < 0.02
    assert rc["b"] == AIRCO_THERMAL_B
    abc, _, _ = learned_airco_params(coord.ems_learned.thermal)
    assert abc is not None
    saved = coord.ems_store.async_save.call_args.args[0]
    assert saved.thermal["rc"] == rc


def test_teach_load_models_rc_insufficient_data_keeps_entry(monkeypatch) -> None:
    prior = {"status": "learned", "a": 0.9, "b": 0.5, "c": 0.1}
    coord = _rc_coord(monkeypatch, 0.93, hours=6, existing=prior)
    _teach_rc(coord)
    assert coord.ems_learned.thermal["rc"] == prior
    coord = _rc_coord(monkeypatch, 0.93, hours=6)
    _teach_rc(coord)
    assert "rc" not in coord.ems_learned.thermal


def test_teach_load_models_rc_garbage_state_does_not_raise(monkeypatch) -> None:
    import dataclasses

    coord = _rc_coord(monkeypatch, 0.93)
    coord.ems_learned = dataclasses.replace(
        coord.ems_learned, thermal={"rc_obs": "junk"}
    )
    _teach_rc(coord)
    assert "rc" not in coord.ems_learned.thermal


def test_teach_load_models_rc_runs_once_per_day(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.ems_runtime import load_models

    coord = _rc_coord(monkeypatch, 0.93)
    _teach_rc(coord)
    calls = []
    monkeypatch.setattr(load_models, "learn_rc", lambda c: calls.append(1) or False)
    _teach_rc(coord)  # base.last_day is "x" only through the stub: force the guard
    newest = coord.store.learned_days(before=__import__("datetime").date(2027, 1, 8))
    coord.ems_learned.thermal["base"] = {"last_day": newest[-1].day.isoformat()}
    calls.clear()
    _teach_rc(coord)
    assert calls == []
