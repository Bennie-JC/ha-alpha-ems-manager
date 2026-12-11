"""Tolerant, offline loaders for the owner's PRIVATE Home Assistant data (see README "Private run").

PRIVACY: this module only READS private files. Nothing it returns for reporting contains raw series,
entity ids, sensor names or the forecast ``bd`` field (that key is dropped while parsing and never stored).
Log lines carry counts and key names only.

Sources form a registry (``SOURCES``): each loader takes the data root and returns a ``PrivateData``
fragment. Only the ``ha_storage`` source (Store JSON of the integration) is implemented; HA statistics CSVs
are handled by ``twin.loaders`` through ``ha_stats/*.csv`` + ``mapping.json``. A ``home-assistant_v2.db``
(SQLite) reader is deliberately not implemented yet.

The nesting of the store files was known from a summary only, so the loaders SEARCH for the documented
shapes instead of assuming a path:

* learning store: any mapping ``YYYY-MM-DD -> {m: [...], e, x, tz}``; any list of dicts with ``solve_ms``;
* forecast store: any dict with a list ``s`` of ``{iat, p: [96 kWh], ...}``; the target day is the nearest
  ancestor key that looks like a date (else a ``d``/``date``/``day`` field); ``p`` starts at local midnight
  of that day;
* forecast_index: any dict with ``sum: {ps, as, ae, cf, ...}``, day as above.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .forecast import IssuedForecasts
from .frame import DEFAULT_TZ

log = logging.getLogger("twin.private")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MIN_QUARTERS = 90  # a day with fewer measured quarters is excluded
DAY_KEYS = ("d", "date", "day")
# Key names of an issued-forecast item that may be reported by name; any other key is only counted.
KNOWN_ITEM_KEYS = frozenset({"iat", "n", "h", "p", "f", "ctx", "fp", "mv", "mp", "s"})


@dataclass
class PrivateData:
    load: pd.DataFrame | None = None  # UTC quarter index; load_kwh, ev_kwh, load_forecast_kwh, day_included
    issues: dict = field(default_factory=dict)  # {date: [(issued_at, [96 kWh])]}
    forecast_index: dict = field(default_factory=dict)  # {date: {ps, as, ae, cf}}
    solve_ms: list = field(default_factory=list)
    coverage: dict = field(default_factory=dict)
    hashes: dict = field(default_factory=dict)  # role -> sha256 (roles, never raw file names)

    def issued(self) -> IssuedForecasts | None:
        return IssuedForecasts(self.issues) if self.issues else None


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_store(path) -> object:
    """HA Store JSON ``{"version", "data": ...}`` -> the ``data`` payload (or the document itself)."""
    import json

    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    return doc["data"] if isinstance(doc, dict) and "data" in doc else doc


def _walk(obj, trail=()):
    """Yield ``(trail of keys, dict)`` for every dict in a nested JSON value."""
    if isinstance(obj, dict):
        yield trail, obj
        for k, v in obj.items():
            yield from _walk(v, trail + (str(k),))
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v, trail)


def _day_of(trail, d) -> str | None:
    for k in reversed(trail):
        if DATE_RE.match(k):
            return k
    for k in DAY_KEYS:
        if isinstance(d.get(k), str) and DATE_RE.match(d[k][:10]):
            return d[k][:10]
    return None


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _quarters(values, n_real: int):
    """List of up to ``n_real`` floats (NaN = unmeasured or invalid); returns (array, invalid count)."""
    arr = np.full(n_real, np.nan)
    bad = 0
    for i, v in enumerate(values[:n_real]):
        f = _num(v)
        if f is None:
            bad += v is not None
        elif f < 0:
            bad += 1
        else:
            arr[i] = f
    return arr, bad


def _local_tz(name) -> ZoneInfo:
    try:
        return ZoneInfo(name) if isinstance(name, str) and name else ZoneInfo(DEFAULT_TZ)
    except Exception:  # unknown zone name -> default
        return ZoneInfo(DEFAULT_TZ)


def _to_utc(text) -> pd.Timestamp | None:
    try:
        ts = pd.Timestamp(text)
    except (ValueError, TypeError):
        return None
    if ts is pd.NaT:
        return None
    if ts.tzinfo is None:
        ts = ts.tz_localize(DEFAULT_TZ, ambiguous=True, nonexistent="shift_forward")
    return ts.tz_convert("UTC")


def parse_learning(payload, min_quarters: int = MIN_QUARTERS):
    """Learning store -> (load frame, solve_ms list, stats). Frame columns: load_kwh (NaN = unmeasured),
    ev_kwh (NaN if unknown), day_included (bool)."""
    frames, stats = [], {"days_found": 0, "invalid_values": 0, "ev_list_days": 0, "ev_number_days": 0, "ev_missing_days": 0,
                         "dst_truncated_days": 0, "x_mismatch_days": 0}
    solve = []
    seen = set()
    for trail, d in _walk(payload):
        for key, val in d.items():
            if not (DATE_RE.match(str(key)) and isinstance(val, dict) and isinstance(val.get("m"), list)):
                continue
            if key in seen:  # same date twice (e.g. a copy): keep the first
                continue
            seen.add(key)
            tz = _local_tz(val.get("tz"))
            start = pd.Timestamp(key).tz_localize(tz)
            end = (pd.Timestamp(key) + pd.Timedelta(days=1)).tz_localize(tz)
            n_real = int((end - start) // pd.Timedelta(minutes=15))
            if len(val["m"]) > n_real:
                stats["dst_truncated_days"] += 1
            m, bad = _quarters(val["m"], n_real)
            ev = np.full(n_real, np.nan)
            e = val.get("e")
            if isinstance(e, list):
                ev, bad_e = _quarters(e, n_real)
                bad += bad_e
                stats["ev_list_days"] += 1
            elif _num(e) is not None and _num(e) >= 0:
                stats["ev_number_days"] += 1
                ev = _spread_daily_ev(m, _num(e))
            else:
                stats["ev_missing_days"] += 1
            stats["invalid_values"] += bad
            n_meas = int(np.isfinite(m).sum())
            if _num(val.get("x")) is not None and int(_num(val["x"])) != n_meas:
                stats["x_mismatch_days"] += 1
            idx = pd.date_range(start.tz_convert("UTC"), periods=n_real, freq="15min")
            frames.append(pd.DataFrame(
                {"load_kwh": m, "ev_kwh": ev, "day_included": n_meas >= min(min_quarters, n_real), "local_day": key}, index=idx))
    for _, d in _walk(payload):
        for v in d.values():
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v) and any("solve_ms" in x for x in v):
                solve.extend(f for f in (_num(x.get("solve_ms")) for x in v) if f is not None)
    stats["days_found"] = len(seen)
    if not frames:
        return None, solve, stats
    df = pd.concat(frames).sort_index()
    return df[~df.index.duplicated(keep="first")], solve, stats


def _spread_daily_ev(m: np.ndarray, e_kwh: float) -> np.ndarray:
    """A daily EV energy number has no timing: attribute it to the quarters where the load is highest above
    the day's median (proportional to that excess, capped at it). Energy that does not fit is dropped, so the
    result is a LOWER bound of the EV share; ``ev_mode exclude`` is therefore approximate for such days."""
    ev = np.zeros(len(m))
    ok = np.isfinite(m)
    if e_kwh <= 0 or not ok.any():
        return ev
    excess = np.where(ok, np.maximum(m - np.nanmedian(m), 0.0), 0.0)
    if excess.sum() > 0:
        ev = np.minimum(e_kwh * excess / excess.sum(), excess)
    return ev


def parse_forecasts(payload):
    """Forecast store -> ({date: [(issued_at_utc, [96 kWh])]}, stats). The ``bd`` field is never read."""
    out, stats = {}, {"issues": 0, "issues_without_day": 0, "issues_bad": 0, "keys_seen": set(), "unknown_keys": set()}
    for trail, d in _walk(payload):
        s = d.get("s")
        if not (isinstance(s, list) and s and all(isinstance(x, dict) for x in s) and any("iat" in x and "p" in x for x in s)):
            continue
        day = _day_of(trail, d)
        for item in s:
            if "iat" not in item or not isinstance(item.get("p"), list):
                continue
            stats["keys_seen"].update(k for k in item if k in KNOWN_ITEM_KEYS)
            stats["unknown_keys"].update(k for k in item if k not in KNOWN_ITEM_KEYS)  # names are never reported
            iat = _to_utc(item["iat"])
            p = [(_num(v) if _num(v) is not None else float("nan")) for v in item["p"]]
            if iat is None or not p:
                stats["issues_bad"] += 1
            elif day is None:
                stats["issues_without_day"] += 1
            else:
                out.setdefault(day, []).append((iat, p))
                stats["issues"] += 1
    stats["keys_seen"] = sorted(stats["keys_seen"])
    stats["unknown_keys"] = len(stats["unknown_keys"])  # count only
    return out, stats


def parse_forecast_index(payload) -> dict:
    out = {}
    for trail, d in _walk(payload):
        sm = d.get("sum")
        if isinstance(sm, dict) and "ps" in sm and "as" in sm:
            day = _day_of(trail, d)
            vals = {k: _num(sm.get(k)) for k in ("ps", "as", "ae", "cf")}
            if day and vals["ps"] is not None and vals["as"] is not None:
                out[day] = vals
    return out


def _find(root: Path, suffix_re: str):
    pat = re.compile(suffix_re)
    return sorted(p for p in root.iterdir() if p.is_file() and pat.search(p.name))


def load_ha_storage(root, min_quarters: int = MIN_QUARTERS) -> PrivateData:
    """Source ``ha_storage``: ``<root>/ha_storage/alpha_ems_manager.<entry>.{learning,forecast.YYYY-MM,forecast_index}``
    (also accepted directly under ``<root>``)."""
    root = Path(root)
    base = root / "ha_storage" if (root / "ha_storage").is_dir() else root
    data = PrivateData()
    cov = {}
    learning = _find(base, r"\.learning$")
    if not learning:
        raise FileNotFoundError("no '*.learning' store found under the data directory (expected ha_storage/)")
    if len(learning) > 1:
        log.warning("%d learning stores found; using the first (sorted by name)", len(learning))
    data.hashes["learning"] = sha256_file(learning[0])
    load, solve, st = parse_learning(read_store(learning[0]), min_quarters)
    if load is None:
        raise ValueError("learning store has no days with an 'm' list (shape not recognised)")
    data.solve_ms = solve
    cov["learning"] = st
    log.info("learning: %s", st)
    for p in _find(base, r"\.forecast\.\d{4}-\d{2}$"):
        role = "forecast_" + p.name.rsplit(".", 1)[1]
        data.hashes[role] = sha256_file(p)
        issues, fst = parse_forecasts(read_store(p))
        for day, items in issues.items():
            data.issues.setdefault(day, []).extend(items)
        cov.setdefault("forecast_files", {})[role] = {k: v for k, v in fst.items() if k != "keys_seen"}  # incl. the count of unknown keys
        cov["forecast_item_keys"] = sorted(set(cov.get("forecast_item_keys", [])) | set(fst["keys_seen"]))
        log.info("%s: %d issues, known keys %s, %d unknown keys", role, fst["issues"], fst["keys_seen"], fst["unknown_keys"])
    for p in _find(base, r"\.forecast_index$"):
        data.hashes["forecast_index"] = sha256_file(p)
        data.forecast_index.update(parse_forecast_index(read_store(p)))
    data.load = load.assign(load_forecast_kwh=_day_ahead_reference(load.index, data.issued()))
    data.coverage = coverage_stats(data.load, cov, data)
    return data


def _day_ahead_reference(index: pd.DatetimeIndex, issued: IssuedForecasts | None) -> np.ndarray:
    """Per quarter: the integration forecast issued latest at or before 12:00 local of the day before (causal)."""
    out = np.full(len(index), np.nan)
    if issued is None:
        return out
    issued.bind(index)
    local = index.tz_convert(DEFAULT_TZ)
    days = local.normalize()
    for day in days.unique():
        sel = np.flatnonzero(days == day)
        decision = (day.tz_localize(None) - pd.Timedelta(days=1) + pd.Timedelta(hours=12)).tz_localize(DEFAULT_TZ)
        out[sel] = issued.values(decision, int(sel[0]), int(sel[-1]) + 1)
    return out


def coverage_stats(load: pd.DataFrame, cov: dict, data: PrivateData) -> dict:
    """Aggregate coverage only (counts and shares)."""
    meas = load["load_kwh"].notna()
    local = load.index.tz_convert(DEFAULT_TZ)
    month = pd.Series(local.strftime("%Y-%m"), index=load.index)
    per_month = (1 - meas.groupby(month).mean()).round(4).to_dict()
    days = load.groupby("local_day")["day_included"].first()
    return {
        **cov,
        "days_total": int(len(days)),
        "days_included": int(days.sum()),
        "days_excluded": int((~days).sum()),
        "min_quarters_per_day": MIN_QUARTERS,
        "missing_quarter_share": round(float(1 - meas.mean()), 4),
        "missing_quarter_share_per_month": per_month,
        "issued_forecast_days": len(data.issues),
        "issued_forecast_issues": sum(len(v) for v in data.issues.values()),
        "forecast_index_days": len(data.forecast_index),
        "decisions_with_solve_ms": len(data.solve_ms),
    }


# registry: name -> loader(root) -> PrivateData; add e.g. "ha_sqlite" here later
SOURCES = {"ha_storage": load_ha_storage}
