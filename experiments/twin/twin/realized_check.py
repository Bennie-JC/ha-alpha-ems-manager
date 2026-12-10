"""Pure twin-vs-realized monthly check: an output-safe aggregate, no file reading, no wiring.

Input rows ``{month_index, days, twin_eur, realized_eur}`` (month indices 1..12, never dates). Per month
``deviation = (twin - realized) / |realized|`` (positive: twin above realized), omitted when ``|realized| < 0.01``.
``within_margin`` is inclusive. ``mape_pct`` and ``bias_pct`` are reported only, never judged. Months with fewer than
``min_days`` days are hidden (counted in ``hidden_months`` only). Refusals never name a key or a value.
"""

from __future__ import annotations

import math

from .private_run import MIN_MONTH_DAYS

SCHEMA_VERSION = 1
MAX_MONTHS = 12
MAX_LEAVES = 200  # leaf values in one input
MIN_DAYS = MIN_MONTH_DAYS
DEFAULT_MARGIN = 0.15
MIN_ABS_REALIZED = 0.01
TOLERANCE = 1e-9  # so that exactly 15 % passes despite float rounding
ROW_KEYS = ("month_index", "days", "twin_eur", "realized_eur")
FILE_ROW_KEYS = ("month_index", "days", "realized_eur")  # the ledger rows: the twin side comes from the aggregate
# exact schemas: a tuple is a list of rows with exactly these keys, a dict an object with exactly these keys
REALIZED_ALLOWED_KEYS = {"schema_version": None, "months": ROW_KEYS}
REALIZED_FILE_KEYS = {"schema_version": None, "months": FILE_ROW_KEYS}


def check_realized_schema(obj, schema=None) -> None:
    """Refuse ``obj`` unless its keys equal ``schema`` (default ``REALIZED_ALLOWED_KEYS``), recursive and exact."""
    schema = REALIZED_ALLOWED_KEYS if schema is None else schema
    leaves = 0

    def walk(o, sch):
        nonlocal leaves
        if isinstance(sch, tuple):
            if not isinstance(o, list) or len(o) > MAX_MONTHS:
                raise ValueError("unexpected row list")
            for row in o:
                check_row(row, sch)
                leaves += len(sch)
        elif isinstance(sch, dict):
            if not isinstance(o, dict) or set(o) != set(sch):
                raise ValueError("unexpected keys")
            for k, sub in sch.items():
                walk(o[k], sub)
        else:
            if isinstance(o, (dict, list, tuple)):
                raise ValueError("unexpected structure")
            leaves += 1
        if leaves > MAX_LEAVES:
            raise ValueError("input too large")

    walk(obj, schema)
    v = obj["schema_version"]
    if isinstance(v, bool) or v != SCHEMA_VERSION:
        raise ValueError("unsupported schema_version")


def check_row(row, keys=ROW_KEYS) -> None:
    if not isinstance(row, dict) or set(row) != set(keys):
        raise ValueError("unexpected row keys")
    for v in row.values():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError("non-numeric or non-finite row value")
    m = row["month_index"]
    if m != int(m) or not 1 <= m <= 12:
        raise ValueError("month_index out of range")
    if row["days"] < 0 or row["days"] != int(row["days"]):
        raise ValueError("days out of range")


def validate_rows(rows) -> None:
    if not isinstance(rows, list):
        raise ValueError("rows are not a list")
    if len(rows) > MAX_MONTHS:
        raise ValueError("too many rows")
    if len(rows) * len(ROW_KEYS) > MAX_LEAVES:
        raise ValueError("input too large")
    for row in rows:
        check_row(row)
    if len({row["month_index"] for row in rows}) != len(rows):
        raise ValueError("duplicate month_index")


def compare_monthly(rows, margin: float = DEFAULT_MARGIN, min_days: int = MIN_DAYS) -> dict:
    """Twin-vs-realized check per month; see the module docstring."""
    validate_rows(rows)
    if isinstance(margin, bool) or not isinstance(margin, (int, float)) or not math.isfinite(margin) or margin < 0:
        raise ValueError("margin must be a finite number >= 0")
    months, devs, hidden = [], [], 0
    for row in sorted(rows, key=lambda r: r["month_index"]):
        if row["days"] < min_days:
            hidden += 1
            continue
        entry = {"month_index": int(row["month_index"]), "days": int(row["days"])}
        realized = float(row["realized_eur"])
        if abs(realized) >= MIN_ABS_REALIZED:
            dev = (float(row["twin_eur"]) - realized) / abs(realized)
            devs.append(dev)
            entry["deviation_pct"] = round(100 * dev, 2) + 0.0
            entry["within_margin"] = abs(dev) <= margin + TOLERANCE
        months.append(entry)
    out = {"schema_version": SCHEMA_VERSION, "margin": float(margin), "months": months}
    if devs:
        out["mape_pct"] = round(100 * sum(abs(d) for d in devs) / len(devs), 2)
        out["bias_pct"] = round(100 * sum(devs) / len(devs), 2) + 0.0
    out["hidden_months"] = hidden
    return out


def pair_rows(realized_file, twin_months) -> list:
    """Rows for ``compare_monthly`` from a validated realized file and the twin's ``[{month_index, days, net_eur}]``.

    The twin result is a cost (net_eur), the realized value is taken as given in the same sign convention. Months
    that exist on one side only are omitted; the days are the smaller of the two."""
    check_realized_schema(realized_file, REALIZED_FILE_KEYS)
    twin = {r["month_index"]: r for r in twin_months}
    rows = []
    for r in realized_file["months"]:
        t = twin.get(r["month_index"])
        if t is not None:
            rows.append({"month_index": r["month_index"], "days": min(r["days"], t["days"]),
                         "twin_eur": t["net_eur"], "realized_eur": r["realized_eur"]})
    return rows
