"""Assumptions of one simulation run, written as ``assumptions.json``.

Defaults mirror the production integration: the wear rate follows the
production option defaults (investment, subsidy, 10,000 warranty cycles), and
the default reserve rule is the production one (no extra EMS reserve on top of
the inverter's own cutoff). ``min_soc`` is never below ``MIN_SOC_FLOOR``.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .privacy import check_out_path, check_sim_output

SCHEMA_VERSION = 1
#: The inverter cutoff is a hard limit; the harness never plans below it.
MIN_SOC_FLOOR = 0.10
TARIFF_REGIMES = ("flat", "dynamic")
RESERVE_KINDS = ("production", "constant_floor")
FORECAST_SOURCES = ("synthetic", "bundle", "persistence", "perfect")
#: Production option defaults (``const.py``); a test pins these to the source.
DEFAULT_WARRANTY_CYCLES = 10000
DEFAULT_INVESTMENT_EUR = 11000.0
DEFAULT_SUBSIDY_EUR = 1250.0


class AssumptionsError(ValueError):
    """An assumption is out of range."""


def default_wear_eur_per_kwh(capacity_kwh: float) -> float:
    """Average wear per kWh, as the production formula without residual value."""
    if capacity_kwh <= 0:
        raise AssumptionsError("capacity_kwh must be positive")
    return (DEFAULT_INVESTMENT_EUR - DEFAULT_SUBSIDY_EUR) / (
        DEFAULT_WARRANTY_CYCLES * capacity_kwh
    )


@dataclass(frozen=True)
class Assumptions:
    capacity_kwh: float
    tariff_regime: str = "dynamic"
    wear_eur_per_kwh: float | None = None
    warranty_cycles: int = DEFAULT_WARRANTY_CYCLES
    efficiency_one_way: float = 0.95
    reserve_kind: str = "production"
    reserve_frac: float = 0.0
    horizon_h: int = 24
    forecast_source: str = "bundle"
    seed: int = 0
    max_charge_kw: float = 5.0
    max_discharge_kw: float = 5.0
    min_soc: float = MIN_SOC_FLOOR
    max_soc: float = 0.95
    start_soc: float = 0.5
    end_soc_value_eur_kwh: float = 0.10
    price_known_until_hour: int = 13
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.wear_eur_per_kwh is None:
            object.__setattr__(
                self, "wear_eur_per_kwh", default_wear_eur_per_kwh(self.capacity_kwh)
            )
        self.validate()

    def validate(self) -> None:
        if self.tariff_regime not in TARIFF_REGIMES:
            raise AssumptionsError(f"tariff_regime must be one of {TARIFF_REGIMES}")
        if self.reserve_kind not in RESERVE_KINDS:
            raise AssumptionsError(f"reserve_kind must be one of {RESERVE_KINDS}")
        if self.forecast_source not in FORECAST_SOURCES:
            raise AssumptionsError(f"forecast_source must be one of {FORECAST_SOURCES}")
        if self.capacity_kwh <= 0:
            raise AssumptionsError("capacity_kwh must be positive")
        if self.wear_eur_per_kwh < 0:
            raise AssumptionsError("wear_eur_per_kwh must not be negative")
        if self.warranty_cycles <= 0:
            raise AssumptionsError("warranty_cycles must be positive")
        if not 0 < self.efficiency_one_way <= 1:
            raise AssumptionsError("efficiency_one_way must be in (0, 1]")
        if self.horizon_h < 1:
            raise AssumptionsError("horizon_h must be at least 1")
        if self.max_charge_kw <= 0 or self.max_discharge_kw <= 0:
            raise AssumptionsError("power limits must be positive")
        if self.min_soc < MIN_SOC_FLOOR:
            raise AssumptionsError(
                f"min_soc must be at least {MIN_SOC_FLOOR} (the inverter cutoff)"
            )
        if not self.min_soc < self.max_soc <= 1:
            raise AssumptionsError("need min_soc < max_soc <= 1")
        if not self.min_soc <= self.start_soc <= self.max_soc:
            raise AssumptionsError("start_soc must lie within min_soc and max_soc")
        if self.end_soc_value_eur_kwh < 0:
            raise AssumptionsError("end_soc_value_eur_kwh must not be negative")
        if not 0 <= self.price_known_until_hour <= 23:
            raise AssumptionsError("price_known_until_hour must be in [0, 23]")
        if not 0 <= self.reserve_frac <= 1:
            raise AssumptionsError("reserve_frac must be in [0, 1]")
        if self.reserve_kind == "constant_floor" and self.reserve_frac < self.min_soc:
            raise AssumptionsError("a constant_floor reserve must be at least min_soc")

    def to_dict(self) -> dict:
        d = asdict(self)
        d["reserve_rule"] = {
            "kind": d.pop("reserve_kind"),
            "reserve_frac": d.pop("reserve_frac"),
        }
        return d

    @classmethod
    def from_dict(cls, data: dict) -> Assumptions:
        data = dict(data)
        rule = data.pop("reserve_rule", {})
        data["reserve_kind"] = rule.get("kind", "production")
        data["reserve_frac"] = rule.get("reserve_frac", 0.0)
        if data.get("schema_version") != SCHEMA_VERSION:
            raise AssumptionsError("unsupported assumptions schema_version")
        try:
            return cls(**data)
        except TypeError:
            raise AssumptionsError("unknown or missing assumption field") from None


def write_assumptions(assumptions: Assumptions, path: Path) -> None:
    """Write ``assumptions.json``; refuses a path inside a git tree."""
    check_out_path(path)
    payload = assumptions.to_dict()
    check_sim_output(payload)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def read_assumptions(path: Path) -> Assumptions:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise AssumptionsError("cannot read assumptions as JSON") from None
    if not isinstance(data, dict):
        raise AssumptionsError("assumptions must be a JSON object")
    return Assumptions.from_dict(data)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """CLI arguments; defaults come from the dataclass."""
    a = parser.add_argument
    a("--capacity-kwh", type=float, required=True)
    a("--tariff-regime", choices=TARIFF_REGIMES, default="dynamic")
    a("--wear-eur-per-kwh", type=float, default=None)
    a("--efficiency", type=float, default=0.95, help="one-way efficiency")
    a("--reserve-kind", choices=RESERVE_KINDS, default="production")
    a("--reserve-frac", type=float, default=0.0)
    a("--horizon-h", type=int, default=24)
    a("--forecast-source", choices=FORECAST_SOURCES, default="bundle")
    a("--seed", type=int, default=0)
    a("--max-charge-kw", type=float, default=5.0)
    a("--max-discharge-kw", type=float, default=5.0)
    a("--min-soc", type=float, default=MIN_SOC_FLOOR)
    a("--max-soc", type=float, default=0.95)
    a("--start-soc", type=float, default=0.5)
    a("--end-soc-value", type=float, default=0.10, help="EUR/kWh of end SoC")
    a("--price-known-hour", type=int, default=13, help="tomorrow known from")


def from_args(ns: argparse.Namespace) -> Assumptions:
    return Assumptions(
        capacity_kwh=ns.capacity_kwh,
        tariff_regime=ns.tariff_regime,
        wear_eur_per_kwh=ns.wear_eur_per_kwh,
        efficiency_one_way=ns.efficiency,
        reserve_kind=ns.reserve_kind,
        reserve_frac=ns.reserve_frac,
        horizon_h=ns.horizon_h,
        forecast_source=ns.forecast_source,
        seed=ns.seed,
        max_charge_kw=ns.max_charge_kw,
        max_discharge_kw=ns.max_discharge_kw,
        min_soc=ns.min_soc,
        max_soc=ns.max_soc,
        start_soc=ns.start_soc,
        end_soc_value_eur_kwh=ns.end_soc_value,
        price_known_until_hour=ns.price_known_hour,
    )


def parse_args(argv: list[str] | None = None) -> Assumptions:
    """Build assumptions from CLI args; a rejected value exits with a message."""
    p = argparse.ArgumentParser(prog="assumptions")
    add_arguments(p)
    ns = p.parse_args(argv)
    try:
        return from_args(ns)
    except AssumptionsError as exc:
        p.error(str(exc))
