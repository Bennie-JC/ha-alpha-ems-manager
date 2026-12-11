"""Private group-meter analysis: ``python -m twin.private_groups`` (see README "Private group-meter analysis").

Reads an HA history CSV of two electricity sub-meter power sensors and writes AGGREGATES only: monthly kWh,
share of the household total, an energy signature vs outdoor temperature, kWh per degree-day bins (an electric
intensity proxy, NOT a COP), coarse 6-hour block shares per season, a summer night test, and a rule-based guess
which group is the air-conditioning (heat pump split units) group. Nothing per day, per quarter or per entity
is ever written: the output is built from allow-listed keys and passes ``check_group_output``.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from .frame import DEFAULT_TZ
from .group_meters import load_groups, quarter_kwh
from .private_data import MIN_QUARTERS, SOURCES, sha256_file
from .private_run import MAX_LIST, MIN_MONTH_DAYS, check_output, git_commit, inside_git_worktree
from .realdata import latest_snapshot, load_weather_snapshot
from .signature import fit_signature

log = logging.getLogger("twin.private_groups")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")  # per-day strings are refused (months "YYYY-MM" are fine)
TIME_RE = re.compile(r"\d{1,2}:\d{2}")
BIN_C = 5  # degC width of the temperature bins
T_REF_C = 18.0  # reference temperature for degree-days |T - T_REF|
MIN_BIN_DAYS = MIN_MONTH_DAYS
HOT_TMAX, COOL_TMAX = 28.0, 24.0
WARM_MONTHS = (5, 6, 7, 8, 9)  # the night test and the cooling response only use May-September days
HEATING_MONTHS = (10, 11, 12, 1, 2, 3, 4)
MIN_NIGHT_SET_DAYS = 5  # fewer hot or cool days -> the night test is reported as insufficient and not scored
NIGHT_QUARTERS = 36  # 22:00-07:00
MIN_NIGHT_QUARTERS = 32
SEASONS = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring", 6: "summer", 7: "summer",
           8: "summer", 9: "autumn", 10: "autumn", 11: "autumn"}
BLOCKS = ("00-06", "06-12", "12-18", "18-24")
SIGNATURE_KEYS = {  # allow-list: output name -> fit_signature key
    "base_kwh_day": "base_kwh_day", "heating_kwh_per_k_day": "heating_kwh_per_k_day",
    "tb_heating_c": "tb_heating_c", "cooling_kwh_per_k_day": "cooling_kwh_per_k_day",
    "tb_cooling_c": "tb_cooling_c", "r2": "r2", "days": "days",
}


# ---------------------------------------------------------------- guard
def check_group_output(obj, forbidden=()) -> None:
    """``private_run.check_output`` (entity-id pattern, lists <= MAX_LIST) plus: no per-day dates or clock times,
    and none of the ``forbidden`` substrings (the real entity ids of the input), in any key or value."""
    check_output(obj)
    bad = [f.lower() for f in forbidden if f]

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(k)
                walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v)
        elif isinstance(o, str):
            if DATE_RE.search(o) or TIME_RE.search(o):
                raise ValueError("refusing to write a date or a clock time")
            low = o.lower()
            if any(b in low for b in bad):
                raise ValueError("refusing to write an entity id")

    walk(obj)


# ---------------------------------------------------------------- aggregates
def _daily(frame: pd.DataFrame, wx: pd.DataFrame) -> pd.DataFrame:
    """Per local day and group: kWh and valid quarters; plus daily mean/max outdoor temperature (needs >= 90
    weather quarters)."""
    local = frame.index.tz_convert(DEFAULT_TZ)
    day = pd.Series(local.strftime("%Y-%m-%d"), index=frame.index)
    out = {}
    for g in frame.columns:
        k = quarter_kwh(frame[g])
        out[(g, "kwh")] = k.groupby(day).sum(min_count=1)
        out[(g, "n")] = frame[g].notna().groupby(day).sum()
    t = wx["temp_c"].reindex(frame.index)
    out[("t", "mean")] = t.groupby(day).mean()
    out[("t", "max")] = t.groupby(day).max()
    out[("t", "n")] = t.notna().groupby(day).sum()
    return pd.DataFrame(out)


def _included(daily: pd.DataFrame, g: str) -> pd.Series:
    return daily[(g, "n")] >= MIN_QUARTERS


def monthly_kwh(daily: pd.DataFrame, g: str) -> tuple[dict, int, dict]:
    """kWh per month over included days, months with < MIN_MONTH_DAYS included days hidden (and counted),
    plus the missing-quarter share per shown month."""
    inc = _included(daily, g)
    month = pd.Series(daily.index.str[:7], index=daily.index)
    shown, miss, hidden = {}, {}, 0
    for m, idx in month.groupby(month).groups.items():
        days = inc[idx]
        if days.sum() < MIN_MONTH_DAYS:
            hidden += 1
            continue
        n_all = len(idx) * 96
        shown[m] = round(float(daily.loc[idx[days.to_numpy()], (g, "kwh")].sum()), 1)
        miss[m] = round(1 - float(daily.loc[idx, (g, "n")].sum()) / n_all, 4)
    return shown, hidden, miss


def household_share(daily: pd.DataFrame, g: str, household: pd.Series) -> dict:
    """Group kWh / household kWh over the days both are measured; months with few days are hidden."""
    inc = _included(daily, g)
    d = pd.DataFrame({"g": daily[(g, "kwh")][inc], "h": household}).dropna()
    d = d[d["h"] > 0]
    if len(d) < MIN_MONTH_DAYS:
        return {"overall": None, "per_month": {}, "days": int(len(d))}
    month = d.index.str[:7]
    per_month = {}
    for m, sub in d.groupby(month):
        if len(sub) >= MIN_MONTH_DAYS:
            per_month[m] = round(float(sub["g"].sum() / sub["h"].sum()), 4)
    return {"overall": round(float(d["g"].sum() / d["h"].sum()), 4), "per_month": per_month, "days": int(len(d))}


def signature(daily: pd.DataFrame, g: str) -> dict:
    ok = _included(daily, g) & (daily[("t", "n")] >= MIN_QUARTERS)
    fit = fit_signature(daily[("t", "mean")][ok].to_numpy(), daily[(g, "kwh")][ok].to_numpy())
    out = {o: fit[k] for o, k in SIGNATURE_KEYS.items() if k in fit}
    out.setdefault("days", int(ok.sum()))
    return out


def degree_day_bins(daily: pd.DataFrame, g: str) -> list[dict]:
    """kWh per degree-day (|T - T_REF|) per 5 degC bin of the daily mean temperature. ELECTRIC intensity proxy,
    NOT a COP: the thermal output is not measured."""
    ok = _included(daily, g) & (daily[("t", "n")] >= MIN_QUARTERS)
    t, y = daily[("t", "mean")][ok], daily[(g, "kwh")][ok]
    lo = (np.floor(t / BIN_C) * BIN_C).astype(int)
    rows = []
    for b, idx in t.groupby(lo).groups.items():
        if len(idx) < MIN_BIN_DAYS:
            continue
        dd = float(np.abs(t[idx] - T_REF_C).sum())
        rows.append({
            "bin_c": f"{b:+d} to {b + BIN_C:+d}", "days": int(len(idx)),
            "mean_kwh_day": round(float(y[idx].mean()), 2),
            "kwh_per_degree_day": round(float(y[idx].sum() / dd), 3) if dd / len(idx) >= 1.0 else None,
        })
    return sorted(rows, key=lambda r: int(r["bin_c"].split()[0]))


def season_blocks(frame: pd.DataFrame, daily: pd.DataFrame, g: str) -> dict:
    """Share of the measured energy in 4 coarse day blocks per season (included days only; seasons with fewer
    than MIN_MONTH_DAYS days hidden). Deliberately no finer profile."""
    local = frame.index.tz_convert(DEFAULT_TZ)
    day = pd.Series(local.strftime("%Y-%m-%d"), index=frame.index)
    inc = _included(daily, g)
    k = quarter_kwh(frame[g])
    k = k[day.map(inc).fillna(False).astype(bool).to_numpy()]
    loc = local[day.map(inc).fillna(False).astype(bool).to_numpy()]
    season = pd.Series([SEASONS[m] for m in loc.month], index=k.index)
    block = pd.Series(loc.hour // 6, index=k.index)
    days_per_season = pd.Series([SEASONS[int(d[5:7])] for d in daily.index[inc]]).value_counts()
    out = {}
    for s in ("winter", "spring", "summer", "autumn"):
        if days_per_season.get(s, 0) < MIN_MONTH_DAYS:
            continue
        e = k[season == s].groupby(block[season == s]).sum()
        tot = float(e.sum())
        if tot <= 0:
            continue
        out[s] = {"days": int(days_per_season[s]), "share": {BLOCKS[i]: round(float(e.get(i, 0.0)) / tot, 3) for i in range(4)}}
    return out


def seasonal_response(daily: pd.DataFrame, g: str) -> dict:
    """Two separate seasonal signals (NOT part of the score): the heating slope below Tb fitted on October-April
    days, and the cooling slope above Tb fitted on May-September days (kWh per K and day, Tb, R2, days)."""
    month = pd.Series(daily.index.str[5:7].astype(int), index=daily.index)
    ok = _included(daily, g) & (daily[("t", "n")] >= MIN_QUARTERS)
    out = {}
    for name, months, slope, tb in (("heating_oct_apr", HEATING_MONTHS, "heating_kwh_per_k_day", "tb_heating_c"),
                                    ("cooling_may_sep", WARM_MONTHS, "cooling_kwh_per_k_day", "tb_cooling_c")):
        sel = ok & month.isin(months)
        fit = fit_signature(daily[("t", "mean")][sel].to_numpy(), daily[(g, "kwh")][sel].to_numpy())
        if slope not in fit:
            out[name] = {"status": "insufficient", "days": int(sel.sum())}
        else:
            out[name] = {"status": "ok", "days": fit["days"], "slope_kwh_per_k_day": fit[slope], "tb_c": fit[tb], "r2": fit["r2"]}
    return out


def night_test(frame: pd.DataFrame, daily: pd.DataFrame, g: str) -> dict:
    """Mean night energy (22:00 of day D to 07:00 of D+1; needs >= 32 of 36 quarters, scaled to 36) on hot days
    (Tmax > 28 degC) vs cool days (Tmax < 24 degC), May-September only so winter heating cannot raise the cool set.
    With fewer than MIN_NIGHT_SET_DAYS days in either set the status is ``insufficient`` and there is no ratio."""
    local = frame.index.tz_convert(DEFAULT_TZ)
    shifted = local - pd.Timedelta(hours=7)  # night of day D = [D 22:00, D+1 07:00) -> shifted date D
    in_night = (local.hour >= 22) | (local.hour < 7)
    night_day = pd.Series(shifted.strftime("%Y-%m-%d"), index=frame.index)[in_night]
    k = quarter_kwh(frame[g])[in_night]
    n = k.notna().groupby(night_day).sum()
    kwh = k.groupby(night_day).sum(min_count=1) * NIGHT_QUARTERS / n.clip(lower=1)
    kwh = kwh[n >= MIN_NIGHT_QUARTERS]
    tmax = daily[("t", "max")].reindex(kwh.index)
    tn = daily[("t", "n")].reindex(kwh.index)
    warm = pd.Series(kwh.index.str[5:7].astype(int), index=kwh.index).isin(WARM_MONTHS) & (tn >= MIN_QUARTERS)
    kwh, tmax = kwh[warm], tmax[warm]
    hot, cool = kwh[tmax > HOT_TMAX], kwh[tmax < COOL_TMAX]
    res = {"hot_days": int(len(hot)), "cool_days": int(len(cool)),
           "hot_mean_night_kwh": round(float(hot.mean()), 3) if len(hot) else None,
           "cool_mean_night_kwh": round(float(cool.mean()), 3) if len(cool) else None, "ratio_hot_over_cool": None,
           "status": "ok" if min(len(hot), len(cool)) >= MIN_NIGHT_SET_DAYS else "insufficient"}
    if res["status"] == "ok" and cool.mean() > 0:
        res["ratio_hot_over_cool"] = round(float(hot.mean() / cool.mean()), 3)
    return res


def infer_aircon(groups: dict) -> dict:
    """Rule-based guess. Score per group: +1 temperature explains the daily energy (R2 >= 0.3); +1 the fitted
    temperature response is large (10 K of heating plus 5 K of cooling add >= 25 % of the base); +1 night energy
    on hot days >= 1.25 x cool days (May-September, >= 5 days in each set, else the test is insufficient and not
    scored). The seasonal heating and cooling slopes are evidence only. The group with the highest score wins if it has >= 2
    points and leads by >= 1; otherwise undetermined."""
    scores, ev = {}, {}
    for g, a in groups.items():
        sig, night = a["signature"], a["summer_night_test"]
        r2 = sig.get("r2")
        base = sig.get("base_kwh_day") or 0.0
        resp = 10 * (sig.get("heating_kwh_per_k_day") or 0.0) + 5 * (sig.get("cooling_kwh_per_k_day") or 0.0)
        ratio = night["ratio_hot_over_cool"]
        pts = {
            "temperature_explains_energy": r2 is not None and r2 >= 0.3,
            "large_temperature_response": base > 0 and resp / base >= 0.25,
        }
        night_ok = night["status"] == "ok" and ratio is not None
        if night_ok:
            pts["night_rises_on_hot_days"] = ratio >= 1.25
        scores[g] = sum(pts.values())
        n_tests = len(pts)
        ev[g] = {"score": scores[g], "r2": r2, "temperature_response_over_base": round(resp / base, 3) if base > 0 else None,
                 "night_ratio_hot_over_cool": ratio, "night_test_status": night["status"], "tests_scored": n_tests,
                 "heating_slope_oct_apr": a["seasonal_response"]["heating_oct_apr"].get("slope_kwh_per_k_day"),
                 "cooling_slope_may_sep": a["seasonal_response"]["cooling_may_sep"].get("slope_kwh_per_k_day"),
                 **{k: bool(v) for k, v in pts.items()}}
    ranked = sorted(scores, key=lambda g: -scores[g])
    top = ranked[0] if ranked else None
    lead = scores[top] - (scores[ranked[1]] if len(ranked) > 1 else 0) if top else 0
    if top and scores[top] >= 2 and lead >= 1:
        guess = top
        reason = f"{top} scores {scores[top]} of {max(e['tests_scored'] for e in ev.values())} tests (temperature dependence, size of the response, hot-day night rise when sufficient) and leads by {lead}"
    else:
        guess = "undetermined"
        reason = "no group has at least 2 passed temperature tests with a lead of at least 1 point"
    return {"aircon_group_guess": guess, "reason": reason, "evidence": ev}


def parse_totals(text: str | None, n: int) -> list[float] | None:
    if not text:
        return None
    vals = [float(x) for x in text.split(",")]
    if len(vals) != n or any(v <= 0 for v in vals):
        raise ValueError(f"--meter-totals needs {n} positive numbers (cumulative kWh, in sorted entity-id order)")
    return vals


def analyse(frame: pd.DataFrame, wx: pd.DataFrame, household: pd.Series | None = None,
            totals: list[float] | None = None) -> dict:
    daily = _daily(frame, wx)
    groups = {}
    for i, g in enumerate(frame.columns):
        months, hidden, miss = monthly_kwh(daily, g)
        total = float(quarter_kwh(frame[g]).sum())
        a = {
            "missing_quarter_share": round(float(frame[g].isna().mean()), 4),
            "kwh_per_month": months, "months_hidden_few_days": hidden, "missing_share_per_month": miss,
            "integrated_kwh_total": round(total, 1),
            "household_share": household_share(daily, g, household) if household is not None else None,
            "signature": signature(daily, g),
            "kwh_per_degree_day_bins": degree_day_bins(daily, g),
            "season_block_shares": season_blocks(frame, daily, g),
            "summer_night_test": night_test(frame, daily, g),
            "seasonal_response": seasonal_response(daily, g),
        }
        if totals is not None:
            a["meter_total_plausibility"] = {"integrated_over_cumulative": round(total / totals[i], 3)}
        groups[g] = a
    return {"groups": groups, "inference": infer_aircon(groups)}


# ---------------------------------------------------------------- report
def _f(x, nd=2):
    return "n/a" if x is None else f"{x:.{nd}f}" if isinstance(x, float) else str(x)


def markdown(res: dict) -> str:
    L = ["# Private group-meter results", "", "Aggregates only; groups are anonymous labels (sorted by entity id).", ""]
    inf = res["inference"]
    L += [f"## Air-conditioning group guess: **{inf['aircon_group_guess']}**", "", f"Reason: {inf['reason']}", ""]
    L += ["| group | score | R2 | response/base | night ratio hot/cool | heating slope Oct-Apr | cooling slope May-Sep |", "|---|---|---|---|---|---|---|---|"]
    for g, e in inf["evidence"].items():
        L.append(f"| {g} | {e['score']} | {_f(e['r2'])} | {_f(e['temperature_response_over_base'])} | {_f(e['night_ratio_hot_over_cool'])} | {_f(e['heating_slope_oct_apr'], 3)} | {_f(e['cooling_slope_may_sep'], 3)} |")
    L.append("")
    for g, a in res["groups"].items():
        s, n = a["signature"], a["summer_night_test"]
        L += [f"## {g}", "", f"- missing quarter share: {_f(a['missing_quarter_share'], 4)}; integrated energy: {_f(a['integrated_kwh_total'], 1)} kWh"]
        if "meter_total_plausibility" in a:
            L.append(f"- integrated / cumulative meter total: {_f(a['meter_total_plausibility']['integrated_over_cumulative'], 3)} (may be <= 1: the counter starts at installation)")
        hs = a["household_share"]
        if hs:
            L.append(f"- share of household total over {hs['days']} common days: {_f(hs['overall'], 4)}")
        L += ["", "kWh per month (months with fewer than 5 days hidden: " + str(a["months_hidden_few_days"]) + "):", "",
              "| month | kWh | missing share | household share |", "|---|---|---|---|"]
        for m, v in a["kwh_per_month"].items():
            share = (hs or {}).get("per_month", {}).get(m)
            L.append(f"| {m} | {_f(v, 1)} | {_f(a['missing_share_per_month'][m], 3)} | {_f(share, 3)} |")
        L += ["", f"Energy signature ({s.get('days')} days): base {_f(s.get('base_kwh_day'), 3)} kWh/day; heating {_f(s.get('heating_kwh_per_k_day'), 3)} kWh/K below {_f(s.get('tb_heating_c'), 1)} C; "
              f"cooling {_f(s.get('cooling_kwh_per_k_day'), 3)} kWh/K above {_f(s.get('tb_cooling_c'), 1)} C; R2 {_f(s.get('r2'), 3)}", "",
              "kWh per degree-day per 5 C bin (electric intensity proxy, NOT a COP: thermal output is not measured):", "",
              "| bin (C) | days | mean kWh/day | kWh/degree-day |", "|---|---|---|---|"]
        for r in a["kwh_per_degree_day_bins"]:
            L.append(f"| {r['bin_c']} | {r['days']} | {_f(r['mean_kwh_day'])} | {_f(r['kwh_per_degree_day'], 3)} |")
        L += ["", "Share of energy per 6-hour block and season:", "", "| season | days | " + " | ".join(BLOCKS) + " |", "|---|---|---|---|---|---|"]
        for s_, v in a["season_block_shares"].items():
            L.append(f"| {s_} | {v['days']} | " + " | ".join(_f(v["share"][b], 3) for b in BLOCKS) + " |")
        sr = a["seasonal_response"]
        L += ["", "Seasonal response (separate from the score): " + "; ".join(
            f"{lbl} {_f(sr[k].get('slope_kwh_per_k_day'), 3)} kWh/K below or above {_f(sr[k].get('tb_c'), 1)} C over {sr[k]['days']} days ({sr[k]['status']})"
            for lbl, k in (("heating Oct-Apr", "heating_oct_apr"), ("cooling May-Sep", "cooling_may_sep")))]
        L += ["", f"Summer night test (22-07 h, May-September days only, status {n['status']}): hot days (Tmax > 28 C) {n['hot_days']} days, mean {_f(n['hot_mean_night_kwh'], 3)} kWh; "
              f"cool days (Tmax < 24 C) {n['cool_days']} days, mean {_f(n['cool_mean_night_kwh'], 3)} kWh; ratio {_f(n['ratio_hot_over_cool'], 3)}", ""]
    L += ["## Provenance", "", f"- git commit: {res['provenance']['git_commit']}"]
    L += [f"- sha256 {k}: {v}" for k, v in res["provenance"]["input_sha256"].items()]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m twin.private_groups", description=__doc__.split("\n")[0])
    ap.add_argument("--history", required=True, help="HA history CSV (entity_id,state,last_changed)")
    ap.add_argument("--out", required=True, help="output directory (must not be inside a git tree)")
    ap.add_argument("--data", default=None, help="data root with ha_storage/ for the household total (optional)")
    ap.add_argument("--meter-totals", default=None, help="A,B cumulative kWh readings, in sorted entity-id order = group_1,group_2")
    ap.add_argument("--min-quarters", type=int, default=MIN_QUARTERS)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    out = Path(args.out)
    if inside_git_worktree(out):
        print("refusing to write results inside a git tree", file=sys.stderr)
        return 2
    frame, ids = load_groups(args.history)
    totals = parse_totals(args.meter_totals, len(frame.columns))
    snap = latest_snapshot("weather")
    wx = load_weather_snapshot(snap)
    hashes = {"ha_history_csv": sha256_file(Path(args.history)), "public_weather_snapshot": sha256_file(snap)}
    household, note = None, "no --data given"
    if args.data:
        try:
            data = SOURCES["ha_storage"](Path(args.data), args.min_quarters)
            load = data.load[data.load["day_included"]]
            household = load["load_kwh"].groupby(load["local_day"]).sum(min_count=1)
            hashes.update({f"ha_storage_{k}": v for k, v in data.hashes.items()})
            note = "household total from ha_storage (included days, EV included)"
        except FileNotFoundError:
            note = "no ha_storage found under --data"
    res = analyse(frame, wx, household, totals)
    res["household_total_source"] = note
    res["provenance"] = {"git_commit": git_commit(), "input_sha256": hashes}
    res["limits"] = {"max_list": MAX_LIST, "min_days_per_month": MIN_MONTH_DAYS, "max_hold_hours": 2}
    check_group_output(res, ids)
    text = markdown(res)
    check_group_output(text, ids)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results_groups.json").write_text(json.dumps(res, indent=2, sort_keys=True, default=lambda o: o.item()) + "\n")
    (out / "results_groups.md").write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
