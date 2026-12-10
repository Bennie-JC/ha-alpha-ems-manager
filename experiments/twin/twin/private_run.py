"""Offline entry point for runs with the owner's PRIVATE Home Assistant data.

    python -m twin.private_run --data /data --out /out

Designed for an isolated container: no network, ``/data`` and the code read-only, writes only to ``--out``.
Prices and weather come ONLY from the committed public snapshots under ``data/``; PV is MODELLED from
irradiance. Only aggregated results are written (see README "Private run (orchestrator)"): never raw or
per-day / per-quarter values, entity ids, sensor names or the forecast ``bd`` field.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
from argparse import Namespace
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from .battery import BatteryParams
from .forecast import PV_ARRAY_CORR, PV_SHAPE_MIX, load_forecast, pv_issue_forecast, smooth_pv
from .frame import DEFAULT_TZ, validate_frame
from .private_data import MIN_QUARTERS, SOURCES, PrivateData, sha256_file
from .pvarray import parse_pv_arrays
from .realdata import PVParams, latest_snapshot, pv_array_power, pv_arrays_forecast_columns, load_price_snapshot, load_weather_snapshot, pv_from_irradiance
from .run import DEFAULT_STRATEGIES as RUN_DEFAULT_STRATEGIES, STRATEGY_NAMES, build_strategy
from .strategies import current_dp
from .simulator import simulate
from .tariff import TariffParams

log = logging.getLogger("twin.private")
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_STRATEGIES = tuple(s for s in RUN_DEFAULT_STRATEGIES if s != "mpc_milp")  # current_integration is opt-in
FORECAST_DEPENDENT = ("mpc_lp", "mpc_milp")  # the only strategies whose result differs per load-forecast variant
VARIANTS = ("twin_forecast", "integration_forecast")
SEED = 42
FILL_LIMIT = 8  # quarters: interior gaps up to 2 h inside an included day are interpolated (and reported)
# HA entity ids look like ``domain.object_id`` (sensor.x, number.x, input_boolean.x, ...): reject any such token
ENTITY_TOKEN = re.compile(r"[a-z_]+\.[a-z0-9_]+", re.I)  # no lookbehind: "1sensor.x" must match too
MIN_MONTH_DAYS = 5  # monthly rows with fewer included days are not shown (counted only)
# Output-guard caps (lesson 705447b7). Measured on the fixture runs of private_run and private_groups: longest list 6,
# most keys in one dict 20, most leaf values in one output 281. Legitimate maxima by design: 12 months, 7 temperature
# bins, 4 day blocks, so MAX_LIST sits just above 12 and a 24-value hourly profile (or 96 quarters) cannot pass.
MAX_LIST = 13  # lists of ANY element type longer than this are refused (no raw series, no per-day strings)
MAX_DICT_KEYS = 40  # keys per dict (fixture max 20)
MAX_LEAVES = 1500  # leaf values in one whole output (fixture max 281; a real 12-month run has a few times that)
MAX_INDEX_KEYS = 12  # more pure-integer / h<N> / q<N> keys in one dict look like an hourly or quarterly profile
INDEX_KEY = re.compile(r"(?:[hq])?\d+", re.I)
DATE_COMPACT = re.compile(r"\b\d{8}\b")  # YYYYMMDD
DATE_SLASH = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b")
EPOCH_RANGES = ((946_684_800, 4_102_444_800), (946_684_800_000, 4_102_444_800_000))  # 2000..2100 in s and ms
DATE_INT_RANGE = (19_000_101, 21_001_231)  # an int in this range looks like a YYYYMMDD date
EPOCH_OK_KEYS: frozenset = frozenset()  # keys that may hold an int in the epoch or YYYYMMDD ranges (none today)


# ---------------------------------------------------------------- guards
def inside_git_worktree(path: Path) -> bool:
    """True if ``path`` (existing or not) lies in this repository or under any directory that has ``.git``."""
    p = path.resolve()
    if p.is_relative_to(REPO_ROOT):
        return True
    return any((q / ".git").exists() for q in (p, *p.parents))


def check_output(obj, trail="") -> None:
    """Refuse to write anything that looks like a raw series, a date, or a sensor reference.

    Errors name only the path and the rule, never the offending value."""
    leaves = _walk_output(obj, trail, "")
    if leaves > MAX_LEAVES:
        raise ValueError(f"refusing to write {leaves} values (more than {MAX_LEAVES}) in one output")


def _walk_output(obj, trail: str, key: str) -> int:
    """Check ``obj`` recursively; returns its number of leaf values. ``key`` is the dict key that holds ``obj``."""
    if isinstance(obj, dict):
        if len(obj) > MAX_DICT_KEYS:
            raise ValueError(f"refusing to write a dict of {len(obj)} keys at {trail}")
        if sum(1 for k in obj if INDEX_KEY.fullmatch(str(k))) > MAX_INDEX_KEYS:
            raise ValueError(f"refusing to write a dict with index-like keys at {trail}")
        n = 0
        for k, v in obj.items():
            _walk_output(k, trail, "")
            n += _walk_output(v, f"{trail}/{k}", str(k))
        return n
    if isinstance(obj, (list, tuple)):
        if len(obj) > MAX_LIST:
            raise ValueError(f"refusing to write a list of {len(obj)} values at {trail}")
        return sum(_walk_output(v, trail, key) for v in obj)
    if isinstance(obj, str):
        if ENTITY_TOKEN.search(obj) or obj == "bd":
            raise ValueError(f"refusing to write an entity reference at {trail}")
        if DATE_COMPACT.search(obj) or DATE_SLASH.search(obj):
            raise ValueError(f"refusing to write a date at {trail}")
    elif isinstance(obj, int) and not isinstance(obj, bool) and key not in EPOCH_OK_KEYS:
        if any(lo <= obj < hi for lo, hi in EPOCH_RANGES):
            raise ValueError(f"refusing to write an epoch timestamp at {trail}")
        if DATE_INT_RANGE[0] <= obj <= DATE_INT_RANGE[1]:
            raise ValueError(f"refusing to write an integer date at {trail}")
    return 1


def git_commit() -> str:
    env = os.environ.get("TWIN_GIT_COMMIT")
    if env:
        return env
    try:  # local git only; no network involved
        out = subprocess.run(["git", "-C", str(Path(__file__).parent), "rev-parse", "HEAD"],
                             capture_output=True, text=True, timeout=10, check=True)
        return out.stdout.strip()
    except Exception:
        return "unknown"


# ---------------------------------------------------------------- data -> frames
def load_sources(root: Path, min_quarters: int) -> tuple[PrivateData, dict]:
    data = SOURCES["ha_storage"](root, min_quarters)
    extra = {}
    stats_dir, mapping = root / "ha_stats", root / "mapping.json"
    csvs = sorted(stats_dir.glob("*.csv")) if stats_dir.is_dir() else []
    if csvs and mapping.exists():
        from .loaders import load_ha_statistics

        frames = [load_ha_statistics(c, mapping) for c in csvs]
        extra["stats"] = pd.concat(frames).sort_index()
        extra["stats"] = extra["stats"][~extra["stats"].index.duplicated()]
        for i, c in enumerate(csvs):
            data.hashes[f"ha_stats[{i}]"] = sha256_file(c)
        data.hashes["mapping_json"] = sha256_file(mapping)
    return data, extra


def day_segments(load: pd.DataFrame, min_days: int):
    """Consecutive included local days -> list of day lists; shorter ones are dropped (counted)."""
    days = load.groupby("local_day")["day_included"].first()
    days.index = pd.to_datetime(days.index)
    segs, cur = [], []
    for day, ok in days.items():
        if ok and cur and day - cur[-1] == pd.Timedelta(days=1):
            cur.append(day)
        elif ok:
            if cur:
                segs.append(cur)
            cur = [day]
        elif cur:
            segs.append(cur)
            cur = []
    if cur:
        segs.append(cur)
    keep = [s for s in segs if len(s) >= min_days]
    return keep, sum(len(s) for s in segs) - sum(len(s) for s in keep)


def build_segment_frame(rows: pd.DataFrame, spot_all, wx_all, args, issued, variant, stats_pv=None):
    """One contiguous segment -> simulator frame (kW). Returns (frame, counts)."""
    idx = rows.index.tz_convert(DEFAULT_TZ)
    load_kwh = rows["load_kwh"].to_numpy(float).copy()
    counts = {"quarters": len(rows), "filled_quarters": 0, "ev_unknown_quarters": 0}
    if args.ev_mode == "exclude":
        ev = rows["ev_kwh"].to_numpy(float)
        counts["ev_unknown_quarters"] = int(np.isnan(ev).sum())
        load_kwh = load_kwh - np.nan_to_num(ev)
    s = pd.Series(load_kwh, index=idx)
    counts["filled_quarters"] = int(s.isna().sum())
    s = s.interpolate(limit=FILL_LIMIT, limit_area="inside").ffill(limit=FILL_LIMIT).bfill(limit=FILL_LIMIT)
    if s.isna().any():
        raise ValueError("a gap longer than 2 h inside an included day; lower --min-quarters is not the fix, check the data")
    load_kw = np.clip(s.to_numpy(), 0, None) * 4.0
    spot = spot_all.reindex(rows.index)
    wx = wx_all.reindex(rows.index)
    if spot.isna().any() or wx.isna().any().any():
        raise ValueError("public price/weather snapshots do not cover the data period; refresh them with scripts/fetch_*.py")
    pv = PVParams(kwp=args.pv_kwp)
    arrays = parse_pv_arrays(getattr(args, "pv_array", None))
    per_array = None
    if arrays:  # one plane-of-array model per array; measured PV (if any) is split by the modelled shares
        per_array = pv_array_power(arrays, wx["ghi_wm2"].to_numpy(), wx["temp_c"].to_numpy(), idx)
        pv_kw = np.sum(list(per_array.values()), axis=0)
    else:
        pv_kw = pv_from_irradiance(wx["gti_wm2"], wx["temp_c"], pv)
    if stats_pv is not None:  # measured PV (ha_stats) replaces the model where present
        meas = stats_pv.reindex(rows.index)
        counts["pv_measured_quarters"] = int(meas.notna().sum())
        has = meas.notna().to_numpy()
        if per_array:
            for a in arrays:
                share = np.where(pv_kw > 1e-9, per_array[a.column] / np.where(pv_kw > 1e-9, pv_kw, 1.0), a.kwp / sum(x.kwp for x in arrays))
                per_array[a.column] = np.where(has, meas.to_numpy() * share, per_array[a.column])
        pv_kw = np.where(has, meas.to_numpy(), pv_kw)
    df = pd.DataFrame({"load_kw": load_kw, "pv_kw": pv_kw, "spot_eur_kwh": spot.to_numpy(), "temp_c": wx["temp_c"].to_numpy()}, index=idx)
    if arrays:
        for col, v in per_array.items():
            df[col] = v
        f, p10, p90, df.attrs["pv_forecast"] = pv_arrays_forecast_columns(arrays, per_array, SEED, 0.0, 1.0, PV_SHAPE_MIX, PV_ARRAY_CORR)
    else:
        f, p10, p90 = pv_issue_forecast(pv_kw, smooth_pv(pv_kw), np.zeros(len(df)), np.full(len(df), 24.0), pv.kwp, 0.0, 0.0, PV_SHAPE_MIX)
        df.attrs["pv_forecast"] = {"seed": SEED, "kwp": pv.kwp, "bias": 0.0, "scale": 1.0, "shape_mix": PV_SHAPE_MIX}
    df["pv_forecast_kw"], df["pv_p10_kw"], df["pv_p90_kw"] = f, p10, p90
    df["load_forecast_kw"] = load_forecast(df["load_kw"], fallback_kw=float(np.mean(load_kw)), lag_days=2)
    if variant == "twin_forecast":
        df.attrs["load_forecast"] = {"seed": SEED, "scale": 1.0}
    else:
        df.attrs["load_forecast_issues"] = issued
    df.index.name = "ts"
    return validate_frame(df), counts


def strategy_args(args) -> Namespace:
    dp = argparse.ArgumentParser()
    current_dp.add_cli_args(dp)  # production defaults for the optional current_integration strategy
    return Namespace(rbc_quarters=16, terminal_frac=0.8, lp_window_days=0, lp_commit_days=0, lp_binary=False,
                     pf_eff_mode="top", pf_bound_gap=1e-9,
                     **vars(dp.parse_args([])))


def run_strategy(name, frames, tariff, battery, args):
    """Run one strategy on every segment; additive summary fields are summed, end SoC averaged."""
    parts, daily = [], []
    for frame in frames:
        strat = build_strategy(name, frame, tariff, battery, strategy_args(args))
        res = simulate(frame, tariff, battery, strat)
        parts.append(res.summary)
        daily.append(res.daily())
    total = {k: float(sum(p[k] for p in parts)) for k in parts[0]}
    total["end_soc_kwh"] = float(np.mean([p["end_soc_kwh"] for p in parts]))
    return total, pd.concat(daily)


def finish(summaries: dict, dailies: dict) -> dict:
    base = summaries.get("no_battery")
    out = {}
    for name, s in summaries.items():
        row = {k: round(v, 4) for k, v in s.items()}
        row["savings_vs_no_battery_eur"] = round(base["soc_adjusted_total_eur"] - s["soc_adjusted_total_eur"], 4) if base else None
        out[name] = row
    pf = out.get("perfect_foresight_lp")
    for row in out.values():
        ok = pf and pf["savings_vs_no_battery_eur"] and row["savings_vs_no_battery_eur"] is not None
        row["pf_captured_pct"] = round(100 * row["savings_vs_no_battery_eur"] / pf["savings_vs_no_battery_eur"], 2) if ok else None
    return out


def monthly(dailies: dict, min_days: int = MIN_MONTH_DAYS) -> tuple[dict, int]:
    """Per month and strategy: grid cost + degradation (NOT SoC-adjusted, no fixed costs) and savings vs no_battery.
    Months with fewer than ``min_days`` included days are left out; their number is returned."""
    cost, ndays = {}, {}
    for name, d in dailies.items():
        cost[name] = (d["grid_cost_eur"] + d["degradation_eur"]).groupby(d.index.str[:7]).sum()
        ndays[name] = d.groupby(d.index.str[:7]).size()
    first = next(iter(ndays.values()))
    hidden = int((first < min_days).sum())
    out = {}
    for name, m in cost.items():
        out[name] = {}
        for month, v in m.items():
            if ndays[name][month] < min_days:
                continue
            row = {"cost_eur": round(float(v), 4)}
            if "no_battery" in cost:
                row["savings_vs_no_battery_eur"] = round(float(cost["no_battery"][month] - v), 4)
            out[name][month] = row
    return out, hidden


# ---------------------------------------------------------------- statistics
def _month_stats(rows: pd.DataFrame) -> dict:
    out = {}
    for month, g in rows.groupby("month"):
        a, f = g["actual_kwh"], g["forecast_kwh"]
        out[month] = {
            "days": int(len(g)),
            "daily_mape_pct": round(float((((f - a).abs()) / a).mean() * 100), 2),
            "bias_pct": round(float((f - a).sum() / a.sum() * 100), 2),
        }
    ok = rows
    out["all"] = {
        "days": int(len(ok)),
        "daily_mape_pct": round(float((((ok["forecast_kwh"] - ok["actual_kwh"]).abs()) / ok["actual_kwh"]).mean() * 100), 2),
        "bias_pct": round(float((ok["forecast_kwh"] - ok["actual_kwh"]).sum() / ok["actual_kwh"].sum() * 100), 2),
    }
    return out


def forecast_error_stats(data: PrivateData) -> dict:
    """Integration forecast (day-ahead issue) vs actual, aggregated per month. MAPE over daily energy, bias =
    sum(forecast - actual) / sum(actual). Quarter-level wMAPE = sum|error| / sum(actual)."""
    load = data.load[data.load["day_included"]]
    res = {}
    if load["load_forecast_kwh"].notna().any():
        g = load.dropna(subset=["load_forecast_kwh", "load_kwh"])
        full = g.groupby("local_day").filter(lambda x: len(x) >= MIN_QUARTERS)
        variants = {"vs_load_incl_ev": full["load_kwh"]}
        if full["ev_kwh"].notna().any():
            variants["vs_load_excl_ev"] = full["load_kwh"] - full["ev_kwh"].fillna(0)
        for name, actual in variants.items():
            df = pd.DataFrame({"a": actual, "f": full["load_forecast_kwh"], "day": full["local_day"]})
            df["abs"] = (df["f"] - df["a"]).abs()
            day = df.groupby("day").agg(actual_kwh=("a", "sum"), forecast_kwh=("f", "sum"), abs_kwh=("abs", "sum"))
            day = day[day["actual_kwh"] > 1.0]
            day["month"] = day.index.str[:7]
            if day.empty:
                continue
            stats = _month_stats(day)
            for month, g2 in day.groupby("month"):
                stats[month]["quarter_wmape_pct"] = round(float(g2["abs_kwh"].sum() / g2["actual_kwh"].sum() * 100), 2)
            stats["all"]["quarter_wmape_pct"] = round(float(day["abs_kwh"].sum() / day["actual_kwh"].sum() * 100), 2)
            res[name] = stats
    idx = pd.DataFrame(data.forecast_index).T
    if not idx.empty:
        idx = idx.dropna(subset=["ps", "as"])
        idx = idx[idx["as"] > 1.0]
        if not idx.empty:
            idx = idx.assign(actual_kwh=idx["as"], forecast_kwh=idx["ps"], month=idx.index.str[:7])
            s = _month_stats(idx)
            for month, g in idx.groupby("month"):
                if "ae" in g and g["ae"].notna().any():
                    s[month]["quarter_wmape_pct"] = round(float(g["ae"].sum() / g["as"].sum() * 100), 2)
                if "cf" in g and g["cf"].notna().any():
                    s[month]["mean_confidence_pct"] = round(float(g["cf"].mean()), 1)
            res["integration_forecast_index"] = s
    return res


def energy_signature(data: PrivateData, wx_all: pd.DataFrame, min_quarters: int) -> dict:
    """Daily energy (EV excluded via ``e``) vs daily mean outdoor temperature; aggregates only. Days with missing
    quarters are scaled to a full day. Also the day-ahead integration forecast's daily MAPE, on exactly the same
    days (``shared_days``) as the signature's leave-one-out MAPE."""
    from .signature import fit_signature

    load = data.load[data.load["day_included"]]
    ex_ev = load["load_kwh"] - load["ev_kwh"].fillna(0)
    g = pd.DataFrame({"a": ex_ev, "f": load["load_forecast_kwh"], "day": load["local_day"]}).groupby("day")
    n_real, n_meas = g.size(), g["a"].count()
    day = pd.DataFrame({"actual": g["a"].sum() * n_real / n_meas, "forecast": g["f"].sum(min_count=96), "n": n_meas})
    day = day[day["n"] >= min_quarters]
    temp = wx_all["temp_c"].groupby(wx_all.index.tz_convert(DEFAULT_TZ).strftime("%Y-%m-%d")).mean()
    day["temp"] = temp.reindex(day.index)
    has_f = day["forecast"].notna().to_numpy()
    # one day mask for everything: days with a temperature, positive load and an integration forecast
    return fit_signature(day["temp"].to_numpy(), day["actual"].to_numpy(), has_f, day["forecast"].to_numpy())


def solve_time_stats(ms) -> dict | None:
    if not ms:
        return None
    a = np.array(ms, float)
    return {"n": int(len(a)), "median_ms": round(float(np.median(a)), 1), "p95_ms": round(float(np.percentile(a, 95)), 1), "max_ms": round(float(a.max()), 1)}


# ---------------------------------------------------------------- report
def markdown(res: dict) -> str:
    m = res["meta"]
    lines = [
        "# Private run results (aggregated)", "",
        f"Scenario {m['year_scenario']}, strategies {', '.join(m['strategies'])}, EV mode `{m['ev_mode']}`, "
        f"commit `{m['git_commit'][:12]}`. PV is **{m['pv_source']}** ({m['pv_kwp'] if not m['pv_arrays_kwp'] else m['pv_arrays_kwp']} kWp, ASSUMPTION). "
        f"Months: {', '.join(m['months'])}.", "",
        "All savings use the SoC-adjusted total (end SoC valued at the period's mean import price x discharge efficiency). "
        "`mpc_*` results are an UPPER estimate for the twin variant (synthetic forecast errors); `integration_forecast` uses the "
        "forecasts the integration really issued.", "",
    ]
    for var, strategies in res["variants"].items():
        lines += [f"## Variant `{var}`", "",
                  "| Strategy | Net cost € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Cycles |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|"]
        for n, s in strategies.items():
            p = "n/a" if s["pf_captured_pct"] is None else f"{s['pf_captured_pct']:.1f}"
            sv = "n/a" if s["savings_vs_no_battery_eur"] is None else f"{s['savings_vs_no_battery_eur']:.2f}"
            lines.append(f"| {n} | {s['net_cost_eur']:.2f} | {s['total_cost_eur']:.2f} | {s['end_soc_kwh']:.2f} | "
                         f"{s['soc_adjusted_total_eur']:.2f} | {sv} | {p} | {s['cycles']:.1f} |")
        lines += ["", "Monthly savings vs no_battery in € (grid cost + degradation). CAVEAT: NOT SoC-adjusted and without fixed "
                  "costs; the battery's end-of-month SoC differs per strategy (see end SoC above), so rows are only indicative "
                  f"and need not add up to the totals. Months with fewer than {MIN_MONTH_DAYS} included days are hidden "
                  f"({res['monthly_hidden_months']} month(s)).", ""]
        months = res["monthly"][var].get("no_battery", next(iter(res["monthly"][var].values()), {})).keys()
        lines += ["| Strategy | " + " | ".join(months) + " |", "|---|" + "---:|" * len(months)]
        for n, mm in res["monthly"][var].items():
            lines.append(f"| {n} | " + " | ".join(str(mm[k].get("savings_vs_no_battery_eur", mm[k]["cost_eur"])) for k in months) + " |")
        lines.append("")
    sig = res["energy_signature"]
    lines += ["## Energy signature (daily load excl. EV vs daily mean outdoor temperature)", "",
              "Model: load = base + h x max(0, Tb_h - T) + c x max(0, T - Tb_c), kWh/day. In-sample MAPE is optimistic; "
              "the leave-one-out MAPE is a LOWER BOUND of a real temperature-aware forecast's error: the balance temperatures are "
              "chosen on all days and the signature uses the OBSERVED daily temperature, not a forecast one. The integration forecast "
              "excludes EV (per forecast_index `as`), so the comparison uses the actual load excluding EV. Both MAPEs are computed on "
              "the same days (`shared_days`).", "",
              "```json", json.dumps(sig, indent=2, sort_keys=True), "```", ""]
    lines += ["## Integration forecast error (day-ahead)", ""]
    for name, stats in res["forecast_error"].items():
        lines += [f"`{name}`:", "", "| Month | Days | Daily MAPE % | Bias % |", "|---|---:|---:|---:|"]
        lines += [f"| {k} | {v['days']} | {v['daily_mape_pct']} | {v['bias_pct']} |" for k, v in stats.items()]
        lines.append("")
    lines += ["## Solve times of the live optimizer (ms)", "", f"{res['solve_times'] or 'n/a'}", "",
              "## Data coverage", "", "```json", json.dumps(res["coverage"], indent=2, sort_keys=True), "```", "",
              "## Input sha256", ""]
    lines += [f"* `{k}`: `{v}`" for k, v in res["meta"]["input_sha256"].items()]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m twin.private_run", description=__doc__.split("\n\n")[0])
    ap.add_argument("--data", default=os.environ.get("TWIN_PRIVATE_DATA"), help="private data root (default: env TWIN_PRIVATE_DATA)")
    ap.add_argument("--out", default=os.environ.get("TWIN_PRIVATE_OUT"), help="output directory outside any git work tree (default: env TWIN_PRIVATE_OUT)")
    ap.add_argument("--year-scenario", default="2027", choices=["2026", "2027"])
    ap.add_argument("--strategies", default=",".join(DEFAULT_STRATEGIES))
    ap.add_argument("--degradation-eur-kwh", type=float)
    ap.add_argument("--power-kw", type=float, help="max charge and discharge power")
    ap.add_argument("--capacity-kwh", type=float)
    ap.add_argument("--pv-kwp", type=float, default=5.0, help="ASSUMPTION: PV is modelled from irradiance")
    ap.add_argument("--pv-array", action="append", default=[], metavar="NAME:KWP:AZIMUTH_DEG:TILT_DEG",
                    help="repeatable: one PV array (azimuth 90 = east, 180 = south, 270 = west); replaces --pv-kwp. "
                    "Only name and kWp are recorded in the output")
    ap.add_argument("--inverter-ac-kw", type=float, help="shared AC limit (kW) of the hybrid inverter for PV and battery (default: off)")
    ap.add_argument("--ev-mode", default="include", choices=["include", "exclude"])
    ap.add_argument("--min-quarters", type=int, default=MIN_QUARTERS, help="a day with fewer measured quarters is excluded")
    ap.add_argument("--min-segment-days", type=int, default=3, help="shorter runs of consecutive included days are dropped")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    if not args.data or not args.out:
        raise SystemExit("--data and --out are required (or env TWIN_PRIVATE_DATA / TWIN_PRIVATE_OUT)")
    out = Path(args.out)
    if inside_git_worktree(out):
        raise SystemExit("refusing to write private results inside a git work tree (privacy); use --out outside the repository")
    names = [s.strip() for s in args.strategies.split(",") if s.strip()]
    bad = [n for n in names if n not in STRATEGY_NAMES]
    if bad:
        raise SystemExit(f"unknown strategies {bad}; choose from {', '.join(STRATEGY_NAMES)}")

    data, extra = load_sources(Path(args.data), args.min_quarters)
    segments, dropped_days = day_segments(data.load, args.min_segment_days)
    if not segments:
        raise SystemExit("no segment of consecutive included days is long enough; see the coverage numbers above")
    issued = data.issued()
    snap_p, snap_w = latest_snapshot("prices"), latest_snapshot("weather")
    spot_all, wx_all = load_price_snapshot(snap_p), load_weather_snapshot(snap_w)
    stats_pv = extra["stats"]["pv_kw"] if "stats" in extra and "pv_kw" in extra["stats"] else None

    battery = BatteryParams()
    over = {k: v for k, v in {"capacity_kwh": args.capacity_kwh, "degradation_eur_kwh": args.degradation_eur_kwh}.items() if v is not None}
    if args.power_kw is not None:
        over.update(max_charge_kw=args.power_kw, max_discharge_kw=args.power_kw)
    if args.inverter_ac_kw is not None:
        over["inverter_ac_kw"] = args.inverter_ac_kw
    battery = replace(battery, **over)
    tariff = TariffParams.scenario(args.year_scenario)

    sim_counts = {"quarters": 0, "filled_quarters": 0, "ev_unknown_quarters": 0, "pv_measured_quarters": 0}
    summaries = {v: {} for v in VARIANTS}
    dailies = {v: {} for v in VARIANTS}
    shared = {}
    for variant in VARIANTS:
        frames = []
        for seg in segments:
            keys = {d.strftime("%Y-%m-%d") for d in seg}
            rows = data.load[data.load["local_day"].isin(keys)]
            frame, counts = build_segment_frame(rows, spot_all, wx_all, args, issued, variant, stats_pv)
            frames.append(frame)
            if variant == VARIANTS[0]:
                for k in sim_counts:
                    sim_counts[k] += counts.get(k, 0)
        for name in names:
            if name not in FORECAST_DEPENDENT and name in shared:
                summaries[variant][name], dailies[variant][name] = shared[name]
                continue
            log.info("variant %s: strategy %s on %d segment(s)", variant, name, len(frames))
            summaries[variant][name], dailies[variant][name] = run_strategy(name, frames, tariff, battery, args)
            if name not in FORECAST_DEPENDENT:
                shared[name] = (summaries[variant][name], dailies[variant][name])

    cov = dict(data.coverage)
    cov.update(
        segments=len(segments), simulated_days=sum(len(s) for s in segments), days_dropped_short_segments=dropped_days,
        simulated_quarters=sim_counts["quarters"],
        filled_quarter_share=round(sim_counts["filled_quarters"] / max(sim_counts["quarters"], 1), 4),
        ev_unknown_quarters=sim_counts["ev_unknown_quarters"], pv_measured_quarters=sim_counts["pv_measured_quarters"],
    )
    months = sorted({k for d in dailies[VARIANTS[0]].values() for k in d.index.str[:7]})
    hashes = dict(data.hashes)
    hashes["public:prices_snapshot"] = sha256_file(snap_p)
    hashes["public:weather_snapshot"] = sha256_file(snap_w)
    result = {
        "meta": {
            "git_commit": git_commit(), "year_scenario": args.year_scenario, "strategies": names, "ev_mode": args.ev_mode,
            "pv_source": "measured+modelled" if stats_pv is not None else "modelled", "pv_kwp": args.pv_kwp,
            "pv_arrays_kwp": {a.name: a.kwp for a in parse_pv_arrays(args.pv_array)},
            "months": months, "seed": SEED, "input_sha256": hashes,
            "public_snapshots": {"prices": snap_p.name, "weather": snap_w.name},
            "battery": {k: (v if v != float("inf") else "inf") for k, v in battery.__dict__.items()},
            "tariff": tariff.__dict__,
            "variants": {
                "twin_forecast": "the twin's own causal load forecast with lead-dependent per-issue error (synthetic noise)",
                "integration_forecast": "the load forecasts the integration really issued (latest issue at or before each decision time; "
                                        "twin forecast only where no issue exists)",
            },
        },
        "variants": {v: finish(summaries[v], dailies[v]) for v in VARIANTS},
        "monthly": {v: monthly(dailies[v])[0] for v in VARIANTS},
        "monthly_hidden_months": monthly(dailies[VARIANTS[0]])[1],
        "energy_signature": energy_signature(data, wx_all, args.min_quarters),
        "forecast_error": forecast_error_stats(data),
        "solve_times": solve_time_stats(data.solve_ms),
        "coverage": cov,
    }
    check_output(result)
    text = markdown(result)
    check_output(text)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    (out / "results.md").write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
