"""Offline per-day reconciliation of finance items against meter statistics.

Reads an HA snapshot directory (given with ``--snapshot``, kept OUTSIDE the
repo) holding two JSON files:

* ``statistics.json``: a list of hourly rows with ``start`` (ISO time) and the
  kWh fields in ``STAT_FIELDS``.
* ``finance_days.json``: a list of day rows with ``day`` (ISO date) and the EUR
  fields in ``FINANCE_FIELDS``.

A missing or non-numeric value is reported as None with a reason, never 0.
Output holds aggregates only, is built from allow-listed keys, never echoes
snapshot keys, entity ids or file contents, and any output string shaped like
an HA entity id is rejected. ``--out`` refuses any path inside a git tree.
Read-only: nothing under ``custom_components/`` is changed.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from custom_components.alpha_ems_manager.ems.insight.meter_basis import (
    meter_basis_diff,
)

STAT_FIELDS = (
    "p1_import_kwh",
    "p1_export_kwh",
    "battery_charge_kwh",
    "battery_discharge_kwh",
    "pv_kwh",
    "house_load_kwh",
)
FINANCE_FIELDS = (
    "zero_reference_eur",
    "conversion_loss_eur",
    "sell_revenue_eur",
    "wear_eur",
    "stored_value_eur",
)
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


def _load_list(directory: Path, name: str) -> list[dict]:
    try:
        data = json.loads((directory / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ReconciliationError("snapshot file unreadable") from None
    if not isinstance(data, list):
        raise ReconciliationError("snapshot file has an unexpected shape")
    return [row for row in data if isinstance(row, dict)]


def _day_of(value: Any) -> str | None:
    try:
        if isinstance(value, str):
            return datetime.fromisoformat(value).date().isoformat()
    except ValueError:
        pass
    return None


def _sum(rows: list[dict], field: str) -> tuple[float | None, str | None]:
    """Day sum of one field; None when any hour lacks it."""
    values = [_num(r.get(field)) for r in rows]
    if not values or any(v is None for v in values):
        return None, REASON_MISSING_STAT
    return sum(values), None  # type: ignore[arg-type]


def build_days(stats: list[dict], finance: list[dict]) -> list[dict]:
    """One allow-listed aggregate row per day, sorted by day."""
    by_day: dict[str, list[dict]] = defaultdict(list)
    for row in stats:
        day = _day_of(row.get("start"))
        if day is not None:
            by_day[day].append(row)
    fin: dict[str, dict] = {}
    for row in finance:
        raw = row.get("day")
        day = None
        try:
            day = date.fromisoformat(raw).isoformat() if isinstance(raw, str) else None
        except ValueError:
            day = None
        if day is not None:
            fin[day] = row
    out = []
    for day in sorted(set(by_day) | set(fin)):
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
            item[field], item[field + "_reason"] = _sum(by_day.get(day, []), field)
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
        else:
            alt_import = alt_export = None
        p1 = [
            None
            if sums[k] is None
            else SimpleNamespace(energy_kwh=sums[k], coverage=1.0)
            for k in ("p1_import_kwh", "p1_export_kwh")
        ]
        diff, reason = meter_basis_diff(p1[0], p1[1], alt_import, alt_export)
        item["p1_minus_inverter_kwh"] = diff
        item["p1_minus_inverter_reason"] = reason
        out.append(item)
    return out


def _fmt(value: Any) -> str:
    return "None" if value is None else f"{value:+.4f}"


def render(days: list[dict]) -> str:
    """Text table. Every line is checked against the entity-id pattern."""
    lines = []
    for d in days:
        parts = [d["day"]]
        for field in (*FINANCE_FIELDS, *STAT_FIELDS, "p1_minus_inverter_kwh"):
            text = f"{field}={_fmt(d[field])}"
            reason = d.get(field + "_reason") or d.get(
                field.removesuffix("_kwh") + "_reason"
            )
            if d[field] is None and reason:
                text += f" ({reason})"
            parts.append(text)
        lines.append(" | ".join(parts))
    for line in lines:
        for token in re.split(r"[\s|]+", line):
            if _ENTITY_ID_RE.match(token):
                raise ReconciliationError("output rejected: entity-id shaped string")
    return "\n".join(lines) + ("\n" if lines else "")


def inside_git_tree(path: Path) -> bool:
    resolved = path.resolve()
    return any((p / ".git").exists() for p in (resolved, *resolved.parents))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--snapshot", required=True, help="snapshot directory")
    parser.add_argument("--out", help="output file, must be outside any git tree")
    args = parser.parse_args(argv)
    out = Path(args.out) if args.out else None
    if out is not None and inside_git_tree(out):
        print("error: --out is inside a git tree", file=sys.stderr)
        return 2
    try:
        directory = Path(args.snapshot)
        days = build_days(
            _load_list(directory, "statistics.json"),
            _load_list(directory, "finance_days.json"),
        )
        text = render(days)
    except ReconciliationError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if out is None:
        sys.stdout.write(text)
    else:
        out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
