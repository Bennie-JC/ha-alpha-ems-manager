"""Second cross-check of the committed price dataset, and the late-December status.

    python benchmarks/2026-under-2027/scripts/price_crosscheck.py \
        --out benchmarks/2026-under-2027/results/breakdown/price_crosscheck.json

Compares the committed ``prices/prices_nl_2026_q.csv`` (energy-charts.info) quarter
by quarter with the public Frank Energie GraphQL ``marketPrice`` (no login) on days
that differ from the 14 days of ``prices/FETCH.md``: the 15th of every month and
the last 14 days of the dataset, DST days excluded (they are in FETCH.md). It also
asks energy-charts again for 28-31 December, to record whether the missing days
are published now. ENTSO-E is not queried (a token is needed; this script never
reads credentials). Standard library only. The result holds counts and EUR/kWh
differences only.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import fetch_prices as fp  # noqa: E402

PRICES = _HERE.parent / "prices" / "prices_nl_2026_q.csv"
TOLERANCE = fp.TOLERANCE


def read_csv(path: Path) -> dict[int, float]:
    """{unix seconds of the UTC quarter start: EUR/kWh excl. VAT}."""
    out = {}
    with path.open(newline="") as fh:
        for row in csv.DictReader(fh):
            ts = dt.datetime.fromisoformat(row["utc_start"].replace("Z", "+00:00"))
            out[int(ts.timestamp())] = float(row["price_eur_per_kwh_excl_vat"])
    return out


def pick_days(last_day: dt.date) -> list[str]:
    """15th of every month plus the final 14 days of the dataset."""
    days = [dt.date(last_day.year, m, 15) for m in range(1, last_day.month + 1)]
    days = [d for d in days if d <= last_day]
    days += [last_day - dt.timedelta(days=i) for i in range(13, -1, -1)]
    return sorted({d.isoformat() for d in days} - {"2026-03-29", "2026-10-25"})


def compare(series: dict[int, float], days: list[str], fetch=fp.http_json) -> dict:
    """Quarter-by-quarter comparison with Frank; ``series`` is EUR/kWh."""
    per_day, diffs, quarters, absmax = [], 0, 0, 0.0
    for day in days:
        try:
            frank = fp.frank_day(day, fetch)
        except Exception as err:  # a day Frank does not answer is reported, not hidden
            per_day.append({"day": day, "frank_quarters": 0, "error": str(err)[:80]})
            continue
        n_diff = 0
        for secs, price in frank.items():
            ours = series.get(secs)
            if ours is None or abs(ours - price) > TOLERANCE:
                n_diff += 1
            else:
                absmax = max(absmax, abs(ours - price))
        quarters += len(frank)
        diffs += n_diff
        per_day.append(
            {"day": day, "frank_quarters": len(frank), "differences": n_diff}
        )
    return {
        "days_requested": len(days),
        "days_answered": sum(1 for d in per_day if d["frank_quarters"]),
        "quarters_compared": quarters,
        "quarters_outside_tolerance": diffs,
        "max_abs_difference_within_tolerance_eur_kwh": round(absmax, 6),
        "tolerance_eur_kwh": TOLERANCE,
        "per_day": per_day,
    }


def late_december(series: dict[int, float], fetch=fp.http_json) -> dict:
    """What energy-charts publishes for 26-31 Dec now, against the committed CSV."""
    secs_prices, _ = fp.fetch_energy_charts("2026-12-26", "2026-12-31", fetch=fetch)
    by_day: dict[str, int] = {}
    for secs in secs_prices:
        local = dt.datetime.fromtimestamp(secs, dt.UTC).astimezone(fp.TZ).date()
        by_day[local.isoformat()] = by_day.get(local.isoformat(), 0) + 1
    last_csv = max(series)
    return {
        "energy_charts_quarters_per_local_day": dict(sorted(by_day.items())),
        "csv_last_quarter_utc": dt.datetime.fromtimestamp(last_csv, dt.UTC).isoformat(),
        "published_after_csv_end_quarters": sum(1 for s in secs_prices if s > last_csv),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prices", default=str(PRICES))
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    series = read_csv(Path(args.prices))
    last_day = dt.datetime.fromtimestamp(max(series), dt.UTC).astimezone(fp.TZ).date()
    result = {
        "dataset": "prices_nl_2026_q.csv",
        "dataset_sha256": fp.sha256_file(Path(args.prices)),
        "second_source": "Frank Energie public GraphQL marketPrices (PT15M), no login",
        "frank_comparison": compare(series, pick_days(last_day)),
        "late_december": late_december(series),
        "entsoe": "not queried: needs a security token, never read by this script",
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=2) + "\n")
    c = result["frank_comparison"]
    print(
        f"days={c['days_answered']}/{c['days_requested']} quarters="
        f"{c['quarters_compared']} outside_tolerance={c['quarters_outside_tolerance']}"
    )
    print(json.dumps(result["late_december"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
