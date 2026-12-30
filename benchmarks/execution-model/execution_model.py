"""Read-only execution model for the simulated benchmark level.

Takes a plan (one row per quarter) and applies quarter planning, the reserve
level of a regime, the configured inverter floor, the replan cadence and the
dispatch limits and cooldown. Returns the simulated executed energy and cost
per quarter. Every output is labelled ``simulated``.

Pure computation: it imports no service caller and no register writer, never
writes a setting and never touches the inverter cutoff. All figures (floor,
regime levels, cadence, limits, installation size) are INPUT PARAMETERS; the
installation values are read at run time from a private path outside git.

Usage: python execution_model.py --input <path outside git> [--plan <plan.json>]
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

QUARTER_H = 0.25
LABEL = "simulated"


@dataclass(frozen=True)
class ModelConfig:
    """All parameters of the model; none has a default for safety values."""

    capacity_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    start_soc_pct: float
    floor_pct: float
    inverter_cutoff_pct: float
    regime_levels: tuple[int, ...]
    regime: int
    replan_every_quarters: int
    cooldown_quarters: int
    round_trip_efficiency: float = 1.0

    def __post_init__(self) -> None:
        if not (math.isfinite(self.capacity_kwh) and self.capacity_kwh > 0):
            raise ValueError("capacity_kwh must be positive")
        for name in ("max_charge_kw", "max_discharge_kw"):
            value = getattr(self, name)
            if not (math.isfinite(value) and value >= 0):
                raise ValueError(f"{name} must be >= 0")
        for name in ("start_soc_pct", "floor_pct", "inverter_cutoff_pct"):
            value = getattr(self, name)
            if not (math.isfinite(value) and 0 <= value <= 100):
                raise ValueError(f"{name} must be within 0..100")
        if self.regime not in self.regime_levels:
            raise ValueError("regime is not one of regime_levels")
        if self.replan_every_quarters < 1:
            raise ValueError("replan_every_quarters must be >= 1")
        if self.cooldown_quarters < 0:
            raise ValueError("cooldown_quarters must be >= 0")
        if not 0 < self.round_trip_efficiency <= 1:
            raise ValueError("round_trip_efficiency must be within (0, 1]")

    @property
    def effective_floor_pct(self) -> float:
        """The highest of the configured floor, inverter cutoff and reserve."""
        return max(self.floor_pct, self.inverter_cutoff_pct, float(self.regime))


def config_from_dict(data: dict[str, Any]) -> ModelConfig:
    """Build the config from an input mapping; missing keys raise KeyError."""
    return ModelConfig(
        capacity_kwh=float(data["capacity_kwh"]),
        max_charge_kw=float(data["max_charge_kw"]),
        max_discharge_kw=float(data["max_discharge_kw"]),
        start_soc_pct=float(data["start_soc_pct"]),
        floor_pct=float(data["floor_pct"]),
        inverter_cutoff_pct=float(data["inverter_cutoff_pct"]),
        regime_levels=tuple(int(v) for v in data["regime_levels"]),
        regime=int(data["regime"]),
        replan_every_quarters=int(data["replan_every_quarters"]),
        cooldown_quarters=int(data["cooldown_quarters"]),
        round_trip_efficiency=float(data.get("round_trip_efficiency", 1.0)),
    )


def _direction(kw: float) -> int:
    return (kw > 0) - (kw < 0)


def simulate(cfg: ModelConfig, plan: list[dict[str, Any]]) -> dict[str, Any]:
    """Execute ``plan`` rows (``battery_kw`` >0 discharge, <0 charge, price in
    ``price_eur_kwh``) and return per-quarter results plus totals.

    Deviation per quarter is planned minus executed energy (kWh, signed in the
    plan's direction), with the cause of the cut named in ``limited_by``.
    """
    capacity = cfg.capacity_kwh
    floor_kwh = capacity * cfg.effective_floor_pct / 100.0
    soc = capacity * cfg.start_soc_pct / 100.0
    held_kw = 0.0
    last_dir = 0
    last_change: int | None = None
    rows: list[dict[str, Any]] = []
    for q, row in enumerate(plan):
        planned_kw = float(row["battery_kw"])
        price = float(row["price_eur_kwh"])
        if q % cfg.replan_every_quarters == 0:
            held_kw = planned_kw  # setpoint only changes on a replan
        wanted_kw = held_kw
        planned_kwh = planned_kw * QUARTER_H
        limited_by: list[str] = []
        kw = wanted_kw
        if wanted_kw != planned_kw:
            limited_by.append("replan_cadence")
        direction = _direction(kw)
        if (
            direction != last_dir
            and direction != 0
            and last_change is not None
            and q - last_change < cfg.cooldown_quarters
        ):
            kw = 0.0
            limited_by.append("cooldown")
        if kw > cfg.max_discharge_kw:
            kw = cfg.max_discharge_kw
            limited_by.append("dispatch_limit")
        elif kw < -cfg.max_charge_kw:
            kw = -cfg.max_charge_kw
            limited_by.append("dispatch_limit")
        energy = kw * QUARTER_H
        if energy > 0:  # discharge: battery side energy leaves the store
            available = max(0.0, soc - floor_kwh)
            if energy > available:
                energy = available
                limited_by.append("reserve_floor")
        elif energy < 0:  # charge: stored energy is net of losses
            room = max(0.0, capacity - soc)
            stored = -energy * cfg.round_trip_efficiency
            if stored > room:
                energy = -room / cfg.round_trip_efficiency
                limited_by.append("capacity")
        if energy > 0:
            soc -= energy
        elif energy < 0:
            soc += -energy * cfg.round_trip_efficiency
        executed_dir = _direction(energy)
        if executed_dir != 0 and executed_dir != last_dir:
            last_change = q
        if executed_dir != 0:
            last_dir = executed_dir
        rows.append(
            {
                "quarter": row.get("quarter", q),
                "planned_kwh": planned_kwh,
                "executed_kwh": energy,
                "deviation_kwh": planned_kwh - energy,
                "limited_by": limited_by,
                "soc_pct": 100.0 * soc / capacity,
                # positive = cost: charging pays, discharging saves
                "cost_eur": -energy * price,
                "label": LABEL,
            }
        )
    return {
        "label": LABEL,
        "effective_floor_pct": cfg.effective_floor_pct,
        "quarters": rows,
        "total_executed_kwh": sum(r["executed_kwh"] for r in rows),
        "total_deviation_kwh": sum(r["deviation_kwh"] for r in rows),
        "total_cost_eur": sum(r["cost_eur"] for r in rows),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="config JSON (private path)")
    parser.add_argument("--plan", required=True, help="plan JSON list of rows")
    args = parser.parse_args(argv)
    cfg = config_from_dict(json.loads(Path(args.input).read_text(encoding="utf-8")))
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    print(json.dumps(simulate(cfg, plan), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
