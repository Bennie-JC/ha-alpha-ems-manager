"""Hindsight optimum and self-consumption baseline (synthetic numbers only)."""

import numpy as np
import pandas as pd
import pytest
from twin import audit_hindsight as ah
from twin import audit_prices as ap
from twin.audit_flows import reconstruct_flows
from twin.battery import BatteryParams

P = BatteryParams()
TERMS = ap.parse_terms(
    {
        "vat": 0.21,
        "purchase_margin_eur_kwh": 0.02,
        "export_adjustment_eur_kwh": -0.01,
        "feed_in_fee_eur_kwh": 0.005,
        "export_tax_refund_eur_kwh": 0.0,
        "export_floor_fraction": 0.0,
        "energy_tax_eur_kwh": {"2026": 0.1, "2027": 0.11},
        "rules_from": "2027-01-01",
    }
)


def _inputs(start="2026-06-01", days=2, tz="Europe/Amsterdam"):
    """Cheap nights, dear evenings, midday PV; the 'actual' never uses the battery."""
    idx = pd.date_range(start, periods=96 * days, freq="15min", tz=tz)
    h = idx.tz_convert(tz).hour + idx.tz_convert(tz).minute / 60
    spot = np.where(h < 6, 0.02, np.where((h >= 17) & (h < 21), 0.30, 0.10))
    pv = np.where((h >= 10) & (h < 15), 0.6, 0.0)
    load = np.full(len(idx), 0.25)
    imp = np.clip(load - pv, 0, None)
    exp = np.clip(pv - load, 0, None)
    frame = pd.DataFrame(
        {
            "pv_kwh": pv,
            "load_kwh": load,
            "grid_import_kwh": imp,
            "grid_export_kwh": exp,
            "battery_soc_pct": 50.0,
            "price_eur_kwh": spot,
            "decision": None,
            "target_w": np.nan,
        },
        index=idx,
    )
    prices = ap.rebuild_prices(frame, TERMS)
    return frame, reconstruct_flows(frame, P), prices


def _run(frame, flows, prices):
    return ah.hindsight_audit(frame, flows, prices, P)


def test_hindsight_not_worse_and_regret_not_negative():
    _q, d = _run(*_inputs())
    assert (d["status"] == "checked").all()
    assert (
        d["hindsight_cost_eur"] <= d["actual_cost_eur"] + ah.REGRET_TOLERANCE_EUR
    ).all()
    assert (d["regret_vs_hindsight_eur"] >= -ah.REGRET_TOLERANCE_EUR).all()
    assert d["regret_vs_hindsight_eur"].sum() > 0.05  # a real spread is left unused


def test_baseline_matches_compare_with_self_consumption():
    frame, flows, prices = _inputs(days=1)
    _q, d = _run(frame, flows, prices)
    data = pd.concat([frame, flows, prices], axis=1)
    soc0 = ah._soc_kwh(50.0, P)
    problem = ah.build_problem(data, P, soc0)
    _, _, _, cmp_mod = ah._modules()
    ref = cmp_mod.compare_with_self_consumption(problem).nominal
    assert d["selfcons_cost_eur"].iloc[0] == pytest.approx(
        -ref.self_consumption.net_eur, abs=1e-9
    )
    assert d["hindsight_cost_eur"].iloc[0] == pytest.approx(-ref.lp.net_eur, abs=1e-6)


def test_daily_sums_equal_quarter_sums():
    q, d = _run(*_inputs())
    for c in ah.COST_COLUMNS:
        by_day = q.groupby("day")[c].sum()
        np.testing.assert_allclose(d[c].to_numpy(), by_day.to_numpy(), atol=1e-9)
    np.testing.assert_allclose(
        (d["actual_cost_eur"] - d["hindsight_cost_eur"]).to_numpy(),
        d["regret_vs_hindsight_eur"].to_numpy(),
        atol=1e-9,
    )


def test_missing_input_day_is_not_checked_never_zero():
    frame, flows, prices = _inputs()
    frame.loc[frame.index[100], "pv_kwh"] = np.nan  # second day
    q, d = _run(frame, flows, prices)
    assert list(d["status"]) == ["checked", "not_checked"]
    assert d.iloc[1][list(ah.COST_COLUMNS)].isna().all()
    assert (q["status"].iloc[96:] == "not_checked").all()
    s = ah.hindsight_summary(d)
    assert (s["days_checked"], s["days_not_checked"]) == (1, 1)


def test_unsolved_window_is_not_checked(monkeypatch):
    opt = ah._modules()[0]

    def boom(*a, **k):
        raise opt.SolveError("x")

    monkeypatch.setattr(opt, "build_and_solve", boom)
    _q, d = _run(*_inputs(days=1))
    assert d["status"].iloc[0] == "not_checked"
    assert d["actual_cost_eur"].isna().all()


def test_end_soc_valuation_identical_across_runs():
    """One terminal value object per day feeds all three; a higher end SoC changes
    the actual cost by exactly its value difference."""
    frame, flows, prices = _inputs(days=1)
    base = _run(frame, flows, prices)[1]
    frame2 = frame.copy()
    frame2.iloc[-1, frame2.columns.get_loc("battery_soc_pct")] = 90.0
    higher = _run(frame2, flows, prices)[1]
    data = pd.concat([frame, flows, prices], axis=1)
    problem = ah.build_problem(data, P, ah._soc_kwh(50.0, P))
    gain = ah._end_value(problem, ah._soc_kwh(90.0, P)) - ah._end_value(
        problem, ah._soc_kwh(50.0, P)
    )
    assert gain > 0
    assert base["actual_cost_eur"].iloc[0] - higher["actual_cost_eur"].iloc[0] == (
        pytest.approx(gain)
    )
    # hindsight and baseline do not depend on the measured end SoC
    for c in ("hindsight_cost_eur", "selfcons_cost_eur"):
        assert higher[c].iloc[0] == pytest.approx(base[c].iloc[0])
    # and all three use the problem's terminal value: end value of the LP and of
    # the baseline are booked through it (day totals match lp_result / simulate)
    _, _, _, cmp_mod = ah._modules()
    opt = ah._modules()[0]
    sol = opt.build_and_solve(problem)
    assert -cmp_mod.lp_result(problem, sol).net_eur == pytest.approx(
        base["hindsight_cost_eur"].iloc[0], abs=1e-6
    )


def test_2027_quarters_use_post_netting_terms_and_dst_day():
    frame, flows, prices = _inputs("2027-03-28", days=1)  # 96 quarters from midnight
    _q, d = _run(frame, flows, prices)
    assert list(d["quarters"]) == [92, 4]  # spring-forward day has 92 local quarters
    assert (
        prices["export_eur_kwh_actual"].iloc[0]
        < prices["import_eur_kwh_actual"].iloc[0]
    )
    assert (d["status"] == "checked").all()


def test_summary_has_only_aggregates():
    s = ah.hindsight_summary(_run(*_inputs())[1])
    assert tuple(s) == ah.SUMMARY_KEYS
    assert s["days_checked"] == 2


def test_private_run_wires_hindsight_summary(tmp_path):
    import json

    from tests.test_audit_prices import TERMS as RAW_TERMS
    from tests.test_audit_prices import _snapshot
    from twin import audit_private_run as apr

    d = _snapshot(tmp_path)
    terms = tmp_path / "terms.json"
    terms.write_text(json.dumps(RAW_TERMS))
    res = apr.build_result(d, terms)
    assert tuple(res["hindsight"]) == ah.SUMMARY_KEYS
    assert res["hindsight"]["days_checked"] + res["hindsight"]["days_not_checked"] == 1
    assert res["hindsight"]["days_checked"] == 1
    assert res["hindsight"]["actual_cost_total_eur"] is not None
    apr.write_result(res, tmp_path / "out")
    assert set(apr.build_result(d)["hindsight"].values()) == {None}
