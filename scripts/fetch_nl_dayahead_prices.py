"""Fetch public NL day-ahead prices (15-minute) from Energy-Charts for the e2e fixture.

Run by hand, never in CI (the committed CSV is the only CI input)::

    python scripts/fetch_nl_dayahead_prices.py \
        --start 2026-12-24 --end 2026-12-27 \
        --out-dir tests/ems/e2e_year_boundary/fixtures

Source: Energy-Charts (Fraunhofer ISE) public API, no token. Day-ahead price for
bidding zone NL in EUR/MWh, converted to EUR/kWh. Licence: CC BY 4.0, attribution
"Bundesnetzagentur | SMARD.de" (taken from the API response). The script refuses a
response that is not exactly 15-minute resolution, complete, and gap-free: it never
fills holes with invented numbers. Output: ``prices_<start>_<end-day>.csv`` with
columns ``quarter_start_utc,market_eur_per_kwh`` and ``MANIFEST.json``.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import itertools
import json
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path

API_URL = "https://api.energy-charts.info/price"
LICENCE = "CC BY 4.0"
LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
QUARTER_S = 900


class FetchError(RuntimeError):
    """The response is not usable; nothing is written."""


def source_url(start: dt.date, end: dt.date) -> str:
    return f"{API_URL}?bzn=NL&start={start.isoformat()}&end={end.isoformat()}"


def http_get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as resp:
        return resp.read()


def parse_response(
    payload: dict, start: dt.date, end: dt.date
) -> list[tuple[int, float]]:
    """Validate the API JSON and return ``(unix_seconds, eur_per_kwh)`` rows."""
    seconds = payload.get("unix_seconds")
    prices = payload.get("price")
    if not isinstance(seconds, list) or not isinstance(prices, list):
        raise FetchError("response lacks unix_seconds/price lists")
    if len(seconds) != len(prices):
        raise FetchError("unix_seconds and price differ in length")
    if payload.get("unit") != "EUR / MWh":
        raise FetchError(f"unexpected unit {payload.get('unit')!r}")
    if any(p is None for p in prices):
        raise FetchError("response contains null prices")
    steps = {b - a for a, b in itertools.pairwise(seconds)}
    if steps != {QUARTER_S}:
        raise FetchError(f"not 15-minute resolution (steps {sorted(steps)})")
    expected = ((end - start).days + 1) * 96
    if len(seconds) != expected:
        raise FetchError(f"expected {expected} quarters, got {len(seconds)}")
    return [(int(s), float(p) / 1000.0) for s, p in zip(seconds, prices, strict=True)]


def write_outputs(
    rows: list[tuple[int, float]],
    payload: dict,
    start: dt.date,
    end: dt.date,
    out_dir: Path,
    fetched_on: dt.date,
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / f"prices_{start.isoformat()}_{end.strftime('%d')}.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["quarter_start_utc", "market_eur_per_kwh"])
        for sec, price in rows:
            stamp = dt.datetime.fromtimestamp(sec, dt.UTC)
            writer.writerow([stamp.strftime("%Y-%m-%dT%H:%M:%SZ"), f"{price:.6f}"])
    manifest = {
        "file": csv_path.name,
        "source": "Energy-Charts (Fraunhofer ISE) day-ahead price, bidding zone NL",
        "source_url": source_url(start, end),
        "licence": LICENCE,
        "licence_url": LICENCE_URL,
        "attribution": str(payload.get("license_info", "")),
        "fetch_date": fetched_on.isoformat(),
        "unit_source": "EUR/MWh",
        "unit_file": "EUR/kWh",
        "resolution_minutes": 15,
        "rows": len(rows),
        "period_utc": [
            dt.datetime.fromtimestamp(rows[0][0], dt.UTC).isoformat(),
            dt.datetime.fromtimestamp(rows[-1][0], dt.UTC).isoformat(),
        ],
        "period_days": [start.isoformat(), end.isoformat()],
        "sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
    }
    manifest_path = out_dir / "MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return csv_path, manifest_path


def run(
    start: dt.date,
    end: dt.date,
    out_dir: Path,
    fetched_on: dt.date,
    getter: Callable[[str], bytes] = http_get,
) -> tuple[Path, Path]:
    payload = json.loads(getter(source_url(start, end)))
    rows = parse_response(payload, start, end)
    return write_outputs(rows, payload, start, end, out_dir, fetched_on)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--end", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    args = ap.parse_args(argv)
    try:
        csv_path, manifest_path = run(
            args.start, args.end, args.out_dir, dt.datetime.now(dt.UTC).date()
        )
    except (FetchError, OSError, ValueError) as err:
        print(f"fetch failed: {err}", file=sys.stderr)
        return 1
    print(f"wrote {csv_path} and {manifest_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
