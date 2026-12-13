"""Generate the SYNTHETIC audit snapshot directory (invented numbers only).

    python tests/fixtures/audit/generate.py [outdir]

Writes ``statistics.csv``, ``history.csv``, ``diagnostics.json`` and
``states.json`` (schema: ``twin/audit_loader.py``) next to this file: one day of
quarters (2001-03-05, Europe/Amsterdam) with one missing statistics quarter, one
duplicated statistics row and a few irregular history/diagnostics records.
"""

import json
import math
import sys
from pathlib import Path

import pandas as pd

DAY = "2001-03-05"
MISSING = 40  # quarter index left out of statistics
DUPLICATE = 10  # quarter index written twice


def main(out: Path) -> None:
    start = pd.Timestamp(DAY, tz="Europe/Amsterdam")
    rows = []
    for q in range(96):
        h = q / 4
        t = (start + pd.Timedelta(minutes=15 * q)).isoformat()
        pv = round(max(0.0, 0.2 * math.sin(math.pi * (h - 6) / 12)), 4)
        row = (t, pv, round(0.05 + 0.01 * (q % 5), 4), 0.01, 0.0)
        if q != MISSING:
            rows.append(row)
        if q == DUPLICATE:
            rows.append(row)
    cols = ["start", "pv_kwh", "load_kwh", "grid_import_kwh", "grid_export_kwh"]
    pd.DataFrame(rows, columns=cols).to_csv(out / "statistics.csv", index=False)

    hist = [
        ((start + pd.Timedelta(minutes=m)).isoformat(), soc, 0.1 + i * 0.01)
        for i, (m, soc) in enumerate([(5, 50.0), (20, 52.5), (21, 53.0), (300, 60.0)])
    ]
    pd.DataFrame(hist, columns=["time", "battery_soc_pct", "price_eur_kwh"]).to_csv(
        out / "history.csv", index=False
    )
    records = [
        {
            "time": (start + pd.Timedelta(minutes=m)).isoformat(),
            "decision": d,
            "target_w": w,
        }
        for m, d, w in [(0, "idle", 0), (60, "charge", 500), (62, "charge", 600)]
    ]
    (out / "diagnostics.json").write_text(json.dumps({"records": records}, indent=2))
    (out / "states.json").write_text(json.dumps({"states": {"a": 1, "b": "x"}}))


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent
    main(target)
