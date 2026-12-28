#!/usr/bin/env python3
"""Fetch the public NL day-ahead quarter-hour prices of 2026.

Primary source: energy-charts.info (Fraunhofer ISE, CC BY 4.0, data from
Bundesnetzagentur | SMARD.de). Cross-check: Frank Energie public GraphQL
(``marketPrices``, PT15M, no login). ENTSO-E is optional and only used when
the token is present in the environment variable ``ENTSOE_TOKEN``; the token is
never stored or written anywhere.

Only the Python standard library is used. Days that are not published are
listed in the log and never invented.

Usage (from the repository root):
    python benchmarks/2026-under-2027/scripts/fetch_prices.py \
        --start 2026-01-01 --end 2026-12-27 \
        --out benchmarks/2026-under-2027/prices/prices_nl_2026_q.csv \
        --crosscheck-days 12
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import sys
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

ENERGY_CHARTS_URL = "https://api.energy-charts.info/price"
FRANK_URL = "https://frank-graphql-prod.graphcdn.app/"
FRANK_QUERY = (
    "query($d:String!){marketPrices(date:$d,resolution:PT15M)"
    "{electricityPrices{from till marketPrice marketPriceTax}}}"
)
TZ = ZoneInfo("Europe/Amsterdam")
HEADER = ["utc_start", "local_start", "price_eur_per_kwh_excl_vat", "source"]
SOURCE_NAME = "energy-charts"
TOLERANCE = 0.0001


def http_json(url, payload=None, retries=5, backoff=2.0, sleep=time.sleep):
    """GET (or POST when payload is given) JSON, retrying with backoff."""
    last = None
    for attempt in range(retries):
        try:
            data = None if payload is None else json.dumps(payload).encode()
            req = urllib.request.Request(
                url,
                data=data,
                headers={
                    "content-type": "application/json",
                    "user-agent": "benchmark-price-fetch/1.0",
                },
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.load(resp)
        except Exception as err:
            last = err
            sleep(backoff * (2**attempt))
    raise RuntimeError(f"giving up on {url}: {last}")


def fetch_energy_charts(start, end, fetch=http_json, retries=5, sleep=time.sleep):
    """Return {unix_seconds: EUR/MWh}; retries on an empty answer."""
    url = (
        ENERGY_CHARTS_URL
        + "?"
        + urllib.parse.urlencode({"bzn": "NL", "start": start, "end": end})
    )
    for attempt in range(retries):
        body = fetch(url)
        secs = body.get("unix_seconds") or []
        prices = body.get("price") or []
        if secs and len(secs) == len(prices):
            return dict(zip(secs, prices, strict=False)), body.get("license_info", "")
        sleep(2.0 * (2**attempt))
    raise RuntimeError("energy-charts returned an empty answer")


def build_rows(series):
    """Turn {unix_seconds: EUR/MWh} into CSV rows; null values are dropped."""
    rows = []
    for secs in sorted(series):
        value = series[secs]
        if value is None:
            continue
        utc = dt.datetime.fromtimestamp(secs, dt.UTC)
        local = utc.astimezone(TZ)
        rows.append(
            [
                utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                local.isoformat(),
                f"{value / 1000.0:.5f}",
                SOURCE_NAME,
            ]
        )
    return rows


def missing_days(rows, start, end):
    """Local days in [start, end] without a full set of quarters."""
    counts = {}
    for row in rows:
        day = row[1][:10]
        counts[day] = counts.get(day, 0) + 1
    out = []
    day = dt.date.fromisoformat(start)
    last = dt.date.fromisoformat(end)
    while day <= last:
        lo = dt.datetime.combine(day, dt.time(), TZ)
        hi = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), TZ)
        expected = int(
            (hi.astimezone(dt.UTC) - lo.astimezone(dt.UTC)).total_seconds() // 900
        )
        if counts.get(day.isoformat(), 0) != expected:
            out.append(day.isoformat())
        day += dt.timedelta(days=1)
    return out


def write_csv(rows, path):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(HEADER)
        writer.writerows(rows)


def sha256_file(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def frank_day(day, fetch=http_json):
    """Frank market price (EUR/kWh excl. VAT) per UTC quarter start."""
    body = fetch(FRANK_URL, {"query": FRANK_QUERY, "variables": {"d": day}})
    items = body["data"]["marketPrices"]["electricityPrices"]
    out = {}
    for item in items:
        start = dt.datetime.fromisoformat(item["from"].replace("Z", "+00:00"))
        out[int(start.timestamp())] = float(item["marketPrice"])
    return out


def crosscheck(series, days, fetch=http_json):
    """Compare days with Frank; returns (n_days, n_quarters, differences)."""
    diffs = []
    quarters = 0
    for day in days:
        frank = frank_day(day, fetch)
        for secs, price in frank.items():
            ours = series.get(secs)
            quarters += 1
            if ours is None:
                diffs.append((day, secs, None, price))
            elif abs(ours / 1000.0 - price) > TOLERANCE:
                diffs.append((day, secs, ours / 1000.0, price))
    return len(days), quarters, diffs


def sample_days(start, end, count):
    first = dt.date.fromisoformat(start)
    span = (dt.date.fromisoformat(end) - first).days
    step = max(span // count, 1)
    days = [(first + dt.timedelta(days=i * step + 3)).isoformat() for i in range(count)]
    for dst_day in ("2026-03-29", "2026-10-25"):  # the 92- and 100-quarter days
        if start <= dst_day <= end and dst_day not in days:
            days.append(dst_day)
    return days


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", default="2026-01-01")
    ap.add_argument("--end", default="2026-12-27")
    ap.add_argument("--out", required=True)
    ap.add_argument("--crosscheck-days", type=int, default=12)
    args = ap.parse_args(argv)

    series, licence = fetch_energy_charts(args.start, args.end)
    rows = build_rows(series)
    write_csv(rows, args.out)
    print(f"fetched_at_utc={dt.datetime.now(dt.UTC):%Y-%m-%dT%H:%M:%SZ}")
    print(f"licence={licence}")
    print(f"rows={len(rows)} sha256={sha256_file(args.out)}")
    print(f"days_without_full_quarters={missing_days(rows, args.start, args.end)}")
    if args.crosscheck_days:
        days = sample_days(args.start, args.end, args.crosscheck_days)
        n_days, n_q, diffs = crosscheck(series, days)
        print(f"frank_days={days}")
        print(f"frank_checked_days={n_days} quarters={n_q} differences={len(diffs)}")
        for diff in diffs:
            print("diff", diff)
    return 0


if __name__ == "__main__":
    sys.exit(main())
