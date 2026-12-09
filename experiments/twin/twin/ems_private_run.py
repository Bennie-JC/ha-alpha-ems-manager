"""Shielded backtest of the EmsLP, current-DP and self-consumption strategies on PRIVATE data.

    python -m twin.ems_private_run --data /data --out /out [--seed 42]

``--data`` (or ``TWIN_PRIVATE_DATA``) is read only after ``--out`` passed its checks: ``--out`` must lie outside
any git work tree (symlinks resolved) and outside the data directory. Only the aggregated, allow-listed result
``ems_summary.json`` is written, after ``private_run.check_output`` accepted it; nothing is created otherwise.
No dates, entity ids, file names or per-day / per-quarter values reach the output (lessons fd8e09e5, 705447b7).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from argparse import Namespace
from dataclasses import replace
from pathlib import Path

import pandas as pd

from .battery import BatteryParams
from .private_data import MIN_QUARTERS, sha256_file
from .private_run import (
    MIN_MONTH_DAYS,
    build_segment_frame,
    check_output,
    day_segments,
    inside_git_worktree,
    load_sources,
    run_strategy,
)
from .realdata import latest_snapshot, load_price_snapshot, load_weather_snapshot
from .run import pessimistic_frame
from .tariff import TariffParams

SCHEMA_VERSION = 1
PESSIMISTIC_SCALE = 1.5
YEAR_SCENARIO = "2027"
MIN_SEGMENT_DAYS = 3
# result key -> strategy name known to ``run.build_strategy``; names never come from input
STRATEGIES = {"ems_lp": "ems_lp", "current_dp": "current_integration", "self_consumption": "self_consumption"}
INPUT_KEYS = ("prices", "load", "pv", "config")
STRATEGY_FIELDS = ("total_eur", "soc_adjusted_total_eur", "end_soc_kwh", "pessimistic_delta_eur")
MONTH_FIELDS = ("days", "month_index", "net_eur")  # sorted, as compared by the key-set test
# The exact output schema: dict -> its keys; a tuple holds the keys of every row / value below it.
ALLOWED_KEYS = {
    "schema_version": None,
    "seed": None,
    "input_sha256": dict.fromkeys(INPUT_KEYS),
    "strategies": {
        "ems_lp": {**dict.fromkeys(STRATEGY_FIELDS), "lp_objective_eur": None},
        "current_dp": dict.fromkeys(STRATEGY_FIELDS),
        "self_consumption": dict.fromkeys(STRATEGY_FIELDS),
    },
    "months": dict.fromkeys(STRATEGIES, MONTH_FIELDS),
}
OUT_NAME = "ems_summary.json"


def _is_hex64(v) -> bool:
    return isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdef" for c in v)


def check_schema(result: dict) -> None:
    """Refuse a result whose keys differ from ``ALLOWED_KEYS`` (recursive, exact)."""
    def walk(obj, schema, trail):
        if isinstance(schema, tuple):  # list of rows with exactly these keys
            if not isinstance(obj, list) or len(obj) > 12:
                raise ValueError(f"unexpected row list at {trail}")
            for row in obj:
                if not isinstance(row, dict) or set(row) != set(schema):
                    raise ValueError(f"unexpected row keys at {trail}")
        elif isinstance(schema, dict):
            if not isinstance(obj, dict) or set(obj) != set(schema):
                raise ValueError(f"unexpected keys at {trail or '/'}")
            for k, sub in schema.items():
                walk(obj[k], sub, f"{trail}/{k}")
        elif isinstance(obj, (dict, list, tuple)):
            raise ValueError(f"unexpected structure at {trail}")

    walk(result, ALLOWED_KEYS, "")
    if not all(_is_hex64(v) for v in result["input_sha256"].values()):
        raise ValueError("input_sha256 values must be 64-hex digests")


def refuse_out(out: Path, data: Path) -> str | None:
    """Reason to refuse ``--out`` (checked before ``--data`` is opened), else None. Paths are resolved."""
    if inside_git_worktree(out):
        return "refusing to write private results inside a git work tree (privacy); use --out outside the repository"
    o, d = out.resolve(), data.resolve()
    if o == d or o.is_relative_to(d):
        return "refusing to write private results inside the data directory (or equal to it); use a separate --out"
    return None


def _monthly(daily: pd.DataFrame) -> list[dict]:
    """Net cost (grid + degradation, not SoC-adjusted) per calendar month; thin months are hidden."""
    net = daily["grid_cost_eur"] + daily["degradation_eur"]
    month = pd.Series(daily.index.str[5:7].astype(int), index=daily.index)
    rows = []
    for m in sorted(set(month)):
        sel = month == m
        if int(sel.sum()) >= MIN_MONTH_DAYS:
            rows.append({"month_index": int(m), "days": int(sel.sum()), "net_eur": round(float(net[sel].sum()), 4)})
    return rows[:12]


def build_result(data_root: Path, seed: int) -> dict:
    data, _extra = load_sources(data_root, MIN_QUARTERS)
    segments, _dropped = day_segments(data.load, MIN_SEGMENT_DAYS)
    if not segments:
        raise SystemExit("no segment of consecutive included days is long enough")
    snap_p, snap_w = latest_snapshot("prices"), latest_snapshot("weather")
    spot_all, wx_all = load_price_snapshot(snap_p), load_weather_snapshot(snap_w)
    fargs = Namespace(ev_mode="include", pv_array=[], pv_kwp=5.0)
    frames = []
    for seg in segments:
        keys = {d.strftime("%Y-%m-%d") for d in seg}
        rows = data.load[data.load["local_day"].isin(keys)]
        frame, _ = build_segment_frame(rows, spot_all, wx_all, fargs, None, "twin_forecast", None)
        for key in ("pv_forecast", "load_forecast"):
            if frame.attrs.get(key):
                frame.attrs[key] = {**frame.attrs[key], "seed": seed}
        frames.append(frame)
    pess = [pessimistic_frame(f, PESSIMISTIC_SCALE) for f in frames]
    battery, tariff = BatteryParams(), TariffParams.scenario(YEAR_SCENARIO)
    sargs = Namespace()
    strategies, months = {}, {}
    for key, name in STRATEGIES.items():
        summ, daily = run_strategy(name, frames, tariff, battery, sargs)
        if all(p is not None for p in pess):
            psumm, _ = run_strategy(name, pess, tariff, battery, sargs)
            delta = psumm["soc_adjusted_total_eur"] - summ["soc_adjusted_total_eur"]
        else:
            delta = 0.0  # static forecast columns: an error scale has no effect
        row = {
            "total_eur": round(summ["total_cost_eur"], 4), "soc_adjusted_total_eur": round(summ["soc_adjusted_total_eur"], 4),
            "end_soc_kwh": round(summ["end_soc_kwh"], 4), "pessimistic_delta_eur": round(float(delta), 4),
        }
        if key == "ems_lp":
            row["lp_objective_eur"] = round(float(summ.get("lp_objective_eur", 0.0)), 4)
        strategies[key] = row
        months[key] = _monthly(daily)
    load_digest = hashlib.sha256("".join(f"{k}={v}" for k, v in sorted(data.hashes.items())).encode()).hexdigest()
    config = {"seed": seed, "scenario": YEAR_SCENARIO, "pessimistic_scale": PESSIMISTIC_SCALE, "battery": repr(replace(battery))}
    return {
        "schema_version": SCHEMA_VERSION, "seed": seed,
        "input_sha256": {
            "prices": sha256_file(snap_p), "load": load_digest, "pv": sha256_file(snap_w),
            "config": hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(),
        },
        "strategies": strategies, "months": months,
    }


def write_result(result: dict, out: Path) -> Path:
    """Guard first, then create ``out`` and write; nothing is created when a guard refuses."""
    check_schema(result)
    check_output(result)
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    out.mkdir(parents=True, exist_ok=True)
    path = out / OUT_NAME
    path.write_text(text)
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m twin.ems_private_run", description=__doc__.split("\n\n")[0])
    ap.add_argument("--data", default=os.environ.get("TWIN_PRIVATE_DATA"), help="private data root (default: env TWIN_PRIVATE_DATA)")
    ap.add_argument("--out", required=True, help="output directory outside any git work tree and outside --data")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)
    if not args.data:
        raise SystemExit("--data is required (or env TWIN_PRIVATE_DATA)")
    reason = refuse_out(Path(args.out), Path(args.data))
    if reason:
        raise SystemExit(reason)
    result = build_result(Path(args.data), args.seed)
    write_result(result, Path(args.out))
    print(f"wrote {OUT_NAME} ({len(result['strategies'])} strategies)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
