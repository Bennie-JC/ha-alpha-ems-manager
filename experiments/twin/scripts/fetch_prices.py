"""Fetch NL day-ahead prices from Energy-Charts once and store a dated snapshot CSV.

Source: https://api.energy-charts.info/price?bzn=NL&start=YYYY-MM-DD&end=YYYY-MM-DD
(Bundesnetzagentur / SMARD.de via Energy-Charts, Fraunhofer ISE, CC BY 4.0).
JSON: ``unix_seconds`` + ``price`` in EUR/MWh; hourly until 2025-09-30, 900 s from 2025-10-01.

The twin itself never calls the network; run this script by hand. The API allows about
2 requests per minute, so requests are chunked per year and spaced >= 31 s.

    python scripts/fetch_prices.py --start 2024-01-01 --end 2026-12-08
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import time
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

URL = "https://api.energy-charts.info/price?bzn=NL&start={start}&end={end}"
SLEEP_S = 31


def chunks(start: dt.date, end: dt.date):
    """Calendar-year chunks (one day of margin on both ends covers the local-day edges)."""
    lo, hi = start - dt.timedelta(days=1), end + dt.timedelta(days=1)
    edges = [lo]
    year = lo.year + 1
    while dt.date(year, 12, 31) < hi:
        edges.append(dt.date(year, 12, 31))
        year += 1
    edges.append(hi)
    return list(zip(edges[:-1], edges[1:]))


def fetch(start: dt.date, end: dt.date) -> pd.Series:
    req = urllib.request.Request(URL.format(start=start, end=end), headers={"User-Agent": "twin-research/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.load(resp)
    s = pd.Series(data["price"], index=pd.to_datetime(data["unix_seconds"], unit="s", utc=True), dtype=float)
    return s.dropna()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--out-dir", default=str(Path(__file__).resolve().parents[1] / "data" / "prices"))
    args = ap.parse_args()
    start, end = dt.date.fromisoformat(args.start), dt.date.fromisoformat(args.end)
    parts = []
    for i, (a, b) in enumerate(chunks(start, end)):
        if i:
            time.sleep(SLEEP_S)
        print(f"fetching {a} .. {b}", flush=True)
        parts.append(fetch(a, b))
    s = pd.concat(parts)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    tz = ZoneInfo("Europe/Amsterdam")
    lo = pd.Timestamp(start, tz=tz).tz_convert("UTC")
    hi = pd.Timestamp(end + dt.timedelta(days=1), tz=tz).tz_convert("UTC")
    s = s[(s.index >= lo) & (s.index < hi)]
    out = Path(args.out_dir) / f"nl_day_ahead_{start}_{end}_fetched-{dt.date.today()}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"timestamp_utc": s.index.strftime("%Y-%m-%dT%H:%M:%SZ"), "price_eur_mwh": s.to_numpy()}).to_csv(out, index=False)
    print(f"wrote {out} ({len(s)} rows)")


if __name__ == "__main__":
    main()
