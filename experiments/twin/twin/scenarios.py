"""Named price scenarios A-E: pure transforms of the spot series (``spot_eur_kwh``).

These presets are documented design choices for robustness testing, not forecasts.
They act on the raw spot price, before the tariff adds markups, tax and VAT.
"""

from __future__ import annotations

import pandas as pd

from .frame import validate_frame

SCENARIOS = ("A", "B", "C", "D", "E")
D_START_HOUR, D_END_HOUR = 11, 15  # local time, [11:00, 15:00)
D_MONTHS = range(4, 10)  # April to September
D_DROP_EUR_KWH = 0.10
D_FLOOR_EUR_KWH = -0.20
E_SHIFT_EUR_KWH = 0.05


def _spread(spot: pd.Series, factor: float) -> pd.Series:
    """Scale each local day's deviation from its own mean (quarters actually present)."""
    day = spot.index.tz_localize(None).normalize()
    mean = spot.groupby(day).transform("mean")
    return mean + factor * (spot - mean)


def apply_scenario(frame: pd.DataFrame, name: str) -> pd.DataFrame:
    """Return a copy of ``frame`` with the spot series transformed by scenario ``name``."""
    if name not in SCENARIOS:
        raise ValueError(f"unknown price scenario {name!r}; choose one of {', '.join(SCENARIOS)}")
    out = frame.copy()
    spot = out["spot_eur_kwh"].astype(float)
    if name == "B":
        spot = _spread(spot, 0.5)
    elif name == "C":
        spot = _spread(spot, 1.5)
    elif name == "D":
        idx = out.index  # tz-aware local time (Europe/Amsterdam)
        window = (idx.hour >= D_START_HOUR) & (idx.hour < D_END_HOUR) & idx.month.isin(list(D_MONTHS))
        spot = spot.where(~window, (spot - D_DROP_EUR_KWH).clip(lower=D_FLOOR_EUR_KWH))
    elif name == "E":
        spot = spot + E_SHIFT_EUR_KWH
    out["spot_eur_kwh"] = spot
    return validate_frame(out)
