#!/usr/bin/env python3
"""Offline strategy comparison on recorded Home Assistant long-term statistics.

Runs four battery strategies through the integration's own LP (``ems.optimizer``)
day by day and reports net result, cycles, wear and losses per strategy:

* ``self_consumption``: PV-only charging, only PV surplus is exported.
* ``current_plan``: today's LP (arbitrage allowed, no hold threshold).
* ``hold_via_reserve``: today's LP with a constant raised SoC floor.
* ``self_consumption_led``: today's LP with an export margin and the hold
  threshold (``Problem.hold_threshold_eur_kwh``) both set.

Nothing is hardcoded about an installation: the statistics file, the roles file
(role -> entity id, kept outside the repo) and every tariff and battery parameter
come from the command line. Output is built from allow-listed keys only, any
string that looks like an entity id is rejected, ``--out`` refuses paths inside a
git tree, small groups are hidden and the sha256 of every input is recorded.
See ``tools/strategy_sim_README.md``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

from daily_performance_lib.bootstrap import import_integration

STRATEGIES = (
    "self_consumption",
    "current_plan",
    "hold_via_reserve",
    "self_consumption_led",
)
METRICS = ("net_eur", "cycles", "wear_eur", "losses_kwh")
ENERGY_ROLES = ("load", "pv")
PRICE_ROLES = ("import_price", "export_price")
STEP_H = 1.0
STEPS_PER_DAY = 24
#: Allow-list of keys that may appear in the output, at any depth.
ALLOWED_KEYS = frozenset(
    {
        "tool",
        "inputs",
        "stats_sha256",
        "roles_sha256",
        "parameters",
        "capacity_kwh",
        "min_soc_frac",
        "max_soc_frac",
        "max_kw",
        "inverter_kw",
        "eta",
        "wear_eur_per_kwh",
        "export_margin_eur_kwh",
        "hold_threshold_eur_kwh",
        "reserve_frac",
        "min_days",
        "tz",
        "days",
        "days_total",
        "overall",
        "by_month",
        "hidden_groups",
        *STRATEGIES,
        *METRICS,
    }
)
_ENTITY_ID = re.compile(r"(?<![\w.])[a-z][a-z0-9_]*\.[a-z0-9_]+(?![\w.])")


class PrivacyError(ValueError):
    """The output or its destination would leak installation data."""


class InputError(ValueError):
    """The statistics, roles file or parameters cannot be used."""


# --------------------------------------------------------------------- privacy


def check_output(node: Any, _path: str = "") -> None:
    """Raise ``PrivacyError`` on a non-allow-listed key or an entity-id string."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key not in ALLOWED_KEYS and not _is_month(key):
                raise PrivacyError("output contains a key outside the allow-list")
            check_output(key)
            check_output(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            check_output(item)
    elif isinstance(node, str) and _ENTITY_ID.search(node):
        raise PrivacyError("output contains a string shaped like an entity id")


def _is_month(key: object) -> bool:
    return isinstance(key, str) and re.fullmatch(r"\d{4}-\d{2}", key) is not None


def inside_git_tree(path: Path) -> bool:
    """True when ``path`` (existing or not) lies inside a directory with ``.git``."""
    current = path.resolve()
    return any((parent / ".git").exists() for parent in (current, *current.parents))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ----------------------------------------------------------------------- input


def _load_json(path: Path, what: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise InputError(f"cannot read {what} as JSON") from None


def _start(row: dict) -> datetime:
    raw = row.get("start")
    if isinstance(raw, (int, float)):
        scale = 1000.0 if raw > 1e11 else 1.0
        return datetime.fromtimestamp(raw / scale, tz=UTC)
    if isinstance(raw, str):
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            raise InputError("a statistics row has an unreadable start") from None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    raise InputError("a statistics row has no start")


def _series(rows: list[dict], role: str) -> dict[datetime, float]:
    """Hourly values of one role: energy as ``change`` (or sum diff), price as mean."""
    out: dict[datetime, float] = {}
    rows = sorted(rows, key=_start)
    previous_sum: float | None = None
    for row in rows:
        value: float | None = None
        if role in PRICE_ROLES:
            value = row.get("mean", row.get("state"))
        elif row.get("change") is not None:
            value = row["change"]
        elif row.get("sum") is not None:
            total = float(row["sum"])
            if previous_sum is not None:
                value = total - previous_sum
            previous_sum = total
        if isinstance(value, (int, float)):
            out[_start(row)] = float(value)
    return out


def load_days(stats: Any, roles: dict[str, str], tz: ZoneInfo, args) -> list[dict]:
    """Complete local days (24 hourly steps, every role present), oldest first."""
    body = stats.get("statistics", stats) if isinstance(stats, dict) else None
    if not isinstance(body, dict):
        raise InputError("statistics file has an unexpected shape")
    series: dict[str, dict[datetime, float]] = {}
    for role in ENERGY_ROLES + PRICE_ROLES:
        entity = roles.get(role)
        if entity is None:
            if role in ENERGY_ROLES:
                raise InputError(f"roles file lacks the role {role}")
            continue
        rows = body.get(entity)
        if not isinstance(rows, list):
            raise InputError(f"statistics lack the entity of role {role}")
        series[role] = _series(rows, role)
    stamps = set(series["load"]) & set(series["pv"])
    for role in PRICE_ROLES:
        if role in series:
            stamps &= set(series[role])
    by_day: dict[Any, list[datetime]] = defaultdict(list)
    for stamp in stamps:
        by_day[stamp.astimezone(tz).date()].append(stamp)
    days = []
    for day in sorted(by_day):
        stamps_day = sorted(by_day[day])
        if len(stamps_day) != STEPS_PER_DAY:
            continue
        local = [s.astimezone(tz) for s in stamps_day]
        days.append(
            {
                "month": f"{day.year:04d}-{day.month:02d}",
                "load": [max(0.0, series["load"][s]) for s in stamps_day],
                "pv": [max(0.0, series["pv"][s]) for s in stamps_day],
                "import": [
                    series["import_price"][s]
                    if "import_price" in series
                    else _tariff(args.import_price, args.offpeak_import_price, h, args)
                    for s, h in zip(stamps_day, (x.hour for x in local), strict=True)
                ],
                "export": [
                    series["export_price"][s]
                    if "export_price" in series
                    else args.export_price
                    for s in stamps_day
                ],
            }
        )
    return days


def _tariff(peak: float, offpeak: float | None, hour: int, args) -> float:
    if offpeak is None:
        return peak
    start, end = args.offpeak_hours
    inside = start <= hour < end if start < end else hour >= start or hour < end
    return offpeak if inside else peak


# ------------------------------------------------------------------ simulation


def build_specs(p: argparse.Namespace) -> tuple[Any, Any]:
    """``(BatterySpec, InverterSpec)`` from the simulation parameters."""
    battery_mod = import_integration("ems.assets.battery")
    pv_mod = import_integration("ems.assets.pv")
    battery = battery_mod.BatterySpec(
        capacity_kwh=p.capacity_kwh,
        min_soc_frac=p.min_soc,
        max_soc_frac=p.max_soc,
        max_charge_kw=p.max_kw,
        max_discharge_kw=p.max_kw,
        bands=(battery_mod.EfficiencyBand(p.max_kw, p.eta, p.eta),),
        wear_eur_per_dc_kwh=p.wear_eur_per_kwh,
    )
    inverter = pv_mod.InverterSpec(max_ac_kw=p.inverter_kw, curtail_supported=False)
    return battery, inverter


def build_problems(day: dict, soc0: float, p: argparse.Namespace) -> dict:
    """One ``Problem`` per strategy for one day (reusing ``ems.optimizer``)."""
    model = import_integration("ems.optimizer.model")
    export, _ = model.clamp_exports(day["import"], day["export"])
    battery, inverter = build_specs(p)
    base = {
        "steps": STEPS_PER_DAY,
        "step_h": STEP_H,
        "import_price": day["import"],
        "export_price": export,
        "load_kwh": day["load"],
        "pv_kwh": day["pv"],
        "battery": battery,
        "inverter": inverter,
    }
    reserve = (p.reserve_frac,) * STEPS_PER_DAY

    def problem(soc: float, **extra) -> Any:
        return model.Problem(soc0_kwh=soc, **base, **extra)

    return {
        "self_consumption": lambda s: problem(
            s, allow_grid_charging=False, block_arbitrage=True
        ),
        "current_plan": lambda s: problem(s),
        "hold_via_reserve": lambda s: problem(s, emergency_floor_frac=reserve),
        "self_consumption_led": lambda s: problem(
            s,
            export_margin_eur_kwh=p.export_margin,
            hold_threshold_eur_kwh=p.hold_threshold,
        ),
    }


def simulate(days: list[dict], p: argparse.Namespace) -> dict[str, list[dict]]:
    """Per strategy and day: net result, cycles, wear and losses. SoC carries over."""
    model = import_integration("ems.optimizer.model")
    result: dict[str, list[dict]] = {name: [] for name in STRATEGIES}
    floor = p.capacity_kwh * p.min_soc
    for name in STRATEGIES:
        soc = max(floor, p.capacity_kwh * p.min_soc)
        for day in days:
            problem = build_problems(day, soc, p)[name](soc)
            raw = model.build_and_solve(problem)
            result[name].append(_metrics(day, problem, raw, soc, p))
            soc = float(raw.end_soc_kwh)
    return result


def _metrics(day: dict, problem: Any, raw: Any, soc0: float, p) -> dict:
    imp = [float(x) for x in raw.import_kwh]
    exp = [float(x) for x in raw.export_kwh]
    charge = float(sum(raw.charge_ac_kwh))
    discharge = float(sum(raw.discharge_ac_kwh))
    dc_throughput = discharge / max(p.eta, 1e-9) + charge * p.eta
    wear = p.wear_eur_per_kwh * dc_throughput
    cash = sum(e * x for e, x in zip(problem.export_price, exp, strict=True)) - sum(
        i * x for i, x in zip(problem.import_price, imp, strict=True)
    )
    return {
        "net_eur": cash - wear,
        "cycles": discharge / p.capacity_kwh,
        "wear_eur": wear,
        "losses_kwh": charge - discharge - (float(raw.end_soc_kwh) - soc0),
    }


def aggregate(days: list[dict], sim: dict[str, list[dict]], min_days: int) -> dict:
    """Totals overall and per month; months with fewer than ``min_days`` are hidden."""
    months: dict[str, list[int]] = defaultdict(list)
    for index, day in enumerate(days):
        months[day["month"]].append(index)

    def total(indexes: list[int]) -> dict:
        return {
            name: {m: round(sum(sim[name][i][m] for i in indexes), 4) for m in METRICS}
            for name in STRATEGIES
        }

    shown = {m: ix for m, ix in sorted(months.items()) if len(ix) >= min_days}
    return {
        "overall": {"days": len(days), **total(list(range(len(days))))},
        "by_month": {m: {"days": len(ix), **total(ix)} for m, ix in shown.items()},
        "hidden_groups": len(months) - len(shown),
    }


def render_table(report: dict) -> str:
    lines = [
        f"{'strategy':<22}{'net_eur':>10}{'cycles':>9}{'wear_eur':>10}{'loss_kwh':>10}"
    ]
    overall = report["overall"]
    for name in STRATEGIES:
        row = overall[name]
        lines.append(
            f"{name:<22}{row['net_eur']:>10.2f}{row['cycles']:>9.2f}"
            f"{row['wear_eur']:>10.2f}{row['losses_kwh']:>10.2f}"
        )
    lines.append(f"days: {overall['days']}")
    return "\n".join(lines)


# ------------------------------------------------------------------------- cli


def _hours(text: str) -> tuple[int, int]:
    try:
        start, end = (int(x) for x in text.split("-"))
    except ValueError:
        raise argparse.ArgumentTypeError("use START-END, e.g. 23-7") from None
    if not (0 <= start <= 24 and 0 <= end <= 24):
        raise argparse.ArgumentTypeError("hours must be within 0-24")
    return start, end


def parser() -> argparse.ArgumentParser:
    a = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    a.add_argument("--stats", type=Path, required=True, help="HA statistics JSON")
    a.add_argument(
        "--roles", type=Path, required=True, help="roles JSON (outside repo)"
    )
    a.add_argument("--out", type=Path, help="write the JSON report here")
    a.add_argument("--tz", default="UTC")
    a.add_argument("--min-days", type=int, default=3, help="hide smaller groups")
    a.add_argument("--import-price", type=float, default=0.30, help="EUR/kWh fallback")
    a.add_argument("--export-price", type=float, default=0.05, help="EUR/kWh fallback")
    a.add_argument("--offpeak-import-price", type=float, default=None)
    a.add_argument("--offpeak-hours", type=_hours, default=(23, 7))
    a.add_argument("--capacity-kwh", type=float, required=True)
    a.add_argument("--min-soc", type=float, default=0.1)
    a.add_argument("--max-soc", type=float, default=0.95)
    a.add_argument("--max-kw", type=float, default=5.0)
    a.add_argument("--inverter-kw", type=float, default=10.0)
    a.add_argument("--eta", type=float, default=0.95, help="one-way efficiency")
    a.add_argument("--wear-eur-per-kwh", type=float, default=0.02)
    a.add_argument("--export-margin", type=float, default=0.05)
    a.add_argument("--hold-threshold", type=float, default=0.05)
    a.add_argument("--reserve-frac", type=float, default=0.5)
    return a


def run(argv: list[str] | None = None) -> tuple[dict, str]:
    args = parser().parse_args(argv)
    if args.out is not None and inside_git_tree(args.out.parent):
        raise PrivacyError("--out must not point inside a git tree")
    roles = _load_json(args.roles, "roles file")
    if not isinstance(roles, dict) or not all(
        isinstance(v, str) for v in roles.values()
    ):
        raise InputError("roles file must map role names to entity ids")
    stats = _load_json(args.stats, "statistics file")
    try:
        tz = ZoneInfo(args.tz)
    except Exception:
        raise InputError("unknown time zone") from None
    days = load_days(stats, roles, tz, args)
    if len(days) < args.min_days:
        raise InputError("too few complete days for the minimum group size")
    report = aggregate(days, simulate(days, args), args.min_days)
    report = {
        "tool": "strategy_sim",
        "inputs": {
            "stats_sha256": sha256_file(args.stats),
            "roles_sha256": sha256_file(args.roles),
        },
        "parameters": {
            "capacity_kwh": args.capacity_kwh,
            "min_soc_frac": args.min_soc,
            "max_soc_frac": args.max_soc,
            "max_kw": args.max_kw,
            "inverter_kw": args.inverter_kw,
            "eta": args.eta,
            "wear_eur_per_kwh": args.wear_eur_per_kwh,
            "export_margin_eur_kwh": args.export_margin,
            "hold_threshold_eur_kwh": args.hold_threshold,
            "reserve_frac": args.reserve_frac,
            "min_days": args.min_days,
            "tz": args.tz,
        },
        **report,
    }
    check_output(report)
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out is not None:
        args.out.write_text(text, encoding="utf-8")
    return report, render_table(report)


def main(argv: list[str] | None = None) -> int:
    try:
        _, table = run(argv)
    except (PrivacyError, InputError) as exc:
        print(f"strategy_sim: {exc}", file=sys.stderr)
        return 2
    print(table)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
