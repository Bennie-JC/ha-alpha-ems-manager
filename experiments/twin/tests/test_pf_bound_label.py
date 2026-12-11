"""``--pf-eff-mode``, the MILP gap forwarding and the checked ``bound_label`` of perfect_foresight_lp."""

import json

import numpy as np
import pytest
from twin import run
from twin.run import bound_label, bands_vs_top, build_parser, build_strategy, pf_binary
from twin.strategies import lp as lp_mod
from twin.strategies.lp import TIEBREAK_EUR, PerfectForesightLP, solve_schedule

OK = {
    "scenario": "2027",
    "lp_window_days": 0,
    "statuses": {"Optimal"},
    "mip_rel_gap": 1e-9,
    "same_physics": True,
    "bands_vs_top_ok": True,
    "tiebreak_ok": True,
}


def parse(*extra):
    return build_parser().parse_args(["--out", "/tmp/x", *extra])


def test_all_conditions_true_is_upper_bound():
    label, checks = bound_label(**OK)
    assert label == "upper-bound" and all(v is True for v in checks.values())


@pytest.mark.parametrize(
    "key,bad",
    [
        ("scenario", "2026"),
        ("lp_window_days", 3),
        ("statuses", {"Optimal", "Time limit reached"}),
        ("statuses", {"Time limit reached"}),
        ("mip_rel_gap", 1e-4),
        ("same_physics", False),
        ("bands_vs_top_ok", False),
        ("bands_vs_top_ok", None),
        ("tiebreak_ok", False),
        ("tiebreak_ok", None),
    ],
)
def test_each_failing_condition_gives_near_upper_bound(key, bad):
    label, checks = bound_label(**{**OK, key: bad})
    assert label == "near-upper-bound"
    assert not all(v is True for v in checks.values())


def test_exact_lp_gap_none_counts_as_satisfied():
    assert bound_label(**{**OK, "mip_rel_gap": None})[0] == "upper-bound"


def test_same_physics_alone_is_not_enough():
    # a top run has no bands-vs-top comparison
    label, checks = bound_label(
        scenario="2027", lp_window_days=0, statuses={"Optimal"}, mip_rel_gap=None, same_physics=True
    )
    assert label == "near-upper-bound" and checks["bands_not_worse_than_top"] is None


def test_pf_eff_mode_bands_implies_binary(week, battery, tariff):
    assert pf_binary(parse()) is False
    assert pf_binary(parse("--pf-eff-mode", "top")) is False
    assert pf_binary(parse("--lp-binary")) is True
    args = parse("--pf-eff-mode", "bands")
    assert args.lp_binary is False and pf_binary(args) is True
    strat = build_strategy("perfect_foresight_lp", week, tariff, battery, args)
    assert strat._binary is True and strat._eff_mode == "bands" and strat._mip_gap == 1e-9
    top = build_strategy("perfect_foresight_lp", week, tariff, battery, parse())
    assert top._binary is False and top._eff_mode == "top" and top._mip_gap is None


def test_mip_gap_forwarded_only_when_given(monkeypatch, week, battery, tariff):
    seen = []

    def stub(*a, **kw):
        seen.append(kw)
        n = len(a[0])
        return np.zeros(n), np.zeros(n), {"status": "Optimal", "solve_time_s": 0.0, "objective": 0.0, "simultaneous_steps": 0, "tiebreak_eur": 0.0}

    monkeypatch.setattr(lp_mod, "solve_schedule", stub)
    for gap in (None, 1e-9):
        PerfectForesightLP(week, tariff, battery, mip_gap=gap)._solve_from(0, 1.0)
    assert "mip_gap" not in seen[0] and seen[1]["mip_gap"] == 1e-9


def test_gap_reaches_highs_option(monkeypatch):
    import highspy

    opts = {}
    orig = highspy.Highs.setOptionValue

    def spy(self, name, value):
        opts[name] = value
        return orig(self, name, value)

    monkeypatch.setattr(highspy.Highs, "setOptionValue", spy)
    from twin.battery import BatteryParams
    from twin.tariff import TariffParams

    args = (np.array([1.0, 1.0]), np.zeros(2), np.full(2, 0.3), np.full(2, 0.05), np.full(2, 2025), 5.0)
    for gap, want in ((None, 1e-4), (1e-9, 1e-9)):
        kw = {} if gap is None else {"mip_gap": gap}
        solve_schedule(*args, BatteryParams(), TariffParams.scenario("2027"), binary=True, **kw)
        assert opts["mip_rel_gap"] == want


def test_tiebreak_sums_over_band_columns():
    # two charge band columns and one discharge column; per-step power is the sum over bands
    c_bands = [np.array([1.0, 0.0, 0.5]), np.array([0.0, 2.0, 0.0])]
    d_bands = [np.array([0.0, 0.0, 1.5])]
    cur = np.array([0.0, 0.25, 0.0])
    c, d = sum(c_bands), sum(d_bands)
    expected = TIEBREAK_EUR * (1.0 + 2.0 + 0.5 + 1.5 + 0.25)
    assert TIEBREAK_EUR * float(c.sum() + d.sum() + cur.sum()) == pytest.approx(expected)


def test_solver_tiebreak_matches_objective_split():
    from twin.battery import BatteryParams
    from twin.tariff import TariffParams

    bat = BatteryParams(capacity_kwh=10.0, degradation_eur_kwh=0.0, standby_w=0.0)
    load = np.array([0.2, 3.0, 0.2, 3.0])
    p_imp = np.array([0.1, 0.5, 0.1, 0.5])
    args = (load, np.zeros(4), p_imp, np.full(4, 0.0), np.full(4, 2025), bat.initial_soc_kwh)
    c, d, info = solve_schedule(*args, bat, TariffParams.scenario("2027"), binary=True, mip_gap=1e-9)
    assert info["tiebreak_eur"] == pytest.approx(TIEBREAK_EUR * (c.sum() + d.sum()))
    assert info["tiebreak_eur"] > 0


def test_bands_vs_top_comparison():
    top = {"total_cost_eur": 10.0, "soc_adjusted_total_eur": 10.0, "end_soc_kwh": 2.0, "lp_objective_eur": 9.0, "lp_tiebreak_eur": 0.5}
    worse = {**top, "total_cost_eur": 10.5, "soc_adjusted_total_eur": 10.5, "lp_objective_eur": 9.8, "lp_tiebreak_eur": 0.4}
    assert bands_vs_top(worse, top) == (False, True)
    better = {**top, "total_cost_eur": 9.0, "soc_adjusted_total_eur": 9.0, "lp_objective_eur": 8.0}
    assert bands_vs_top(better, top) == (True, False)
    # different terminal SoC: the SoC-adjusted total decides
    other = {**worse, "end_soc_kwh": 3.0, "soc_adjusted_total_eur": 9.0}
    assert bands_vs_top(other, top)[0] is True


def run_main(tmp_path, monkeypatch, week_fc, *extra):
    monkeypatch.setattr(run, "load_data", lambda *a, **k: week_fc)  # synthetic CLI frames carry no forecasts
    out = tmp_path / "o"
    run.main(["--data", "synthetic", "--year", "2025", "--out", str(out), "--window", "2025-06-03:2025-06-03", "--strategies", "no_battery,perfect_foresight_lp,ems_lp", *extra])
    return json.loads((out / "summary.json").read_text())["strategies"]


@pytest.mark.parametrize("same,label", [(True, "upper-bound"), (False, "near-upper-bound")])
def test_ems_lp_label_unchanged(tmp_path, monkeypatch, week_fc, same, label):
    s = run_main(tmp_path, monkeypatch, week_fc, *(["--same-physics"] if same else []))
    assert s["ems_lp"]["bound_label"] == label
    assert s["perfect_foresight_lp"]["bound_label"] == "near-upper-bound"  # top run: never a bound
    assert s["perfect_foresight_lp"]["bound_checks"]["bands_not_worse_than_top"] is None
    assert s["perfect_foresight_lp"]["pf_statuses"] == ["Optimal"]


def test_bands_run_writes_checks_and_respects_2026(tmp_path, monkeypatch, week_fc):
    s = run_main(tmp_path, monkeypatch, week_fc, "--pf-eff-mode", "bands", "--same-physics", "--scenario", "2026")
    pf = s["perfect_foresight_lp"]
    assert pf["bound_label"] == "near-upper-bound" and pf["bound_checks"]["scenario_not_2026"] is False
    assert pf["pf_eff_mode"] == "bands" and pf["pf_mip_gap"] == 1e-9
    assert pf["bound_checks"]["bands_not_worse_than_top"] is not None


def test_bands_vs_top_fixture_2027(tmp_path, monkeypatch, week_fc):
    s = run_main(tmp_path, monkeypatch, week_fc, "--pf-eff-mode", "bands", "--same-physics")
    pf = s["perfect_foresight_lp"]
    assert pf["bound_checks"]["scenario_not_2026"] is True
    assert pf["bound_checks"]["all_solves_optimal"] is True
    assert pf["bound_label"] == "upper-bound" and all(v is True for v in pf["bound_checks"].values())
