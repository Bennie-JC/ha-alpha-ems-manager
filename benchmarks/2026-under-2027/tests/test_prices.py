"""Offline checks on the committed 2026 NL quarter-hour price dataset."""

import csv
import datetime as dt
import hashlib
import importlib.util
import itertools
import re
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "prices" / "prices_nl_2026_q.csv"
FETCH_MD = ROOT / "prices" / "FETCH.md"
TZ = ZoneInfo("Europe/Amsterdam")

_spec = importlib.util.spec_from_file_location(
    "fetch_prices", ROOT / "scripts" / "fetch_prices.py"
)
fetch_prices = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch_prices)


def _rows():
    with open(CSV_PATH, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _per_day():
    return Counter(r["local_start"][:10] for r in _rows())


def test_96_quarters_per_day_except_dst_days():
    counts = _per_day()
    assert len(counts) == 361
    for day, n in counts.items():
        expected = {"2026-03-29": 92, "2026-10-25": 100}.get(day, 96)
        assert n == expected, day


def test_dst_days_are_92_and_100():
    counts = _per_day()
    assert counts["2026-03-29"] == 92
    assert counts["2026-10-25"] == 100


def test_no_duplicate_timestamps():
    rows = _rows()
    assert len({r["utc_start"] for r in rows}) == len(rows)
    assert len({r["local_start"] for r in rows}) == len(rows)


def test_no_nulls_and_values_are_numbers():
    for r in _rows():
        assert all(v.strip() for v in r.values()), r
        float(r["price_eur_per_kwh_excl_vat"])


def test_quarters_are_contiguous():
    stamps = [
        dt.datetime.strptime(r["utc_start"], "%Y-%m-%dT%H:%M:%SZ") for r in _rows()
    ]
    assert all(b - a == dt.timedelta(minutes=15) for a, b in itertools.pairwise(stamps))


def test_csv_sha256_matches_fetch_md():
    text = FETCH_MD.read_text(encoding="utf-8")
    m = re.search(r"CSV sha256: ([0-9a-f]{64})", text)
    assert m
    assert hashlib.sha256(CSV_PATH.read_bytes()).hexdigest() == m.group(1)


def test_fetch_md_has_attribution_and_late_december():
    text = FETCH_MD.read_text(encoding="utf-8")
    assert "CC BY 4.0" in text and "energy-charts" in text
    assert "Late December" in text and "Fetch time" in text


# Script logic on a tiny synthetic fixture (no network).
def test_build_rows_converts_units_and_drops_nulls():
    start = int(dt.datetime(2026, 3, 28, 23, 0, tzinfo=dt.UTC).timestamp())
    rows = fetch_prices.build_rows(
        {start: 100.0, start + 900: None, start + 1800: -5.0}
    )
    assert [r[2] for r in rows] == ["0.10000", "-0.00500"]
    assert rows[0][0] == "2026-03-28T23:00:00Z"
    assert rows[0][1] == "2026-03-29T00:00:00+01:00"


def test_missing_days_detects_gap_and_dst():
    full = int(dt.datetime(2026, 3, 28, 23, 0, tzinfo=dt.UTC).timestamp())
    series = {full + 900 * i: 1.0 for i in range(92)}
    rows = fetch_prices.build_rows(series)
    assert fetch_prices.missing_days(rows, "2026-03-29", "2026-03-29") == []
    assert fetch_prices.missing_days(rows[:-1], "2026-03-29", "2026-03-29") == [
        "2026-03-29"
    ]


def test_fetch_energy_charts_retries_on_empty_answer():
    answers = [
        {"unix_seconds": [], "price": []},
        {"unix_seconds": [1], "price": [2.0], "license_info": "x"},
    ]
    series, lic = fetch_prices.fetch_energy_charts(
        "a", "b", fetch=lambda url: answers.pop(0), sleep=lambda s: None
    )
    assert series == {1: 2.0} and lic == "x"


def test_crosscheck_lists_differences():
    frank = {
        "data": {
            "marketPrices": {
                "electricityPrices": [
                    {"from": "2026-01-01T00:00:00.000Z", "marketPrice": 0.10},
                    {"from": "2026-01-01T00:15:00.000Z", "marketPrice": 0.20},
                ]
            }
        }
    }
    series = {1767225600: 100.0, 1767226500: 250.0}
    n_days, n_q, diffs = fetch_prices.crosscheck(
        series, ["2026-01-01"], fetch=lambda *a, **k: frank
    )
    assert (n_days, n_q, len(diffs)) == (1, 2, 1)
    assert diffs[0][1] == 1767226500
