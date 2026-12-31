#!/usr/bin/env python3
"""Synthetic replay: row cap on the achievable-power band, on versus off (#5234).

Invented data only. An evening like 30-12 (price peak, discharge band that is
lower than the configured limit inside one SoC window) is planned with and
without the per-row cap and then executed open loop against the true band: a
row above the band at its real start SoC delivers only the band energy and the
shortfall is bought from the grid. Net cost = grid cost - export revenue +
battery wear. Run: ``python3 scripts/benchmark_cap_rows_replay.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
    row_cap_kw,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    solve_plan,
)

CAP, DT, N, ETA = 20.0, 0.25, 24, 0.97
WEAR = 0.05  # EUR per DC kWh throughput (assumption)
FLOOR = 0.1
# True band: discharge limit per SoC percent threshold (kW).
TABLE = ((0.0, 10.0), (50.0, 7.0), (70.0, 10.0))
IMPORT = [0.22] * 8 + [0.34] * 8 + [0.45] * 8  # evening ramp, 16:00-22:00 style
EXPORT = [p - 0.02 for p in IMPORT]


def _problem(soc_pct: float, load: float, table) -> Problem:
    return Problem(
        steps=N,
        step_h=DT,
        import_price=IMPORT,
        export_price=EXPORT,
        load_kwh=[load] * N,
        pv_kwh=[0.0] * N,
        battery=BatterySpec(
            capacity_kwh=CAP,
            min_soc_frac=FLOOR,
            max_soc_frac=1.0,
            max_charge_kw=10.0,
            max_discharge_kw=10.0,
            bands=(EfficiencyBand(10.0, ETA, ETA),),
            wear_eur_per_dc_kwh=WEAR,
            discharge_row_cap_bands=table,
        ),
        inverter=InverterSpec(max_ac_kw=20.0, curtail_supported=False),
        soc0_kwh=CAP * soc_pct / 100.0,
    )


def execute(soc_pct: float, load: float, capped: bool) -> dict:
    plan = solve_plan(_problem(soc_pct, load, TABLE if capped else ()))
    soc, prev = CAP * soc_pct / 100.0, CAP * soc_pct / 100.0
    net = wear = moved = 0.0
    above = 0
    for i, s in enumerate(plan.steps):
        band_kwh = (row_cap_kw(TABLE, 100.0 * soc / CAP) or 10.0) * DT
        d = min(s.discharge_ac_kwh, band_kwh)
        if s.discharge_ac_kwh > band_kwh + 1e-6:
            above += 1
        short = s.discharge_ac_kwh - d
        # Planned SoC change, corrected for the undelivered discharge.
        soc = max(CAP * FLOOR, soc + (s.soc_kwh - prev) + short / ETA)
        prev = s.soc_kwh
        imp = s.import_kwh + short
        net += imp * IMPORT[i] - s.export_kwh * EXPORT[i]
        dc = d / ETA + s.charge_ac_kwh * ETA
        wear += dc * WEAR
        moved += d + s.charge_ac_kwh
    return {
        "cost_incl_wear": net + wear,
        "wear": wear,
        "above": above,
        "moved": moved,
    }


def main() -> int:
    rows = []
    for soc in (55, 62, 69, 75, 85):
        for load in (0.15, 0.3, 0.5):
            off, on = execute(soc, load, False), execute(soc, load, True)
            rows.append((soc, load, off, on))
    print(
        "| start SoC % | load kWh/q | cost off | cost on | diff | above off | above on |"
    )
    print("|---|---|---|---|---|---|---|")
    for soc, load, off, on in rows:
        diff = on["cost_incl_wear"] - off["cost_incl_wear"]
        print(
            f"| {soc} | {load} | {off['cost_incl_wear']:.3f} | "
            f"{on['cost_incl_wear']:.3f} | {diff:+.3f} | {off['above']} | {on['above']} |"
        )
    tot = {
        k: [sum(r[i][k] for r in rows) for i in (2, 3)]
        for k in ("cost_incl_wear", "wear", "above", "moved")
    }
    for k, (a, b) in tot.items():
        print(f"TOTAL {k}: off={a:.3f} on={b:.3f} diff={b - a:+.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
