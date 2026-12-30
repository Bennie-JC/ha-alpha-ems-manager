"""Negative-price quarters of one closed day and what the EMS did in them (pure).

Input: the ``quarter_history`` and ``execution`` quarters of the day (dicts keyed
by quarter). A quarter is *negative-import* when ``price < 0`` and
*negative-export* when ``export_price_eur_kwh < 0``; a price of exactly 0 counts
in neither. The grid kWh is read from
``grid_net_sample_mean_kwh`` on purpose (a mean of instant samples, import
positive, export negative; old rows without that key fall back to
``grid_net_kwh``), so the kWh classes are approximate and unchanged by the P1
integral in ``grid_net_kwh``.

Classes (``planned_action`` as in ``plan_execution``):

* ``charged_from_grid``: negative-import, ``charge``, measured battery kWh above
  ``MIN_CHARGE_KWH`` and grid import; kWh = ``min(measured, grid)``, EUR =
  ``-(kWh * price)`` (a gain).
* ``held``: negative-import, ``hold`` and ``battery_held is True``; kWh of grid
  import; EUR ``None`` (``not_priced``: a hold has no direct cost).
* ``exported_at_negative_price``: negative-export with ``grid_net_kwh < 0``; kWh =
  ``-grid_net_kwh``, EUR = ``kWh * export_price`` (negative: a cost).
* ``curtailment_not_possible``: the same quarters while the LP steered the
  quarter (``steering == "lp"``): the ``ems_lp`` path has no executable
  curtailment. Counted as quarters, no separate EUR.
* ``estimated_only_not_executed``: negative-import, ``price_estimated is True``,
  ``charge`` and ``execution_gap == "not_executed"``; kWh = the planned total
  of those quarters capped from the SoC path (``window_energy``, so a replan
  that re-counted energy never exceeds what the battery can move); EUR = the
  forgone gain ``-(kWh * price)`` with the planned-weighted price of those
  quarters. Without a battery or a start SoC both are ``None`` with reason
  ``cap_unknown``, never the raw sum.

A quarter with ``price_estimated`` ``None`` counts in
``unknown_estimation_quarters`` and never in the estimated-only class. A quarter
with a missing price or grid value is skipped (``skipped_quarters`` per reason).
A class without a qualifying quarter has kWh and EUR ``None`` with a reason,
never 0.
"""

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, Final

from ..assets.battery import BatterySpec
from .window_energy import QuarterEnergy, window_energy

MIN_CHARGE_KWH: Final = 0.05
CLASSES: Final = (
    "charged_from_grid",
    "held",
    "exported_at_negative_price",
    "curtailment_not_possible",
    "estimated_only_not_executed",
)
REASON_NO_QUARTERS: Final = "no_qualifying_quarters"
REASON_NOT_PRICED: Final = "not_priced"
REASON_NO_EXECUTABLE_CURTAIL: Final = "curtail_no_executable_path"
REASON_NO_DATA: Final = "no_quarter_data"
REASON_CAP_UNKNOWN: Final = "cap_unknown"
SKIP_NO_PRICE: Final = "no_price"
SKIP_NO_GRID: Final = "no_grid"
_DECIMALS: Final = 6


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value == value and abs(value) != float("inf") else None


def _cell(entry: Any, key: str) -> Any:
    cell = entry.get(key) if isinstance(entry, Mapping) else None
    return cell.get("value") if isinstance(cell, Mapping) else cell


def _blank() -> dict[str, Any]:
    return {"quarters": 0, "kwh": None, "eur": None, "reason": REASON_NO_QUARTERS}


def _add(cls: dict[str, Any], kwh: float | None, eur: float | None) -> None:
    cls["quarters"] += 1
    if kwh is not None:
        cls["kwh"] = (cls["kwh"] or 0.0) + kwh
    if eur is not None:
        cls["eur"] = (cls["eur"] or 0.0) + eur


def day_negative_prices(
    quarters_history: Mapping[Any, Any] | Iterable[Any] | None,
    quarters_execution: Mapping[Any, Any] | None = None,
    spec: BatterySpec | None = None,
) -> dict[str, Any]:
    """Negative-price counts and actions of one day; never raises on bad input."""
    hist_items: list[tuple[Any, Any]] = []
    if isinstance(quarters_history, Mapping):
        hist_items = list(quarters_history.items())
    elif quarters_history is not None:
        hist_items = list(enumerate(quarters_history))
    execution = quarters_execution if isinstance(quarters_execution, Mapping) else {}
    classes = {name: _blank() for name in CLASSES}
    out: dict[str, Any] = {
        "negative_import_quarters": None,
        "negative_export_quarters": None,
        "skipped_quarters": {},
        "unknown_estimation_quarters": 0,
        "classes": classes,
        "reason": None,
    }
    evaluated = n_import = n_export = 0
    skipped = out["skipped_quarters"]
    #: (quarter, price) of the estimated-only quarters, capped after the loop.
    estimated_only: list[tuple[QuarterEnergy, float]] = []
    for key, q in hist_items:
        if not isinstance(q, Mapping):
            continue
        price = _num(q.get("price"))
        grid = _num(
            q["grid_net_sample_mean_kwh"]
            if "grid_net_sample_mean_kwh" in q
            else q.get("grid_net_kwh")
        )
        if price is None or grid is None:
            reason = SKIP_NO_PRICE if price is None else SKIP_NO_GRID
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        evaluated += 1
        export_price = _num(q.get("export_price_eur_kwh"))
        action = q.get("planned_action")
        if export_price is not None and export_price < 0:
            n_export += 1
            if grid < 0:
                kwh = -grid
                _add(classes["exported_at_negative_price"], kwh, kwh * export_price)
                if q.get("steering") == "lp":
                    _add(classes["curtailment_not_possible"], None, None)
        if price >= 0:
            continue
        n_import += 1
        estimated = q.get("price_estimated")
        if estimated is None:
            out["unknown_estimation_quarters"] += 1
        measured = _num(q.get("measured_battery_kwh"))
        if (
            action == "charge"
            and measured is not None
            and measured > MIN_CHARGE_KWH
            and grid > 0
        ):
            kwh = min(measured, grid)
            _add(classes["charged_from_grid"], kwh, -(kwh * price) + 0.0)
        elif action == "hold" and q.get("battery_held") is True:
            _add(classes["held"], max(grid, 0.0), None)
        if estimated is True and action == "charge":
            gap = _cell(execution.get(key), "execution_gap")
            gap = execution.get(key, {}).get("execution_gap") if gap is None else gap
            planned = _num(q.get("planned_battery_kwh"))
            if gap == "not_executed" and planned is not None:
                _add(classes["estimated_only_not_executed"], None, None)
                estimated_only.append(
                    (
                        QuarterEnergy(
                            _slot(q),
                            planned,
                            None,
                            _num(q.get("soc_start_pct")),
                            _num(q.get("soc_end_pct")),
                        ),
                        price,
                    )
                )
    cap_unknown = _cap_estimated_only(
        classes["estimated_only_not_executed"], estimated_only, spec
    )
    if evaluated:
        out["negative_import_quarters"] = n_import
        out["negative_export_quarters"] = n_export
    else:
        out["reason"] = REASON_NO_DATA
    for name, cls in classes.items():
        if cls["quarters"]:
            cls["reason"] = None
            for field in ("kwh", "eur"):
                if cls[field] is not None:
                    cls[field] = round(cls[field], _DECIMALS)
        if name == "held" and cls["quarters"]:
            cls["reason"] = REASON_NOT_PRICED
        if name == "held" and not cls["quarters"]:
            cls["reason"] = REASON_NO_QUARTERS
        if name == "curtailment_not_possible":
            cls["reason"] = (
                REASON_NO_EXECUTABLE_CURTAIL
                if cls["quarters"]
                else (REASON_NO_QUARTERS)
            )
        if name == "held" or name == "curtailment_not_possible":
            cls["eur"] = None
        if cls["quarters"] and cls["eur"] is None and not cls["reason"]:
            cls["reason"] = REASON_NOT_PRICED
        if name == "estimated_only_not_executed" and cap_unknown:
            cls["reason"] = REASON_CAP_UNKNOWN
    return out


def _slot(q: Mapping[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(q.get("quarter_start")))
    except ValueError:
        return None


def _cap_estimated_only(
    cls: dict[str, Any],
    found: list[tuple[QuarterEnergy, float]],
    spec: BatterySpec | None,
) -> bool:
    """Set kWh and EUR of the estimated-only class; True when the cap is unknown."""
    if not found:
        return False
    found.sort(key=lambda f: (f[0].slot_start is None, f[0].slot_start or datetime.min))
    result = (
        window_energy([f[0] for f in found], spec)["charge"]
        if spec is not None
        else None
    )
    if result is None or result["cap_unknown"]:
        return True
    raw = result["planned_raw_kwh"]
    kwh = result["planned_capped_kwh"]
    price = (
        sum(abs(f[0].planned_kwh or 0.0) * f[1] for f in found) / raw if raw else 0.0
    )
    cls["kwh"] = kwh
    cls["eur"] = -(kwh * price) + 0.0
    return False


WINDOWS: Final = (("7d", 7), ("30d", 30))
_SUM_FIELDS: Final = (
    "negative_import_quarters",
    "negative_export_quarters",
)


def rolling_negative_prices(
    rows: Iterable[Mapping[str, Any]],
) -> dict[str, dict[str, dict[str, Any]]]:
    """Counts and euros of the stored decision rows, 7/30 days, per regime.

    The window ends on the newest row's date (``days`` older, that day included);
    a gap shortens ``days`` and is never extrapolated. A row without the figures
    (older schema, no source) counts in ``days_without_data`` and adds nothing:
    a sum is ``None`` when no row in the window had the value, never 0.
    ``eur`` per class sums only rows with a euro value.
    """
    from datetime import date as date_type

    dated: list[tuple[date_type, Mapping[str, Any]]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        try:
            dated.append((date_type.fromisoformat(str(row.get("date"))), row))
        except ValueError:
            continue
    result: dict[str, dict[str, dict[str, Any]]] = {k: {} for k, _n in WINDOWS}
    if not dated:
        return result
    end = max(d for d, _r in dated)
    seen: set[date_type] = set()
    for d, row in sorted(dated, key=lambda item: item[0], reverse=True):
        age = (end - d).days
        if d in seen or age >= WINDOWS[-1][1]:
            continue
        seen.add(d)
        regime = row.get("regime")
        regime = regime if isinstance(regime, str) and regime else "unknown"
        actions = row.get("negative_price_actions")
        actions = actions if isinstance(actions, Mapping) else None
        for key, length in WINDOWS:
            if age >= length:
                continue
            cell = result[key].setdefault(
                regime,
                {
                    "days": 0,
                    "days_without_data": 0,
                    **dict.fromkeys(_SUM_FIELDS),
                    "actions": {
                        c: {"quarters": None, "kwh": None, "eur": None} for c in CLASSES
                    },
                },
            )
            cell["days"] += 1
            if actions is None:
                cell["days_without_data"] += 1
                continue
            for name in _SUM_FIELDS:
                value = _num(row.get(name))
                if value is not None:
                    cell[name] = (cell[name] or 0) + int(value)
            for cls in CLASSES:
                part = actions.get(cls)
                if not isinstance(part, Mapping):
                    continue
                for field in ("quarters", "kwh", "eur"):
                    value = _num(part.get(field))
                    if value is not None:
                        have = cell["actions"][cls][field]
                        cell["actions"][cls][field] = (have or 0) + value
    for windows in result.values():
        for cell in windows.values():
            for part in cell["actions"].values():
                for field in ("kwh", "eur"):
                    if part[field] is not None:
                        part[field] = round(part[field], _DECIMALS)
                if part["quarters"] is not None:
                    part["quarters"] = int(part["quarters"])
    return result
