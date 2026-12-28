"""2027 tariff regime and cost accounting for the 2026-under-2027 benchmark.

Prices every quarter under the 2027 rules (no net metering) by calling the
integration's own tariff code READ-ONLY: ``calculator.supplier_quarter_tariffs``
with the energy tax and VAT taken from ``rules``/``registry``. Nothing under
``custom_components/`` and no ``registry.json`` is ever edited or copied.

Per-kWh prices (``QuarterPrice``) carry only per-kWh items. The annual tax
reduction and the fixed monthly costs are fixed items (``FixedItems``) and never
enter a per-kWh price.

Usage::

    python benchmarks/2026-under-2027/scripts/tariffs_2027.py --report
    python benchmarks/2026-under-2027/scripts/tariffs_2027.py --write-assumptions
    python benchmarks/2026-under-2027/scripts/tariffs_2027.py \
        --market-csv prices.csv [--fixed-monthly 7.00] [--days 365]

``prices.csv`` has the columns ``start`` (aware ISO datetime) and
``market_eur_kwh``. Household data never goes into the repository.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import json
import re
import sys
import types
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = "custom_components.alpha_ems_manager"
TARIFFS = f"{PACKAGE}.ems.tariffs"
TZ = ZoneInfo("Europe/Amsterdam")
REGIME_DATE = date(2027, 1, 1)
REGIME_STAMP = datetime(REGIME_DATE.year, REGIME_DATE.month, REGIME_DATE.day, tzinfo=TZ)
DEFAULT_SUPPLIER = "frank-energie"
DEFAULT_CONTRACT = "dynamic"
ASSUMPTIONS_PATH = ROOT / "benchmarks" / "2026-under-2027" / "assumptions.md"
_PENDING = re.compile(r"re-?confirmation[^.]*pending|pending", re.IGNORECASE)


def _load(name: str) -> types.ModuleType:
    """Import ``ems.tariffs.<name>`` without running the package ``__init__``.

    The integration ``__init__`` needs Home Assistant. Bare stub packages with
    the real ``__path__`` let the pure tariff modules load read-only.
    """
    if PACKAGE not in sys.modules:
        base = ROOT / "custom_components"
        for pkg, path in (
            ("custom_components", base),
            (PACKAGE, base / "alpha_ems_manager"),
        ):
            stub = types.ModuleType(pkg)
            stub.__path__ = [str(path)]
            sys.modules[pkg] = stub
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module(f"{TARIFFS}.{name}")


def registry_path() -> Path:
    return Path(_load("registry").BUNDLED_PATH)


def registry_sha256() -> str:
    return hashlib.sha256(registry_path().read_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class QuarterPrice:
    """Per-kWh prices of one quarter in EUR/kWh (import incl. tax and VAT)."""

    start: datetime
    market: float
    import_price: float
    export_price: float


@dataclass(frozen=True, slots=True)
class FixedItems:
    """Fixed items in EUR. Never part of a per-kWh price."""

    fixed_monthly_eur: float  # incl. VAT
    feed_in_fixed_month_eur: float  # no VAT
    # Incl. VAT: registry value x (1 + vat), exactly as the integration's
    # comparison simulator does (ems/comparison/simulator.py: reduction =
    # value * (1.0 + vat)).
    tax_reduction_eur_year: float
    tax_reduction_excl_vat_eur_year: float  # as the registry states it

    def cost_eur(self, days: float) -> float:
        """Net fixed cost over ``days``: monthly fees minus the tax reduction."""
        year = days / 365.0
        monthly = (self.fixed_monthly_eur + self.feed_in_fixed_month_eur) * 12 * year
        return monthly - self.tax_reduction_eur_year * year


@dataclass(frozen=True, slots=True)
class Regime:
    registry: object
    rules: object
    supplier_id: str
    contract_id: str
    energy_tax_excl: float
    vat: float
    tax_reduction_eur_year: float


def load_regime(
    supplier_id: str = DEFAULT_SUPPLIER, contract_id: str = DEFAULT_CONTRACT
) -> Regime:
    reg_mod, rules_mod = _load("registry"), _load("rules")
    registry = reg_mod.load_bundled()
    rules = rules_mod.rules_from_registry(registry)
    year = rules_mod.rules_at(REGIME_DATE, rules)
    tax = year.energy_tax_eur_kwh.value
    reduction = year.tax_reduction_eur_year.value
    if tax is None or reduction is None or rules.vat.value is None:
        raise ValueError("2027 rule values missing in the registry")
    if rules_mod.netting_active_at(REGIME_DATE, rules):
        raise ValueError("net metering still active in 2027 rules")
    return Regime(
        registry, rules, supplier_id, contract_id, tax, rules.vat.value, reduction
    )


def price_quarters(
    market: Sequence[float], starts: Sequence[datetime], regime: Regime
) -> list[QuarterPrice]:
    """Import/export price per quarter from ``supplier_quarter_tariffs``.

    The calculator picks the supplier profile by the local date of each start.
    Every quarter is priced with the 2027 profile, whatever its own date (a
    2026 quarter must carry the 2027 markups). The calculator therefore gets
    ``regime_starts`` (all on ``REGIME_DATE``); the result keeps the quarter's
    own ``start``. The calculator uses ``start`` for nothing but the profile
    date, so DST and local time stay with the real timestamp.
    """
    calc = _load("calculator")
    regime_starts = [REGIME_STAMP] * len(starts)
    tariffs = calc.supplier_quarter_tariffs(
        market,
        regime_starts,
        regime.registry,
        regime.supplier_id,
        regime.contract_id,
        TZ,
        energy_tax_excl=regime.energy_tax_excl,
        vat=regime.vat,
    )
    out = []
    for start, m, t in zip(starts, market, tariffs, strict=True):
        if t is None:
            raise ValueError(f"no registry profile for {start.isoformat()}")
        out.append(QuarterPrice(start, m, t.import_price, t.net_feed_in))
    return out


def fixed_items(regime: Regime, fixed_monthly: float | None = None) -> FixedItems:
    """Fixed items; ``fixed_monthly`` overrides the registry (sensitivity run)."""
    calc = _load("calculator")
    probe = calc.supplier_quarter_tariffs(
        [0.0],
        [REGIME_STAMP],
        regime.registry,
        regime.supplier_id,
        regime.contract_id,
        TZ,
        energy_tax_excl=regime.energy_tax_excl,
        vat=regime.vat,
    )[0]
    if probe is None:
        raise ValueError("no registry profile for 2027")
    monthly = probe.fixed_monthly_eur if fixed_monthly is None else fixed_monthly
    return FixedItems(
        monthly,
        probe.feed_in_fixed_month_eur,
        regime.tax_reduction_eur_year * (1.0 + regime.vat),
        regime.tax_reduction_eur_year,
    )


def variable_cost_eur(
    import_kwh: Sequence[float],
    export_kwh: Sequence[float],
    prices: Sequence[QuarterPrice],
) -> float:
    """Per-kWh cost only: imports at the import price minus exports at export."""
    return sum(
        i * p.import_price - e * p.export_price
        for i, e, p in zip(import_kwh, export_kwh, prices, strict=True)
    )


# ---------------------------------------------------------------- reporting


def _flag(note: str | None) -> str:
    return (
        "re-confirmation pending (see note)" if note and _PENDING.search(note) else ""
    )


def _row(name, value, unit, status, source, note=None, flag=None):
    return {
        "name": name,
        "value": value,
        "unit": unit,
        "status": status,
        "source": source,
        "note": note or "",
        "flag": _flag(note) if flag is None else flag,
    }


def value_rows(regime: Regime) -> list[dict]:
    """Every tariff value with the status exactly as the registry/rules state it."""
    reg_mod = _load("registry")
    rows = []
    stat = next(s for s in regime.registry.statutory_rules if s.year == 2027)
    rows.append(
        _row(
            "energy_tax",
            stat.energy_tax_eur_kwh,
            "EUR/kWh excl. VAT",
            stat.status,
            stat.source_url,
            stat.note,
        )
    )
    rows.append(
        _row(
            "tax_reduction",
            stat.tax_reduction_eur_year,
            "EUR/year excl. VAT",
            stat.status,
            stat.source_url,
            stat.note,
        )
    )
    vat = regime.rules.vat
    rows.append(_row("vat", vat.value, "fraction", vat.status, vat.source, None))
    net = regime.rules.netting_end_value
    rows.append(
        _row(
            "netting_ends",
            regime.rules.netting_ends.isoformat(),
            "date",
            net.status,
            net.source,
            None,
        )
    )
    profile = reg_mod.profile_at(
        regime.registry, regime.supplier_id, regime.contract_id, REGIME_DATE
    )
    for c in profile.components:
        rows.append(_row(c.kind, c.value, c.unit, c.status, c.source_url or "", c.note))
    kinds = {c.kind for c in profile.components}
    for kind in ("feed_in_fee_per_kwh", "feed_in_fee_fixed_month"):
        if kind not in kinds:
            rows.append(
                _row(
                    kind,
                    0.0,
                    "EUR/kWh" if "kwh" in kind else "EUR/month",
                    "assumption",
                    "not published; absent from the registry",
                    "Feed-in costs are not published for this contract; "
                    "0 EUR is an assumption, not a registry value.",
                    "",
                )
            )
    return rows


RUNNER_ASSUMPTIONS = [
    "## Strategy runner (`scripts/run_benchmark.py`, `scripts/strategies.py`)",
    "",
    "- period: 2026 quarter-hours priced under the 2027 regime; every local month "
    "is simulated on its own from the calibration start SoC",
    "- strategies: S0 no battery; S1 inverter-default self-consumption (charge "
    "from the PV surplus, discharge to the deficit, at the inverter-default power "
    "cap); S2 maximal PV self-consumption (same rule at the full battery power); "
    "R perfect foresight (LP per month, an upper bound, not causal). S1 and S2 "
    "differ only in the power cap: this is a modelling choice",
    "- no lookahead: day-ahead prices of D+1 are visible from 13:00 local "
    "(`--price-known-hour`); a strategy reads prices only through `PriceView`, "
    "which raises `LookaheadError` on an unpublished quarter. The load and PV of "
    "the current quarter are the real-time measurement, not a forecast",
    "- shared inverter AC limit (`inverter_ac_max_kw`, DC-coupled hybrid): in "
    "every quarter |PV used + discharge - charge| <= the limit, for every "
    "strategy and in the R LP. A discharge request is cut first (PV 6 kW and a "
    "10 kW request under a 10 kW limit give 4 kW); PV above the limit charges "
    "the battery directly when there is room, else it is curtailed "
    "(`curtailed_kwh`, never paid). Charging from the grid is capped by the "
    "same limit (grid charge + PV feeding the battery <= limit + PV used). "
    "Battery efficiency is applied once per kWh crossing the AC/DC boundary",
    "- physics for all strategies: SoC window [reserve, capacity], the hard floor "
    "and the reserve asserted at every step, one-way efficiencies, one direction "
    "per quarter; wear = rate x (DC charged + DC discharged) / 2; cycles = "
    "(DC charged + DC discharged) / (2 x capacity)",
    "- profile date: every 2026 quarter and every fixed item resolves against "
    "the 2027 supplier profile (`REGIME_DATE`), so the purchase markup and the "
    "feed-in markup/bonus apply; the quarter's own timestamp only drives DST "
    "and local time",
    "- energy-tax reduction: credited in full as a fixed item (VAT incl., "
    "pro rata), never capped. Reported next to it: `energy_tax_owed_eur` = "
    "import kWh x registry energy tax x (1 + VAT), `tax_reduction_eur` and "
    "`reduction_exceeds_tax_owed` (reduction > tax owed; per month and over "
    "the run period, pro rata, in `annual`)",
    "- equal end SoC: R ends exactly at the start SoC. A causal strategy keeps "
    "what its rule gives; the residual (end - start) is valued at the month's "
    "average import price and reported separately (`residual_value_eur`); "
    "`adjusted_cost_eur` = total cost - residual value. Gaps to R use the "
    "adjusted cost",
    "- load = metered house load (a total that already contains EV, boiler and "
    "airco), so the strategies never read `base_load`",
    "- sensor presence (review remark of the data bundle): the EV and boiler "
    "columns are zero-filled before their sensor existed. The runner detects "
    "the first non-zero quarter per optional load role (or takes "
    "`--sensor-start ROLE=DAY`) and flags every month that began before it "
    "(`sensor_gap_roles`). Such months are in `annual.complete_months` but "
    "excluded from `annual.headline`; both are always reported",
    "- completeness: a month with missing quarters (data gaps, the unpublished "
    "end of the year, a dropped glitch) is `complete = false` and in no annual "
    "figure. A quarter whose load exceeds grid limit + battery discharge + PV "
    "(a counter jump) is dropped and counted in `quarters_implausible`; a "
    "quarter with a negative load is dropped and counted in "
    "`quarters_negative_load`. The bundle load is derived from the energy "
    "balance by default (see README), so meter spikes and negative meter "
    "hours do not reach the runner. The derived load refuses a mapping without "
    "battery_charge and battery_discharge (opt-out: --allow-missing-battery-roles, "
    "recorded as `battery_roles_missing`); an hour whose mapped battery value is "
    "missing falls back to the metered load and is counted",
    "- fixed items (monthly fees, tax reduction incl. VAT) are identical for "
    "every strategy and prorated by the simulated quarters",
    "- calibration (capacity, reserve, floor, power, grid limit, efficiencies, "
    "wear) comes from `--calibration`; git holds only the generic example",
    "",
]


def render_assumptions(regime: Regime | None = None) -> str:
    regime = regime or load_regime()
    reg = regime.registry
    lines = [
        "# Benchmark 2026-under-2027: assumptions",
        "",
        "Generated by `scripts/tariffs_2027.py --write-assumptions`; a test fails "
        "when this file drifts from the registry. Never edit by hand.",
        "",
        "## Pinned registry",
        "",
        f"- registry data_version: {reg.data_version}",
        f"- registry.json sha256: `{registry_sha256()}`",
        "- the benchmark reads `registry.json` and never edits it",
        "",
        "## Regime",
        "",
        f"- supplier / contract: `{regime.supplier_id}` / `{regime.contract_id}`",
        f"- rules valid from: {REGIME_DATE.isoformat()} (no net metering)",
        "- import = (market + markup excl. VAT + energy tax) x (1 + VAT)",
        "- export = max(market + feed-in markup; 0.5 x market) where the floor "
        "applies only at a positive market price (`floor_feed_in`)",
        "- the tax reduction and fixed monthly costs are fixed items, never per kWh",
        "- VAT on the tax reduction: the registry value (519.58 EUR/year excl. "
        "VAT) is multiplied by (1 + VAT) = 628.69 EUR/year, as "
        "`ems/comparison/simulator.py` does",
        "- `--fixed-monthly 7.00` replaces the fixed monthly fee for a sensitivity run",
        "",
        "## Values and their registry status",
        "",
        "Status is copied from the registry/rules as stated. A `Flag` is shown when "
        "the registry note says a re-confirmation is pending; the status itself is "
        "then unchanged.",
        "",
        "| Value | Amount | Unit | Status | Flag | Source |",
        "|---|---|---|---|---|---|",
    ]
    for r in value_rows(regime):
        lines.append(
            f"| {r['name']} | {r['value']} | {r['unit']} | {r['status']} | "
            f"{r['flag'] or '-'} | {r['source'] or '-'} |"
        )
    lines += ["", "## Registry notes", ""]
    for r in value_rows(regime):
        if r["note"]:
            lines.append(f"- **{r['name']}** ({r['status']}): {r['note']}")
    lines.append("")
    lines += RUNNER_ASSUMPTIONS
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--supplier", default=DEFAULT_SUPPLIER)
    ap.add_argument("--contract", default=DEFAULT_CONTRACT)
    ap.add_argument("--fixed-monthly", type=float, default=None)
    ap.add_argument("--days", type=float, default=365.0)
    ap.add_argument("--market-csv", type=Path)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--write-assumptions", action="store_true")
    args = ap.parse_args(argv)
    regime = load_regime(args.supplier, args.contract)
    if args.write_assumptions:
        ASSUMPTIONS_PATH.write_text(render_assumptions(regime), encoding="utf-8")
        return 0
    items = fixed_items(regime, args.fixed_monthly)
    out: dict = {
        "fixed_items": {
            "fixed_monthly_eur": items.fixed_monthly_eur,
            "feed_in_fixed_month_eur": items.feed_in_fixed_month_eur,
            "tax_reduction_eur_year": items.tax_reduction_eur_year,
            "tax_reduction_excl_vat_eur_year": items.tax_reduction_excl_vat_eur_year,
        },
        "fixed_cost_eur": items.cost_eur(args.days),
    }
    if args.report or not args.market_csv:
        out["values"] = value_rows(regime)
    if args.market_csv:
        with args.market_csv.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        starts = [datetime.fromisoformat(r["start"]) for r in rows]
        market = [float(r["market_eur_kwh"]) for r in rows]
        prices = price_quarters(market, starts, regime)
        out["quarters"] = len(prices)
        out["mean_import"] = sum(p.import_price for p in prices) / len(prices)
        out["mean_export"] = sum(p.export_price for p in prices) / len(prices)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
