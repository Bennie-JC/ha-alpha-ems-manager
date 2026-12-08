"""Generate the SYNTHETIC private-like fixture (no real data: invented numbers, seeded RNG).

    python tests/fixtures/private_like/generate.py

Shape mirrors the documented store files; edge cases: missing quarters (one day), a day with x < 90
(excluded), ``e`` as a per-quarter list vs a daily number, an unknown extra key, and an ev-sensor
reference in ``bd`` that must never reach any output (it is a made-up placeholder).
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).parent / "ha_storage"
ENTRY = "synthetic0001"
DAYS = [d.strftime("%Y-%m-%d") for d in pd.date_range("2026-10-20", periods=12)]  # includes the DST end 2026-10-25
rng = np.random.default_rng(1234)


def profile(i):
    h = np.arange(96) / 4
    return 0.05 + 0.03 * np.exp(-((h - 7.5) ** 2) / 2) + 0.09 * np.exp(-((h - 19) ** 2) / 4) + rng.normal(0, 0.005, 96)


def main():
    days, true = {}, {}
    for i, d in enumerate(DAYS):
        m = np.clip(profile(i), 0.01, None)
        e = 0.0
        if i == 2:  # EV as a per-quarter list
            ev = np.zeros(96)
            ev[72:80] = 0.9
            m = m + ev
            e = [round(float(x), 3) for x in ev]
        elif i == 6:  # EV as a daily number
            m[70:78] += 0.8
            e = 6.4
        true[d] = m
        vals = [round(float(x), 4) for x in m]
        n_meas = 96
        if i == 4:  # too many missing quarters: excluded
            for q in range(10, 30):
                vals[q] = None
            n_meas = 76
        if i == 8:  # a few missing quarters: included, filled and reported
            for q in (40, 41, 90):
                vals[q] = None
            n_meas = 93
        days[d] = {"tz": "Europe/Amsterdam", "n": 96, "m": vals, "e": e, "x": n_meas, "zz_unknown": {"k": 1}}
    decisions = [{"decision_at": f"2026-10-20T{h:02d}:00:00+02:00", "solve_ms": float(40 + 7 * h % 90), "solves": 1, "cost_eur": 0.1,
                  "hold_cost_eur": 0.2, "grid_import_kwh": 0.3, "grid_export_kwh": 0.0, "battery_throughput_kwh": 0.1} for h in range(24)]
    learning = {"version": 1, "minor_version": 9, "key": "synthetic.learning",
                "data": {"days": days, "decisions": decisions, "balance": {}, "execution": {}, "unknown_extra": [1, 2, 3]}}
    (OUT / f"alpha_ems_manager.{ENTRY}.learning").write_text(json.dumps(learning, indent=1) + "\n")

    fc_days, index_days = {}, {}
    for i, d in enumerate(DAYS):
        day0 = pd.Timestamp(d)
        issues = []
        for hours_before, noise in ((30, 0.35), (18, 0.30), (6, 0.2)):
            iat = (day0 - pd.Timedelta(hours=hours_before)).tz_localize("Europe/Amsterdam", ambiguous=True)
            p = np.clip(true[d] * (1 + rng.normal(0, noise)) + rng.normal(0, 0.01, 96), 0, None)
            issues.append({"iat": iat.isoformat(), "n": 96, "h": hours_before, "p": [round(float(x), 4) for x in p], "f": 0,
                           "ctx": {"load_model": {"confidence": 55, "model_days": 14}}, "bd": "sensor.synthetic_placeholder_ev"})
        fc_days[d] = {"s": issues}
        ps = float(np.sum(issues[0]["p"]))
        as_ = float(np.sum(true[d]))
        index_days[d] = {"sum": {"ps": round(ps, 3), "as": round(as_, 3), "ae": round(abs(ps - as_) * 1.6, 3), "cf": 61.0, "md": 14, "zz": 0}}
    fc = {"version": 1, "data": {"days": fc_days}}
    (OUT / f"alpha_ems_manager.{ENTRY}.forecast.2026-10").write_text(json.dumps(fc) + "\n")
    (OUT / f"alpha_ems_manager.{ENTRY}.forecast_index").write_text(json.dumps({"version": 1, "data": {"days": index_days}}) + "\n")


if __name__ == "__main__":
    main()
