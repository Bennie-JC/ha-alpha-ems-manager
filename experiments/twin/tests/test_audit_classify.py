"""Quarter classification: one synthetic quarter per class and the rule order."""

import numpy as np
import pandas as pd
import pytest
from twin import audit_classify as ac
from twin.battery import BatteryParams

P = BatteryParams()
N = 8
IDX = pd.date_range("2026-06-01", periods=N, freq="15min", tz="Europe/Amsterdam")


def _inputs():
    frame = pd.DataFrame(
        {
            "pv_kwh": 0.0,
            "load_kwh": 0.25,
            "battery_soc_pct": 50.0,
            "pv_forecast_kwh": 0.0,
            "load_forecast_kwh": 0.25,
            "ev_forecast_kwh": 0.0,
            "ev_kwh": 0.0,
            "price_forecast_eur_kwh": 0.20,
        },
        index=IDX,
    )
    flows = pd.DataFrame(
        {
            "decision": "idle",
            "decision_source": "plan",
            "grid_import_kwh": 0.0,
            "battery_kwh": 0.0,
        },
        index=IDX,
    )
    prices = pd.DataFrame(
        {"import_eur_kwh_actual": 0.20, "price_parity_ok": True}, index=IDX
    )
    hind = pd.DataFrame(
        {"status": "checked", "regret_vs_hindsight_eur": 0.0}, index=IDX
    )
    hind.iloc[0, hind.columns.get_loc("regret_vs_hindsight_eur")] = 0.5
    return frame, flows, prices, hind


def _cls(**edits):
    frame, flows, prices, hind = _inputs()
    tabs = {"frame": frame, "flows": flows, "prices": prices, "hind": hind}
    for table, col, val in edits.values():
        tabs[table].iloc[0, tabs[table].columns.get_loc(col)] = val
    return ac.classify_quarters(frame, flows, prices, hind, P)["class"].iloc[0]


WRONG_PRICE = ("prices", "price_parity_ok", False)
SIGN = [("flows", "decision", "charge"), ("flows", "battery_kwh", -0.5)]
LOAD = ("frame", "load_forecast_kwh", 0.75)
EV = ("frame", "ev_forecast_kwh", 0.6)
BUY = [("flows", "grid_import_kwh", 0.2)]


def test_each_class_has_a_quarter():
    assert _cls(a=WRONG_PRICE) == "wrong_price"
    assert _cls(a=SIGN[0], b=SIGN[1]) == "sign_error"
    assert _cls(a=LOAD) == "consumption_forecast_error"
    assert _cls(a=EV) == "ev_forecast_error"
    assert _cls(a=BUY[0]) == "unnecessary_buy"
    assert _cls() == "forecast_uncertainty"


def test_rule_order():
    s0, s1 = SIGN
    assert _cls(a=WRONG_PRICE, b=s0, c=s1, d=LOAD, e=EV, f=BUY[0]) == "wrong_price"
    assert _cls(b=s0, c=s1, d=LOAD, e=EV, f=BUY[0]) == "sign_error"
    assert _cls(d=LOAD, e=EV, f=BUY[0]) == "consumption_forecast_error"
    assert _cls(e=EV, f=BUY[0]) == "ev_forecast_error"
    assert _cls(f=BUY[0]) == "unnecessary_buy"


def test_threshold_edges_and_non_costly_quarters():
    assert _cls(a=("frame", "load_forecast_kwh", 0.25 + ac.LOAD_ERROR_KWH)) == (
        "forecast_uncertainty"
    )
    assert _cls(a=("hind", "regret_vs_hindsight_eur", ac.COSTLY_REGRET_EUR)) == "ok"
    assert _cls(a=("hind", "status", "not_checked")) == "not_checked"
    # a plan charge with a charging battery is not a sign error
    assert _cls(a=SIGN[0], b=("flows", "battery_kwh", 0.5)) == "forecast_uncertainty"


def test_unnecessary_buy_needs_cover_and_no_cheaper_later():
    empty = ("frame", "battery_soc_pct", 20.0)  # at the floor: cannot cover
    assert _cls(a=BUY[0], b=empty) == "forecast_uncertainty"
    frame, flows, prices, hind = _inputs()
    flows.iloc[0, flows.columns.get_loc("grid_import_kwh")] = 0.2
    prices.iloc[3, prices.columns.get_loc("import_eur_kwh_actual")] = 0.05
    out = ac.classify_quarters(frame, flows, prices, hind, P)
    assert out["class"].iloc[0] == "forecast_uncertainty"  # cheaper price later


def test_missing_forecasts_never_make_an_error():
    frame, flows, prices, hind = _inputs()
    frame = frame.drop(columns=["load_forecast_kwh", "ev_forecast_kwh", "ev_kwh"])
    out = ac.classify_quarters(frame, flows, prices, hind, P)
    assert out["class"].iloc[0] == "forecast_uncertainty"
    assert out["load_error_kwh"].isna().all()


def test_uncertainty_is_reported_per_track():
    frame, flows, prices, hind = _inputs()
    frame.iloc[0, frame.columns.get_loc("pv_forecast_kwh")] = 0.1
    frame.iloc[0, frame.columns.get_loc("price_forecast_eur_kwh")] = 0.30
    out = ac.classify_quarters(frame, flows, prices, hind, P)
    u = ac.uncertainty_by_track(out, hind)
    assert set(u) == {"pv", "load", "price", "ev"}
    assert u["pv"]["bias"] == pytest.approx(0.1)
    assert u["price"]["mean_abs_error"] == pytest.approx(0.10)
    assert u["load"]["mean_abs_error"] == pytest.approx(0.0)
    assert u["pv"]["quarters"] == 1
    assert u["pv"]["regret_eur"] == pytest.approx(0.5)
    totals = ac.class_totals(out, hind)
    assert totals["forecast_uncertainty"]["quarters"] == 1
    assert set(totals) == set(ac.CLASSES)
    assert np.isclose(sum(t["regret_eur"] for t in totals.values()), 0.5)
