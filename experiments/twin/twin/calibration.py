"""Optional household calibration, read from a file OUTSIDE the repository.

PRIVACY: a real calibration is private household data. It must never be committed:
only ``calibration.example.json`` (generic values) lives in the repo, and the CLI refuses
to write the results of a real calibration inside the repository.

Schema (all keys optional):

* ``monthly_mean_daily_load_kwh``: 12 numbers, mean household load per day for Jan..Dec.
* ``block_load_share``: 6 numbers summing to 1, the share of the load in the 4-hour blocks
  00-04, 04-08, ..., 20-24 (local time).
* ``ev``: ``{"kwh_per_event", "events_per_month": [12], "charge_power_kw" (default 7.4)}``,
  a separate EV load added on top (events start at a seeded random evening time).
* ``battery``: any ``BatteryParams`` field (``null``/"inf" for an infinite band edge), e.g.
  ``inverter_ac_kw`` for the shared AC limit of a hybrid inverter (omit/``null`` = no limit).
* ``pv_arrays``: list of ``{"name", "kwp", "azimuth_deg", "tilt_deg"}`` (azimuth 90 = east,
  180 = south, 270 = west); replaces the single-array PV model of the weather snapshot.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, fields, replace
from pathlib import Path

import numpy as np
import pandas as pd

from .battery import BatteryParams
from .frame import DT_H
from .pvarray import parse_pv_arrays

EXAMPLE_PATH = Path(__file__).resolve().parents[1] / "calibration.example.json"
NONE_LABEL = "none/example"
_KEYS = {"_comment", "monthly_mean_daily_load_kwh", "block_load_share", "ev", "battery", "pv_arrays"}


@dataclass(frozen=True)
class Calibration:
    monthly_daily_kwh: tuple | None = None
    block_share: tuple | None = None
    ev: dict | None = None
    battery: dict | None = None
    pv_arrays: tuple = ()  # validated PVArray objects
    label: str = NONE_LABEL  # sha256 of the file, or "none/example"

    @property
    def is_real(self) -> bool:
        return self.label != NONE_LABEL


def load_calibration(path) -> Calibration:
    raw = Path(path).read_bytes()
    cfg = json.loads(raw)
    unknown = set(cfg) - _KEYS
    if unknown:
        raise ValueError(f"unknown calibration keys: {sorted(unknown)}")
    monthly = cfg.get("monthly_mean_daily_load_kwh")
    if monthly is not None and (len(monthly) != 12 or min(monthly) <= 0):
        raise ValueError("monthly_mean_daily_load_kwh needs 12 positive values")
    share = cfg.get("block_load_share")
    if share is not None and (len(share) != 6 or min(share) <= 0 or abs(sum(share) - 1) > 1e-6):
        raise ValueError("block_load_share needs 6 positive values summing to 1")
    ev = cfg.get("ev")
    if ev is not None and (len(ev.get("events_per_month", [])) != 12 or ev.get("kwh_per_event", 0) <= 0):
        raise ValueError("ev needs kwh_per_event > 0 and 12 events_per_month values")
    battery = cfg.get("battery")
    if battery is not None:
        bad = set(battery) - {f.name for f in fields(BatteryParams)}
        if bad:
            raise ValueError(f"unknown battery fields: {sorted(bad)}")
    pv_arrays = parse_pv_arrays(cfg.get("pv_arrays"))
    is_example = EXAMPLE_PATH.exists() and raw == EXAMPLE_PATH.read_bytes()
    label = NONE_LABEL if is_example else hashlib.sha256(raw).hexdigest()
    return Calibration(tuple(monthly) if monthly else None, tuple(share) if share else None, ev, battery, pv_arrays, label)


def _bands(bands):
    return tuple((float("inf") if u in (None, "inf") else float(u), float(e)) for u, e in bands)


def battery_params(cal: Calibration | None, base: BatteryParams | None = None) -> BatteryParams:
    base = base or BatteryParams()
    if not cal or not cal.battery:
        return base
    kw = dict(cal.battery)
    for k in ("charge_eff_bands", "discharge_eff_bands"):
        if k in kw:
            kw[k] = _bands(kw[k])
    return replace(base, **kw)


def apply_load(idx: pd.DatetimeIndex, load_kw: np.ndarray, cal: Calibration | None, seed: int = 42) -> np.ndarray:
    """Rescale the base load to the calibration and add the separate EV load."""
    if cal is None:
        return load_kw
    load = np.asarray(load_kw, float).copy()
    local = idx.tz_localize(None)
    year, month = local.year.to_numpy(), local.month.to_numpy()
    block = local.hour.to_numpy() // 4
    months = sorted(set(zip(year.tolist(), month.tolist())))
    for _ in range(4 if (cal.block_share and cal.monthly_daily_kwh) else 1):
        if cal.block_share:
            tot = np.array([load[block == b].sum() for b in range(6)])
            load *= np.array(cal.block_share)[block] * load.sum() / tot[block]
        if cal.monthly_daily_kwh:
            for y, m in months:
                sel = (year == y) & (month == m)
                n_days = sel.sum() / 96.0
                load[sel] *= cal.monthly_daily_kwh[m - 1] * n_days / (load[sel].sum() * DT_H)
    if cal.ev:
        rng = np.random.default_rng(seed + 3000)
        power = float(cal.ev.get("charge_power_kw", 7.4))
        n_steps = max(1, int(round(cal.ev["kwh_per_event"] / power / DT_H)))
        per_step = cal.ev["kwh_per_event"] / (n_steps * DT_H)
        hour = local.hour.to_numpy()
        for y, m in months:
            cand = np.flatnonzero((year == y) & (month == m) & (hour >= 17) & (hour < 22))
            for _ in range(int(cal.ev["events_per_month"][m - 1])):
                if len(cand):
                    start = int(rng.choice(cand))
                    load[start : start + n_steps] += per_step
    return load
