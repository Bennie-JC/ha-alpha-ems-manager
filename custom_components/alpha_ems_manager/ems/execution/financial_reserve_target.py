"""Financial reserve target: how much to keep in reserve while the plan holds.

Pure: no Home Assistant import, no I/O, no clock (``now`` is passed in). While
the plan holds (the battery idles, discharging is not worth it yet), the
inverter's backup reserve is raised to the level the battery has now, so the
native mode cannot drain it before the expensive hours. The central reserve
layer (``backup_reserve.py``) applies hysteresis, a minimum hold and the budget.

The hold decision is the one of the former floor hold: a step whose commanded
battery power satisfies ``abs(kW) <= HOLD_EPSILON_KW`` is a hold. This module
imports nothing from the floor-hold modules, which are going away.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

# A step whose commanded battery power satisfies abs(kW) <= this is a hold.
HOLD_EPSILON_KW = 0.01
# Row length when the last row has no successor to measure it by.
_DEFAULT_ROW_S = 15 * 60.0
# Actions of a row that discharges for value (to the house at a high price or
# to the grid): the raise ends where such a row starts.
_VALUE_DISCHARGE_ACTIONS = frozenset({"discharge", "export", "self_consume"})


def _instant(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return value if value.tzinfo is not None else None


def _number(raw: Any) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    return float(raw) if math.isfinite(raw) else None


def _is_hold(row: dict[str, Any]) -> bool:
    power = _number(row.get("battery_kw"))
    return (
        row.get("action") == "hold"
        and power is not None
        and (abs(power) <= HOLD_EPSILON_KW)
    )


def _is_value_discharge(row: dict[str, Any]) -> bool:
    power = _number(row.get("battery_kw"))
    return (
        row.get("action") in _VALUE_DISCHARGE_ACTIONS
        and power is not None
        and power < -HOLD_EPSILON_KW
    )


def financial_reserve_target(
    rows: Sequence[dict[str, Any]],
    soc: float | None,
    emergency: float | None,
    now: datetime,
    max_raise_s: float,
) -> tuple[int, datetime] | None:
    """Return ``(target_percent, until)`` or ``None`` (nothing to raise).

    ``rows`` are the plan rows of ``lp_series_rows`` (``start`` ISO UTC,
    ``action``, ``battery_kw``). The row covering ``now`` must be a hold; the
    target is then the current SoC rounded down, so it is never above the
    actual SoC, and only when it exceeds ``emergency`` (the effective emergency
    reserve, raised or not; ``None`` when off), so it is never below it either.
    ``until`` is the start of the next value-discharge row, or the end of the
    plan when none follows, bounded by ``now + max_raise_s``. A past or
    unusable end gives ``None``: a raise always has an end.
    """
    if now.tzinfo is None or max_raise_s <= 0:
        return None
    soc_value = _number(soc)
    if soc_value is None:
        return None
    floor = _number(emergency)
    starts = [_instant(row.get("start")) for row in rows]
    current: int | None = None
    for k, start in enumerate(starts):
        if start is None:
            continue
        nxt = next((s for s in starts[k + 1 :] if s is not None), None)
        end = nxt if nxt is not None else start + timedelta(seconds=_DEFAULT_ROW_S)
        if start <= now < end:
            current = k
            break
    if current is None or not _is_hold(rows[current]):
        return None
    target = math.floor(soc_value)
    if floor is not None and target <= floor:
        return None  # the emergency level already holds at least this much
    target = min(100, target)
    until: datetime | None = None
    last_start: datetime | None = None
    for k in range(current + 1, len(rows)):
        start = starts[k]
        if start is None:
            continue
        last_start = start
        if _is_value_discharge(rows[k]):
            until = start
            break
    if until is None:
        if last_start is None:
            until = starts[current] + timedelta(seconds=_DEFAULT_ROW_S)  # type: ignore[operator]
        else:
            until = last_start + timedelta(seconds=_DEFAULT_ROW_S)
    until = min(until, now + timedelta(seconds=max_raise_s))
    if until <= now:
        return None
    return target, until


def next_hold_window(
    rows: Sequence[dict[str, Any]], now: datetime, max_raise_s: float
) -> tuple[datetime, datetime] | None:
    """Return ``(start, until)`` of the first hold row starting after ``now``.

    ``until`` is computed like in ``financial_reserve_target``: the start of the
    next value-discharge row after that hold row, else the end of the plan,
    bounded by ``now + max_raise_s``. ``None`` when no hold row follows, a
    value-discharge row comes before it, a hold row starts at or beyond that
    bound, or no row has a usable start.
    """
    if now.tzinfo is None or max_raise_s <= 0:
        return None
    starts = [_instant(row.get("start")) for row in rows]
    bound = now + timedelta(seconds=max_raise_s)
    for k, start in enumerate(starts):
        if start is None or start <= now:
            continue
        if _is_value_discharge(rows[k]):
            return None  # a planned discharge comes first: the raise must end
        if not _is_hold(rows[k]):
            continue
        if start >= bound:
            return None
        until: datetime | None = None
        last_start = start
        for j in range(k + 1, len(rows)):
            later = starts[j]
            if later is None:
                continue
            last_start = later
            if _is_value_discharge(rows[j]):
                until = later
                break
        if until is None:
            until = last_start + timedelta(seconds=_DEFAULT_ROW_S)
        return start, min(until, bound)
    return None


def next_value_discharge(
    rows: Sequence[dict[str, Any]], now: datetime
) -> datetime | None:
    """Start of the first value-discharge row after ``now``, else ``None``."""
    if now.tzinfo is None:
        return None
    for row in rows:
        if not isinstance(row, dict):
            continue
        start = _instant(row.get("start"))
        if start is not None and start > now and _is_value_discharge(row):
            return start
    return None


def charge_before_discharge(rows: Sequence[dict[str, Any]], now: datetime) -> bool:
    """Whether a charge row starts after ``now`` and before the next value discharge.

    Without a later value discharge any later charge row counts.
    """
    if now.tzinfo is None:
        return False
    discharge = next_value_discharge(rows, now)
    for row in rows:
        if not isinstance(row, dict):
            continue
        start = _instant(row.get("start"))
        power = _number(row.get("battery_kw"))
        if start is None or power is None or power <= HOLD_EPSILON_KW:
            continue
        if start > now and (discharge is None or start < discharge):
            return True
    return False


def hold_window_seconds(rows: Sequence[dict[str, Any]], now: datetime) -> float:
    """Length (s) of the consecutive hold rows from the row covering ``now``.

    0.0 when no row covers ``now`` or that row is not a hold. The window ends at
    the first non-hold row, or at the end of the plan (last row length is the
    default row length).
    """
    if now.tzinfo is None:
        return 0.0
    starts = [_instant(row.get("start")) for row in rows]
    current: int | None = None
    for k, start in enumerate(starts):
        if start is None:
            continue
        nxt = next((s for s in starts[k + 1 :] if s is not None), None)
        end = nxt if nxt is not None else start + timedelta(seconds=_DEFAULT_ROW_S)
        if start <= now < end:
            current = k
            break
    if current is None or not _is_hold(rows[current]):
        return 0.0
    begin = starts[current]
    window_end: datetime | None = None
    last_start = begin
    for k in range(current + 1, len(rows)):
        start = starts[k]
        if start is None:
            continue
        if not _is_hold(rows[k]):
            window_end = start
            break
        last_start = start
    if window_end is None:
        window_end = last_start + timedelta(seconds=_DEFAULT_ROW_S)  # type: ignore[operator]
    return (window_end - begin).total_seconds()  # type: ignore[operator]


def day_hold_planned(
    rows: Sequence[dict[str, Any]],
    now: datetime,
    horizon_s: float,
    min_quarters: int,
) -> bool:
    """Whether a run of at least ``min_quarters`` hold rows lies in the horizon.

    Counts hold rows that cover ``now`` or start after it and before
    ``now + horizon_s``; a run is consecutive hold rows. Pure.
    """
    if now.tzinfo is None or min_quarters <= 0:
        return False
    end = now + timedelta(seconds=horizon_s)
    run = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        start = _instant(row.get("start"))
        if start is None:
            continue
        if start + timedelta(seconds=_DEFAULT_ROW_S) <= now or start >= end:
            continue
        if _is_hold(row):
            run += 1
            if run >= min_quarters:
                return True
        else:
            run = 0
    return False


def charge_row_now(
    rows: Sequence[dict[str, Any]], now: datetime
) -> tuple[float, datetime, float] | None:
    """Return ``(battery_kw, start, duration_s)`` of a charge row covering ``now``.

    ``None`` when no row covers ``now`` or that row does not charge
    (``battery_kw > HOLD_EPSILON_KW``). The duration is measured to the next row.
    """
    if now.tzinfo is None:
        return None
    starts = [_instant(row.get("start")) for row in rows]
    for k, start in enumerate(starts):
        if start is None:
            continue
        nxt = next((s for s in starts[k + 1 :] if s is not None), None)
        end = nxt if nxt is not None else start + timedelta(seconds=_DEFAULT_ROW_S)
        if start <= now < end:
            power = _number(rows[k].get("battery_kw"))
            if power is None or power <= HOLD_EPSILON_KW:
                return None
            return power, start, (end - start).total_seconds()
    return None


def charge_ahead(
    rows: Sequence[dict[str, Any]], now: datetime, horizon_s: float
) -> bool:
    """Whether a charge row starts in ``(now, now + horizon_s]``.

    A charge row has ``battery_kw > HOLD_EPSILON_KW``. A row exactly at the
    horizon end counts, one just beyond it or already started does not.
    """
    if now.tzinfo is None or horizon_s <= 0:
        return False
    end = now + timedelta(seconds=horizon_s)
    for row in rows:
        if not isinstance(row, dict):
            continue
        start = _instant(row.get("start"))
        power = _number(row.get("battery_kw"))
        if start is None or power is None or power <= HOLD_EPSILON_KW:
            continue
        if now < start <= end:
            return True
    return False


def _grid_fed_charge(row: dict[str, Any], power: float) -> bool:
    """Whether a charge row (``power`` = battery_kw > epsilon) is grid-fed.

    ``grid_kw = min(battery_kw, import_kw - max(0, house_load_kw - pv_kw))``.
    A missing or non-finite field counts as grid-fed (the old rule).
    """
    imported = _number(row.get("import_kw"))
    load = _number(row.get("house_load_kw"))
    pv = _number(row.get("pv_kw"))
    if imported is None or load is None or pv is None:
        return True
    return min(power, imported - max(0.0, load - pv)) > HOLD_EPSILON_KW


def grid_charge_ahead(
    rows: Sequence[dict[str, Any]], now: datetime, horizon_s: float
) -> bool:
    """Like :func:`charge_ahead`, but only a grid-fed charge row counts.

    Same window rule as ``charge_ahead``. A PV-fed charge row does not count;
    a row with an unknown import, house load or PV value counts as a charge.
    """
    if now.tzinfo is None or horizon_s <= 0:
        return False
    end = now + timedelta(seconds=horizon_s)
    for row in rows:
        if not isinstance(row, dict):
            continue
        start = _instant(row.get("start"))
        power = _number(row.get("battery_kw"))
        if start is None or power is None or power <= HOLD_EPSILON_KW:
            continue
        if now < start <= end and _grid_fed_charge(row, power):
            return True
    return False


def hold_window_protects_charge(rows: Sequence[dict[str, Any]], now: datetime) -> bool:
    """Whether the hold window covering ``now`` ends at a charge row.

    True when the row covering ``now`` is a hold and the first non-hold row
    after the window is a charge row (``battery_kw > HOLD_EPSILON_KW``).
    """
    if now.tzinfo is None:
        return False
    if not all(isinstance(row, dict) for row in rows):
        return False
    starts = [_instant(row.get("start")) for row in rows]
    current: int | None = None
    for k, start in enumerate(starts):
        if start is None:
            continue
        nxt = next((s for s in starts[k + 1 :] if s is not None), None)
        end = nxt if nxt is not None else start + timedelta(seconds=_DEFAULT_ROW_S)
        if start <= now < end:
            current = k
            break
    if current is None or not _is_hold(rows[current]):
        return False
    for k in range(current + 1, len(rows)):
        if starts[k] is None:
            continue
        if _is_hold(rows[k]):
            continue
        power = _number(rows[k].get("battery_kw"))
        return power is not None and power > HOLD_EPSILON_KW
    return False


def planned_charge_target(
    rows: Sequence[dict[str, Any]],
    now: datetime,
    battery_capacity_kwh: float | None = None,
) -> int | None:
    """Highest planned SoC (floored %) of a charge row that protects a raise.

    Looks at charge rows that cover ``now`` or start after it and before the
    next value discharge; their ``soc_pct`` is the SoC at the end of the row
    (derived from ``soc_kwh`` and ``battery_capacity_kwh`` when the row has no
    percentage). ``None`` when no such row has a known SoC.
    """
    if now.tzinfo is None:
        return None
    discharge = next_value_discharge(rows, now)
    best: int | None = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        start = _instant(row.get("start"))
        power = _number(row.get("battery_kw"))
        soc_end = _number(row.get("soc_pct"))
        kwh = _number(row.get("soc_kwh"))
        if soc_end is None and kwh is not None and battery_capacity_kwh:
            soc_end = kwh / battery_capacity_kwh * 100.0
        if start is None or power is None or soc_end is None:
            continue
        if power <= HOLD_EPSILON_KW:
            continue
        if start + timedelta(seconds=_DEFAULT_ROW_S) <= now:
            continue
        if discharge is not None and start >= discharge:
            continue
        level = math.floor(soc_end)
        best = level if best is None else max(best, level)
    return best
