"""One-time, read-only reconstruction of past finance days from HA statistics.

Finance-layer module: it must not import the optimizer, runner, executor or
bridge and calls no service (see ``tests/test_finance_layer_isolation.py``).

Reads the hourly ``sum`` statistics of the grid import/export, PV and battery
charge/discharge energy counters and the hourly ``mean`` statistics of a price
sensor from the recorder (read only), and stores one row per local day that has
no row yet, labelled ``data_source = reconstructed``. The house load is the
residual of the five flows. Prices are hourly, so the euro figure is an
estimate. A field that cannot be derived (a statistics gap, a counter reset, a
missing or unsupported sensor) stays ``None`` with a reason, never 0. Planned
cost, missed value, wear rate, stored value and the extra EMS benefit are never
derivable and stay ``None``. A marker (``backfill`` on the finance document)
records the covered date range, so a later run only adds dates outside it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from typing import Any

from homeassistant.util import dt as dt_util

from ..const import (
    CONF_BATTERY_CHARGE_ENERGY_ENTITY,
    CONF_BATTERY_DISCHARGE_ENERGY_ENTITY,
    CONF_EV_POWER_ENTITY,
    CONF_GRID_EXPORT_ENERGY_ENTITY,
    CONF_GRID_IMPORT_ENERGY_ENTITY,
    CONF_INVERTER_GRID_EXPORT_ENERGY_ENTITY,
    CONF_INVERTER_GRID_IMPORT_ENERGY_ENTITY,
)
from ..ems.insight.day_history import (
    DATA_SOURCE_LEDGER_BACKFILL,
    DATA_SOURCE_RECONSTRUCTED,
    FinanceDay,
    decode_row,
    encode_row,
)
from ..ems.insight.finance_gaps import missing_finance_days
from ..ems.insight.meter_basis import _counter_delta
from ..ems_finance_day_store import EV_REPAIR_MARKER, REPAIR_FLOW_FIELDS, REPAIR_MARKER
from ..year_stats import _points, read_hourly_statistics
from .finance_regime import regime_of

_LOGGER = logging.getLogger(__name__)

#: Optional entry options read here only (no UI field): the cumulative PV energy
#: counter and the sensor whose hourly mean is the import price (EUR/kWh).
OPT_PV_ENERGY_ENTITY = "pv_energy_entity"
OPT_PRICE_STATISTICS_ENTITY = "price_statistics_entity"

BACKFILL_DAYS = 400
COVERAGE = "hourly_statistics"
REASON_NO_SENSOR = "no_sensor"
REASON_STATISTICS_GAP = "statistics_gap"
REASON_COUNTER_RESET = "counter_reset"
REASON_PRICE_GAP = "price_gap"
REASON_NOT_DERIVABLE = "not_derivable"
REASON_RESIDUAL = "residual_inconsistent"

_HOUR = timedelta(hours=1)
_UNIT_FACTORS = {"kwh": 1.0, "wh": 0.001}
_POWER_FACTORS = {"kw": 1.0, "w": 0.001}
#: Fields that statistics can never give; they stay None with a reason.
_NEVER = (
    "planned_net_cost_eur",
    "missed_eur",
    "wear_rate_eur_per_dc_kwh",
    "stored_value_eur",
    "stored_value_rate_eur_kwh",
    "ems_extra_eur",
    "boiler_kwh",
    "ev_kwh",
)
_FLOWS = (
    ("import_kwh", CONF_GRID_IMPORT_ENERGY_ENTITY),
    ("export_kwh", CONF_GRID_EXPORT_ENERGY_ENTITY),
    ("pv_kwh", OPT_PV_ENERGY_ENTITY),
    ("charge_dc_kwh", CONF_BATTERY_CHARGE_ENERGY_ENTITY),
    ("discharge_dc_kwh", CONF_BATTERY_DISCHARGE_ENERGY_ENTITY),
)

Hourly = dict[datetime, float | None]


def _options(coord: Any) -> dict[str, Any]:
    entry = getattr(coord, "entry", None)
    return {**(entry.data or {}), **(entry.options or {})} if entry else {}


def _factor(hass: Any, entity: str) -> float | None:
    state = hass.states.get(entity)
    unit = (getattr(state, "attributes", None) or {}).get("unit_of_measurement")
    return _UNIT_FACTORS.get(str(unit).strip().lower()) if unit else None


def hourly_deltas(rows: Any, factor: float) -> tuple[Hourly, set[datetime]]:
    """kWh per hour from consecutive hourly sums, and the hours of a reset.

    A drop of the counter gives ``None`` for that hour (never 0). A missing
    predecessor gives no entry at all, which the day check reads as a gap.
    """
    out: Hourly = {}
    resets: set[datetime] = set()
    previous: tuple[datetime, float] | None = None
    for start, total in sorted(_points(rows)):
        if previous is not None and start - previous[0] == _HOUR:
            delta = (total - previous[1]) * factor
            if delta < 0 or not math.isfinite(delta):
                out[start] = None
                resets.add(start)
            else:
                out[start] = delta
        previous = (start, total)
    return out, resets


def _hour_means(rows: Any) -> dict[datetime, float]:
    means: dict[datetime, float] = {}
    for row in rows or ():
        start, mean = row.get("start"), row.get("mean")
        if start is None or mean is None:
            continue
        if not isinstance(start, datetime):
            start = datetime.fromtimestamp(float(start), UTC)
        if math.isfinite(float(mean)):
            means[start.astimezone(UTC)] = float(mean)
    return means


def _day_hours(day: date) -> list[datetime]:
    start = dt_util.as_utc(dt_util.start_of_local_day(day))
    end = dt_util.as_utc(dt_util.start_of_local_day(day + timedelta(days=1)))
    hours, cursor = [], start
    while cursor < end:
        hours.append(cursor)
        cursor += _HOUR
    return hours


def _sum_day(
    series: Hourly | None, resets: set[datetime], hours: list[datetime]
) -> tuple[float | None, str]:
    """The day sum of one counter, or None with the reason."""
    if series is None:
        return None, REASON_NO_SENSOR
    if any(h in resets for h in hours):
        return None, REASON_COUNTER_RESET
    values = [series.get(h) for h in hours]
    if any(v is None for v in values):
        return None, REASON_STATISTICS_GAP
    return float(sum(values)), ""  # type: ignore[arg-type]


def build_reconstructed_row(
    day: date,
    series: dict[str, Hourly | None],
    resets: dict[str, set[datetime]],
    prices: dict[datetime, float] | None,
) -> dict[str, Any] | None:
    """Encode the reconstructed row of ``day``; None when no flow is known."""
    hours = _day_hours(day)
    values: dict[str, float | None] = {}
    reasons: dict[str, str] = {}
    for name, _key in _FLOWS:
        value, reason = _sum_day(series.get(name), resets.get(name, set()), hours)
        values[name] = value
        if reason:
            reasons[name] = reason
    if all(v is None for v in values.values()):
        return None
    # House load: residual of the five flows, hour by hour (also priced hourly).
    load_kwh: float | None = None
    cost: float | None = None
    if all(values[n] is not None for n, _k in _FLOWS):
        hourly = []
        for h in hours:
            parts = [(series[n] or {}).get(h) for n, _k in _FLOWS]
            imp, exp, pv, chg, dis = parts
            hourly.append(imp + pv + dis - exp - chg)  # type: ignore[operator]
        if any(x < -1e-9 for x in hourly):
            reasons["load_kwh"] = REASON_RESIDUAL
        else:
            load_kwh = float(sum(max(0.0, x) for x in hourly))
            if prices is None:
                reasons["cost_no_solar_no_battery_eur"] = REASON_NO_SENSOR
            elif any(h not in prices for h in hours):
                reasons["cost_no_solar_no_battery_eur"] = REASON_PRICE_GAP
            else:
                cost = sum(
                    max(0.0, x) * prices[h] for x, h in zip(hourly, hours, strict=True)
                )
    else:
        reasons["load_kwh"] = REASON_STATISTICS_GAP
        reasons["cost_no_solar_no_battery_eur"] = REASON_STATISTICS_GAP
    fields: dict[str, Any] = {
        **values,
        "load_kwh": load_kwh,
        "cost_no_solar_no_battery_eur": cost,
        "regime": regime_of(day),
        "data_source": DATA_SOURCE_RECONSTRUCTED,
        "coverage": COVERAGE,
    }
    for name in _NEVER:
        reasons[name] = REASON_NOT_DERIVABLE
    row = FinanceDay(date=day.isoformat(), reasons=reasons)
    for name, value in fields.items():
        setattr(row, name, value)
    return encode_row(row)


def _interior_gap_days(
    store: Any, today: date, backfill_days: int, tried: dict[str, str]
) -> list[date]:
    """Gap days between the first and last stored row, inside the window.

    A day already tried (and not built) on this local day is left out.
    """
    oldest = today - timedelta(days=backfill_days)
    out = []
    for iso in missing_finance_days([{"date": d} for d in store.days()]):
        day = date.fromisoformat(iso)
        if oldest <= day < today and tried.get(iso) != today.isoformat():
            out.append(day)
    return out


def candidate_days(
    store: Any,
    today: date,
    backfill_days: int = BACKFILL_DAYS,
    tried: dict[str, str] | None = None,
) -> list[date]:
    """Days without a row to rebuild, oldest first.

    Dates before the first stored row and outside the marker; with a marker the
    window starts at its first date, never earlier. Interior gap days (between
    the first and last stored row, within ``backfill_days`` of today) follow,
    unless ``tried`` says they were already tried on this local day.
    """
    existing = store.days()
    end = min(date.fromisoformat(existing[0]), today) if existing else today
    marker = store.backfill
    covered = (
        (date.fromisoformat(marker["first"]), date.fromisoformat(marker["last"]))
        if marker
        else None
    )
    out = []
    for offset in range(backfill_days, 0, -1):
        day = end - timedelta(days=offset)
        # A finished run is anchored: its window never slides further back.
        if covered and day < covered[0]:
            continue
        if day.isoformat() in existing:
            continue
        if covered and covered[0] <= day <= covered[1]:
            continue
        out.append(day)
    if existing:
        out.extend(_interior_gap_days(store, today, backfill_days, tried or {}))
    return out


def _power_factor(hass: Any, entity: str) -> float | None:
    state = hass.states.get(entity)
    unit = (getattr(state, "attributes", None) or {}).get("unit_of_measurement")
    return _POWER_FACTORS.get(str(unit).strip().lower()) if unit else None


async def async_repair_finance_ev(coord: Any, now: datetime | None = None) -> int:
    """Fill a ``None`` ``ev_kwh`` of stored rows from the EV power statistics.

    The day total is the sum of the hourly mean kW (times 1 h) over every hour
    of the local day, so a session over midnight counts only its own hours in
    each day. Needs ``ev_power_entity`` with unit kW or W; a day with a missing
    hour stays ``None`` with reason ``statistics_gap``. Never overwrites a
    value, touches no other field and not the EV session store; a repaired row
    carries ``EV_REPAIR_MARKER``. Never raises (except cancellation). Returns
    the number of rows changed.
    """
    try:
        store = getattr(coord, "finance_day_store", None)
        hass = getattr(coord, "hass", None)
        if store is None or hass is None or store.read_only:
            return 0
        if "recorder" not in hass.config.components:
            return 0
        entity = _options(coord).get(CONF_EV_POWER_ENTITY)
        if not entity:
            return 0
        factor = _power_factor(hass, entity)
        if factor is None:
            return 0
        today = dt_util.as_local(now or datetime.now(UTC)).date()
        oldest = (today - timedelta(days=BACKFILL_DAYS)).isoformat()
        days = []
        for iso in store.days():
            if iso < oldest or iso >= today.isoformat():
                continue
            row = store.get_row(iso) or {}
            reasons = row.get("reasons")
            if row.get("ev_kwh") is None and not (
                isinstance(reasons, dict) and EV_REPAIR_MARKER in reasons
            ):
                days.append(date.fromisoformat(iso))
        if not days:
            return 0
        from homeassistant.components.recorder import get_instance

        start = dt_util.as_utc(dt_util.start_of_local_day(days[0]))
        stop = dt_util.as_utc(dt_util.start_of_local_day(days[-1] + timedelta(days=1)))
        rows = await get_instance(hass).async_add_executor_job(
            read_hourly_statistics, hass, {entity}, start, stop, {"mean"}
        )
        means = _hour_means((rows or {}).get(entity))
        changed, months = 0, set()
        for day in days:
            hours = _day_hours(day)
            if all(h in means for h in hours):
                value, reason = sum(means[h] for h in hours) * factor, None
                value = max(value, 0.0)
            else:
                value, reason = None, REASON_STATISTICS_GAP
            if store.repair_ev_kwh(day.isoformat(), value, reason):
                changed += 1
                months.add(day.isoformat()[:7])
        for month in sorted(months):
            store.rebuild_periods(month)
        return changed
    except asyncio.CancelledError:
        raise
    except Exception as err:
        _LOGGER.warning(
            "EMS finance EV repair skipped (%s: %s)", type(err).__name__, err
        )
        return 0


async def async_backfill_finance_days(coord: Any, now: datetime | None = None) -> int:
    """Write reconstructed rows once, then repair stored rows' missing kWh.

    Never raises (except cancellation). Returns the number of rows written.
    """
    written = await _backfill_missing_rows(coord, now)
    written += backfill_ledger_rows(coord)
    await async_repair_finance_flows(coord, now)
    await async_repair_finance_ev(coord, now)
    return written


def _ledger_row(coord: Any, sealed: Any, iso: str) -> FinanceDay:
    """Build the ``ledger_backfill`` row of one ledger day (ledger values only)."""
    wear = getattr(sealed, "wear_eur", None)
    return FinanceDay(
        date=iso,
        version=getattr(coord, "integration_version", None),
        wear_eur=None if wear is None else -wear,
        wear_rate_eur_per_dc_kwh=getattr(sealed, "wear_rate_eur_per_dc_kwh", None),
        cash_saving_eur=sealed.import_saving_eur + sealed.export_gain_eur,
        stored_value_eur=sealed.soc_adjust_eur,
        net_result_eur=sealed.total_eur,
        soc_start_kwh=getattr(sealed, "soc_start_kwh", None),
        soc_end_kwh=getattr(sealed, "soc_end_kwh", None),
        stored_value_rate_eur_kwh=getattr(sealed, "stored_value_rate_eur_kwh", None),
        regime=regime_of(date.fromisoformat(iso)),
        data_source=DATA_SOURCE_LEDGER_BACKFILL,
        reasons={"row": "ledger_backfill"},
    )


def backfill_ledger_rows(coord: Any, ledger_days: Any = None) -> int:
    """Write a row for each finished ledger day that has no sealed row.

    The measured net-return ledger and the sealed finance rows must cover the
    same days. A missing row is built from the ledger values only, labelled
    ``data_source = ledger_backfill`` (never a measured day); fields the ledger
    does not hold stay ``None``. Idempotent, record only, never raises. Returns
    the number of rows written.
    """
    try:
        store = getattr(coord, "finance_day_store", None)
        if store is None or store.read_only:
            return 0
        if ledger_days is None:
            ledger_days = tuple(coord.ems_shadow.net_return.sealed_days())
        written, months = 0, set()
        for sealed in ledger_days:
            iso = getattr(sealed, "date", None)
            if not isinstance(iso, str):
                continue
            try:
                if store.get_row(iso) is not None:
                    continue
                if store.put_row(iso, encode_row(_ledger_row(coord, sealed, iso))):
                    written += 1
                    months.add(iso[:7])
            except Exception as err:
                # One malformed ledger day must not stop the days after it.
                _LOGGER.warning(
                    "EMS ledger backfill skipped %s (%s: %s)",
                    iso,
                    type(err).__name__,
                    err,
                )
        for month in sorted(months):
            store.rebuild_periods(month)
        return written
    except Exception as err:
        _LOGGER.warning("EMS ledger backfill skipped (%s: %s)", type(err).__name__, err)
        return 0


def _tried_registry(store: Any) -> dict[str, str]:
    """In-memory ``{gap day: local day of the last failed try}`` on the store."""
    registry = getattr(store, "_interior_gap_tried", None)
    if not isinstance(registry, dict):
        registry = {}
        with contextlib.suppress(AttributeError):
            store._interior_gap_tried = registry
    return registry


async def _backfill_missing_rows(coord: Any, now: datetime | None = None) -> int:
    """Write reconstructed rows for days without a row; never raises."""
    try:
        store = getattr(coord, "finance_day_store", None)
        hass = getattr(coord, "hass", None)
        if store is None or hass is None or store.read_only:
            return 0
        if "recorder" not in hass.config.components:
            return 0  # no recorder: nothing read, no marker
        options = _options(coord)
        entities = {name: options.get(key) for name, key in _FLOWS}
        entities = {n: e for n, e in entities.items() if e}
        if not entities:
            return 0
        end = now or datetime.now(UTC)
        today = dt_util.as_local(end).date()
        tried = _tried_registry(store)
        stored = store.days()
        days = candidate_days(store, today, tried=tried)
        if not days:
            return 0
        from homeassistant.components.recorder import get_instance

        start = dt_util.as_utc(dt_util.start_of_local_day(days[0])) - _HOUR
        stop = dt_util.as_utc(dt_util.start_of_local_day(days[-1] + timedelta(days=1)))
        factors = {n: _factor(hass, e) for n, e in entities.items()}
        usable = {n: e for n, e in entities.items() if factors[n] is not None}
        price_entity = options.get(OPT_PRICE_STATISTICS_ENTITY)
        recorder = get_instance(hass)
        rows = await recorder.async_add_executor_job(
            read_hourly_statistics, hass, set(usable.values()), start, stop, {"sum"}
        )
        price_rows = None
        if price_entity:
            price_rows = await recorder.async_add_executor_job(
                read_hourly_statistics, hass, {price_entity}, start, stop, {"mean"}
            )
        series: dict[str, Hourly | None] = dict.fromkeys((n for n, _k in _FLOWS))
        resets: dict[str, set[datetime]] = {}
        for name, entity in usable.items():
            series[name], resets[name] = hourly_deltas(
                (rows or {}).get(entity),
                factors[name],  # type: ignore[arg-type]
            )
        prices = (
            _hour_means((price_rows or {}).get(price_entity)) if price_entity else None
        )
        written, months = 0, set()
        first_stored = stored[0] if stored else None
        for day in days:
            iso = day.isoformat()
            if store.get_row(iso) is not None:
                continue
            row = build_reconstructed_row(day, series, resets, prices)
            if row is not None and store.put_row(iso, row):
                written += 1
                months.add(iso[:7])
            elif first_stored is not None and iso > first_stored:
                # An interior gap that could not be built stays missing (no
                # guess) and is not tried again on this local day.
                tried[iso] = today.isoformat()
        for month in sorted(months):
            store.rebuild_periods(month)
        # The marker covers only the window before the first stored row.
        window = [
            d for d in days if first_stored is None or d.isoformat() < first_stored
        ]
        if not window:
            return written
        marker = store.backfill
        first = (
            min(window[0].isoformat(), marker["first"])
            if marker
            else window[0].isoformat()
        )
        last = (
            max(window[-1].isoformat(), marker["last"])
            if marker
            else window[-1].isoformat()
        )
        store.set_backfill(str(first), str(last))
        return written
    except asyncio.CancelledError:
        raise
    except Exception as err:
        _LOGGER.warning(
            "EMS finance backfill skipped (%s: %s)", type(err).__name__, err
        )
        return 0


_COUNTERS = (
    ("p1_import", CONF_GRID_IMPORT_ENERGY_ENTITY),
    ("p1_export", CONF_GRID_EXPORT_ENERGY_ENTITY),
    ("inv_import", CONF_INVERTER_GRID_IMPORT_ENERGY_ENTITY),
    ("inv_export", CONF_INVERTER_GRID_EXPORT_ENERGY_ENTITY),
)


def _counter_pair(
    rows: Any, factor: float, first: datetime, last: datetime
) -> tuple[tuple[float, float] | None, str]:
    """``(start, end)`` kWh from the boundary hours, or None with the reason."""
    points = dict(_points(rows))
    start, end = points.get(first), points.get(last)
    if start is None or end is None:
        return None, REASON_STATISTICS_GAP
    values = [v for _t, v in sorted(points.items())]
    if any(b < a for a, b in pairwise(values)):
        return None, REASON_COUNTER_RESET
    pair = (start * factor, end * factor)
    if not all(math.isfinite(v) for v in pair):
        return None, REASON_STATISTICS_GAP
    return pair, ""


async def day_counter_pairs(hass: Any, coord: Any, day: date) -> dict[str, Any]:
    """Start and end cumulative kWh of the four grid counters for one local day.

    Read only. The start is the hourly ``sum`` of the hour before local
    midnight, the end that of the last hour of the day. A counter that is not
    configured, has no usable unit, lacks a boundary hour or decreases within
    the window gives ``None`` for its key and a reason under ``reasons``; the
    other counters are unaffected. Never raises (except cancellation).
    """
    options = _options(coord)
    hours = _day_hours(day)
    first, last = hours[0] - _HOUR, hours[-1]
    result: dict[str, Any] = dict.fromkeys((n for n, _k in _COUNTERS))
    reasons: dict[str, str] = {}
    entities: dict[str, str] = {}
    factors: dict[str, float] = {}
    for name, key in _COUNTERS:
        entity = options.get(key)
        if not entity:
            reasons[name] = REASON_NO_SENSOR
            continue
        factor = _factor(hass, entity)
        if factor is None:
            reasons[name] = REASON_STATISTICS_GAP
            continue
        entities[name], factors[name] = entity, factor
    rows: Any = {}
    if entities:
        try:
            if "recorder" not in hass.config.components:
                raise LookupError("no recorder")
            from homeassistant.components.recorder import get_instance

            rows = await get_instance(hass).async_add_executor_job(
                read_hourly_statistics,
                hass,
                set(entities.values()),
                first,
                last + _HOUR,
                {"sum"},
            )
        except asyncio.CancelledError:
            raise
        except Exception as err:
            _LOGGER.debug("EMS day counter pairs unavailable (%s)", err)
            rows = {}
    for name, entity in entities.items():
        pair, reason = _counter_pair(
            (rows or {}).get(entity), factors[name], first, last
        )
        result[name] = pair
        if reason:
            reasons[name] = reason
    result["reasons"] = reasons
    return result


REASON_COUNTER_READ_FAILED = "counter_read_failed"
REASON_NO_COUNTER = "no_counter"
#: Reason of a repaired row whose flow stays ``None`` and statistics name no cause.
REASON_CAUSE_UNKNOWN = "cause_unknown"
_GENERIC_REASONS = ("no_input", "missing")


def p1_day_deltas(
    pairs: dict[str, Any] | None,
) -> tuple[dict[str, float | None], dict[str, str]]:
    """``(values, reasons)`` of the P1 import/export deltas of a ``day_counter_pairs``.

    Keys are the row columns ``p1_import_delta_kwh`` and ``p1_export_delta_kwh``.
    A counter without a usable pair gives None and a reason (the pair's own
    reason, ``no_counter`` or, when the whole read failed (``pairs`` None),
    ``counter_read_failed``), never 0. Pure; never raises.
    """
    values: dict[str, float | None] = {}
    reasons: dict[str, str] = {}
    for counter, column in (
        ("p1_import", "p1_import_delta_kwh"),
        ("p1_export", "p1_export_delta_kwh"),
    ):
        if not isinstance(pairs, dict):
            values[column], reasons[column] = None, REASON_COUNTER_READ_FAILED
            continue
        delta = _counter_delta(pairs.get(counter))
        values[column] = delta
        if delta is None:
            reasons[column] = str(
                (pairs.get("reasons") or {}).get(counter) or REASON_NO_COUNTER
            )
    return values, reasons


def repair_candidate_days(
    store: Any, today: date, backfill_days: int = BACKFILL_DAYS
) -> list[date]:
    """Stored days in the window with a ``None`` repairable flow, not yet repaired."""
    oldest = (today - timedelta(days=backfill_days)).isoformat()
    out = []
    for iso in store.days():
        if iso < oldest or iso >= today.isoformat():
            continue
        row = store.get_row(iso) or {}
        reasons = row.get("reasons")
        if isinstance(reasons, dict) and REPAIR_MARKER in reasons:
            # Repaired earlier: only a flow that is still None without a
            # specific reason is picked up again, to name why (reason-only).
            if any(
                row.get(n) is None and reasons.get(n) in (None, *_GENERIC_REASONS)
                for n in REPAIR_FLOW_FIELDS
            ):
                out.append(date.fromisoformat(iso))
            continue
        if any(row.get(n) is None for n in REPAIR_FLOW_FIELDS):
            out.append(date.fromisoformat(iso))
    return out


async def async_repair_finance_flows(coord: Any, now: datetime | None = None) -> int:
    """Fill ``None`` kWh flows of stored rows from hourly statistics.

    Never overwrites a value, never touches money fields, ``ev_kwh`` or
    ``boiler_kwh`` (``ev_kwh`` has its own repair, ``async_repair_finance_ev``);
    a day with an incomplete hour stays ``None`` with its reason.
    Each repaired row is marked, so a second run changes nothing. Never raises
    (except cancellation). Returns the number of rows changed.
    """
    try:
        store = getattr(coord, "finance_day_store", None)
        hass = getattr(coord, "hass", None)
        if store is None or hass is None or store.read_only:
            return 0
        if "recorder" not in hass.config.components:
            return 0
        options = _options(coord)
        entities = {n: options.get(k) for n, k in _FLOWS}
        entities = {n: e for n, e in entities.items() if e}
        if not entities:
            return 0
        today = dt_util.as_local(now or datetime.now(UTC)).date()
        days = repair_candidate_days(store, today)
        if not days:
            return 0
        from homeassistant.components.recorder import get_instance

        start = dt_util.as_utc(dt_util.start_of_local_day(days[0])) - _HOUR
        stop = dt_util.as_utc(dt_util.start_of_local_day(days[-1] + timedelta(days=1)))
        factors = {n: _factor(hass, e) for n, e in entities.items()}
        usable = {n: e for n, e in entities.items() if factors[n] is not None}
        if not usable:
            return 0
        rows = await get_instance(hass).async_add_executor_job(
            read_hourly_statistics, hass, set(usable.values()), start, stop, {"sum"}
        )
        series: dict[str, Hourly | None] = dict.fromkeys((n for n, _k in _FLOWS))
        resets: dict[str, set[datetime]] = {}
        for name, entity in usable.items():
            series[name], resets[name] = hourly_deltas(
                (rows or {}).get(entity),
                factors[name],  # type: ignore[arg-type]
            )
        changed, months = 0, set()
        for day in days:
            marked = REPAIR_MARKER in (store.get_row(day.isoformat()) or {}).get(
                "reasons", {}
            )
            built = build_reconstructed_row(day, series, resets, None)
            fresh = decode_row(built) if built is not None else None
            if marked:
                # Already repaired: record why a flow is still None, never a value.
                named = {
                    n: (fresh.reasons.get(n) if fresh else None) or REASON_CAUSE_UNKNOWN
                    for n in REPAIR_FLOW_FIELDS
                }
                if store.annotate_flow_reasons(day.isoformat(), named):
                    changed += 1
                    months.add(day.isoformat()[:7])
                continue
            if fresh is None:
                continue  # nothing known for this day: no marker, retry later
            values = {n: getattr(fresh, n) for n in REPAIR_FLOW_FIELDS}
            if store.repair_flow_fields(day.isoformat(), values, fresh.reasons):
                changed += 1
                months.add(day.isoformat()[:7])
        for month in sorted(months):
            store.rebuild_periods(month)
        return changed
    except asyncio.CancelledError:
        raise
    except Exception as err:
        _LOGGER.warning(
            "EMS finance flow repair skipped (%s: %s)", type(err).__name__, err
        )
        return 0
