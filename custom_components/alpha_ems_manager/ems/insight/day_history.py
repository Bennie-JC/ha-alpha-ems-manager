"""Daily financial row and its week/month/year/version aggregates (pure).

One ``FinanceDay`` per local day with ten fields. No storage here: the module
only builds a row from stored inputs and sums rows.

Sign convention (same as ``daily_evaluation``): every ``*_eur`` figure is a
COST, so positive means money paid and negative means money earned. ``missed_eur``
is the regret (realised cost minus hindsight cost), so positive is money left on
the table. ``wear_eur`` is a positive cost.

A figure that is unavailable is ``None`` with a reason in ``reasons[field]``,
never 0. In an aggregate, a field is summed over the rows that have it and is
``None`` when no row has it; ``complete_days`` counts the days with every money
field present.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date as date_type
from typing import Any

SCHEMA = 1
BY_WEEK = "week"
BY_MONTH = "month"
BY_YEAR = "year"
BY_VERSION = "version"
AGGREGATE_BY = (BY_WEEK, BY_MONTH, BY_YEAR, BY_VERSION)

#: Numeric fields in row order (``cycles`` is not money).
NUMERIC_FIELDS = (
    "actual_net_cost_eur",
    "cost_without_battery_eur",
    "plain_self_consumption_cost_eur",
    "planned_net_cost_eur",
    "wear_eur",
    "cycles",
    "missed_eur",
)
#: Fields that decide whether a day is complete.
REQUIRED_FIELDS = NUMERIC_FIELDS
REASON_MISSING = "missing"


@dataclass
class FinanceDay:
    """One financial day row; ``None`` means unavailable (see ``reasons``)."""

    date: str
    version: str | None = None
    actual_net_cost_eur: float | None = None
    cost_without_battery_eur: float | None = None
    plain_self_consumption_cost_eur: float | None = None
    planned_net_cost_eur: float | None = None
    wear_eur: float | None = None
    cycles: float | None = None
    missed_eur: float | None = None
    efficiency_source: str | None = None
    #: Sealed wear rate (EUR per DC kWh) the day was booked at; not summed.
    wear_rate_eur_per_dc_kwh: float | None = None
    #: Whether that rate came from a known cycles-per-year basis.
    wear_cpy_known: bool | None = None
    #: Sealed opening/closing SoC (kWh) and the stored-energy rate (EUR/kWh) that
    #: valued the day's SoC change; information only, never summed.
    soc_start_kwh: float | None = None
    soc_end_kwh: float | None = None
    stored_value_rate_eur_kwh: float | None = None
    reasons: dict[str, str] = field(default_factory=dict)
    schema: int = SCHEMA

    @property
    def complete(self) -> bool:
        return all(getattr(self, name) is not None for name in REQUIRED_FIELDS)


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _eval_value(
    evaluation: Mapping[str, Any] | None, key: str
) -> tuple[float | None, str]:
    """A ``{"value", "label"}`` figure of the stored evaluation, else its reason."""
    item = (evaluation or {}).get(key)
    if not isinstance(item, Mapping):
        return None, "no_evaluation"
    value = _finite(item.get("value"))
    if value is None:
        return None, str(item.get("reason") or REASON_MISSING)
    return value, ""


#: Row field to the evaluation key it comes from.
EVALUATION_FIELDS = (
    ("actual_net_cost_eur", "realised_cost_eur"),
    ("plain_self_consumption_cost_eur", "baseline_cost_eur"),
    ("missed_eur", "regret_eur"),
)


def evaluation_fields(
    evaluation: Mapping[str, Any] | None,
) -> tuple[dict[str, float | None], dict[str, str]]:
    """The evaluation-derived row figures and their reasons (``""`` when present)."""
    values: dict[str, float | None] = {}
    reasons: dict[str, str] = {}
    for name, key in EVALUATION_FIELDS:
        values[name], reasons[name] = _eval_value(evaluation, key)
    return values, reasons


def build_day_row(
    date: date_type | str,
    version: str | None,
    evaluation: Mapping[str, Any] | None,
    no_battery_cost: float | None,
    no_battery_reason: str,
    plan_cost: float | None,
    wear: float | None,
    cycles: float | None,
    assumptions: Mapping[str, Any] | None = None,
    wear_rate: float | None = None,
    wear_cpy_known: bool | None = None,
    soc_start_kwh: float | None = None,
    soc_end_kwh: float | None = None,
    stored_value_rate_eur_kwh: float | None = None,
) -> FinanceDay:
    """The row of one day.

    ``evaluation`` is the stored ``daily_evaluation`` record (realised, baseline
    and regret). ``no_battery_cost`` is the measured
    no-battery counterfactual net cost of the realised window (import cost minus
    export revenue of the same load and PV without a battery), or ``None`` with
    ``no_battery_reason``. ``plan_cost`` is the planned net cost at window
    start. ``assumptions`` may carry ``efficiency_source``. ``wear_rate`` and
    ``wear_cpy_known`` record the sealed wear rate and its basis (optional).
    The SoC endpoints and the stored-value rate are optional information.
    """
    values, reasons = evaluation_fields(evaluation)
    nb = _finite(no_battery_cost)
    values["cost_without_battery_eur"] = nb
    reasons["cost_without_battery_eur"] = (
        "" if nb is not None else (no_battery_reason or REASON_MISSING)
    )
    for name, raw in (
        ("planned_net_cost_eur", plan_cost),
        ("wear_eur", wear),
        ("cycles", cycles),
    ):
        values[name] = _finite(raw)
        reasons[name] = "" if values[name] is not None else "no_input"

    source = (assumptions or {}).get("efficiency_source")
    return FinanceDay(
        date=date.isoformat() if isinstance(date, date_type) else str(date),
        version=version,
        efficiency_source=str(source) if source else None,
        wear_rate_eur_per_dc_kwh=_finite(wear_rate),
        wear_cpy_known=wear_cpy_known if isinstance(wear_cpy_known, bool) else None,
        soc_start_kwh=_finite(soc_start_kwh),
        soc_end_kwh=_finite(soc_end_kwh),
        stored_value_rate_eur_kwh=_finite(stored_value_rate_eur_kwh),
        reasons={k: v for k, v in reasons.items() if v},
        **values,
    )


def encode_row(row: FinanceDay) -> dict[str, Any]:
    """The row as a plain dict."""
    return {
        "schema": row.schema,
        "date": row.date,
        "version": row.version,
        **{name: getattr(row, name) for name in NUMERIC_FIELDS},
        "efficiency_source": row.efficiency_source,
        "wear_rate_eur_per_dc_kwh": row.wear_rate_eur_per_dc_kwh,
        "wear_cpy_known": row.wear_cpy_known,
        "soc_start_kwh": row.soc_start_kwh,
        "soc_end_kwh": row.soc_end_kwh,
        "stored_value_rate_eur_kwh": row.stored_value_rate_eur_kwh,
        "reasons": dict(row.reasons),
    }


def decode_row(data: Mapping[str, Any]) -> FinanceDay | None:
    """A row from a dict; missing fields become None, extra fields are ignored.

    Returns None when there is no usable ``date``.
    """
    date = data.get("date") if isinstance(data, Mapping) else None
    if not isinstance(date, str) or not date:
        return None
    reasons = data.get("reasons")
    schema = data.get("schema")
    version = data.get("version")
    source = data.get("efficiency_source")
    cpy_known = data.get("wear_cpy_known")
    values = {name: _finite(data.get(name)) for name in NUMERIC_FIELDS}
    row_reasons = {
        str(k): str(v)
        for k, v in (reasons if isinstance(reasons, Mapping) else {}).items()
    }
    for name, value in values.items():
        if value is None:
            row_reasons.setdefault(name, REASON_MISSING)
    return FinanceDay(
        date=date,
        version=str(version) if version is not None else None,
        efficiency_source=str(source) if source is not None else None,
        wear_rate_eur_per_dc_kwh=_finite(data.get("wear_rate_eur_per_dc_kwh")),
        wear_cpy_known=cpy_known if isinstance(cpy_known, bool) else None,
        soc_start_kwh=_finite(data.get("soc_start_kwh")),
        soc_end_kwh=_finite(data.get("soc_end_kwh")),
        stored_value_rate_eur_kwh=_finite(data.get("stored_value_rate_eur_kwh")),
        reasons=row_reasons,
        schema=schema
        if isinstance(schema, int) and not isinstance(schema, bool)
        else SCHEMA,
        **values,
    )


def _key(row: FinanceDay, by: str) -> str:
    if by == BY_VERSION:
        return row.version or "unknown"
    day = date_type.fromisoformat(row.date)
    if by == BY_WEEK:
        iso = day.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    if by == BY_MONTH:
        return f"{day.year}-{day.month:02d}"
    return f"{day.year}"


def aggregate(rows: Iterable[FinanceDay], by: str) -> dict[str, dict[str, Any]]:
    """Sums per ``week`` (ISO), ``month``, ``year`` or ``version``, keyed by period.

    Each group has the summed numeric fields (None when no day has it),
    ``days`` and ``complete_days``.
    """
    if by not in AGGREGATE_BY:
        raise ValueError(f"unknown aggregate: {by!r}")
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        group = groups.setdefault(
            _key(row, by),
            {**dict.fromkeys(NUMERIC_FIELDS), "days": 0, "complete_days": 0},
        )
        group["days"] += 1
        group["complete_days"] += int(row.complete)
        for name in NUMERIC_FIELDS:
            value = getattr(row, name)
            if value is not None:
                group[name] = (group[name] or 0.0) + value
    return dict(sorted(groups.items()))
