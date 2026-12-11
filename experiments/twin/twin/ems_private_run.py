"""Shielded backtest of the EmsLP, current-DP and self-consumption strategies.

    python -m twin.ems_private_run --data /data --out /out [--seed 42]

Runs on PRIVATE data. ``--data`` (or ``TWIN_PRIVATE_DATA``) is read only after
``--out`` passed its checks: ``--out`` must lie outside any git work tree
(symlinks resolved) and outside the data directory. Only the aggregated,
allow-listed result ``ems_summary.json`` is written, after
``private_run.check_output`` accepted it; nothing is created otherwise. No
dates, entity ids, file names or per-day / per-quarter values reach the output
(lessons fd8e09e5, 705447b7).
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
from .forecast_error import aggregate_forecast_error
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

SCHEMA_VERSION = 2
PESSIMISTIC_SCALE = 1.5
YEAR_SCENARIO = "2027"
MIN_SEGMENT_DAYS = 3
# result key -> strategy name known to ``run.build_strategy``;
# names never come from input
STRATEGIES = {
    "ems_lp": "ems_lp",
    "current_dp": "current_integration",
    "self_consumption": "self_consumption",
}
INPUT_KEYS = ("prices", "load", "pv", "config", "pv_orientations", "forecast_history")
ROW_KEYS = (
    "bias_pct",
    "lead_from_h",
    "lead_to_h",
    "mae_pct",
    "n",
)  # sorted, as compared by the key-set test
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
STRATEGY_FIELDS = (
    "total_eur",
    "soc_adjusted_total_eur",
    "end_soc_kwh",
    "pessimistic_delta_eur",
)
MONTH_FIELDS = (
    "days",
    "month_index",
    "net_eur",
)  # sorted, as compared by the key-set test
# The exact output schema: dict -> its keys; a tuple holds the keys of every
# row / value below it.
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
    "forecast_error": {"array_1": ROW_KEYS, "array_2": ROW_KEYS, "array_3": ROW_KEYS},
}
OUT_NAME = "ems_summary.json"


def _is_hex64(v) -> bool:
    return (
        isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdef" for c in v)
    )


def walk_schema(obj, schema, trail: str) -> None:
    """Refuse ``obj`` unless it matches ``schema`` exactly; errors name a path only."""
    if isinstance(schema, tuple):  # list of rows with exactly these keys
        if not isinstance(obj, list) or len(obj) > 12:
            raise ValueError(f"unexpected row list at {trail}")
        for row in obj:
            if not isinstance(row, dict) or set(row) != set(schema):
                raise ValueError(f"unexpected row keys at {trail}")
            if any(
                isinstance(v, bool) or not isinstance(v, (int, float))
                for v in row.values()
            ):
                raise ValueError(f"non-numeric row value at {trail}")
    elif isinstance(schema, dict):
        if not isinstance(obj, dict) or set(obj) != set(schema):
            raise ValueError(f"unexpected keys at {trail or '/'}")
        for k, sub in schema.items():
            walk_schema(obj[k], sub, f"{trail}/{k}")
    elif isinstance(obj, (dict, list, tuple)):
        raise ValueError(f"unexpected structure at {trail}")


def check_schema(result: dict) -> None:
    """Refuse a result whose keys differ from ``ALLOWED_KEYS`` (recursive, exact)."""
    walk_schema(result, ALLOWED_KEYS, "")
    if not all(_is_hex64(v) for v in result["input_sha256"].values()):
        raise ValueError("input_sha256 values must be 64-hex digests")


def refuse_out(out: Path, data: Path) -> str | None:
    """Reason to refuse ``--out``, else None.

    Checked before ``--data`` is opened. Paths are resolved.
    """
    if inside_git_worktree(out):
        return (
            "refusing to write private results inside a git work tree (privacy); "
            "use --out outside the repository"
        )
    o, d = out.resolve(), data.resolve()
    if o == d or o.is_relative_to(d):
        return (
            "refusing to write private results inside the data directory "
            "(or equal to it); use a separate --out"
        )
    return None


def _monthly(daily: pd.DataFrame) -> list[dict]:
    """Net cost (grid + degradation, not SoC-adjusted) per calendar month.

    Thin months are hidden.
    """
    net = daily["grid_cost_eur"] + daily["degradation_eur"]
    month = pd.Series(daily.index.str[5:7].astype(int), index=daily.index)
    rows = []
    for m in sorted(set(month)):
        sel = month == m
        if int(sel.sum()) >= MIN_MONTH_DAYS:
            rows.append(
                {
                    "month_index": int(m),
                    "days": int(sel.sum()),
                    "net_eur": round(float(net[sel].sum()), 4),
                }
            )
    return rows[:12]


HISTORY_COLUMNS = (
    "orientation",
    "issued_at",
    "target_at",
    "forecast_kwh",
    "actual_kwh",
)


def load_forecast_inputs(
    orientations_path: Path | None, history_path: Path | None
) -> dict:
    """Strict loader for the optional private PV inputs.

    Errors never carry file content, keys or paths.

    ``orientations_path``: JSON list of at most 3 distinct orientation labels.
    ``history_path``: CSV with the columns ``HISTORY_COLUMNS``. Returns
    {label: frame}; empty when no history is given.
    """
    labels = None
    if orientations_path is not None:
        try:
            labels = json.loads(Path(orientations_path).read_text())
        except (OSError, ValueError):
            raise ValueError(
                "pv orientations input could not be read as JSON"
            ) from None
        if not (
            isinstance(labels, list)
            and 0 < len(labels) <= 3
            and all(isinstance(x, str) and x for x in labels)
            and len(set(labels)) == len(labels)
        ):
            raise ValueError(
                "pv orientations input must be a list of 1 to 3 distinct "
                "non-empty strings"
            )
    if history_path is None:
        return {}
    try:
        frame = pd.read_csv(history_path, dtype={"orientation": str})
    except (OSError, ValueError):
        raise ValueError("forecast history input could not be read as CSV") from None
    if list(frame.columns) != list(HISTORY_COLUMNS):
        raise ValueError("forecast history input has unexpected columns")
    try:
        frame["issued_at"] = pd.to_datetime(frame["issued_at"])
        frame["target_at"] = pd.to_datetime(frame["target_at"])
        frame["forecast_kwh"] = frame["forecast_kwh"].astype(float)
        frame["actual_kwh"] = frame["actual_kwh"].astype(float)
    except (ValueError, TypeError):
        raise ValueError("forecast history input has unparsable values") from None
    if frame["orientation"].isna().any():
        raise ValueError("forecast history input has rows without orientation")
    found = sorted(set(frame["orientation"]))
    if labels is not None and not set(found) <= set(labels):
        raise ValueError(
            "forecast history input has an orientation not listed in the "
            "orientations input"
        )
    if len(found) > 3:
        raise ValueError("forecast history input has more than 3 orientations")
    return {k: g.drop(columns="orientation") for k, g in frame.groupby("orientation")}


def _sha256_or_empty(path: Path | None) -> str:
    return EMPTY_SHA256 if path is None else sha256_file(path)


def build_result(
    data_root: Path,
    seed: int,
    pv_orientations: Path | None = None,
    forecast_history: Path | None = None,
) -> dict:
    per_orientation = load_forecast_inputs(pv_orientations, forecast_history)
    data, _extra = load_sources(data_root, MIN_QUARTERS)
    segments, _dropped = day_segments(data.load, MIN_SEGMENT_DAYS)
    if not segments:
        raise SystemExit("no segment of consecutive included days is long enough")
    snap_p, snap_w = latest_snapshot("prices"), latest_snapshot("weather")
    spot_all, wx_all = load_price_snapshot(snap_p), load_weather_snapshot(snap_w)
    fargs = Namespace(ev_mode="include", pv_array=[], pv_kwp=4.0)
    frames = []
    for seg in segments:
        keys = {d.strftime("%Y-%m-%d") for d in seg}
        rows = data.load[data.load["local_day"].isin(keys)]
        frame, _ = build_segment_frame(
            rows, spot_all, wx_all, fargs, None, "twin_forecast", None
        )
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
            "total_eur": round(summ["total_cost_eur"], 4),
            "soc_adjusted_total_eur": round(summ["soc_adjusted_total_eur"], 4),
            "end_soc_kwh": round(summ["end_soc_kwh"], 4),
            "pessimistic_delta_eur": round(float(delta), 4),
        }
        if key == "ems_lp":
            row["lp_objective_eur"] = round(float(summ.get("lp_objective_eur", 0.0)), 4)
        strategies[key] = row
        months[key] = _monthly(daily)
    load_digest = hashlib.sha256(
        "".join(f"{k}={v}" for k, v in sorted(data.hashes.items())).encode()
    ).hexdigest()
    config = {
        "seed": seed,
        "scenario": YEAR_SCENARIO,
        "pessimistic_scale": PESSIMISTIC_SCALE,
        "battery": repr(replace(battery)),
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "input_sha256": {
            "prices": sha256_file(snap_p),
            "load": load_digest,
            "pv": sha256_file(snap_w),
            "config": hashlib.sha256(
                json.dumps(config, sort_keys=True).encode()
            ).hexdigest(),
            "pv_orientations": _sha256_or_empty(pv_orientations),
            "forecast_history": _sha256_or_empty(forecast_history),
        },
        "strategies": strategies,
        "months": months,
        "forecast_error": {
            **{k: [] for k in ("array_1", "array_2", "array_3")},
            **aggregate_forecast_error(per_orientation),
        },
    }


def write_result(result: dict, out: Path) -> Path:
    """Guard first, then create ``out`` and write.

    Nothing is created when a guard refuses.
    """
    check_schema(result)
    check_output(result)
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    out.mkdir(parents=True, exist_ok=True)
    path = out / OUT_NAME
    path.write_text(text)
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m twin.ems_private_run", description=__doc__.split("\n\n")[0]
    )
    ap.add_argument(
        "--data",
        default=os.environ.get("TWIN_PRIVATE_DATA"),
        help="private data root (default: env TWIN_PRIVATE_DATA)",
    )
    ap.add_argument(
        "--out",
        required=True,
        help="output directory outside any git work tree and outside --data",
    )
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument(
        "--pv-orientations",
        default=os.environ.get("TWIN_PV_ORIENTATIONS"),
        help=(
            "optional private JSON list of PV orientation labels "
            "(default: env TWIN_PV_ORIENTATIONS)"
        ),
    )
    ap.add_argument(
        "--forecast-history",
        default=os.environ.get("TWIN_FORECAST_HISTORY"),
        help=(
            "optional private CSV of PV forecast history "
            "(default: env TWIN_FORECAST_HISTORY)"
        ),
    )
    args = ap.parse_args(argv)
    if not args.data:
        raise SystemExit("--data is required (or env TWIN_PRIVATE_DATA)")
    reason = refuse_out(Path(args.out), Path(args.data))
    if reason:
        raise SystemExit(reason)
    result = build_result(
        Path(args.data),
        args.seed,
        Path(args.pv_orientations) if args.pv_orientations else None,
        Path(args.forecast_history) if args.forecast_history else None,
    )
    write_result(result, Path(args.out))
    print(f"wrote {OUT_NAME} ({len(result['strategies'])} strategies)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
