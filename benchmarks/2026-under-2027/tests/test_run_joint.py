"""Tests of the joint battery + boiler runner on a tiny synthetic bundle.

Synthetic data only (no household data); the fictional example calibration, as a
stand-in canonical file from ``BENCH_CALIBRATION`` for the CLI run (the real file
is kept outside git); the clock is never read (all timestamps are fixed inputs).
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BASE / "runners"))
sys.path.insert(0, str(_BASE / "scripts"))

import calibration_source as cs  # noqa: E402
import run_joint as rj  # noqa: E402
from calibration_fixtures import install_fake_canonical  # noqa: E402

from tools.simulation import privacy  # noqa: E402
from tools.simulation.privacy import PrivacyError  # noqa: E402

CAL_FILE = cs.EXAMPLE  # fictional values; the canonical file is outside git
CAL = json.loads(CAL_FILE.read_text())
COLS = (
    "timestamp,pv_kwh,house_load_kwh,house_metered_kwh,base_load_kwh,ev_kwh,"
    "boiler_kwh,airco_kwh,grid_import_kwh,grid_export_kwh,temp_c,simulated"
)


def write_bundle(path: Path) -> None:
    """Mon 2026-01-05 00:00 local to Thu 2026-01-08 23:45 local, boiler from Tuesday."""
    start = datetime(2026, 1, 4, 23, 0, tzinfo=UTC)
    rows = []
    for q in range(4 * 96):
        ts = start + timedelta(minutes=15 * q)
        hour = (ts.hour + 1) % 24
        pv = 0.05 if 10 <= hour < 15 else 0.0
        base = 0.12 + (0.1 if 17 <= hour < 21 else 0.0)
        boiler = 0.03 if q >= 96 and 6 <= hour < 9 else 0.0
        vals = [pv, base + boiler, "", base, 0.0, boiler, 0.0, "", "", 5.0, 0]
        rows.append([ts.strftime("%Y-%m-%dT%H:%M:%SZ"), *vals])
    with path.open("w", newline="") as fh:
        fh.write(COLS + "\n")
        csv.writer(fh, lineterminator="\n").writerows(rows)


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("joint")
    write_bundle(tmp / "bundle.csv")
    out = tmp / "out"
    with pytest.MonkeyPatch.context() as mp:
        # no --calibration: the canonical file comes from BENCH_CALIBRATION
        cal = install_fake_canonical(mp, tmp)
        rc = rj.main(["--bundle", str(tmp / "bundle.csv"), "--out", str(out)])
        sha = cs.sha256(cal)
    assert rc == 0
    assert sha == cs.sha256(CAL_FILE)  # the stand-in is a byte copy of the example
    return json.loads((out / "results.json").read_text())


def test_calibration_file_is_recorded_with_its_sha256(result):
    assert result["calibration_file"] == cs.CANONICAL_LABEL
    assert (
        result["calibration_sha256"]
        == hashlib.sha256(CAL_FILE.read_bytes()).hexdigest()
    )
    a = result["assumptions"]
    assert (a["reserve_frac_winter"], a["reserve_frac_other"]) == (
        CAL["reserve_frac_winter"],
        CAL["reserve_frac"],
    )
    # absolute battery/grid values, efficiency and wear are installation data:
    # only the calibration sha256 identifies them (D-0488)
    for key in (
        "capacity_kwh",
        "max_charge_kw",
        "grid_limit_kw",
        "efficiency_one_way",
        "wear_eur_per_dc_kwh",
        "end_soc_target_kwh",
    ):
        assert key not in a, key


def test_one_timeline_start_and_end_state(result):
    cal = result["annual"]["totals"]
    months = result["monthly"]
    assert len(months) == 1  # one reporting month of the one trace
    start = CAL["start_soc_frac"] * CAL["capacity_kwh"]
    for name in rj.NAMES:
        t = cal[name]
        assert t["start_soc_kwh"] == pytest.approx(start)
        assert t["tank_start_th"] == pytest.approx(
            result["assumptions"]["flex"]["tank_start_th"]
        )
        assert months[0]["strategies"][name]["start_soc_kwh"] == t["start_soc_kwh"]
    pf = cal["J_perfect_foresight_theoretical"]
    assert pf["end_soc_kwh"] == pytest.approx(start, abs=1e-6)  # equal state, LP
    assert pf["tank_end_th"] == pytest.approx(pf["tank_start_th"], abs=1e-6)


def test_boiler_comfort_and_energy_constraints(result):
    cap = result["assumptions"]["flex"]["tank_capacity_th"]
    for name in rj.NAMES:
        t = result["annual"]["totals"][name]
        assert 0.0 <= t["tank_min_th"] <= t["tank_max_th"] <= cap + 1e-6
        assert t["comfort_shortfall_kwh_th"] < 0.2
        assert t["legionella_weeks_done"] == t["legionella_weeks"] == 1
        assert t["legionella_shortfall_kwh"] == pytest.approx(0.0, abs=0.01)
        # energy: the executed boiler energy holds the one legionella cycle
        assert t["boiler_kwh"] >= result["assumptions"]["flex"]["legionella_kwh"] - 0.01
    assert (
        result["strategies"]["J_perfect_foresight_theoretical"]["theoretical"] is True
    )


def test_causal_never_beats_perfect_foresight_with_equal_end_states(result):
    t = result["annual"]["totals"]
    assert (
        t["J_causal"]["adjusted_cost_eur"]
        >= t["J_perfect_foresight_theoretical"]["adjusted_cost_eur"]
    )


def test_hard_end_soc_of_both_strategies_is_the_start_soc(result):
    assert result["assumptions"]["end_condition"] == "hard"
    for name in rj.NAMES:
        t = result["annual"]["totals"][name]
        end = CAL["start_soc_frac"] * CAL["capacity_kwh"]
        assert t["end_soc_kwh"] == pytest.approx(end, abs=1e-6)
        assert t["residual_kwh"] == pytest.approx(0.0, abs=1e-6)


def test_soc_stays_inside_floor_and_capacity(result):
    for name in rj.NAMES:
        t = result["annual"]["totals"][name]
        assert t["min_soc_kwh"] >= CAL["floor_frac"] * CAL["capacity_kwh"] - 1e-6


def test_forecast_reads_only_the_past():
    series = list(range(400))
    # quarter 300 forecast at t=200: only entries with index < 200 can contribute
    v = rj._fc(series, 300, 200, 3)
    assert v == pytest.approx((108 + 12) / 2)
    assert rj._fc([1.0] * 10, 5, 3, 3) == 0.0  # no full day before t: no forecast
    changed = [x if i < 200 else -999.0 for i, x in enumerate(series)]
    assert rj._fc(changed, 300, 200, 3) == v  # values at or after t are never read


def test_check_flex_rejects_an_overfilled_tank():
    from run_joint import JointTrace, check_flex

    spec = rj.fl.load_flex_spec(CAL_FILE)
    tr = JointTrace(boiler=[1.0, 1.0], leg=[0.0, 0.0], tank_start=0.0)
    with pytest.raises(AssertionError):
        check_flex(tr, spec, [0.0, 0.0], [True, True], {}, [0.0, 0.0])


def test_result_passes_the_unmodified_privacy_check(result):
    privacy.check_sim_output(result)
    with pytest.raises(PrivacyError):
        privacy.check_sim_output({**result, "household_profile": [1.0]})


def test_main_refuses_a_calibration_that_is_not_the_canonical_file(
    tmp_path, monkeypatch
):
    other = tmp_path / "cal.json"
    other.write_text(CAL_FILE.read_text().replace("10.0", "12.0"))
    write_bundle(tmp_path / "b.csv")
    out = ["--out", str(tmp_path / "o")]
    monkeypatch.delenv(cs.ENV_VAR, raising=False)
    with pytest.raises(SystemExit, match="no calibration file given"):
        rj.main(["--bundle", str(tmp_path / "b.csv"), *out])
    with pytest.raises(SystemExit, match="does not exist"):
        rj.main(["--bundle", "b", "--calibration", str(tmp_path / "x.json"), *out])
    with pytest.raises(SystemExit, match="not the canonical"):
        rj.main(
            [
                "--bundle",
                str(tmp_path / "b.csv"),
                "--calibration",
                str(other),
                "--out",
                str(tmp_path / "o"),
            ]
        )


def _discharge_at_price(price: float) -> float:
    """Total discharge of a two-quarter LP with a flat import price and no PV."""
    cal = rj.st.load_calibration(CAL_FILE)
    spec = rj.fl.load_flex_spec(CAL_FILE)
    sol = rj.joint_lp(
        pv=[0.0, 0.0],
        base=[0.5, 0.5],
        imp_p=[price, price],
        exp_p=[0.0, 0.0],
        soc0=cal.start_soc_kwh,
        lo_soc=[cal.reserve_kwh] * 2,
        cal=cal,
        spec=spec,
        tank0=0.0,
        tank_end=0.0,
        tank_on=[False, False],
        draw=[0.0, 0.0],
        weeks=[],
        soc_terminal=("slope", 0.0),
        tank_terminal="min",
    )
    return sum(sol["d"])


def test_lp_prices_wear_on_discharge_only_at_the_full_rate():
    # discharging saves `price` per AC kWh and costs wear / eff_discharge
    full = CAL["wear_eur_per_dc_kwh"] / CAL["eff_discharge"]
    assert _discharge_at_price(0.9 * full) == pytest.approx(0.0, abs=1e-9)
    assert _discharge_at_price(1.1 * full) > 0.4  # worth it above the full rate
    # (a half-rate-per-leg LP, as the old adapter error, would discharge at 0.9 x)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("env")
    write_bundle(tmp / "bundle.csv")
    cal = rj.st.load_calibration(CAL_FILE)
    spec = rj.fl.load_flex_spec(CAL_FILE)
    bundle = rj.rb.read_bundle(tmp / "bundle.csv")
    p_starts, p_market = rj.rb.read_prices(rj.rb.DEFAULT_PRICES)
    jobs = rj.rb.build_jobs(bundle, p_starts, p_market, cal, None, 13)
    whole = dict(jobs[0])
    for k in ("idx", "load", "pv"):
        whole[k] = [x for j in jobs for x in j[k]]
    whole["winter_frac"], whole["winter_months"] = rj.rc.winter_rule(CAL_FILE)
    sub = {p_starts[i]: bundle[p_starts[i]] for i in whole["idx"]}
    return rj.Env(whole, spec, sub)


def test_terminal_constraint_holds_and_the_option_is_off_before_the_last_horizon(env):
    hard, meta = rj.run_causal(env, hard_end=True)
    free, _ = rj.run_causal(env, hard_end=False)
    assert hard.soc[-1] == pytest.approx(env.cal.start_soc_kwh, abs=1e-6)
    assert meta["fallbacks"]["soc_min_tank_min"] == 0
    assert sum(meta["fallbacks"].values()) > 0
    # without the option the end state is free (here it is not the start SoC) ...
    assert abs(free.soc[-1] - env.cal.start_soc_kwh) > 1e-3
    # ... and the quarters before the last horizon are identical in both modes
    m = env.n - 48 * 4
    assert m > 0
    for field in ("charge", "discharge", "boiler", "leg", "imp", "exp"):
        assert getattr(hard, field)[:m] == getattr(free, field)[:m]
