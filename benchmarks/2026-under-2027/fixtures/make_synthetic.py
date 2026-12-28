"""Seeded synthetic fixture: HA-style hourly statistics plus 5-minute truth.

No value comes from real data: everything is a function of ``seed``. Entity ids
are generic ``sensor.example_*`` names. The 5-minute truth is generated first;
the hourly cumulative counters are its exact hourly sums, so the disaggregation
error against that truth is known.

    python benchmarks/2026-under-2027/fixtures/make_synthetic.py OUT_DIR \
        [--seed 7] [--start 2026-03-27] [--days 5]
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "scripts"))

from disaggregate import DEFAULT_LAT, DEFAULT_LON, sin_elevation  # noqa: E402

ENTITIES = {
    "sensor.example_pv_energy": "pv",
    "sensor.example_house_energy": "house_load",
    "sensor.example_ev_energy": "ev",
    "sensor.example_boiler_energy": "boiler",
    "sensor.example_airco_energy": "airco",
    "sensor.example_grid_import": "grid_import",
    "sensor.example_grid_export": "grid_export",
    "sensor.example_battery_charge": "battery_charge",
    "sensor.example_battery_discharge": "battery_discharge",
}
FIVE = timedelta(minutes=5)


def mapping() -> dict:
    return {
        "timezone": "Europe/Amsterdam",
        "site": {"lat": DEFAULT_LAT, "lon": DEFAULT_LON},
        "entities": {i: {"role": r, "unit": "kWh"} for i, r in ENTITIES.items()},
    }


def truth(seed: int, start: date, days: int) -> dict[str, dict[datetime, float]]:
    """kWh per 5 minutes per role, over ``days`` UTC days from ``start``."""
    rng = random.Random(seed)
    t0 = datetime(start.year, start.month, start.day, tzinfo=UTC)
    out: dict[str, dict[datetime, float]] = {r: {} for r in ENTITIES.values()}
    ev_left = 0
    for i in range(days * 288):
        t = t0 + i * FIVE
        sun = max(0.0, sin_elevation(t + FIVE / 2, DEFAULT_LAT, DEFAULT_LON))
        cloud = 0.4 + 0.6 * rng.random()
        pv = 6.0 * sun * cloud * (5 / 60)
        ev_left = ev_left or (rng.randint(6, 30) if rng.random() < 0.004 else 0)
        ev = 0.0
        if ev_left:
            ev, ev_left = 7.0 * (5 / 60), ev_left - 1
        boiler = 2.0 * (5 / 60) if rng.random() < 0.05 else 0.0
        airco = 0.8 * (5 / 60) if rng.random() < 0.08 else 0.0
        base = (0.25 + 0.2 * rng.random() + (0.4 if 17 <= t.hour <= 21 else 0)) * (
            5 / 60
        )
        house = base + ev + boiler + airco
        out["pv"][t] = pv
        out["house_load"][t] = house
        out["ev"][t] = ev
        out["boiler"][t] = boiler
        out["airco"][t] = airco
        out["grid_import"][t] = max(0.0, house - pv)
        out["grid_export"][t] = max(0.0, pv - house)
        out["battery_charge"][t] = 0.0  # no battery flow in the synthetic home
        out["battery_discharge"][t] = 0.0
    return out


def hourly_statistics(
    series: dict[str, dict[datetime, float]], counter_seed: int
) -> dict:
    """HA statistics rows (``start`` ms, ``change``) from the 5-minute truth."""
    rng = random.Random(counter_seed)
    stats: dict[str, list[dict]] = {}
    for ident, role in ENTITIES.items():
        per_hour: dict[datetime, float] = {}
        for t, v in series[role].items():
            h = t.replace(minute=0, second=0, microsecond=0)
            per_hour[h] = per_hour.get(h, 0.0) + v
        total = rng.uniform(100, 900)
        rows = []
        for h in sorted(per_hour):
            total += per_hour[h]
            rows.append(
                {
                    "start": int(h.timestamp() * 1000),
                    "end": int((h + timedelta(hours=1)).timestamp() * 1000),
                    "state": total,
                    "sum": total,
                    "change": per_hour[h],
                    "mean": None,
                }
            )
        stats[ident] = rows
    return stats


def write_five_minute(series: dict, path: Path) -> None:
    roles = ("pv", "house_load", "ev", "boiler", "airco")
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["timestamp", *(f"{r}_kwh" for r in roles)])
        for t in sorted(series["pv"]):
            w.writerow(
                [
                    t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    *(f"{series[r][t]:.9f}" for r in roles),
                ]
            )


def make(
    out: Path, seed: int = 7, start: date = date(2026, 3, 27), days: int = 5
) -> dict:
    """Write ``statistics.json``, ``ids.json`` and ``five_minute.csv`` into ``out``."""
    out.mkdir(parents=True, exist_ok=True)
    series = truth(seed, start, days)
    (out / "statistics.json").write_text(
        json.dumps(hourly_statistics(series, seed + 1))
    )
    (out / "ids.json").write_text(json.dumps(mapping(), indent=2))
    write_five_minute(series, out / "five_minute.csv")
    return series


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--start", type=date.fromisoformat, default=date(2026, 3, 27))
    ap.add_argument("--days", type=int, default=5)
    a = ap.parse_args()
    make(a.out, a.seed, a.start, a.days)
    print(f"wrote synthetic fixture ({a.days} days, seed {a.seed})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
