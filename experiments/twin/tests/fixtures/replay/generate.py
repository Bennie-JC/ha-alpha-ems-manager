"""Generate the SYNTHETIC replay snapshot (invented numbers, no installation data).

    python tests/fixtures/replay/generate.py

Writes ``snapshot.json`` next to this file: three days of quarter-hour load, PV
and spot prices.
"""

import json
import math
from pathlib import Path

DAYS = 3
SPOT_STEP = 0.0005  # arbitrary price wiggle (EUR/kWh) between days


def main() -> None:
    load, pv, spot = [], [], []
    for d in range(DAYS):
        for q in range(96):
            h = q / 4
            load.append(
                round(0.05 + 0.04 * math.exp(-(((h - 19) / 2) ** 2)) + 0.01 * d, 4)
            )
            pv.append(
                round(
                    max(0.0, 0.25 * math.sin(math.pi * (h - 6) / 12))
                    if 6 < h < 18
                    else 0.0,
                    4,
                )
            )
            spot.append(
                round(
                    0.10
                    + 0.08 * math.exp(-(((h - 19) / 2) ** 2))
                    - 0.06 * math.exp(-(((h - 13) / 2) ** 2))
                    + SPOT_STEP * d,
                    5,
                )
            )
    doc = {
        "version": 1,
        "tz": "Europe/Amsterdam",
        "start": "2026-03-10T00:00:00",
        "load_kwh": load,
        "pv_kwh": pv,
        "spot_eur_kwh": spot,
    }
    (Path(__file__).parent / "snapshot.json").write_text(json.dumps(doc) + "\n")


if __name__ == "__main__":
    main()
