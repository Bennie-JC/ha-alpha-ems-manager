"""Fetch hourly weather for De Bilt (52.10 N, 5.18 E) from Open-Meteo once; store a dated CSV.

Source: https://archive-api.open-meteo.com/v1/archive (Open-Meteo.com, CC BY 4.0, no token).
Fields: temperature_2m (degC), shortwave_radiation (global horizontal, W/m2) and
global_tilted_irradiance (W/m2) for a plane tilted 35 deg facing south (azimuth 0 in
Open-Meteo's convention). Times are UTC; radiation values are means over the PRECEDING hour.

    python scripts/fetch_weather.py --start 2024-01-01 --end 2026-11-30
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

URL = "https://archive-api.open-meteo.com/v1/archive"
LAT, LON, TILT, AZIMUTH = 52.10, 5.18, 35, 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--out-dir", default=str(Path(__file__).resolve().parents[1] / "data" / "weather"))
    args = ap.parse_args()
    # one day of margin: the local-day edges are UTC-1h / UTC-2h
    start = dt.date.fromisoformat(args.start) - dt.timedelta(days=1)
    end = min(dt.date.fromisoformat(args.end) + dt.timedelta(days=1), dt.date.today())  # the archive rejects future dates
    query = urllib.parse.urlencode(
        {
            "latitude": LAT, "longitude": LON, "start_date": start, "end_date": end,
            "hourly": "temperature_2m,shortwave_radiation,global_tilted_irradiance",
            "tilt": TILT, "azimuth": AZIMUTH, "timezone": "UTC",
        }
    )
    req = urllib.request.Request(f"{URL}?{query}", headers={"User-Agent": "twin-research/1.0"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        hourly = json.load(resp)["hourly"]
    df = pd.DataFrame(hourly).rename(columns={"time": "timestamp_utc"})
    df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    out = Path(args.out_dir) / f"debilt_{args.start}_{args.end}_fetched-{dt.date.today()}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    print(f"wrote {out} ({len(df)} rows; nulls: {int(df.isna().sum().sum())})")


if __name__ == "__main__":
    main()
