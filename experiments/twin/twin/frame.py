"""The 15-minute timeseries frame every loader produces and the simulator consumes."""

from __future__ import annotations

import pandas as pd

STEP = pd.Timedelta(minutes=15)
DT_H = 0.25  # hours per step
DEFAULT_TZ = "Europe/Amsterdam"

# Raw day-ahead price in EUR/kWh, excl. any tariff component.
REQUIRED = ("load_kw", "pv_kw", "spot_eur_kwh")
FORECAST_COLUMNS = ("pv_forecast_kw", "pv_p10_kw", "pv_p90_kw", "load_forecast_kw")
OPTIONAL = ("temp_c",) + FORECAST_COLUMNS
ALL_COLUMNS = REQUIRED + OPTIONAL


def validate_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Check the frame contract and return it unchanged.

    * tz-aware DatetimeIndex, strictly regular 15 min steps (absolute time, so a
      DST day simply has 92 or 100 rows);
    * required columns present without NaN; optional columns may be absent;
    * load/pv non-negative (``load_kw`` = household consumption, ``pv_kw`` = PV
      production, both positive numbers).
    """
    if not isinstance(df.index, pd.DatetimeIndex) or df.index.tz is None:
        raise ValueError("frame index must be a tz-aware DatetimeIndex")
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"frame is missing required columns: {missing}")
    if len(df) < 2:
        raise ValueError("frame needs at least two rows")
    steps = df.index.to_series().diff().dropna()
    if not (steps == STEP).all():
        raise ValueError("frame index must be strictly regular with 15 minute steps")
    for col in REQUIRED:
        if df[col].isna().any():
            raise ValueError(f"column {col} contains {int(df[col].isna().sum())} NaN values")
    if (df["load_kw"] < 0).any() or (df["pv_kw"] < 0).any():
        raise ValueError("load_kw and pv_kw must be >= 0")
    return df
