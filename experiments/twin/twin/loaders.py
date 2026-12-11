"""Loaders for Home Assistant exports and the synthetic generator.

Both HA formats are mapped onto the frame columns with a YAML/JSON mapping file
(see README). Cumulative energy counters are converted to average kW per 15-min
interval, W to kW, ct/kWh to EUR/kWh, signs are applied, and several entities may
feed one column (they are summed, e.g. grid import - grid export + pv ...).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .frame import ALL_COLUMNS, DEFAULT_TZ, DT_H, FORECAST_COLUMNS, REQUIRED, STEP, validate_frame
from .synthetic import generate

# unit -> (quantity, factor to the base unit kW / kWh / EUR/kWh / degC)
UNITS = {
    "kW": ("power", 1.0), "W": ("power", 1e-3), "MW": ("power", 1e3),
    "kWh": ("energy", 1.0), "Wh": ("energy", 1e-3), "MWh": ("energy", 1e3),
    "EUR/kWh": ("price", 1.0), "ct/kWh": ("price", 0.01), "EUR/MWh": ("price", 1e-3),
    "C": ("temp", 1.0),
}
COLUMN_QUANTITY = {"spot_eur_kwh": "price", "temp_c": "temp", "load_kw": "power", "pv_kw": "power"}
COLUMN_QUANTITY.update({c: "power" for c in FORECAST_COLUMNS})


def load_mapping(mapping) -> dict:
    """Read a mapping from a dict or a .yaml/.yml/.json file path."""
    if isinstance(mapping, dict):
        cfg = mapping
    else:
        path = Path(mapping)
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".json":
            cfg = json.loads(text)
        else:
            import yaml

            cfg = yaml.safe_load(text)
    if not isinstance(cfg, dict) or not cfg.get("entities"):
        raise ValueError("mapping needs an 'entities' section")
    return cfg


def _spec(entity: str, spec: dict) -> dict:
    column = spec.get("column")
    if column not in ALL_COLUMNS:
        raise ValueError(f"{entity}: column {column!r} is not one of {ALL_COLUMNS}")
    unit = spec.get("unit")
    if unit not in UNITS:
        raise ValueError(f"{entity}: unit {unit!r} is not one of {sorted(UNITS)}")
    quantity, factor = UNITS[unit]
    kind = spec.get("kind", "instant")
    if kind not in ("instant", "cumulative"):
        raise ValueError(f"{entity}: kind must be 'instant' or 'cumulative'")
    want = "energy" if kind == "cumulative" else COLUMN_QUANTITY[column]
    if quantity != want:
        raise ValueError(f"{entity}: unit {unit} ({quantity}) does not fit column {column} / kind {kind}")
    if kind == "cumulative" and COLUMN_QUANTITY[column] != "power":
        raise ValueError(f"{entity}: only power columns can come from a cumulative energy counter")
    return {"column": column, "factor": factor * float(spec.get("sign", 1.0)), "kind": kind, "field": spec.get("field")}


def _instant_to_grid(t: pd.DatetimeIndex, v: np.ndarray, hold_min: float) -> pd.Series:
    """Step-hold the samples (each value valid until the next one, at most ``hold_min``)
    and average over 15-min bins (time weighted at 1 min resolution)."""
    s = pd.Series(v, index=t).sort_index()
    s = s[~s.index.duplicated(keep="last")]
    minutes = pd.date_range(s.index[0].floor("min"), s.index[-1].ceil("min") + pd.Timedelta(minutes=hold_min), freq="1min")
    held = s.reindex(minutes, method="ffill", tolerance=pd.Timedelta(minutes=hold_min))
    return held.resample("15min").mean()


def _cumulative_to_grid(t: pd.DatetimeIndex, v: np.ndarray, hold_min: float) -> pd.Series:
    """Counter in kWh at times ``t`` -> average kW per 15-min interval.

    Counter resets (value drops) are treated as a restart from zero. The counter is
    interpolated linearly in time; intervals whose surrounding samples are further
    apart than ``hold_min`` are NaN.
    """
    s = pd.Series(v, index=t).sort_index()
    s = s[~s.index.duplicated(keep="last")]
    if len(s) < 2:
        return pd.Series(dtype=float)
    vals = s.to_numpy(float)
    diff = np.diff(vals)
    diff = np.where(diff < 0, vals[1:], diff)
    cum = np.concatenate([[0.0], np.cumsum(diff)])
    times = s.index
    grid = pd.date_range(times[0].ceil("15min"), times[-1].floor("15min"), freq="15min")
    if len(grid) < 2:
        return pd.Series(dtype=float)
    secs = ((times - times[0]) / pd.Timedelta(seconds=1)).to_numpy()
    gsecs = ((grid - times[0]) / pd.Timedelta(seconds=1)).to_numpy()
    cum_g = np.interp(gsecs, secs, cum)
    kw = np.diff(cum_g) / DT_H
    t_utc = times.tz_convert(None).to_numpy()
    lo = np.searchsorted(t_utc, grid[:-1].tz_convert(None).to_numpy(), side="right") - 1
    hi = np.searchsorted(t_utc, grid[1:].tz_convert(None).to_numpy(), side="left")
    ok = (lo >= 0) & (hi < len(times))
    gap = np.full(len(kw), np.inf)
    gap[ok] = (t_utc[hi[ok]] - t_utc[lo[ok]]) / np.timedelta64(1, "m")
    kw[gap > hold_min] = np.nan
    return pd.Series(kw, index=grid[:-1])


def _assemble(series: dict, cfg: dict, max_gap_steps: int) -> pd.DataFrame:
    """Combine per-entity grid series into a validated frame."""
    cols = {}
    for column, parts in series.items():
        cols[column] = pd.concat(parts, axis=1).sum(axis=1, skipna=False)
    missing = [c for c in REQUIRED if c not in cols]
    if missing:
        raise ValueError(f"mapping does not provide required columns: {missing}")
    df = pd.DataFrame(cols)
    valid = df[list(REQUIRED)].notna().all(axis=1)
    if not valid.any():
        raise ValueError("no interval has all required columns")
    df = df.loc[valid.idxmax() : valid[::-1].idxmax()]
    df = df.reindex(pd.date_range(df.index[0], df.index[-1], freq=STEP))
    df = df.interpolate(limit=max_gap_steps, limit_area="inside")
    left = df[list(REQUIRED)].isna().any(axis=1).sum()
    if left:
        raise ValueError(
            f"{left} intervals remain without data after filling gaps of <= {max_gap_steps} steps; "
            "cut the export to a period with complete data or raise 'max_gap_steps' in the mapping"
        )
    df.index = df.index.tz_convert(cfg.get("timezone", DEFAULT_TZ))
    df.index.name = "ts"
    df = df[[c for c in ALL_COLUMNS if c in df.columns]]
    df[["load_kw", "pv_kw"]] = df[["load_kw", "pv_kw"]].clip(lower=0)
    return validate_frame(df)


def _load(df: pd.DataFrame, id_col: str, time_col: str, value_col, cfg: dict, default_hold: dict, shift_min: float):
    series: dict = {}
    for entity, raw in cfg["entities"].items():
        spec = _spec(entity, raw)
        sub = df[df[id_col] == entity]
        if sub.empty:
            raise ValueError(f"entity {entity} not found in the export")
        field = spec["field"] or value_col(spec["kind"])
        t = pd.to_datetime(sub[time_col], utc=True, format="ISO8601") + pd.Timedelta(minutes=shift_min if spec["kind"] == "cumulative" else 0)
        v = pd.to_numeric(sub[field], errors="coerce")
        ok = v.notna().to_numpy()
        t, v = pd.DatetimeIndex(t[ok]), v[ok].to_numpy(float) * spec["factor"]
        if len(v) == 0:
            raise ValueError(f"entity {entity}: no numeric values")
        hold = float(raw.get("max_hold_minutes", cfg.get("max_hold_minutes", default_hold[spec["kind"]])))
        grid = (_cumulative_to_grid if spec["kind"] == "cumulative" else _instant_to_grid)(t, v, hold)
        series.setdefault(spec["column"], []).append(grid)
    return _assemble(series, cfg, int(cfg.get("max_gap_steps", 8)))


def load_ha_statistics(csv_path, mapping) -> pd.DataFrame:
    """HA long-term statistics CSV: ``statistic_id,start,mean,min,max,state,sum``.

    ``start`` is the period start (UTC). Instant entities use the ``mean`` field,
    cumulative ones the ``sum`` field (override per entity with ``field``). HA stores
    the counter value at the END of the period, so a cumulative sample is placed at
    ``start + period_minutes`` (default 60).
    """
    cfg = load_mapping(mapping)
    period = float(cfg.get("period_minutes", 60))
    df = pd.read_csv(csv_path)
    # instant: the value of period [start, start+period) is held for exactly that period
    hold = {"instant": period, "cumulative": 2 * period}
    return _load(df, "statistic_id", "start", lambda kind: "sum" if kind == "cumulative" else "mean", cfg, hold, period)


def load_ha_history(csv_path, mapping) -> pd.DataFrame:
    """HA History CSV export: ``entity_id,state,last_changed`` (non-numeric states such
    as ``unknown`` / ``unavailable`` are ignored). Instant states are held until the
    next change (at most ``max_hold_minutes``, default 120)."""
    cfg = load_mapping(mapping)
    df = pd.read_csv(csv_path)
    return _load(df, "entity_id", "last_changed", lambda kind: "state", cfg, {"instant": 120.0, "cumulative": 120.0}, 0.0)


def load_data(kind: str, path=None, mapping=None, **synthetic_kwargs) -> pd.DataFrame:
    """Dispatch used by the CLI: 'synthetic', 'ha-stats' or 'ha-history'."""
    if kind == "synthetic":
        return generate(**synthetic_kwargs)
    if kind == "nl-real":
        from .realdata import PVParams, build_nl_real

        kw = dict(synthetic_kwargs)
        kw.pop("year", None)
        pv = PVParams(kwp=kw.pop("kwp", 4.0))
        return build_nl_real(pv=pv, **kw)
    if path is None or mapping is None:
        raise ValueError(f"data kind {kind!r} needs a file and a mapping")
    if kind == "ha-stats":
        return load_ha_statistics(path, mapping)
    if kind == "ha-history":
        return load_ha_history(path, mapping)
    raise ValueError(f"unknown data kind {kind!r}")
