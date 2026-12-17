"""Scenario comparison: variants, reconciliation, the 0.3515 vs 0.345 tie, guards.

Synthetic data only."""

import numpy as np
import pandas as pd
import pytest
from twin import scenario_compare as sc_mod
from twin.battery import BatteryParams
from twin.ems_core import load_ems
from twin.private_run import check_output

FIELDS = ("net_eur", "throughput_kwh", "wear_eur", "terminal_eur", "end_soc_kwh")


@pytest.fixture(scope="module")
def tie():
    return sc_mod.preset("tie_3515_345")


@pytest.fixture(scope="module")
def result(tie):
    return sc_mod.compare(tie, margin=0.01)


def test_six_variants_report_every_field(result):
    assert len(result["variants"]) == 6
    for v in result["variants"].values():
        assert v["status"] == "ok"
        assert all(isinstance(v[f], float) for f in FIELDS)


def test_net_reconciles_with_cash_terminal_wear(result):
    for v in result["variants"].values():
        assert v["net_eur"] == pytest.approx(
            v["cash_eur"] + v["terminal_eur"] - v["wear_eur"], abs=1e-9
        )


def test_plain_net_equals_negative_lp_objective(tie):
    """Without netting and margin the LP objective is minus the net EUR."""
    opt = load_ems("optimizer")
    b = BatteryParams()
    problem, terminal = sc_mod._problem(tie, b, b.degradation_eur_kwh, False, 0.0)
    plan = sc_mod._solve(opt, problem)
    net = sc_mod._settle(tie, plan, b, terminal, b.degradation_eur_kwh, False)[
        "net_eur"
    ]
    assert net == pytest.approx(-plan.objective_eur, abs=1e-6)


def test_hold_does_not_move_the_battery(result):
    for key in ("hold_plain", "hold_netting"):
        v = result["variants"][key]
        assert v["throughput_kwh"] == 0.0 and v["wear_eur"] == 0.0
        assert v["end_soc_kwh"] == pytest.approx(BatteryParams().initial_soc_kwh)
        assert v["terminal_eur"] > 0  # held energy is valued, not free


def test_self_consumption_never_exports_from_battery(tie):
    opt = load_ems("optimizer")
    b = BatteryParams()
    n = len(tie.load_kw)
    problem, _ = sc_mod._problem(
        tie, b, 0.04, False, 0.0, battery_export_blocked=True, pv_only_charge=[True] * n
    )
    plan = sc_mod._solve(opt, problem)
    assert sc_mod._classify(plan) in ("self_consumption", "hold")
    assert (
        sum(s.import_kwh for s in plan.steps)
        <= sum(max(0.0, x * 0.25) for x in tie.load_kw) + 1e-6
    )


def test_tie_preset_self_consumption_at_least_export_above_margin(tie):
    for m in (0.01, 0.02):
        r = sc_mod.compare(tie, margin=m)
        v = r["variants"]
        assert r["lp_chose"]["plain"] != "export"
        assert (
            v["self_consumption_plain"]["net_eur"]
            >= v["export_plain"]["net_eur"] - 1e-6
        )


def test_sweep_is_small_and_complete(tie):
    res = sc_mod.sweep(tie, margins=(0.0065, 0.01), wears=(0.04,))
    assert set(res) == {"m0.0065_w0.04", "m0.01_w0.04"}
    assert res["m0.01_w0.04"]["lp_chose"] != "export"
    assert res["m0.01_w0.04"]["self_minus_export_eur"] >= -1e-6


def test_output_passes_size_guard_and_has_no_installation_values(result):
    rounded = sc_mod._round(result)
    check_output(rounded)
    text = sc_mod.to_markdown(rounded)
    check_output(text)
    for needle in ("21.6", "4.32 kWh", "reference install"):
        assert needle not in text


def test_infeasible_variant_is_reported_not_raised(tie, monkeypatch):
    opt = load_ems("optimizer")

    def boom(*a, **k):
        raise opt.SolveError("forced")

    monkeypatch.setattr(sc_mod, "_solve", boom)
    r = sc_mod.compare(tie)
    assert all(v == {"status": "infeasible"} for v in r["variants"].values())
    assert r["lp_chose"] == {"plain": "infeasible", "netting": "infeasible"}


def test_untagged_frames_are_refused_by_default():
    day = sc_mod.generate_day("summer")
    assert sc_mod.scenario_from_frame("x", day).synthetic
    plain = pd.DataFrame(day).copy()
    plain.attrs = {}
    with pytest.raises(ValueError, match="synthetic"):
        sc_mod.scenario_from_frame("x", plain)
    ext = sc_mod.scenario_from_frame("x", plain, allow_external=True)
    assert not ext.synthetic
    with pytest.raises(ValueError, match="synthetic"):
        sc_mod.compare(ext)


def test_generate_day_is_deterministic_and_one_day():
    a, b = sc_mod.generate_day("winter"), sc_mod.generate_day("winter")
    assert len(a) == 96 and np.allclose(a["pv_kw"], b["pv_kw"])
    with pytest.raises(ValueError, match="unknown day"):
        sc_mod.generate_day("spring")


def test_cli_prints_a_table(capsys):
    assert sc_mod.main(["--preset", "tie_3515_345"]) == 0
    out = capsys.readouterr().out
    assert "| export_plain |" in out and "LP chose" in out
