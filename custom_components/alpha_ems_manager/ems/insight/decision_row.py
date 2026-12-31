"""Compact decision row of one closed day (pure).

One bounded dict per day for the decision-day store (``ems_decision_day_store``):
a fixed key set, ``SCHEMA`` number, ``encode_row`` / ``decode_row`` and
``build_decision_row`` that reads the stored evidence sections and the sealed
finance row. A field without a source is ``None`` and ``reasons`` names why
(a code of at most ``MAX_REASON_CHARS`` characters), never 0.

Mapping of the order's figure names (O-0125 part 5) to row fields. The external
bridge key list was not supplied, so these names stand until it is:

* date -> ``date``; schema number -> ``schema``
* planned / executed charge kWh -> ``planned_charge_kwh`` / ``executed_charge_kwh``
  (executed: traced quarters only, ``reasons.unmeasured_quarters`` counts the rest);
  ``battery_charged_total_kwh`` is the day's charge-counter delta (all quarters)
* planned / executed discharge kWh -> ``planned_discharge_kwh`` /
  ``executed_discharge_kwh`` (positive numbers)
* deviation quarters -> ``deviation_quarters`` (quarters with an ``execution_gap``)
* minutes below reserve -> ``minutes_below_reserve``
* lowest SoC -> ``lowest_soc_pct`` (minimum ``soc_end_pct`` of ``quarter_history``)
* missed euros -> ``missed_eur`` (finance row name); unnecessary euros ->
  ``unnecessary_eur`` (no stored field supports it: ``None`` / ``no_source``);
  cycles flagged as unnecessary by ``cycle_settlement.flag_unnecessary_cycles`` ->
  ``unnecessary_cycle_count`` / ``_kwh`` / ``_eur`` (record only; ``no_source`` on a
  day without cycle data)
* cycles, wear, net result -> ``cycles``, ``wear_eur``, ``net_result_eur``
* load / PV bias and WAPE -> ``load_forecast_bias_pct``, ``load_forecast_wape_pct``,
  ``pv_forecast_bias_pct``, ``pv_forecast_wape_pct``
* regime, tariff -> ``regime``, ``tariff``
* signals per rule id -> ``signals`` (count of listed findings per ``reason``)
* regret categories -> ``regret_categories`` (stored ``attribution`` totals)
* dispatch gap records per local day -> ``gap_counts`` (``{kind: {reason: n}}``, the
  true count; accumulated by the decision-day store, never derived here)
* error register -> ``error_register`` (categories a-f, each ``{count, eur, source}``;
  record only, nothing reads it): a = ``early_stop`` gaps, b = every other gap kind
  (both from ``gap_counts``), c = regret of ``non_executable`` + ``model``, d =
  ``unnecessary_eur``, e = regret of ``forecast_load`` + ``forecast_pv``, f = recurrence
  (no source yet). A category without a source has ``source`` ``no_source``.

Sign convention of the ``execution`` section: battery kWh charge positive,
discharge negative. A quarter without a measurement is never executed 0 kWh: it
is left out of the executed sums and counted in ``reasons``. No efficiency, wear,
reserve or stored-energy value is recomputed. No I/O, never raises.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from ..assets.battery import BatterySpec
from .cycle_settlement import flag_unnecessary_cycles
from .evidence_sections import SECTION_EXECUTION, SECTION_QUARTER_HISTORY
from .findings import SECTION_FINDINGS
from .hold_settlement import decode_settlement, encode_settlement
from .negative_prices import day_negative_prices
from .regret_attribution import CATEGORIES, SECTION_ATTRIBUTION, SPLIT_COMPUTED
from .utilisation import day_utilisation
from .window_energy import QuarterEnergy, window_energy

SCHEMA: Final = 7
MAX_REASON_CHARS: Final = 48
#: Settled holds kept per day; the oldest is dropped first.
MAX_HOLDS_PER_DAY: Final = 24

REASON_NO_SOURCE: Final = "no_source"
REASON_NO_PLAN: Final = "no_plan"
REASON_NO_MEASUREMENT: Final = "no_measurement"
REASON_UNMEASURED = "unmeasured_quarters"
REASON_CAP_UNKNOWN: Final = "cap_unknown"
#: ``planned_basis``: the planned value is the first row of whichever plan applied.
PLANNED_BASIS_ROLLING: Final = "rolling_first_row"

FIELDS: Final = (
    "date",
    "schema",
    "planned_charge_kwh",
    "executed_charge_kwh",
    "planned_discharge_kwh",
    "executed_discharge_kwh",
    "deviation_quarters",
    "planned_charge_raw_kwh",
    "planned_discharge_raw_kwh",
    "planned_basis",
    "planned_over_feasible",
    "minutes_below_reserve",
    "lowest_soc_pct",
    "missed_eur",
    "unnecessary_eur",
    "unnecessary_cycle_count",
    "unnecessary_cycle_kwh",
    "unnecessary_cycle_eur",
    "cycles",
    "wear_eur",
    "net_result_eur",
    "load_forecast_bias_pct",
    "load_forecast_wape_pct",
    "pv_forecast_bias_pct",
    "pv_forecast_wape_pct",
    "regime",
    "utilisation_ratio",
    "utilisation_numerator_eur",
    "utilisation_denominator_eur",
    "tariff",
    "signals",
    "regret_categories",
    "reasons",
    "holds",
    "negative_import_quarters",
    "negative_export_quarters",
    "negative_price_actions",
    "battery_charged_total_kwh",
    "gap_counts",
    "error_register",
    "load_error_drivers",
    "pv_error_day_parts",
    "pv_error_eur",
)
#: Fields copied from the sealed finance row (row name -> finance row name).
_FINANCE_FIELDS: Final = {
    "missed_eur": "missed_eur",
    "cycles": "cycles",
    "wear_eur": "wear_eur",
    "net_result_eur": "net_result_eur",
    "tariff": "tariff",
}
#: Fields the caller supplies from their existing sources (``external``).
_EXTERNAL_FIELDS: Final = (
    "minutes_below_reserve",
    "load_forecast_bias_pct",
    "load_forecast_wape_pct",
    "pv_forecast_bias_pct",
    "pv_forecast_wape_pct",
    "regime",
)
_DECIMALS: Final = 6
_NEGATIVE_FIELDS: Final = (
    "negative_import_quarters",
    "negative_export_quarters",
    "negative_price_actions",
)
REASON_COUNTER_MISSING: Final = "counter_missing"
ERROR_CATEGORIES: Final = ("a", "b", "c", "d", "e", "f")
_GAP_EARLY_STOP: Final = "early_stop"
_REGRET_C: Final = ("non_executable", "model")
_REGRET_E: Final = ("forecast_load", "forecast_pv")


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _reason(code: Any) -> str:
    return str(code)[:MAX_REASON_CHARS]


def _cell(entry: Any, key: str) -> float | None:
    """The number of a labelled ``{"value": x}`` cell of an entry, else None."""
    cell = entry.get(key) if isinstance(entry, Mapping) else None
    return _num(cell.get("value")) if isinstance(cell, Mapping) else None


def _quarters(section: Any) -> list[Mapping[str, Any]] | None:
    rows = section.get("quarters") if isinstance(section, Mapping) else None
    if not isinstance(rows, Mapping):
        return None
    return [r for r in rows.values() if isinstance(r, Mapping)]


def _kwh(values: list[float], *, charge: bool) -> float:
    part = [v for v in values if (v > 0 if charge else v < 0)]
    return round(abs(math.fsum(part)), _DECIMALS)


def _blank() -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(FIELDS)
    row["schema"] = SCHEMA
    row["reasons"] = {}
    return row


def _slot(q: Mapping[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(q.get("quarter_start")))
    except ValueError:
        return None


def _planned_fields(
    row: dict[str, Any], quarters: list[Mapping[str, Any]], spec: Any
) -> None:
    """Planned totals from the window-energy helper (capped, raw kept)."""
    reasons = row["reasons"]
    energy = [
        QuarterEnergy(
            _slot(q),
            _cell(q, "planned_battery_kwh"),
            _cell(q, "measured_battery_kwh"),
            _num(q.get("soc_start_pct")),
            _num(q.get("soc_end_pct")),
        )
        for q in quarters
    ]
    energy.sort(key=lambda e: (e.slot_start is None, e.slot_start or datetime.min))
    row["planned_basis"] = PLANNED_BASIS_ROLLING
    if not isinstance(spec, BatterySpec):
        planned = [e.planned_kwh for e in energy if e.planned_kwh is not None]
        for key, charge in (("charge", True), ("discharge", False)):
            value = _kwh(planned, charge=charge)
            row[f"planned_{key}_kwh"] = row[f"planned_{key}_raw_kwh"] = value
        reasons["planned_charge_kwh"] = reasons["planned_discharge_kwh"] = (
            REASON_CAP_UNKNOWN
        )
        return
    result = window_energy(energy, spec)
    unknown = False
    flags: list[bool | None] = []
    for key in ("charge", "discharge"):
        d = result[key]
        row[f"planned_{key}_raw_kwh"] = round(d["planned_raw_kwh"], _DECIMALS)
        row[f"planned_{key}_kwh"] = round(d["planned_capped_kwh"], _DECIMALS)
        unknown = unknown or d["cap_unknown"]
        flags.append(d["over_feasible"])
    if unknown:
        reasons["planned_charge_kwh"] = reasons["planned_discharge_kwh"] = (
            REASON_CAP_UNKNOWN
        )
    if True in flags:
        row["planned_over_feasible"] = True
    elif not unknown and False in flags:
        row["planned_over_feasible"] = False


def _execution_fields(row: dict[str, Any], section: Any, spec: Any = None) -> None:
    reasons = row["reasons"]
    quarters = _quarters(section)
    names = (
        "planned_charge_kwh",
        "executed_charge_kwh",
        "planned_discharge_kwh",
        "executed_discharge_kwh",
        "deviation_quarters",
    )
    if not quarters:
        for name in names:
            reasons[name] = REASON_NO_SOURCE
        return
    planned = [
        v for q in quarters if (v := _cell(q, "planned_battery_kwh")) is not None
    ]
    measured = [
        v for q in quarters if (v := _cell(q, "measured_battery_kwh")) is not None
    ]
    if planned:
        _planned_fields(row, quarters, spec)
    else:
        reasons["planned_charge_kwh"] = reasons["planned_discharge_kwh"] = (
            REASON_NO_PLAN
        )
    if measured:
        row["executed_charge_kwh"] = _kwh(measured, charge=True)
        row["executed_discharge_kwh"] = _kwh(measured, charge=False)
    else:
        reasons["executed_charge_kwh"] = reasons["executed_discharge_kwh"] = (
            REASON_NO_MEASUREMENT
        )
    unmeasured = len(quarters) - len(measured)
    if unmeasured:
        reasons[REASON_UNMEASURED] = str(unmeasured)
    row["deviation_quarters"] = sum(1 for q in quarters if q.get("execution_gap"))


def _lowest_soc(row: dict[str, Any], section: Any) -> None:
    quarters = _quarters(section)
    socs = [v for q in quarters or () if (v := _num(q.get("soc_end_pct"))) is not None]
    if socs:
        row["lowest_soc_pct"] = round(min(socs), _DECIMALS)
    else:
        row["reasons"]["lowest_soc_pct"] = REASON_NO_SOURCE


def _finance_fields(row: dict[str, Any], finance: Any) -> None:
    for name, source in _FINANCE_FIELDS.items():
        value = finance.get(source) if isinstance(finance, Mapping) else None
        if name == "tariff":
            value = value if isinstance(value, str) and value else None
        else:
            value = _num(value)
        if value is None:
            row["reasons"][name] = REASON_NO_SOURCE
        else:
            row[name] = value
    row["reasons"]["unnecessary_eur"] = REASON_NO_SOURCE
    util = day_utilisation(finance)
    row["utilisation_ratio"] = util["ratio"]
    row["utilisation_numerator_eur"] = util["numerator_eur"]
    row["utilisation_denominator_eur"] = util["denominator_eur"]
    for name in (
        "utilisation_ratio",
        "utilisation_numerator_eur",
        "utilisation_denominator_eur",
    ):
        if row[name] is None:
            row["reasons"][name] = util["reason"] or REASON_NO_SOURCE


def _attribution(row: dict[str, Any], section: Any) -> None:
    cats = section.get("categories") if isinstance(section, Mapping) else None
    if (
        not isinstance(section, Mapping)
        or section.get("split") != SPLIT_COMPUTED
        or not isinstance(cats, Mapping)
    ):
        reason = section.get("reason") if isinstance(section, Mapping) else None
        row["reasons"]["regret_categories"] = _reason(reason or REASON_NO_SOURCE)
        return
    row["regret_categories"] = {
        c: _cell(cats, c) for c in CATEGORIES
    }  # a not-computed category stays None


def _signals(row: dict[str, Any], section: Any) -> None:
    if not isinstance(section, Mapping):
        row["reasons"]["signals"] = REASON_NO_SOURCE
        return
    counts: dict[str, int] = {}
    day = section.get("day")
    found = [day] if isinstance(day, Mapping) and "regret_eur" in day else []
    quarters = section.get("quarters")
    if isinstance(quarters, Mapping):
        found += [
            f for f in quarters.values() if isinstance(f, Mapping) and "regret_eur" in f
        ]
    for finding in found:
        rule = str(finding.get("reason") or "unknown")[:MAX_REASON_CHARS]
        counts[rule] = counts.get(rule, 0) + 1
    row["signals"] = dict(sorted(counts.items()))


def _negative_prices(
    row: dict[str, Any], secs: Mapping[str, Any], spec: Any = None
) -> None:
    """Negative-price quarters and the EMS actions in them (see negative_prices)."""
    reasons = row["reasons"]
    history = secs.get(SECTION_QUARTER_HISTORY)
    hist = history.get("quarters") if isinstance(history, Mapping) else None
    execution = secs.get(SECTION_EXECUTION)
    exe = execution.get("quarters") if isinstance(execution, Mapping) else None
    if not isinstance(hist, Mapping) or not hist:
        for name in _NEGATIVE_FIELDS:
            reasons[name] = REASON_NO_SOURCE
        return
    found = day_negative_prices(
        hist, exe, spec if isinstance(spec, BatterySpec) else None
    )
    if found["reason"]:
        for name in _NEGATIVE_FIELDS:
            reasons[name] = _reason(found["reason"])
        return
    row["negative_import_quarters"] = found["negative_import_quarters"]
    row["negative_export_quarters"] = found["negative_export_quarters"]
    actions: dict[str, Any] = {
        name: {k: cls[k] for k in ("quarters", "kwh", "eur")}
        for name, cls in found["classes"].items()
    }
    actions["unknown_estimation_quarters"] = found["unknown_estimation_quarters"]
    actions["skipped_quarters"] = sum(found["skipped_quarters"].values())
    row["negative_price_actions"] = actions
    for name, cls in found["classes"].items():
        if cls["reason"]:
            reasons[f"negative_price_{name}"] = _reason(cls["reason"])
    for why, count in found["skipped_quarters"].items():
        reasons[f"negative_price_skipped_{why}"] = str(count)


def _charged_total(row: dict[str, Any], external: Any) -> None:
    """Daily charge-counter delta from ``external``: a number or None plus a reason."""
    ext = external if isinstance(external, Mapping) else {}
    value = _num(ext.get("battery_charged_total_kwh"))
    if value is None or value < 0:
        code = ext.get("battery_charged_total_reason")
        row["reasons"]["battery_charged_total_kwh"] = _reason(
            code or REASON_COUNTER_MISSING
        )
    else:
        row["battery_charged_total_kwh"] = round(value, _DECIMALS)


def _entry(count: int | None, eur: float | None, source: str | None) -> dict[str, Any]:
    return {"count": count, "eur": eur, "source": source or REASON_NO_SOURCE}


def _gap_totals(gaps: Any) -> tuple[int, int] | None:
    """``(early_stop gaps, other gaps)`` of a ``gap_counts`` mapping, else None."""
    if not isinstance(gaps, Mapping):
        return None
    early = other = 0
    for kind, reasons in gaps.items():
        if not isinstance(reasons, Mapping):
            continue
        total = sum(
            v
            for v in reasons.values()
            if isinstance(v, int) and not isinstance(v, bool)
        )
        if kind == _GAP_EARLY_STOP:
            early += total
        else:
            other += total
    return early, other


def _regret_entry(row: Mapping[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    cats = row.get("regret_categories")
    values = [_num(cats.get(n)) for n in names] if isinstance(cats, Mapping) else []
    known = [v for v in values if v is not None]
    if not known:
        return _entry(None, None, None)
    signals = row.get("signals")
    count = (
        sum(signals.get(f"dominant_{n}", 0) for n in names)
        if isinstance(signals, Mapping)
        else None
    )
    return _entry(count, round(math.fsum(known), _DECIMALS), "regret_attribution")


def _unnecessary_cycles(
    row: dict[str, Any], secs: Mapping[str, Any], ext: Mapping[str, Any]
) -> None:
    """Flag unnecessary cycles from the finance row's cycles (record only)."""
    reasons = row["reasons"]
    names = (
        "unnecessary_cycle_count",
        "unnecessary_cycle_kwh",
        "unnecessary_cycle_eur",
    )
    history = secs.get(SECTION_QUARTER_HISTORY)
    quarters = history.get("quarters") if isinstance(history, Mapping) else None
    cycles = ext.get("cycle_details")
    if (
        not isinstance(quarters, Mapping)
        or not isinstance(cycles, (list, tuple))
        or not cycles
    ):
        for name in names:
            reasons[name] = REASON_NO_SOURCE
        return
    prices = [
        (q.get("quarter_start"), _num(q.get("price")))
        for q in quarters.values()
        if isinstance(q, Mapping)
    ]
    result, why = flag_unnecessary_cycles(
        cycles, prices, _num(ext.get("cycle_wear_eur_per_dc_kwh"))
    )
    if result is None:
        for name in names:
            reasons[name] = _reason(why or REASON_NO_SOURCE)
        return
    row["unnecessary_cycle_count"] = result.count
    row["unnecessary_cycle_kwh"] = result.kwh
    row["unnecessary_cycle_eur"] = result.eur
    if result.reasons:
        reasons["unnecessary_cycle"] = _reason(",".join(result.reasons))
    if result.skipped:
        reasons["unnecessary_cycle_skipped"] = str(result.skipped)


def _error_register(row: dict[str, Any]) -> None:
    """The error register a-f from the row's own sources (record only)."""
    totals = _gap_totals(row.get("gap_counts"))
    reg: dict[str, Any] = {name: _entry(None, None, None) for name in ERROR_CATEGORIES}
    if totals is not None:
        reg["a"] = _entry(totals[0], None, "gap_counts")
        reg["b"] = _entry(totals[1], None, "gap_counts")
    reg["c"] = _regret_entry(row, _REGRET_C)
    unnecessary = _num(row.get("unnecessary_eur"))
    cycle_count = row.get("unnecessary_cycle_count")
    cycle_eur = _num(row.get("unnecessary_cycle_eur"))
    if unnecessary is not None:
        reg["d"] = _entry(None, unnecessary, "unnecessary_eur")
    elif isinstance(cycle_count, int) and cycle_eur is not None:
        reg["d"] = _entry(cycle_count, cycle_eur, "cycle_settlements")
    reg["e"] = _regret_entry(row, _REGRET_E)
    row["error_register"] = reg


_DRIVER_NUMBERS: Final = (
    "error_kwh",
    "actual_kwh",
    "airco_kwh",
    "ev_kwh",
    "boiler_kwh",
    "deferrable_kwh",
    "outdoor_mean_c",
)
_DRIVER_FLAGS: Final = ("holiday", "absent")


def _load_error_drivers(raw: Any) -> dict[str, Any] | None:
    """Per-day load-error drivers; an unknown part is None, named in ``reasons``."""
    if not isinstance(raw, Mapping):
        return None
    out: dict[str, Any] = {name: _num(raw.get(name)) for name in _DRIVER_NUMBERS}
    weekday = raw.get("weekday")
    out["weekday"] = (
        weekday if isinstance(weekday, int) and not isinstance(weekday, bool) else None
    )
    for name in _DRIVER_FLAGS:
        out[name] = raw.get(name) if isinstance(raw.get(name), bool) else None
    given = raw.get("reasons") if isinstance(raw.get("reasons"), Mapping) else {}
    out["reasons"] = {
        name: _reason(given.get(name) or REASON_NO_SOURCE)
        for name in (*_DRIVER_NUMBERS, "weekday", *_DRIVER_FLAGS)
        if out[name] is None
    }
    return out


_PV_PART_KEYS: Final = ("bias_pct", "wape_pct", "actual_kwh", "n")
_PV_PARTS: Final = ("morning", "midday", "afternoon")
_PV_EUR_KEYS: Final = ("sum_eur", "days_with_value", "days_without_value")


def _pv_error_day_parts(raw: Any) -> dict[str, Any] | None:
    """Per-day-part PV error (known quarter-bucket names only, rounded)."""
    if not isinstance(raw, Mapping):
        return None
    out: dict[str, Any] = {}
    for part in _PV_PARTS:
        item = raw.get(part)
        if isinstance(item, Mapping):
            vals = {k: _num(item.get(k)) for k in _PV_PART_KEYS}
            out[part] = {k: None if v is None else round(v, 4) for k, v in vals.items()}
    return out or None


def _pv_error_eur(raw: Any) -> dict[str, Any] | None:
    """EUR weight of the PV forecast error (bounded keys, rounded)."""
    if not isinstance(raw, Mapping):
        return None
    vals = {k: _num(raw.get(k)) for k in _PV_EUR_KEYS}
    if all(v is None for v in vals.values()):
        return None
    return {k: None if v is None else round(v, 4) for k, v in vals.items()}


def build_decision_row(
    day: str,
    sections: Mapping[str, Any] | None,
    finance_row: Mapping[str, Any] | None = None,
    external: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The decision row of closed ``day`` (ISO date) from stored sources.

    ``sections`` are the day's evidence sections by name; ``finance_row`` the
    sealed finance row; ``external`` carries the figures that live elsewhere
    (``minutes_below_reserve``, the four bias/WAPE percentages and ``regime``,
    each ``None`` when unknown).
    """
    row = _blank()
    row["date"] = str(day)
    secs = sections if isinstance(sections, Mapping) else {}
    try:
        ext_in = external if isinstance(external, Mapping) else {}
        _execution_fields(row, secs.get(SECTION_EXECUTION), ext_in.get("battery_spec"))
        _lowest_soc(row, secs.get(SECTION_QUARTER_HISTORY))
        _finance_fields(row, finance_row)
        _attribution(row, secs.get(SECTION_ATTRIBUTION))
        _signals(row, secs.get(SECTION_FINDINGS))
        _negative_prices(row, secs, ext_in.get("battery_spec"))
        _charged_total(row, external)
        ext = external if isinstance(external, Mapping) else {}
        gaps = ext.get("gap_counts")
        if isinstance(gaps, Mapping) and gaps:
            row["gap_counts"] = {
                str(k): {str(r): n for r, n in v.items()}
                for k, v in gaps.items()
                if isinstance(v, Mapping)
            }
        _unnecessary_cycles(row, secs, ext)
        row["load_error_drivers"] = _load_error_drivers(ext.get("load_error_drivers"))
        if row["load_error_drivers"] is None:
            row["reasons"]["load_error_drivers"] = REASON_NO_SOURCE
        for name, build in (
            ("pv_error_day_parts", _pv_error_day_parts),
            ("pv_error_eur", _pv_error_eur),
        ):
            row[name] = build(ext.get(name))
            if row[name] is None:
                row["reasons"][name] = REASON_NO_SOURCE
        _error_register(row)
        for name in _EXTERNAL_FIELDS:
            value = ext.get(name)
            value = (
                value if name == "regime" and isinstance(value, str) else _num(value)
            )
            if name == "regime" and not value:
                value = None
            if value is None:
                row["reasons"][name] = REASON_NO_SOURCE
            else:
                row[name] = value
    except (KeyError, TypeError, ValueError, AttributeError):
        return encode_row(row)
    return encode_row(row)


def normalise_holds(raw: Any) -> list[dict[str, Any]] | None:
    """The valid settled holds of ``raw`` (oldest first), capped; ``None`` if none.

    Entries that are not a settlement of the current hold schema are dropped.
    Beyond ``MAX_HOLDS_PER_DAY`` the oldest entries go first.
    """
    if not isinstance(raw, (list, tuple)):
        return None
    holds = []
    for item in raw:
        settlement = decode_settlement(item)
        if settlement is not None:
            holds.append(encode_settlement(settlement))
    return holds[-MAX_HOLDS_PER_DAY:] or None


def append_hold(raw: Any, hold: Mapping[str, Any]) -> list[dict[str, Any]]:
    """``raw`` holds plus ``hold`` at the end, capped at ``MAX_HOLDS_PER_DAY``."""
    return (
        normalise_holds([*(raw if isinstance(raw, (list, tuple)) else ()), hold]) or []
    )


def replace_hold(raw: Any, hold: Mapping[str, Any]) -> list[dict[str, Any]]:
    """``raw`` holds with the entry of ``hold``'s ``start_quarter`` replaced.

    The match keeps its position; without a match ``hold`` is appended. Never
    duplicates a ``start_quarter``; same normalisation and cap as ``append_hold``.
    """
    holds = normalise_holds(raw) or []
    new = normalise_holds([hold])
    if not new:
        return holds
    entry = new[0]
    for i, old in enumerate(holds):
        if old["start_quarter"] == entry["start_quarter"]:
            holds[i] = entry
            return holds[-MAX_HOLDS_PER_DAY:]
    return [*holds, entry][-MAX_HOLDS_PER_DAY:]


def encode_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """The row with the fixed key set only (missing keys ``None``), JSON-safe."""
    out: dict[str, Any] = {name: row.get(name) for name in FIELDS}
    out["schema"] = SCHEMA
    out["holds"] = normalise_holds(row.get("holds"))
    reasons = row.get("reasons")
    out["reasons"] = {
        str(k)[:MAX_REASON_CHARS]: _reason(v)
        for k, v in (reasons.items() if isinstance(reasons, Mapping) else ())
    }
    return out


def decode_row(raw: Any) -> dict[str, Any] | None:
    """A stored row as the fixed key set; unknown keys are dropped.

    ``None`` when ``raw`` is not a mapping.
    """
    if not isinstance(raw, Mapping):
        return None
    return encode_row(raw)
