"""Tests for the benchmark strategy runner. Synthetic data and the example
calibration only (AC-5): no household data, no private path."""

from __future__ import annotations

import csv
import dataclasses
import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BASE / "scripts"))
sys.path.insert(0, str(_BASE / "fixtures"))

import build_bundle as bb  # noqa: E402
import make_synthetic as ms  # noqa: E402
import private_results  # noqa: E402
import run_benchmark as rb  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation.privacy import PrivacyError  # noqa: E402

REPO = _BASE.parents[1]
EXAMPLE = _BASE / "config" / "calibration.example.json"
CAL = st.load_calibration(EXAMPLE)
TZ = CAL.tz
FIX_START = date(2026, 4, 10)
FIX_DAYS = 5


@pytest.fixture(scope="module")
def fx(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("runner")
    ms.make(tmp / "data", seed=7, start=FIX_START, days=FIX_DAYS)
    out = tmp / "bundle"
    bb.build(tmp / "data", tmp / "data" / "ids.json", out)
    starts, market = rb.read_prices(rb.DEFAULT_PRICES)
    bundle = rb.read_bundle(out / "bundle_15min.csv")
    (job,) = rb.build_jobs(bundle, starts, market, CAL, None, 13)
    return {
        "tmp": tmp,
        "bundle_path": out / "bundle_15min.csv",
        "bundle": bundle,
        "job": job,
    }


def _view(job, imp=None, exp=None):
    return st.PriceView(job["starts"], imp or job["imp"], exp or job["exp"], TZ, 13)


def _local_idx(job, day: date, hour: int, minute: int = 0) -> int:
    target = datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ)
    return job["starts"].index(target.astimezone(UTC))


def _window(job, end_idx: int):
    keep = [k for k, i in enumerate(job["idx"]) if i < end_idx]
    return (
        [job["idx"][k] for k in keep],
        [job["load"][k] for k in keep],
        [job["pv"][k] for k in keep],
    )


class _Legit(st.Strategy):
    """Causal, price-aware: grid-charge at the cheapest published quarter."""

    name = "legit"

    def act(self, ctx):
        p = ctx.prices
        now = p.import_price(ctx.t)
        cheapest = min(p.import_price(k) for k in range(ctx.t, p.visible))
        if now <= cheapest:
            return ctx.cal.max_charge_kw * st.DT_H, 0.0
        return 0.0, max(ctx.load_kwh - ctx.pv_kwh, 0.0)


class _Peeker(st.Strategy):
    """Reads tomorrow's price through the context (illegal before 13:00)."""

    name = "peeker"

    def act(self, ctx):
        ctx.prices.import_price(ctx.t + 96)
        return 0.0, 0.0


def _cheat_run(job, view, idx, load, pv):
    """A cheating strategy: reads the raw price array one day ahead."""

    class Cheat(st.Strategy):
        name = "cheat"

        def act(self, ctx):
            ahead = view._imp[ctx.t + 96]
            return (ctx.cal.max_charge_kw * st.DT_H if ahead < 0.0 else 0.0), 0.0

    return st.simulate_month(Cheat(), idx, load, pv, view, CAL)


# AC-1 -------------------------------------------------------------------
def test_publication_boundary_is_13_local(fx):
    job = fx["job"]
    view = _view(job)
    day = FIX_START + timedelta(days=1)
    tomorrow_first = _local_idx(job, day + timedelta(days=1), 0)
    before = view.visible_until(_local_idx(job, day, 12, 45))
    at = view.visible_until(_local_idx(job, day, 13, 0))
    assert before == tomorrow_first  # D+1 hidden at 12:45
    assert at == _local_idx(job, day + timedelta(days=2), 0)  # D+1 visible at 13:00


def test_unpublished_price_raises(fx):
    job = fx["job"]
    idx, load, pv = _window(job, _local_idx(job, FIX_START + timedelta(days=2), 12, 45))
    with pytest.raises(st.LookaheadError):
        st.simulate_month(_Peeker(), idx, load, pv, _view(job), CAL)


def _poisoned(job, first_poisoned: int):
    imp = list(job["imp"])
    exp = list(job["exp"])
    for k in range(first_poisoned, len(imp)):
        imp[k], exp[k] = -1000.0, -1000.0
    return imp, exp


def _end_before_1300(job):
    d = FIX_START + timedelta(days=2)
    return d, _local_idx(job, d, 13, 0)


@pytest.mark.parametrize("make", [st.S0, st.S1, st.S2, _Legit])
def test_poisoned_future_price_does_not_change_causal_strategies(fx, make):
    job = fx["job"]
    day, end = _end_before_1300(job)
    idx, load, pv = _window(job, end)  # decisions up to 12:45 local
    poison_from = _local_idx(job, day + timedelta(days=1), 0)  # D+1: unpublished
    imp, exp = _poisoned(job, poison_from)
    clean = st.simulate_month(make(), idx, load, pv, _view(job), CAL)
    dirty = st.simulate_month(make(), idx, load, pv, _view(job, imp, exp), CAL)
    assert dirty.imp == clean.imp and dirty.soc == clean.soc


def test_poison_would_change_a_cheating_strategy(fx):
    job = fx["job"]
    day, end = _end_before_1300(job)
    idx, load, pv = _window(job, end)
    imp, exp = _poisoned(job, _local_idx(job, day + timedelta(days=1), 0))
    clean = _cheat_run(job, _view(job), idx, load, pv)
    dirty = _cheat_run(job, _view(job, imp, exp), idx, load, pv)
    assert dirty.soc != clean.soc  # the poison is effective when read illegally


def test_price_becomes_usable_exactly_at_publication(fx):
    job = fx["job"]
    day = FIX_START + timedelta(days=2)
    tomorrow = _local_idx(job, day + timedelta(days=1), 0)
    end = _local_idx(job, day, 14, 0)
    idx, load, pv = _window(job, end)
    imp, exp = _poisoned(job, tomorrow)
    clean = st.simulate_month(_Legit(), idx, load, pv, _view(job), CAL)
    dirty = st.simulate_month(_Legit(), idx, load, pv, _view(job, imp, exp), CAL)
    cut = idx.index(_local_idx(job, day, 13, 0))
    assert dirty.soc[:cut] == clean.soc[:cut]  # identical before publication
    assert dirty.soc != clean.soc  # legitimately different after 13:00


# AC-2 -------------------------------------------------------------------
@pytest.fixture(scope="module")
def month(fx):
    return rb.run_month(fx["job"])


@pytest.mark.parametrize("name", rb.STRATEGY_NAMES)
def test_end_soc_equal_or_residual_valued(month, name):
    r = month["strategies"][name]
    assert r["start_soc_kwh"] == pytest.approx(CAL.start_soc_kwh)
    if abs(r["end_soc_kwh"] - r["start_soc_kwh"]) > 0.1:
        assert not r["end_soc_equal"]
        avg = month["avg_import_price_eur_kwh"]
        assert r["residual_value_eur"] == pytest.approx(r["residual_kwh"] * avg)
        assert r["adjusted_cost_eur"] == pytest.approx(
            r["total_cost_eur"] - r["residual_value_eur"]
        )
    else:
        assert r["end_soc_equal"]


def test_perfect_foresight_ends_at_start_soc(month):
    r = month["strategies"]["R"]
    assert abs(r["end_soc_kwh"] - r["start_soc_kwh"]) < 1e-6


def test_a_residual_exists_for_some_causal_strategy(month):
    # Guards the test above: the fixture exercises the valued-residual branch.
    assert any(not month["strategies"][n]["end_soc_equal"] for n in ("S1", "S2"))


# AC-3 -------------------------------------------------------------------
@pytest.mark.parametrize("name", ["S0", "S1", "S2"])
def test_perfect_foresight_is_never_worse(month, name):
    s = month["strategies"]
    assert s["R"]["adjusted_cost_eur"] <= s[name]["adjusted_cost_eur"] + 1e-6


def test_strategies_are_not_all_equal(month):
    s = month["strategies"]
    assert s["S1"]["cycles"] > 0 and s["S0"]["cycles"] == 0
    assert s["S1"]["total_cost_eur"] < s["S0"]["total_cost_eur"]
    assert s["R"]["total_cost_eur"] < s["S2"]["total_cost_eur"]


# AC-4 -------------------------------------------------------------------
@pytest.mark.parametrize("name", rb.STRATEGY_NAMES)
def test_reserve_and_floor_hold_at_every_step(fx, name):
    job = fx["job"]
    idx, load, pv = job["idx"], job["load"], job["pv"]
    imp = [job["imp"][i] for i in idx]
    exp = [job["exp"][i] for i in idx]
    if name == "R":
        tr = st.perfect_foresight(load, pv, imp, exp, CAL)
    else:
        tr = st.simulate_month(
            rb.STRATEGY_CLASSES[name](), idx, load, pv, _view(job), CAL
        )
    assert len(tr.soc) == len(idx)
    floor = max(CAL.floor_kwh, CAL.reserve_kwh)
    assert all(floor - 1e-6 <= s <= CAL.capacity_kwh + 1e-6 for s in tr.soc)


def test_constraint_check_detects_violations():
    with pytest.raises(st.ConstraintViolation):
        st.check_soc(CAL.floor_kwh - 0.5, CAL)
    with pytest.raises(st.ConstraintViolation):  # above the floor, below the reserve
        st.check_soc((CAL.floor_kwh + CAL.reserve_kwh) / 2, CAL)
    with pytest.raises(st.ConstraintViolation):
        st.check_soc(CAL.capacity_kwh + 0.5, CAL)
    st.check_soc(CAL.reserve_kwh, CAL)


def test_greedy_request_beyond_the_reserve_is_clamped(fx):
    class Drain(st.Strategy):
        name = "drain"

        def act(self, ctx):
            return 0.0, 1000.0

    job = fx["job"]
    idx, load, pv = job["idx"][:96], job["load"][:96], job["pv"][:96]
    tr = st.simulate_month(Drain(), idx, load, pv, _view(job), CAL)
    assert min(tr.soc) == pytest.approx(CAL.reserve_kwh)


def test_calibration_validation(tmp_path):
    raw = json.loads(EXAMPLE.read_text())
    bad = {**raw, "reserve_frac": 0.05}  # reserve below the hard floor
    p = tmp_path / "c.json"
    p.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="floor_frac"):
        st.load_calibration(p)
    p.write_text(json.dumps({k: v for k, v in raw.items() if k != "capacity_kwh"}))
    with pytest.raises(ValueError, match="capacity_kwh"):
        st.load_calibration(p)


# Sensor presence, completeness, accounting ---------------------------------
def test_sensor_flag_marks_months_before_the_sensor(fx):
    bundle = {
        datetime(2026, 6, 25, tzinfo=UTC): {"ev_kwh": 1.0, "boiler_kwh": 0.0},
        datetime(2026, 9, 5, tzinfo=UTC): {"ev_kwh": 0.0, "boiler_kwh": 0.5},
    }
    starts = rb.sensor_starts(bundle, {})
    assert starts["airco"] is None  # never any data: not a gap
    assert rb.month_flags("2026-05", TZ, starts) == ["ev", "boiler"]
    assert rb.month_flags("2026-06", TZ, starts) == ["ev", "boiler"]  # starts mid-month
    assert rb.month_flags("2026-09", TZ, starts) == ["boiler"]
    assert rb.month_flags("2026-10", TZ, starts) == []
    forced = rb.sensor_starts(bundle, {"ev": datetime(2026, 7, 1, tzinfo=UTC)})
    assert rb.month_flags("2026-06", TZ, forced).count("ev") == 1


def _args(fx, out, **kw):
    ns = dict(  # noqa: C408
        bundle=str(fx["bundle_path"]),
        calibration=str(EXAMPLE),
        out=str(out),
        prices=str(rb.DEFAULT_PRICES),
        jobs=1,
        fixed_monthly=None,
        price_known_hour=13,
        sensor_start=None,
    )
    ns.update(kw)
    return type("A", (), ns)()


def test_partial_months_are_not_headline_and_gaps_counted(fx, tmp_path):
    res = rb.run(_args(fx, tmp_path / "o"))
    assert [m["month"] for m in res["monthly"]] == ["2026-04"]
    m = res["monthly"][0]
    assert not m["complete"] and not m["headline"]
    assert m["quarters_simulated"] + m["quarters_missing"] == st.month_quarters(
        "2026-04", TZ
    )
    assert res["annual"]["headline"]["S0"]["months"] == 0


def test_headline_excludes_sensor_gap_months(month):
    ok = {"complete": True, "sensor_gap_roles": [], "strategies": month["strategies"]}
    gap = {
        "complete": True,
        "sensor_gap_roles": ["ev"],
        "strategies": month["strategies"],
    }
    allm = rb.aggregate([ok, gap], lambda m: m["complete"])
    head = rb.aggregate(
        [ok, gap], lambda m: m["complete"] and not m["sensor_gap_roles"]
    )
    assert allm["S0"]["months"] == 2 and head["S0"]["months"] == 1
    assert allm["S0"]["total_cost_eur"] == pytest.approx(
        2 * head["S0"]["total_cost_eur"]
    )
    assert head["R"]["gap_to_perfect_foresight_eur"] == 0.0


def test_fixed_items_use_the_vat_inclusive_tax_reduction(month):
    # 5 fixture days: fixed = monthly fees - 628.69 EUR/year x days/365.
    r = month["strategies"]["S0"]
    t27 = rb._tariffs()
    assert t27.fixed_items(t27.load_regime()).tax_reduction_eur_year == pytest.approx(
        628.69, abs=0.01
    )
    assert r["fixed_eur"] < 0  # the reduction outweighs the fixed fee over 5 days


def test_parallel_months_equal_serial(fx, tmp_path):
    a = rb.run(_args(fx, tmp_path / "a", jobs=1))
    b = rb.run(_args(fx, tmp_path / "b", jobs=2))
    assert a == b


# Outputs, privacy (AC-5) -----------------------------------------------------
def test_outputs_are_aggregates_and_written(fx, tmp_path):
    res = rb.run(_args(fx, tmp_path / "o"))
    rb.write_outputs(res, tmp_path / "o")
    assert (
        json.loads((tmp_path / "o" / "results.json").read_text())["tariff_regime"]
        == "2027"
    )
    rows = list(csv.DictReader((tmp_path / "o" / "monthly.csv").open()))
    assert {r["strategy"] for r in rows} == set(rb.STRATEGY_NAMES)
    assert "timestamp" not in rows[0]
    assert (tmp_path / "o" / "annual.csv").exists()


def test_out_inside_git_tree_is_refused(fx):
    with pytest.raises(PrivacyError):
        rb.run(_args(fx, REPO / "benchmarks" / "2026-under-2027" / "out_run"))
    code = rb.main(
        [
            "--bundle",
            str(fx["bundle_path"]),
            "--calibration",
            str(EXAMPLE),
            "--out",
            str(REPO / "bm_out_refused"),
        ]
    )
    assert code == 2
    assert not (REPO / "bm_out_refused").exists()


def test_non_example_calibration_inside_git_is_refused(fx, tmp_path):
    inside = REPO / "benchmarks" / "2026-under-2027" / "config" / "tmp_private_cal.json"
    inside.write_text(EXAMPLE.read_text())
    try:
        with pytest.raises(PrivacyError):
            rb.run(_args(fx, tmp_path / "o", calibration=str(inside)))
    finally:
        inside.unlink()


def test_example_calibration_holds_only_generic_values():
    raw = json.loads(EXAMPLE.read_text())
    # documented keys the loader does not need (read by other scripts or notes)
    extra = {
        "_comment",
        "reserve_frac_winter",
        "reserve_winter_months",
        "end_soc_frac",
        "round_trip_efficiency",
        "wear_eur_per_kwh_throughput",
        "wear_basis",
    }
    assert set(raw) - {"flex"} - extra == set(st.Calibration.__dataclass_fields__)
    assert "NOT the household" in raw["_comment"]
    text = EXAMPLE.read_text()
    assert "sensor." not in text and "/" not in text.replace("Europe/Amsterdam", "")


# AC-6 -------------------------------------------------------------------
def test_nothing_under_custom_components_changed():
    """No commit of this benchmark changes the integration (custom_components)."""
    assert private_results.benchmark_commits_touching("custom_components") == []


def test_counter_glitch_quarter_is_dropped_and_counted(fx):
    bundle = {k: dict(v) for k, v in fx["bundle"].items()}
    glitch = sorted(bundle)[10]
    bundle[glitch]["house_load_kwh"] = 4000.0  # a counter jump, impossible in 15 min
    starts, market = rb.read_prices(rb.DEFAULT_PRICES)
    (job,) = rb.build_jobs(bundle, starts, market, CAL, None, 13)
    (clean,) = rb.build_jobs(fx["bundle"], starts, market, CAL, None, 13)
    assert job["implausible"] == 1
    assert len(job["idx"]) == len(clean["idx"]) - 1
    assert max(job["load"]) < 100


# AC-3
def test_negative_load_quarter_is_dropped_and_counted(fx):
    bundle = {k: dict(v) for k, v in fx["bundle"].items()}
    bad = sorted(bundle)[10]
    bundle[bad]["house_load_kwh"] = -20.15  # a quarter of an -80.6 kWh hour
    starts, market = rb.read_prices(rb.DEFAULT_PRICES)
    (job,) = rb.build_jobs(bundle, starts, market, CAL, None, 13)
    (clean,) = rb.build_jobs(fx["bundle"], starts, market, CAL, None, 13)
    assert job["negative_load"] == 1
    assert job["implausible"] == 0
    assert len(job["idx"]) == len(clean["idx"]) - 1
    assert min(job["load"]) >= 0
    assert clean["negative_load"] == 0


# AC-2
def test_spike_hour_in_the_source_data_drops_no_quarter(tmp_path):
    data = tmp_path / "data"
    ms.make(data, seed=7, start=FIX_START, days=FIX_DAYS)
    stats = json.loads((data / "statistics.json").read_text())
    stats["sensor.example_house_energy"][30]["change"] = 4653.0
    stats["sensor.example_house_energy"][50]["change"] = -80.6
    (data / "statistics.json").write_text(json.dumps(stats))
    bb.build(data, data / "ids.json", tmp_path / "out")
    starts, market = rb.read_prices(rb.DEFAULT_PRICES)
    bundle = rb.read_bundle(tmp_path / "out" / "bundle_15min.csv")
    (job,) = rb.build_jobs(bundle, starts, market, CAL, None, 13)
    (clean,) = rb.build_jobs(
        {k: dict(v) for k, v in rb.read_bundle(fx_bundle_path(tmp_path)).items()},
        starts,
        market,
        CAL,
        None,
        13,
    )
    assert job["implausible"] == 0
    assert job["negative_load"] == 0
    assert len(job["idx"]) == len(clean["idx"]) == FIX_DAYS * 96


def fx_bundle_path(tmp_path):
    data = tmp_path / "clean"
    ms.make(data, seed=7, start=FIX_START, days=FIX_DAYS)
    bb.build(data, data / "ids.json", tmp_path / "clean_out")
    return tmp_path / "clean_out" / "bundle_15min.csv"


# Shared inverter AC limit (D-0482) ----------------------------------------
KW = st.DT_H  # kWh per quarter for 1 kW
# neutral placeholder values (not the installation's): 10 kW port, 20 kWh battery
TEN_KW = dataclasses.replace(
    CAL,
    capacity_kwh=20.0,
    reserve_frac=0.30,
    max_charge_kw=10.0,
    max_discharge_kw=10.0,
    inverter_default_max_kw=10.0,
    inverter_ac_max_kw=10.0,
)


class _Request(st.Strategy):
    """Asks for a fixed charge/discharge every quarter, whatever the physics."""

    name = "request"

    def __init__(self, charge=0.0, discharge=0.0):
        self.want = (charge, discharge)

    def act(self, ctx):
        return self.want


def _one_quarter(strategy, pv_kw, load_kw, cal=TEN_KW, soc_frac=0.5):
    cal = dataclasses.replace(cal, start_soc_frac=soc_frac)
    job = {"starts": [datetime(2026, 4, 10, 12, 0, tzinfo=UTC)]}
    view = st.PriceView(job["starts"], [0.3], [0.1], TZ, 13)
    return st.simulate_month(strategy, [0], [load_kw * KW], [pv_kw * KW], view, cal)


@pytest.mark.parametrize(
    "strategy",
    [st.S1(), st.S2(), _Request(discharge=10 * KW)],
    ids=["S1", "S2", "request"],
)
def test_pv_6kw_and_10kw_discharge_request_is_capped_to_4kw(strategy):
    # PV 6 kW, load 20 kW (deficit 14 kW), a 10 kW discharge wanted, limit 10 kW.
    tr = _one_quarter(strategy, pv_kw=6.0, load_kw=20.0)
    assert tr.discharge[0] == pytest.approx(4.0 * KW)
    assert tr.curtail[0] == 0.0
    assert 6.0 * KW + tr.discharge[0] == pytest.approx(10.0 * KW)


def test_perfect_foresight_caps_discharge_at_4kw_next_to_6kw_pv():
    # One expensive quarter with PV 6 kW and a big load: R wants all the
    # discharge it can get; the SoC is only restored by cheap quarters around it.
    n = 3
    load = [0.0, 20.0 * KW, 0.0]
    pv = [0.0, 6.0 * KW, 0.0]
    imp = [0.05, 5.0, 0.05]
    exp = [0.0, 0.0, 0.0]
    tr = st.perfect_foresight(load, pv, imp, exp, TEN_KW)
    assert len(tr.soc) == n
    assert tr.discharge[1] == pytest.approx(4.0 * KW, abs=1e-6)


def test_curtail_only_when_the_battery_cannot_take_the_pv():
    full = _one_quarter(_Request(), pv_kw=12.0, load_kw=0.0, soc_frac=1.0)
    assert full.curtail[0] == pytest.approx(2.0 * KW)  # no room: PV above limit lost
    room = _one_quarter(st.S2(), pv_kw=12.0, load_kw=0.0, soc_frac=0.5)
    assert room.curtail[0] == pytest.approx(0.0)  # the excess charges the battery
    assert room.charge[0] >= 2.0 * KW - 1e-9
    assert room.imp[0] == 0.0


def test_grid_charge_is_capped_by_the_same_limit():
    tight = dataclasses.replace(TEN_KW, inverter_ac_max_kw=4.0)
    tr = _one_quarter(_Request(charge=10 * KW), pv_kw=0.0, load_kw=0.0, cal=tight)
    assert tr.charge[0] == pytest.approx(4.0 * KW)
    with_pv = _one_quarter(_Request(charge=10 * KW), pv_kw=3.0, load_kw=0.0, cal=tight)
    # PV 3 kW feeds the battery directly; AC grid charge adds up to the limit.
    assert with_pv.charge[0] == pytest.approx(7.0 * KW)
    assert abs(ac := 3.0 * KW - with_pv.charge[0]) <= 4.0 * KW + 1e-9, ac


def _port_series(tr, pv):
    return [
        st.ac_port(p, cu, c, d)
        for p, cu, c, d in zip(pv, tr.curtail, tr.charge, tr.discharge, strict=True)
    ]


@pytest.mark.parametrize("limit_kw", [3.0, 5.0])
def test_perfect_foresight_respects_the_ac_limit_every_quarter(fx, limit_kw):
    job = fx["job"]
    idx, load, pv = job["idx"], job["load"], job["pv"]
    imp = [job["imp"][i] for i in idx]
    exp = [job["exp"][i] for i in idx]
    cal = dataclasses.replace(CAL, inverter_ac_max_kw=limit_kw)
    tr = st.perfect_foresight(load, pv, imp, exp, cal)
    port = _port_series(tr, pv)
    assert len(port) == len(idx)
    assert all(abs(x) <= limit_kw * KW + 1e-6 for x in port)
    assert max(abs(x) for x in port) == pytest.approx(limit_kw * KW, abs=1e-6)  # binds
    # Mutation check: without the limit the same month breaks it.
    loose = st.perfect_foresight(
        load, pv, imp, exp, dataclasses.replace(CAL, inverter_ac_max_kw=100.0)
    )
    assert max(abs(x) for x in _port_series(loose, pv)) > limit_kw * KW + 1e-6


@pytest.mark.parametrize("name", ["S1", "S2"])
def test_causal_strategies_respect_the_ac_limit_every_quarter(fx, name):
    job = fx["job"]
    cal = dataclasses.replace(CAL, inverter_ac_max_kw=2.0, inverter_default_max_kw=5.0)
    view = st.PriceView(job["starts"], job["imp"], job["exp"], TZ, 13)
    tr = st.simulate_month(
        rb.STRATEGY_CLASSES[name](), job["idx"], job["load"], job["pv"], view, cal
    )
    assert all(abs(x) <= 2.0 * KW + 1e-6 for x in _port_series(tr, job["pv"]))
    assert sum(tr.curtail) > 0


def test_ac_limit_is_checked_and_required(tmp_path):
    tr = st.MonthTrace(charge=[0.0], discharge=[3.0], curtail=[0.0])
    with pytest.raises(st.ConstraintViolation):
        st.check_ac_port([3.0], tr, dataclasses.replace(CAL, inverter_ac_max_kw=4.0))
    raw = json.loads(EXAMPLE.read_text())
    assert "inverter_ac_max_kw" in raw
    p = tmp_path / "c.json"
    p.write_text(
        json.dumps({k: v for k, v in raw.items() if k != "inverter_ac_max_kw"})
    )
    with pytest.raises(ValueError, match="inverter_ac_max_kw"):
        st.load_calibration(p)


def test_curtailed_kwh_is_reported(month):
    assert all("curtailed_kwh" in r for r in month["strategies"].values())


# Tariff fix: 2027 profile for 2026 quarters, energy tax owed ----------------
def test_build_jobs_prices_2026_quarters_with_the_2027_profile(fx):
    # Through the real call site: build_jobs -> price_quarters.
    t27 = rb._tariffs()
    regime = t27.load_regime()
    _starts, market = rb.read_prices(rb.DEFAULT_PRICES)
    job = fx["job"]
    i = job["idx"][0]
    assert job["starts"][i].year == 2026
    imp, exp = job["imp"][i], job["exp"][i]
    probe = t27.price_quarters([market[i]], [datetime(2027, 6, 1, tzinfo=TZ)], regime)[
        0
    ]
    assert imp == pytest.approx(probe.import_price)
    assert exp == pytest.approx(probe.export_price)
    # Both markups are in: import above (m + tax) x 1.21, export above m.
    assert imp > (market[i] + regime.energy_tax_excl) * (1 + regime.vat) + 0.01
    assert exp > market[i]


def test_energy_tax_owed_uses_the_registry_rate(month):
    t27 = rb._tariffs()
    regime = t27.load_regime()
    for r in month["strategies"].values():
        assert r["energy_tax_owed_eur"] == pytest.approx(
            r["import_kwh"] * regime.energy_tax_excl * (1 + regime.vat)
        )
        assert r["energy_tax_owed_eur"] > 0
        assert r["tax_reduction_eur"] > 0
        assert r["reduction_exceeds_tax_owed"] == (
            r["tax_reduction_eur"] > r["energy_tax_owed_eur"]
        )


def test_reduction_exceeds_tax_owed_true_and_false_over_the_period(month):
    def scaled(factor):
        m = json.loads(json.dumps(month))
        for r in m["strategies"].values():
            r["energy_tax_owed_eur"] = factor * r["tax_reduction_eur"]
        return m

    low = rb.aggregate([scaled(0.5)], lambda m: True)  # tax owed below reduction
    high = rb.aggregate([scaled(2.0)], lambda m: True)  # tax owed above reduction
    assert all(a["reduction_exceeds_tax_owed"] for a in low.values())
    assert not any(a["reduction_exceeds_tax_owed"] for a in high.values())
    # Pro rata over the period: a high month and a low month net out by sums.
    mixed = rb.aggregate([scaled(0.5), scaled(2.0)], lambda m: True)
    assert not mixed["S0"]["reduction_exceeds_tax_owed"]  # 2.5 owed vs 2.0 credit
    # The run_month flag itself follows the fixture numbers.
    for r in month["strategies"].values():
        assert r["reduction_exceeds_tax_owed"] == (
            r["tax_reduction_eur"] > r["energy_tax_owed_eur"]
        )


def test_results_json_carries_the_tax_fields(fx, tmp_path):
    res = rb.run(_args(fx, tmp_path / "o"))
    rb.write_outputs(res, tmp_path / "o")
    data = json.loads((tmp_path / "o" / "results.json").read_text())
    for name in rb.STRATEGY_NAMES:
        s = data["monthly"][0]["strategies"][name]
        assert s["energy_tax_owed_eur"] > 0
        assert isinstance(s["reduction_exceeds_tax_owed"], bool)
        a = data["annual"]["complete_months"][name]
        assert "energy_tax_owed_eur" in a and "reduction_exceeds_tax_owed" in a


# DST through build_jobs and run_month (real call sites) ----------------------
def _dst_bundle(day: datetime, load_kwh: float):
    start = day.astimezone(UTC)
    end = (day + timedelta(days=1)).astimezone(UTC)
    n = int((end - start) / timedelta(minutes=15))
    starts = [start + timedelta(minutes=15 * i) for i in range(n)]
    bundle = {s: {"pv_kwh": 0.0, "house_load_kwh": load_kwh} for s in starts}
    return starts, bundle


@pytest.mark.parametrize(
    ("day", "count", "local_hours"),
    [
        (datetime(2026, 3, 29, tzinfo=TZ), 92, [h for h in range(24) if h != 2]),
        (datetime(2026, 10, 25, tzinfo=TZ), 100, list(range(24))),
    ],
)
def test_build_jobs_on_a_dst_day_keeps_starts_and_2027_prices(day, count, local_hours):
    t27 = rb._tariffs()
    regime = t27.load_regime()
    starts, bundle = _dst_bundle(day, 0.1)
    market = [0.05 + i / 1000 for i in range(len(starts))]  # non-flat
    (job,) = rb.build_jobs(bundle, list(starts), market, CAL, None, 13)
    assert job["month"] == f"{day.year}-{day.month:02d}"
    assert len(job["idx"]) == count
    assert job["starts"] == starts  # every quarter keeps its own start
    local = [job["starts"][i].astimezone(TZ) for i in job["idx"]]
    assert sorted({t.hour for t in local}) == local_hours
    assert sum(1 for t in local if t.hour == 2) == (8 if count == 100 else 0)
    for i in job["idx"]:
        (p,) = t27.price_quarters(
            [market[i]], [datetime(2027, 6, 1, tzinfo=TZ)], regime
        )
        assert job["imp"][i] == pytest.approx(p.import_price)
        assert job["exp"][i] == pytest.approx(p.export_price)
    # Pinned literal, quarter 0 (market 0.05): 2027 markups included.
    assert job["imp"][0] == pytest.approx(0.1851542, abs=1e-9)
    assert job["exp"][0] == pytest.approx(0.06815, abs=1e-12)


@pytest.mark.parametrize(
    ("load_kwh", "exceeds"),
    [(0.001, True), (1.5, False)],
)
def test_run_month_reduction_exceeds_tax_owed_real_cases(load_kwh, exceeds):
    # Spring DST day, 92 quarters. Tiny load: the pro rata reduction (628.69 x
    # 92/96/365) is above the tax owed. 1.5 kWh/quarter: the tax owed is far
    # above the reduction for every strategy.
    t27 = rb._tariffs()
    regime = t27.load_regime()
    starts, bundle = _dst_bundle(datetime(2026, 3, 29, tzinfo=TZ), load_kwh)
    market = [0.05 + i / 1000 for i in range(len(starts))]
    (job,) = rb.build_jobs(bundle, list(starts), market, CAL, None, 13)
    res = rb.run_month(job)
    reduction = t27.fixed_items(regime).tax_reduction_eur_year * 92 / 96 / 365
    names = ("S0", "S1", "S2") if exceeds else rb.STRATEGY_NAMES
    for name in names:
        r = res["strategies"][name]
        assert r["tax_reduction_eur"] == pytest.approx(reduction)
        assert r["energy_tax_owed_eur"] == pytest.approx(
            r["import_kwh"] * regime.energy_tax_excl * (1 + regime.vat)
        )
        assert r["reduction_exceeds_tax_owed"] is exceeds
    agg = rb.aggregate([res], lambda m: True)
    assert agg["S0"]["reduction_exceeds_tax_owed"] is exceeds
