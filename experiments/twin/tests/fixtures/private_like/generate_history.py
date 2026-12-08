"""Generate the SYNTHETIC two-meter history fixture (invented numbers, seeded RNG, no real data).

    python tests/fixtures/private_like/generate_history.py

Two fake entities with the HA history schema ``entity_id,state,last_changed`` (W, UTC): ``..._flat_...`` is
temperature independent, ``..._split_...`` is driven by the (public) outdoor temperature: heating below ~16 degC,
cooling above ~22 degC, extra load on hot days that also runs at night. The older part has hourly rounded
timestamps (like long-term statistics), the last 14 days irregular state changes. Sorted by entity id the flat
meter is ``group_1`` and the temperature-driven one ``group_2``.
"""

from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
FLAT, SPLIT = "sensor.synthetic_flat_power", "sensor.synthetic_split_power"
PERIODS = [("2025-01-10", "2025-02-28"), ("2025-06-01", "2025-08-31")]
IRREGULAR_DAYS = 14


def main():
    rng = np.random.default_rng(2024)
    wx = pd.read_csv(sorted((HERE.parents[2] / "data" / "weather").glob("debilt_*.csv"))[-1])
    temp = pd.Series(wx["temperature_2m"].to_numpy(float), index=pd.to_datetime(wx["timestamp_utc"], utc=True))
    tmax_day = temp.groupby(temp.index.date).max()
    rows = []
    for a, b in PERIODS:
        hours = pd.date_range(a, b + " 23:00", freq="h", tz="UTC")
        irregular_from = hours[-1] - pd.Timedelta(days=IRREGULAR_DAYS)
        times = []
        for h in hours:
            if h < irregular_from:
                times.append(h)
        t = irregular_from
        while t <= hours[-1]:
            times.append(t)
            t += pd.Timedelta(minutes=float(rng.integers(5, 40)))
        for t in times:
            tt = float(np.interp(t.timestamp(), temp.index.astype("int64") / 1e9, temp.to_numpy()))
            hot = max(0.0, float(tmax_day[t.date()]) - 26.0)
            split = 40 + 90 * max(0, 16 - tt) + 140 * max(0, tt - 22) + 120 * hot + rng.normal(0, 8)
            flat = 150 + rng.normal(0, 10)
            rows.append((FLAT, round(flat, 1), t))
            rows.append((SPLIT, round(max(split, 0.0), 1), t))
    df = pd.DataFrame(rows, columns=["entity_id", "state", "t"]).sort_values(["t", "entity_id"])
    df["last_changed"] = df["t"].dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ").str.replace(r"\.000000Z$", "Z", regex=True)
    out = HERE / "ha_history" / "ha-history-synthetic.csv"
    df[["entity_id", "state", "last_changed"]].to_csv(out, index=False)
    print(f"{len(df)} rows -> {out.name}")


if __name__ == "__main__":
    main()
