"""Audit step 4: classify the costly quarters (error vs forecast uncertainty).

Input: the per-quarter frame (``audit_loader``), the flows (``audit_flows``), the
price parity table (``audit_prices.check_price_parity``) and the per-quarter
hindsight table (``audit_hindsight.hindsight_audit``).

A quarter is *costly* when it is ``checked`` and ``regret_vs_hindsight_eur`` is
above ``COSTLY_REGRET_EUR``. Every other quarter gets class ``ok`` (or
``not_checked`` when the hindsight step could not value it). A costly quarter gets
exactly ONE class, from the first rule below that matches (the order is part of
the contract and is tested):

1. ``wrong_price``: the used prices differ from the rebuilt actual prices
   (parity failed, P-758);
2. ``sign_error``: the plan setpoint (``decision_source == "plan"``) points the
   other way than the measured battery flow (charge vs. discharge/export);
3. ``consumption_forecast_error``: ``|load forecast - load|`` above
   ``LOAD_ERROR_KWH``;
4. ``ev_forecast_error``: ``|EV forecast - EV|`` above ``EV_ERROR_KWH``;
5. ``unnecessary_buy``: grid import above the flow deadband while the battery
   could have covered it from the energy above its floor, and no later quarter of
   the same local day had a lower import price (the issue's wording: the buy was
   not waiting for a cheaper price);
6. ``forecast_uncertainty``: everything else.

A rule whose input column is absent or NaN for the quarter does not match (a
missing forecast can never make an error). The forecast errors per track
(``pv_error_kwh``, ``load_error_kwh``, ``ev_error_kwh``, ``price_error_eur_kwh``;
forecast minus actual) are columns of every quarter and ``uncertainty_by_track``
measures them over the ``forecast_uncertainty`` quarters.

Thresholds are judgment calls, kept as named constants below.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .audit_flows import DEADBAND_KWH
from .battery import BatteryParams

#: a quarter costing more than this against the hindsight optimum is costly; it
#: is about a tenth of the per-day tolerance of ``audit_hindsight`` spread over a
#: day's expensive quarters, so model gaps do not flood the list.
COSTLY_REGRET_EUR = 0.01
#: per-quarter absolute load error (kWh) above which the load forecast is blamed;
#: roughly a 1 kW difference in average power over the quarter.
LOAD_ERROR_KWH = 0.25
#: per-quarter absolute EV energy error (kWh) above which the EV forecast is
#: blamed; the EV is a switched load, so one step of a slow charger counts.
EV_ERROR_KWH = 0.25

CLASSES = (
    "wrong_price",
    "sign_error",
    "consumption_forecast_error",
    "ev_forecast_error",
    "unnecessary_buy",
    "forecast_uncertainty",
)
NON_COSTLY = ("ok", "not_checked")
TRACKS = ("pv", "load", "price", "ev")
ERROR_COLUMNS = {
    "pv": "pv_error_kwh",
    "load": "load_error_kwh",
    "price": "price_error_eur_kwh",
    "ev": "ev_error_kwh",
}
QUARTER_COLUMNS = ("class", *ERROR_COLUMNS.values())
_FORECAST_SOURCES = {
    "pv": ("pv_forecast_kwh", "pv_kwh"),
    "load": ("load_forecast_kwh", "load_kwh"),
    "ev": ("ev_forecast_kwh", "ev_kwh"),
    "price": ("price_forecast_eur_kwh", "import_eur_kwh_actual"),
}


def forecast_errors(frame: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """Forecast minus actual per track (NaN when a column is absent or empty)."""
    cols = {}
    for track, (fc, act) in _FORECAST_SOURCES.items():
        src = prices if track == "price" else frame
        if fc in frame.columns and act in src.columns:
            diff = frame[fc].astype(float) - src[act].astype(float)
        else:
            diff = pd.Series(np.nan, index=frame.index)
        cols[ERROR_COLUMNS[track]] = diff
    return pd.DataFrame(cols, index=frame.index)


def _later_min_price(price: pd.Series) -> pd.Series:
    """Minimum import price over the LATER quarters of the same local day."""
    day = price.index.tz_convert("Europe/Amsterdam").date
    rev = price.iloc[::-1].groupby(day[::-1]).cummin().iloc[::-1]
    return rev.groupby(day).shift(-1)


def _sign_error(flows: pd.DataFrame) -> pd.Series:
    plan = flows["decision_source"] == "plan"
    batt = flows["battery_kwh"]
    wrong_charge = (flows["decision"] == "charge") & (batt < -DEADBAND_KWH)
    wrong_discharge = flows["decision"].isin(("discharge", "export")) & (
        batt > DEADBAND_KWH
    )
    return (plan & (wrong_charge | wrong_discharge)).fillna(False).astype(bool)


def _unnecessary_buy(
    frame: pd.DataFrame, flows: pd.DataFrame, prices: pd.DataFrame, p: BatteryParams
) -> pd.Series:
    price = prices["import_eur_kwh_actual"].astype(float)
    later = _later_min_price(price)
    eta_d = p.lp_efficiency("top")[1]
    floor_kwh = p.soc_min_frac * p.capacity_kwh
    stored = frame["battery_soc_pct"].astype(float) / 100.0 * p.capacity_kwh
    cover_kwh = (stored - floor_kwh).clip(lower=0.0) * eta_d
    imp = flows["grid_import_kwh"].astype(float)
    cap_kwh = p.max_discharge_kw * 0.25
    can_cover = (cover_kwh >= imp) & (imp <= cap_kwh)
    not_cheaper_later = later.isna() | (later >= price)
    return ((imp > DEADBAND_KWH) & can_cover & not_cheaper_later).fillna(False)


def classify_quarters(
    frame: pd.DataFrame,
    flows: pd.DataFrame,
    prices: pd.DataFrame,
    hindsight: pd.DataFrame,
    params: BatteryParams | None = None,
) -> pd.DataFrame:
    """Per quarter ``class`` plus the forecast errors per track (``QUARTER_COLUMNS``).

    ``prices`` is the parity table of ``check_price_parity`` (it carries
    ``price_parity_ok`` and the actual prices).
    """
    p = params or BatteryParams()
    err = forecast_errors(frame, prices)
    checked = hindsight["status"] == "checked"
    costly = checked & (hindsight["regret_vs_hindsight_eur"] > COSTLY_REGRET_EUR)
    rules = (
        ("wrong_price", ~prices["price_parity_ok"].astype(bool)),
        ("sign_error", _sign_error(flows)),
        (
            "consumption_forecast_error",
            err["load_error_kwh"].abs() > LOAD_ERROR_KWH,
        ),
        ("ev_forecast_error", err["ev_error_kwh"].abs() > EV_ERROR_KWH),
        ("unnecessary_buy", _unnecessary_buy(frame, flows, prices, p)),
    )
    cls = pd.Series("forecast_uncertainty", index=frame.index, dtype=object)
    for name, mask in reversed(rules):  # last write is the first rule: order wins
        cls[mask.reindex(frame.index).fillna(False).astype(bool)] = name
    cls[~costly] = "ok"
    cls[~checked] = "not_checked"
    out = err.copy()
    out.insert(0, "class", cls)
    return out[list(QUARTER_COLUMNS)]


def uncertainty_by_track(classified: pd.DataFrame, hindsight: pd.DataFrame) -> dict:
    """Per track: quarters with a forecast, mean error (bias) and mean absolute error.

    Over the ``forecast_uncertainty`` quarters only; ``regret_eur`` is their total
    regret (the same for every track: the cost is not attributed to one track).
    """
    sel = classified["class"] == "forecast_uncertainty"
    regret = float(hindsight.loc[sel, "regret_vs_hindsight_eur"].sum())
    out = {}
    for track, col in ERROR_COLUMNS.items():
        e = classified.loc[sel, col].dropna()
        out[track] = {
            "quarters": len(e),
            "bias": round(float(e.mean()), 6) if len(e) else None,
            "mean_abs_error": round(float(e.abs().mean()), 6) if len(e) else None,
            "regret_eur": round(regret, 6),
        }
    return out


def class_totals(classified: pd.DataFrame, hindsight: pd.DataFrame) -> dict:
    """Quarters and regret (EUR) per costly class; every class is present."""
    out = {}
    for name in CLASSES:
        sel = classified["class"] == name
        out[name] = {
            "quarters": int(sel.sum()),
            "regret_eur": round(
                float(hindsight.loc[sel, "regret_vs_hindsight_eur"].sum()), 6
            ),
        }
    return out
