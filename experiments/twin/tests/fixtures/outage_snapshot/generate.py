"""Write the SYNTHETIC outage snapshot fixture (fake names, invented values).

Run from this directory: ``python generate.py``. Eleven January days and three
February days (a hidden group), one twelve-hour mains outage on 2027-01-15.
"""

import json
from pathlib import Path

import pandas as pd

OUT = Path(__file__).parent
ROLES = {
    "mains_a": "binary_sensor.fixture_mains_a",
    "mains_b": "binary_sensor.fixture_mains_b",
    "soc": "sensor.fixture_battery_soc",
    "load": "sensor.fixture_house_load",
}


def main():
    hours = list(pd.date_range("2027-01-10", "2027-01-20 23:00", freq="h", tz="UTC"))
    hours += list(pd.date_range("2027-02-01", "2027-02-03 23:00", freq="h", tz="UTC"))
    outage = (
        pd.Timestamp("2027-01-15 12:00", tz="UTC"),
        pd.Timestamp("2027-01-16 00:00", tz="UTC"),
    )
    soc, load = [], []
    level = 80.0
    for h in hours:
        down = outage[0] <= h < outage[1]
        level = max(15.0, level - 8.0) if down else min(90.0, level + 2.0)
        soc.append({"start": h.isoformat(), "mean": round(level, 1)})
        load.append({"start": h.isoformat(), "mean": 400.0 + 20.0 * (h.hour % 6)})
    off = [
        {"state": "on", "last_changed": "2027-01-10T00:00:00+00:00"},
        {"state": "off", "last_changed": outage[0].isoformat()},
        {"state": "on", "last_changed": outage[1].isoformat()},
    ]
    files = {
        "states.json": [
            {
                "entity_id": v,
                "state": "on" if k.startswith("mains") else "50",
                "attributes": {},
            }
            for k, v in ROLES.items()
        ],
        "history.json": {ROLES["mains_a"]: off, ROLES["mains_b"]: off},
        "statistics.json": {ROLES["soc"]: soc, ROLES["load"]: load},
        "roles.json": ROLES,
    }
    for name, doc in files.items():
        (OUT / name).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
