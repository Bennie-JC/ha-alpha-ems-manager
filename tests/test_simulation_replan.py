"""Hourly re-plan harness: horizon, no lookahead, determinism, variant series."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("numpy", reason="the harness needs numpy")
pytest.importorskip("highspy", reason="the harness needs highspy")

from tools.simulation import replan, run
from tools.simulation.assumptions import Assumptions
from tools.simulation.bundle import Bundle, load_bundle

FIXTURE = Path(__file__).parent / "fixtures" / "simulation" / "bundle.csv"
T = 30  # a decision hour in the middle of the fixture (2026-01-02 06:00 UTC)


def _assumptions(**kw) -> Assumptions:
    return Assumptions(capacity_kwh=10.0, horizon_h=48, **kw)


def _mutate(bundle: Bundle, start: int, **cols: float) -> Bundle:
    rows = list(bundle.rows)
    for i in range(start, len(rows)):
        rows[i] = dataclasses.replace(rows[i], **cols)
    return dataclasses.replace(bundle, rows=tuple(rows))


@pytest.fixture(scope="module")
def bundle() -> Bundle:
    return load_bundle(FIXTURE)


def _cli(out: Path, *extra: str) -> int:
    return run.main(
        [
            "--bundle",
            str(FIXTURE),
            "--out",
            str(out),
            "--capacity-kwh",
            "10",
            "--max-hours",
            "6",
            *extra,
        ]
    )


def test_cli_writes_results_and_assumptions_outside_repo(tmp_path):
    assert _cli(tmp_path / "o", "--seed", "3") == 0
    results = json.loads((tmp_path / "o" / "results.json").read_text())
    assert (tmp_path / "o" / "assumptions.json").is_file()
    assert results["results"]["hours_simulated"] == 6
    assert results["horizon_h"] == 48
    assert results["results"]["solve_failures"] == 0


def test_cli_refuses_out_inside_git_tree(capsys):
    root = Path(__file__).resolve().parents[1]
    assert _cli(root / "tmp_sim_out") == 2
    assert not (root / "tmp_sim_out").exists()


def test_each_replan_uses_48h_and_executes_first_hour_only(bundle):
    rp = replan.Replanner(bundle, _assumptions())
    problem = rp.problem(T, 5.0)
    assert problem.steps == 48
    assert len(problem.load_kwh) == len(problem.import_price) == 48
    out = replan.run_replan(bundle, _assumptions(), max_hours=4)
    assert len(out["hours"]) == 4  # one executed hour per solve
    # the executed hour is settled on actuals: no net flow beyond load - pv +- plan
    first = out["hours"][0]
    r0 = bundle.rows[0]
    net = r0.actual_load_kwh - r0.actual_pv_kwh + first["charge_ac_kwh"]
    net -= first["discharge_ac_kwh"]
    assert out["results"]["imported_kwh"] >= max(net, 0.0) - 1e-9


def test_horizon_is_cut_at_the_end_of_the_bundle(bundle):
    rp = replan.Replanner(bundle, _assumptions())
    assert rp.problem(len(bundle.rows) - 5, 5.0).steps == 5


def test_no_lookahead_future_actuals_do_not_change_decision(bundle):
    a = _assumptions()
    base = replan.run_replan(bundle, a, max_hours=T + 1)
    changed = _mutate(bundle, T + 1, actual_load_kwh=9.0, actual_pv_kwh=0.0)
    other = replan.run_replan(changed, a, max_hours=T + 1)
    assert other["hours"] == base["hours"]
    # the same holds for the Problem handed to the LP at T
    soc = 5.0
    p1 = replan.Replanner(bundle, a).problem(T, soc)
    p2 = replan.Replanner(changed, a).problem(T, soc)
    assert list(p1.load_kwh) == list(p2.load_kwh)
    assert list(p1.pv_kwh) == list(p2.pv_kwh)


def test_actual_of_the_executed_hour_settles_but_does_not_plan(bundle):
    a = _assumptions()
    changed = _mutate(bundle, 0, actual_load_kwh=7.0)
    p1 = replan.Replanner(bundle, a).problem(0, 5.0)
    p2 = replan.Replanner(changed, a).problem(0, 5.0)
    assert list(p1.load_kwh) == list(p2.load_kwh)
    r1 = replan.run_replan(bundle, a, max_hours=1)["results"]
    r2 = replan.run_replan(changed, a, max_hours=1)["results"]
    assert r2["imported_kwh"] > r1["imported_kwh"]


def test_prices_beyond_known_horizon_never_enter_the_problem(bundle):
    a = _assumptions()
    t = 6  # 06:00: tomorrow not yet known (before 13:00)
    limit = replan.known_until(bundle.rows[t].timestamp, 13)
    assert limit == datetime(2026, 1, 2, tzinfo=UTC)
    hidden = [i for i, r in enumerate(bundle.rows) if r.timestamp >= limit]
    rows = list(bundle.rows)
    for i in hidden:
        rows[i] = dataclasses.replace(
            rows[i], import_price_eur_kwh=99.0, export_price_eur_kwh=98.0
        )
    changed = dataclasses.replace(bundle, rows=tuple(rows))
    p1 = replan.Replanner(bundle, a).problem(t, 5.0)
    p2 = replan.Replanner(changed, a).problem(t, 5.0)
    assert list(p1.import_price) == list(p2.import_price)
    assert list(p1.export_price) == list(p2.export_price)
    assert max(p2.import_price) < 90
    # after 13:00 tomorrow becomes visible
    p3 = replan.Replanner(changed, a).problem(14, 5.0)
    assert max(p3.import_price) == 99.0


def test_known_until_switches_at_the_configured_hour():
    d = datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert replan.known_until(d, 13) == datetime(2026, 1, 2, tzinfo=UTC)
    d = datetime(2026, 1, 1, 13, tzinfo=UTC)
    assert replan.known_until(d, 13) == datetime(2026, 1, 3, tzinfo=UTC)


def test_same_seed_is_byte_identical_and_other_noise_seed_differs(tmp_path):
    for name in ("a", "b"):
        assert _cli(tmp_path / name, "--seed", "5", "--noise-sigma", "0.3") == 0
    assert _cli(tmp_path / "c", "--seed", "6", "--noise-sigma", "0.3") == 0
    ra = (tmp_path / "a" / "results.json").read_bytes()
    assert ra == (tmp_path / "b" / "results.json").read_bytes()
    assert ra != (tmp_path / "c" / "results.json").read_bytes()


def test_no_noise_run_ignores_the_seed(tmp_path):
    assert _cli(tmp_path / "a", "--seed", "1") == 0
    assert _cli(tmp_path / "b", "--seed", "2") == 0
    a = json.loads((tmp_path / "a" / "results.json").read_text())
    b = json.loads((tmp_path / "b" / "results.json").read_text())
    assert a["results"] == b["results"]


def test_results_include_end_soc_and_soc_corrected_net(bundle):
    low = replan.run_replan(
        bundle, _assumptions(end_soc_value_eur_kwh=0.0), max_hours=8
    )
    high = replan.run_replan(
        bundle, _assumptions(end_soc_value_eur_kwh=0.2), max_hours=8
    )
    r = high["results"]
    assert "end_soc_kwh" in r and "soc_corrected_net_eur" in r
    assert low["results"]["soc_corrected_net_eur"] == pytest.approx(
        low["results"]["net_eur"]
    )
    start = 10.0 * 0.5
    assert r["soc_corrected_net_eur"] == pytest.approx(
        r["net_eur"] + 0.2 * (r["end_soc_kwh"] - start)
    )


def test_alternative_forecast_load_changes_only_the_forecast_hours(bundle):
    a = _assumptions()
    rp0 = replan.Replanner(bundle, a)
    base = rp0.problem(T, 5.0)
    variant = [r.forecast_load_kwh for r in bundle.rows]
    for i in range(T + 1, len(variant)):
        variant[i] += 1.5
    rp1 = replan.Replanner(bundle, a, forecast_load=variant)
    alt = rp1.problem(T, 5.0)
    assert alt.load_kwh[0] == base.load_kwh[0]  # hour t is unchanged
    for k in range(1, 48):
        assert alt.load_kwh[k] == pytest.approx(base.load_kwh[k] + 1.5)
    assert list(alt.pv_kwh) == list(base.pv_kwh)
    # past hours never enter the window: a change before t has no effect
    past = list(variant)
    past[T - 1] += 50
    assert list(
        replan.Replanner(bundle, a, forecast_load=past).problem(T, 5.0).load_kwh
    ) == list(alt.load_kwh)
    # actuals still settle the executed hour
    out = replan.run_replan(bundle, a, forecast_load=variant, max_hours=3)
    assert out["results"]["hours_simulated"] == 3


def test_forecast_load_length_is_checked(bundle):
    with pytest.raises(replan.ReplanError):
        replan.Replanner(bundle, _assumptions(), forecast_load=[1.0])


def test_report_names_the_four_quantities_and_the_export_basis(tmp_path):
    assert _cli(tmp_path / "o", "--seed", "3") == 0
    results = json.loads((tmp_path / "o" / "results.json").read_text())["results"]
    assert results["export_basis"] == "net_grid"
    assert "negative=export" in results["balance_basis"]
    rows = results["hourly_balance"]
    assert len(rows) == 6
    for row in rows:
        assert set(row) == {"hour", "battery_kw", "pv_kw", "house_kw", "net_grid_kw"}
        total = row["battery_kw"] + row["pv_kw"] - row["house_kw"]
        assert total == pytest.approx(-row["net_grid_kw"], abs=1e-4)
