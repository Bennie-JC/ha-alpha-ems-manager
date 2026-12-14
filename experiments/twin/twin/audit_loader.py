"""Loader: an exported read-only snapshot directory -> one per-quarter frame.

Snapshot directory schema (SYNTHETIC example: ``tests/fixtures/audit``). Every
timestamp is ISO 8601 WITH a UTC offset; a naive timestamp is refused. Unknown
columns and keys are ignored; the required ones below are strict.

``statistics.csv``   one row per quarter (recorder long-term statistics)
    ``start``, ``pv_kwh``, ``load_kwh``, ``grid_import_kwh``, ``grid_export_kwh``
``history.csv``      state changes (irregular)
    ``time``, ``battery_soc_pct``, ``price_eur_kwh``
``diagnostics.json`` ``{"records": [{"time", "decision", "target_w"}, ...]}``
                     optional per record: ``import_eur_kwh_used``,
                     ``export_eur_kwh_used`` (the prices the EMS used) and the
                     forecast tracks ``pv_forecast_kwh``, ``load_forecast_kwh``,
                     ``ev_forecast_kwh``, ``ev_kwh``, ``price_forecast_eur_kwh``
``states.json``      ``{"states": {<key>: <value>, ...}}``; only the number of
                     keys is reported (values are never copied anywhere).

Result: ``(frame, meta)``. ``frame`` has one row per quarter on a tz-aware
``Europe/Amsterdam`` index (UTC-based, so DST days have 92 or 100 rows) with the
columns ``FRAME_COLUMNS``. History and diagnostics are reduced to the LAST value
inside each quarter. Gaps and duplicates are never filled: a quarter without
data stays NaN and is counted in ``meta["data_quality"]``; of duplicated
quarters the first row is kept. ``meta["input_sha256"]`` holds the sha256 of
every input file. Error messages name a file and a rule, never a value.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from .private_data import sha256_file

TZ = "Europe/Amsterdam"
OFFSET_RE = r"[T ]\d.*(?:Z|[+-]\d{2}(?::?\d{2})?)$"
QUARTER = pd.Timedelta(minutes=15)

STATISTICS_NAME = "statistics.csv"
HISTORY_NAME = "history.csv"
DIAGNOSTICS_NAME = "diagnostics.json"
STATES_NAME = "states.json"
INPUT_NAMES = (STATISTICS_NAME, HISTORY_NAME, DIAGNOSTICS_NAME, STATES_NAME)

STATISTICS_COLUMNS = ("pv_kwh", "load_kwh", "grid_import_kwh", "grid_export_kwh")
HISTORY_COLUMNS = ("battery_soc_pct", "price_eur_kwh")
DIAGNOSTICS_COLUMNS = ("decision", "target_w")
FRAME_COLUMNS = STATISTICS_COLUMNS + HISTORY_COLUMNS + DIAGNOSTICS_COLUMNS
# Prices the EMS used; carried into the frame only when the diagnostics hold them.
OPTIONAL_DIAGNOSTICS_COLUMNS = (
    "import_eur_kwh_used",
    "export_eur_kwh_used",
    # forecast tracks of the decision, read by ``audit_classify`` (kWh per quarter,
    # price in EUR/kWh); ``ev_kwh`` is the measured EV energy of the quarter
    "pv_forecast_kwh",
    "load_forecast_kwh",
    "ev_forecast_kwh",
    "ev_kwh",
    "price_forecast_eur_kwh",
)


def _quarters(values, name: str) -> pd.DatetimeIndex:
    """Parse timestamps to the UTC quarter they fall in; naive input is refused."""
    try:
        text = pd.Series(values, dtype=object).astype(str)
        if not text.str.contains(OFFSET_RE).all():
            raise ValueError("naive")
        # utc=True: a file may span a DST change, so offsets differ per row
        ts = pd.to_datetime(text, utc=True, format="ISO8601")
        return pd.DatetimeIndex(ts.dt.floor("15min"))
    except (ValueError, TypeError) as exc:
        raise ValueError(
            f"{name}: timestamps must be ISO 8601 with a UTC offset"
        ) from exc


def _need(columns, required, name: str) -> None:
    if not set(required) <= set(columns):
        raise ValueError(f"{name}: required columns missing")


def _read_csv(path: Path, time_col: str, required) -> pd.DataFrame:
    df = pd.read_csv(path)
    _need(df.columns, (time_col, *required), path.name)
    df = df[[time_col, *required]].copy()
    df.index = _quarters(df.pop(time_col), path.name)
    for c in required:
        try:
            df[c] = pd.to_numeric(df[c], errors="raise")
        except (ValueError, TypeError) as exc:
            raise ValueError(f"{path.name}: non-numeric values in a column") from exc
    return df


def _read_json(path: Path, key: str):
    try:
        obj = json.loads(path.read_text())
        part = obj[key]
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"{path.name}: expected an object with '{key}'") from exc
    return part


def _read_diagnostics(path: Path) -> pd.DataFrame:
    records = _read_json(path, "records")
    if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
        raise ValueError(f"{path.name}: 'records' must be a list of objects")
    df = pd.DataFrame(records, columns=None)
    if df.empty:
        df = pd.DataFrame(columns=["time", *DIAGNOSTICS_COLUMNS])
    _need(df.columns, ("time", *DIAGNOSTICS_COLUMNS), path.name)
    extra = [c for c in OPTIONAL_DIAGNOSTICS_COLUMNS if c in df.columns]
    df = df[["time", *DIAGNOSTICS_COLUMNS, *extra]].copy()
    for c in extra:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df.index = _quarters(df.pop("time"), path.name)
    return df


def _last_per_quarter(df: pd.DataFrame, input_order_sorted: bool) -> pd.DataFrame:
    # stable sort keeps file order inside a quarter, so "last" is the latest row
    return df.groupby(level=0, sort=True).last()


def load_snapshot_dir(data: Path) -> tuple[pd.DataFrame, dict]:
    """Read the snapshot directory ``data`` into ``(frame, meta)`` (see module doc)."""
    data = Path(data)
    paths = {n: data / n for n in INPUT_NAMES}
    for n, p in paths.items():
        if not p.is_file():
            raise ValueError(f"{n}: required input file missing")
    digests = {n: sha256_file(p) for n, p in paths.items()}

    stats = _read_csv(paths[STATISTICS_NAME], "start", STATISTICS_COLUMNS)
    hist = _read_csv(paths[HISTORY_NAME], "time", HISTORY_COLUMNS)
    diag = _read_diagnostics(paths[DIAGNOSTICS_NAME])
    states = _read_json(paths[STATES_NAME], "states")
    if not isinstance(states, dict):
        raise ValueError(f"{STATES_NAME}: 'states' must be an object")
    if stats.empty:
        raise ValueError(f"{STATISTICS_NAME}: no rows")

    dup_stats = int(stats.index.duplicated().sum())
    stats = stats[~stats.index.duplicated(keep="first")].sort_index()
    hist = _last_per_quarter(hist, True)
    diag = _last_per_quarter(diag, True)

    full = pd.date_range(stats.index.min(), stats.index.max(), freq=QUARTER, tz="UTC")
    frame = pd.concat(
        [stats.reindex(full), hist.reindex(full), diag.reindex(full)], axis=1
    )
    frame = frame[
        list(FRAME_COLUMNS)
        + [c for c in OPTIONAL_DIAGNOSTICS_COLUMNS if c in frame.columns]
    ]
    frame.index = frame.index.tz_convert(TZ)
    frame.index.name = "quarter_start"

    outside = int((~hist.index.isin(full)).sum() + (~diag.index.isin(full)).sum())
    meta = {
        "input_sha256": digests,
        "quarters": len(frame),
        "n_states": len(states),
        "data_quality": {
            "statistics_gap_quarters": int(len(full) - len(stats)),
            "statistics_duplicate_rows": dup_stats,
            "history_empty_quarters": int(frame["battery_soc_pct"].isna().sum()),
            "diagnostics_empty_quarters": int(frame["decision"].isna().sum()),
            "history_diagnostics_outside_statistics": outside,
        },
    }
    return frame, meta
