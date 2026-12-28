"""Offline per-day reconciliation of finance items against meter statistics.

Reads an HA snapshot directory (given with ``--snapshot``, kept OUTSIDE the
repo) in the real snapshot layout:

* ``statistics.json``: a dict keyed by entity id; each value is a list of hourly
  rows with ``start`` (epoch milliseconds) and ``change`` (kWh in that hour).
* ``diagnostics*.json``: the integration diagnostics file; the finance day rows
  are ``data.finance_days.rows`` (``date`` plus the EUR fields in
  ``FINANCE_FIELDS``).

Which entity feeds which kWh field comes from ``DEFAULT_ENTITY_MAP`` and can be
replaced with ``--map <json file>`` (a JSON object ``{field: entity id}``).
Hours are grouped into local Europe/Amsterdam days.

A missing entity, hour or value is reported as None with a reason, never 0.
Output holds aggregates only, is built from allow-listed keys, never echoes
snapshot keys, entity ids or file contents, and any output string shaped like
an HA entity id is rejected. ``--out`` refuses any path inside a git tree.
Read-only: nothing under ``custom_components/`` is changed, and Home Assistant
is not needed (only two pure modules are loaded by file path).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import re
import sys
import types
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

_PKG = (
    Path(__file__).resolve().parent.parent / "custom_components" / "alpha_ems_manager"
)
_PARENTS = (
    "custom_components",
    "custom_components.alpha_ems_manager",
    "custom_components.alpha_ems_manager.ems",
    "custom_components.alpha_ems_manager.ems.insight",
)
_MODULES = (
    ("custom_components.alpha_ems_manager.const", _PKG / "const.py"),
    ("custom_components.alpha_ems_manager.quarter", _PKG / "quarter.py"),
    (
        "custom_components.alpha_ems_manager.ems.insight.meter_basis",
        _PKG / "ems" / "insight" / "meter_basis.py",
    ),
)


def _load_meter_basis_diff():
    """Load the pure modules by path; the package ``__init__`` never runs."""
    for name in _PARENTS:
        if name not in sys.modules:
            stub = types.ModuleType(name)
            stub.__path__ = []  # marks a package so relative imports resolve
            sys.modules[name] = stub
    for name, path in _MODULES:
        if name in sys.modules and hasattr(sys.modules[name], "__file__"):
            continue
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[_MODULES[-1][0]].meter_basis_diff


meter_basis_diff = _load_meter_basis_diff()

TZ = ZoneInfo("Europe/Amsterdam")

#: Default entity per kWh field (cumulative-change statistics of an AlphaESS and
#: P1 setup). Generic names; replace them with ``--map`` for another install.
DEFAULT_ENTITY_MAP = {
    "p1_import_kwh": "sensor.p1_energy_import_total",
    "p1_export_kwh": "sensor.p1_energy_export_total",
    "battery_charge_kwh": "sensor.alphaess_total_battery_charge",
    "battery_discharge_kwh": "sensor.alphaess_total_battery_discharge",
    "pv_kwh": "sensor.alphaess_total_solar_generation",
    "house_load_kwh": "sensor.alphaess_total_house_load",
}
STAT_FIELDS = (
    "p1_import_kwh",
    "p1_export_kwh",
    "battery_charge_kwh",
    "battery_discharge_kwh",
    "pv_kwh",
    "house_load_kwh",
)
FINANCE_FIELDS = (
    "cost_without_battery_eur",
    "conversion_loss_eur",
    "wear_eur",
    "stored_value_eur",
)
#: kWh fields of a finance day row used for the row's own closure.
ROW_KWH_FIELDS = (
    "import_kwh",
    "export_kwh",
    "pv_kwh",
    "charge_dc_kwh",
    "discharge_dc_kwh",
    "load_kwh",
)
DEFAULT_TOLERANCE_KWH = 0.05
ROW_OK, ROW_GAPS, ROW_MISSING = "ok", "gaps", "missing_finance_row"
REASON_MISSING_FINANCE = "missing_finance_row"
REASON_MISSING_STAT = "missing_statistic"
REASON_MISSING_VALUE = "missing_value"
_ENTITY_ID_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")


class ReconciliationError(Exception):
    """Fixed-message failure; never carries snapshot content."""


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ReconciliationError("snapshot file unreadable") from None


def load_entity_map(path: Path | None) -> dict[str, str]:
    """Defaults, or the ``--map`` file (fields outside STAT_FIELDS are refused)."""
    if path is None:
        return dict(DEFAULT_ENTITY_MAP)
    data = _read_json(path)
    if not isinstance(data, dict) or not all(
        k in STAT_FIELDS and isinstance(v, str) for k, v in data.items()
    ):
        raise ReconciliationError("map file has an unexpected shape")
    return {**DEFAULT_ENTITY_MAP, **data}


def load_statistics(directory: Path, entity_map: dict[str, str]) -> dict[str, dict]:
    """Per field ``{hour start (UTC datetime): change}``; absent entity -> {}."""
    data = _read_json(directory / "statistics.json")
    if not isinstance(data, dict):
        raise ReconciliationError("snapshot file has an unexpected shape")
    out: dict[str, dict] = {}
    for field in STAT_FIELDS:
        hours: dict[datetime, Any] = {}
        rows = data.get(entity_map[field])
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            ms = row.get("start")
            if isinstance(ms, bool) or not isinstance(ms, int | float):
                continue
            try:
                start = datetime.fromtimestamp(ms / 1000, UTC)
            except (OverflowError, OSError, ValueError):
                continue
            hours[start] = row.get("change")
        out[field] = hours
    return out


def load_finance(directory: Path) -> list[dict]:
    """Finance rows from ``data.finance_days.rows`` of the diagnostics file."""
    files = sorted(directory.glob("*diagnostics*.json"))
    if not files:
        raise ReconciliationError("snapshot file unreadable")
    data = _read_json(files[0])
    try:
        rows = data["data"]["finance_days"]["rows"]
    except (KeyError, TypeError):
        raise ReconciliationError("snapshot file has an unexpected shape") from None
    if not isinstance(rows, list):
        raise ReconciliationError("snapshot file has an unexpected shape")
    return [row for row in rows if isinstance(row, dict)]


def _day_hours(day: str) -> list[datetime]:
    """UTC hour starts of one local day (23, 24 or 25 on DST days)."""
    d = date.fromisoformat(day)
    start = datetime.combine(d, time(0), TZ).astimezone(UTC)
    end = datetime.combine(d + timedelta(days=1), time(0), TZ).astimezone(UTC)
    hours = []
    while start < end:
        hours.append(start)
        start += timedelta(hours=1)
    return hours


def _sum(stats: dict[datetime, Any], day: str) -> tuple[float | None, str | None]:
    """Day sum of one field; None when any hour or value is missing."""
    values = [_num(stats.get(h)) for h in _day_hours(day)]
    if not values or any(v is None for v in values):
        return None, REASON_MISSING_STAT
    return sum(values), None  # type: ignore[arg-type]


def _finance_day(row: dict) -> str | None:
    raw = row.get("date", row.get("day"))
    try:
        return date.fromisoformat(raw).isoformat() if isinstance(raw, str) else None
    except ValueError:
        return None


def _closure(item: dict, frow: dict | None, tolerance: float) -> None:
    """Add the closure columns. Unknown residuals are None with a reason."""
    p1i, p1e = item["p1_import_kwh"], item["p1_export_kwh"]
    p1_net = None if p1i is None or p1e is None else p1i - p1e
    item["p1_net_import_kwh"] = p1_net
    item["p1_net_import_reason"] = None if p1_net is not None else REASON_MISSING_STAT
    inv = item.pop("_inv_net")
    item["inverter_net_import_kwh"] = inv
    item["inverter_net_import_reason"] = (
        None if inv is not None else REASON_MISSING_STAT
    )
    item["meter_basis_kwh"] = item["p1_minus_inverter_kwh"]
    item["meter_basis_reason"] = item["p1_minus_inverter_reason"]
    # house load + charge - discharge - PV - net grid import (P1).
    res = None
    if p1_net is not None and inv is not None:
        res = inv - p1_net
    item["inverter_balance_residual_kwh"] = res
    item["inverter_balance_residual_reason"] = (
        None if res is not None else REASON_MISSING_STAT
    )
    row_res, row_reason = None, None
    if frow is None:
        item["row_status"] = ROW_MISSING
        row_reason = REASON_MISSING_FINANCE
    else:
        v = {k: _num(frow.get(k)) for k in ROW_KWH_FIELDS}
        if any(x is None for x in v.values()):
            item["row_status"] = ROW_GAPS
            row_reason = REASON_MISSING_VALUE
        else:
            item["row_status"] = ROW_OK
            row_res = (
                v["pv_kwh"]
                + v["import_kwh"]
                + v["discharge_dc_kwh"]
                - v["charge_dc_kwh"]
                - v["export_kwh"]
                - v["load_kwh"]
            )
    item["row_balance_residual_kwh"] = row_res
    item["row_balance_residual_reason"] = row_reason
    item["closes"] = (
        res is not None
        and row_res is not None
        and abs(res) <= tolerance
        and abs(row_res) <= tolerance
    )


def build_days(
    stats: dict[str, dict],
    finance: list[dict],
    tolerance: float = DEFAULT_TOLERANCE_KWH,
) -> list[dict]:
    """One allow-listed aggregate row per day, sorted by day."""
    stat_days = {
        h.astimezone(TZ).date().isoformat() for hours in stats.values() for h in hours
    }
    fin: dict[str, dict] = {}
    for row in finance:
        day = _finance_day(row)
        if day is not None:
            fin[day] = row
    out = []
    for day in sorted(stat_days | set(fin)):
        item: dict[str, Any] = {"day": day}
        frow = fin.get(day)
        for field in FINANCE_FIELDS:
            if frow is None:
                item[field], item[field + "_reason"] = None, REASON_MISSING_FINANCE
                continue
            value = _num(frow.get(field))
            item[field] = value
            item[field + "_reason"] = (
                None if value is not None else REASON_MISSING_VALUE
            )
        sums = {}
        for field in STAT_FIELDS:
            item[field], item[field + "_reason"] = _sum(stats.get(field, {}), day)
            sums[field] = item[field]
        # Inverter-side grid net import from the energy balance.
        inv_keys = ("house_load_kwh", "battery_charge_kwh", "battery_discharge_kwh")
        if all(sums[k] is not None for k in (*inv_keys, "pv_kwh")):
            inv = (
                sums["house_load_kwh"]
                + sums["battery_charge_kwh"]
                - sums["battery_discharge_kwh"]
                - sums["pv_kwh"]
            )
            alt_import = SimpleNamespace(energy_kwh=max(inv, 0.0), coverage=1.0)
            alt_export = SimpleNamespace(energy_kwh=max(-inv, 0.0), coverage=1.0)
            item["_inv_net"] = inv
        else:
            alt_import = alt_export = None
            item["_inv_net"] = None
        p1 = [
            None
            if sums[k] is None
            else SimpleNamespace(energy_kwh=sums[k], coverage=1.0)
            for k in ("p1_import_kwh", "p1_export_kwh")
        ]
        diff, reason = meter_basis_diff(p1[0], p1[1], alt_import, alt_export)
        item["p1_minus_inverter_kwh"] = diff
        item["p1_minus_inverter_reason"] = reason
        _closure(item, frow, tolerance)
        out.append(item)
    return out


def _fmt(value: Any) -> str:
    return "None" if value is None else f"{value:+.4f}"


CLOSURE_FIELDS = (
    "p1_net_import_kwh",
    "inverter_net_import_kwh",
    "meter_basis_kwh",
    "inverter_balance_residual_kwh",
    "row_balance_residual_kwh",
)


def render(days: list[dict], price_eur_kwh: float | None = None) -> str:
    """Text table. Every line is checked against the entity-id pattern.

    A euro column is only printed when a price is given.
    """
    lines = []
    for d in days:
        parts = [d["day"]]
        for field in (
            *FINANCE_FIELDS,
            *STAT_FIELDS,
            "p1_minus_inverter_kwh",
            *CLOSURE_FIELDS,
        ):
            text = f"{field}={_fmt(d[field])}"
            reason = d.get(field + "_reason") or d.get(
                field.removesuffix("_kwh") + "_reason"
            )
            if d[field] is None and reason:
                text += f" ({reason})"
            parts.append(text)
        parts.append(f"row_status={d['row_status']}")
        parts.append(f"closes={'true' if d['closes'] else 'false'}")
        if price_eur_kwh is not None:
            diff = d["meter_basis_kwh"]
            parts.append(
                "meter_basis_eur="
                + ("None" if diff is None else f"{diff * price_eur_kwh:+.4f}")
            )
        lines.append(" | ".join(parts))
    for line in lines:
        for token in re.split(r"[\s|]+", line):
            if _ENTITY_ID_RE.match(token):
                raise ReconciliationError("output rejected: entity-id shaped string")
    return "\n".join(lines) + ("\n" if lines else "")


def summary(days: list[dict]) -> str:
    """Counts only: days, non-closing days, days without a finance row."""
    open_days = sum(1 for d in days if not d["closes"])
    missing = sum(1 for d in days if d["row_status"] == ROW_MISSING)
    return (
        f"days={len(days)} non_closing_days={open_days} "
        f"missing_finance_row_days={missing}\n"
    )


def inside_git_tree(path: Path) -> bool:
    resolved = path.resolve()
    return any((p / ".git").exists() for p in (resolved, *resolved.parents))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--snapshot", required=True, help="snapshot directory")
    parser.add_argument(
        "--map", help="JSON file {field: entity id} overriding defaults"
    )
    parser.add_argument(
        "--price-eur-kwh",
        type=float,
        default=None,
        help="optional price; without it no euro column is printed",
    )
    parser.add_argument(
        "--tolerance-kwh",
        type=float,
        default=DEFAULT_TOLERANCE_KWH,
        help="closure tolerance per day (default 0.05)",
    )
    parser.add_argument("--out", help="output file, must be outside any git tree")
    args = parser.parse_args(argv)
    out = Path(args.out) if args.out else None
    if out is not None and inside_git_tree(out):
        print("error: --out is inside a git tree", file=sys.stderr)
        return 2
    try:
        directory = Path(args.snapshot)
        entity_map = load_entity_map(Path(args.map) if args.map else None)
        days = build_days(
            load_statistics(directory, entity_map),
            load_finance(directory),
            args.tolerance_kwh,
        )
        text = render(days, args.price_eur_kwh)
    except ReconciliationError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if out is None:
        sys.stdout.write(text)
    else:
        out.write_text(text, encoding="utf-8")
    sys.stderr.write(summary(days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
