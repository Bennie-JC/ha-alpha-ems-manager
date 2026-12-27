"""Inputs for the end-to-end year-boundary simulation (31-12-2026 .. 3-1-2027).

Everything here is public or synthetic. No measured home data is committed (rule
fd8e09e5); real recent history can only be read from outside the git tree.

Assumptions
-----------
* **Prices.** ``fixtures/prices_2026-12-24_27.csv`` holds public NL day-ahead prices
  (Energy-Charts, Fraunhofer ISE, CC BY 4.0, see ``fixtures/MANIFEST.json``), 15-minute
  resolution, EUR/kWh market price (no tax, no VAT, no supplier margin). The CSV is
  produced by ``scripts/fetch_nl_dayahead_prices.py`` and is the only CI input.
* **Day mapping.** Source days are shifted by exactly +7 days, so the weekday and the
  holiday pattern are preserved: Thu 24-12 -> Thu 31-12, Fri 25-12 (public holiday) ->
  Fri 1-1 (public holiday), Sat 26-12 -> Sat 2-1, Sun 27-12 -> Sun 3-1. The 2-1 and 3-1
  days only serve as look-ahead prices. Relabelling keeps the quarter index within the
  Europe/Amsterdam local day. No DST change falls in the period: every day has 96
  quarters (a day with 92 or 100 quarters is refused, not stretched).
* **Synthetic profile** (``synthetic_profile``). Seeded ``random.Random``; no file, no
  home data. Load: generic NL household shape in kW per quarter-hour: base 0.25 kW,
  morning bump 07:00-09:00 (+0.35 kW), evening bump 17:00-21:00 (+0.9 kW), weekend
  daytime +0.15 kW, multiplied per quarter by a noise factor in [0.85, 1.15]. PV:
  generic 3 kWp-class winter curve, a sine between sunrise 08:45 and sunset 16:30 local
  (Amsterdam, late December), peak 1.2 kW times a per-day cloud factor in [0.15, 1.0];
  exactly 0 outside daylight. Values are kWh per quarter (kW x 0.25 h).
* **Private loader** (``load_private_summary``). Reads one CSV named by the env var
  ``EMS_E2E_PRIVATE_DIR`` (directory outside the git tree, refused otherwise), columns
  ``timestamp_utc,load_kwh,pv_kwh``. Emits aggregates only (row count, period in days,
  total/mean daily kWh, sha256 of the file); never rows, timestamps per row or names.
  Its committed manifest format (``private_manifest``) is ``{file, rows, period,
  sha256}``; ``file`` is the basename.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import math
import os
import random
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tools.strategy_sim import inside_git_tree  # noqa: E402

AMS = ZoneInfo("Europe/Amsterdam")
UTC = dt.UTC
FIXTURES = Path(__file__).parent / "fixtures"
PRICE_CSV = FIXTURES / "prices_2026-12-24_27.csv"
MANIFEST = FIXTURES / "MANIFEST.json"
PRIVATE_ENV = "EMS_E2E_PRIVATE_DIR"
PRIVATE_FILE = "history.csv"
QUARTERS = 96

# target local day -> source local day (exactly +7 days, same weekday)
DAY_MAP = {
    dt.date(2026, 12, 31): dt.date(2026, 12, 24),
    dt.date(2027, 1, 1): dt.date(2026, 12, 25),
    dt.date(2027, 1, 2): dt.date(2026, 12, 26),
    dt.date(2027, 1, 3): dt.date(2026, 12, 27),
}


def day_quarters(day: dt.date) -> list[dt.datetime]:
    """UTC start of every quarter of local ``day`` (Europe/Amsterdam)."""
    start = dt.datetime.combine(day, dt.time(), tzinfo=AMS).astimezone(UTC)
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), tzinfo=AMS)
    end = end.astimezone(UTC)
    out = []
    cur = start
    while cur < end:
        out.append(cur)
        cur += dt.timedelta(minutes=15)
    return out


def load_source_prices(path: Path = PRICE_CSV) -> dict[dt.datetime, float]:
    """Read the price CSV into ``{utc quarter start: EUR/kWh}``."""
    out: dict[dt.datetime, float] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            stamp = dt.datetime.strptime(
                row["quarter_start_utc"], "%Y-%m-%dT%H:%M:%SZ"
            ).replace(tzinfo=UTC)
            if stamp in out:
                raise ValueError(f"duplicate quarter {stamp.isoformat()}")
            out[stamp] = float(row["market_eur_per_kwh"])
    return out


def relabel(
    source_day: dt.date,
    target_day: dt.date,
    prices: dict[dt.datetime, float] | None = None,
) -> dict[dt.datetime, float]:
    """Return the 96 prices of local ``source_day`` placed on local ``target_day``.

    Quarter ``i`` of the source day becomes quarter ``i`` of the target day; keys are
    UTC quarter starts. Raises ``ValueError`` for a day without exactly 96 quarters or
    with a missing source price.
    """
    table = load_source_prices() if prices is None else prices
    src = day_quarters(source_day)
    dst = day_quarters(target_day)
    if len(src) != QUARTERS or len(dst) != QUARTERS:
        raise ValueError("relabel needs two 96-quarter days (no DST change)")
    try:
        return {d: table[s] for s, d in zip(src, dst, strict=True)}
    except KeyError as err:
        raise ValueError(f"no source price for {err.args[0]}") from None


def prices_for(day: dt.date) -> dict[dt.datetime, float]:
    """Prices (EUR/kWh market, 96 quarters keyed by UTC start) for one e2e day."""
    if day not in DAY_MAP:
        raise ValueError(f"{day} is not one of {sorted(DAY_MAP)}")
    return relabel(DAY_MAP[day], day)


def synthetic_profile(
    seed: int, start: dt.date = dt.date(2026, 12, 31), days: int = 4
) -> dict[str, dict[dt.datetime, float]]:
    """Seeded synthetic winter load and PV, kWh per quarter keyed by UTC start.

    Returns ``{"load_kwh": {...}, "pv_kwh": {...}}``. Assumptions: see module docstring.
    Deterministic for a given ``seed``; contains no measured data.
    """
    rng = random.Random(seed)
    load: dict[dt.datetime, float] = {}
    pv: dict[dt.datetime, float] = {}
    sunrise, sunset = 8.75, 16.5
    for n in range(days):
        day = start + dt.timedelta(days=n)
        cloud = rng.uniform(0.15, 1.0)
        weekend = day.weekday() >= 5
        for slot in day_quarters(day):
            hour = slot.astimezone(AMS).hour + slot.astimezone(AMS).minute / 60
            kw = 0.25
            if 7 <= hour < 9:
                kw += 0.35
            if 17 <= hour < 21:
                kw += 0.9
            if weekend and 9 <= hour < 17:
                kw += 0.15
            load[slot] = kw * rng.uniform(0.85, 1.15) * 0.25
            mid = hour + 0.125  # centre of the quarter
            if sunrise <= mid <= sunset:
                shape = math.sin(math.pi * (mid - sunrise) / (sunset - sunrise))
                pv[slot] = 1.2 * cloud * shape * 0.25
            else:
                pv[slot] = 0.0
    return {"load_kwh": load, "pv_kwh": pv}


def private_manifest(path: Path) -> dict:
    """Manifest of a private history file: file, rows, period, sha256."""
    stamps = [r["timestamp_utc"] for r in _read_private_rows(path)]
    return {
        "file": path.name,
        "rows": len(stamps),
        "period": [min(stamps), max(stamps)] if stamps else [],
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def _read_private_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def load_private_summary(env: dict[str, str] | None = None) -> dict | None:
    """Aggregates of the private history, or ``None`` when the env var is unset.

    Raises ``PermissionError`` when the directory lies inside a git tree, and
    ``FileNotFoundError`` when it holds no ``history.csv``. The result holds only
    counts, totals and the file hash, never per-row values.
    """
    raw = (os.environ if env is None else env).get(PRIVATE_ENV)
    if not raw:
        return None
    folder = Path(raw)
    if inside_git_tree(folder):
        raise PermissionError(f"{PRIVATE_ENV} must not point inside a git tree")
    path = folder / PRIVATE_FILE
    rows = _read_private_rows(path)
    if not rows:
        raise ValueError("private history is empty")
    load = sum(float(r["load_kwh"]) for r in rows)
    pv = sum(float(r["pv_kwh"]) for r in rows)
    days = len({r["timestamp_utc"][:10] for r in rows})
    return {
        "rows": len(rows),
        "days": days,
        "load_kwh_total": round(load, 2),
        "pv_kwh_total": round(pv, 2),
        "load_kwh_per_day": round(load / days, 2),
        "pv_kwh_per_day": round(pv / days, 2),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
