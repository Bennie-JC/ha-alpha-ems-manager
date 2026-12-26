"""Pure shadow settlement of one climate room: measured airco energy and EUR.

The measured side comes from the room's energy meter and exists whenever a meter
does. The planned side comes from the executed LP plan, so it exists only while
airco planning is on; otherwise it is ``None`` with reason ``planning_off``.
There is no estimate and no shadow solve. An unknown value is ``None`` with a
reason, never 0, and averages run over covered days only. Nothing here reads
storage or Home Assistant and nothing is written to a device.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

REASON_PLANNING_OFF = "planning_off"
REASON_NO_ENERGY_METER = "no_energy_meter"
REASON_NO_PRICES = "no_prices"
REASON_NO_COVERAGE = "no_coverage"

#: Share of the day's quarters with a measured value and a price for the day to
#: count as covered.
MIN_DAY_COVERAGE = 0.5
QUARTERS_PER_DAY = 96
WINDOW_DAYS = 7
_MINUTES_PER_DAY = 1440
_REASON_ORDER = (
    REASON_PLANNING_OFF,
    REASON_NO_ENERGY_METER,
    REASON_NO_PRICES,
    REASON_NO_COVERAGE,
)


@dataclass(frozen=True)
class RoomSettlement:
    """Planned and measured kWh and EUR of one room over a day or a window."""

    planned_kwh: float | None
    measured_kwh: float | None
    planned_eur: float | None
    measured_eur: float | None
    delta_eur: float | None
    days_with_coverage: int
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "planned_kwh": self.planned_kwh,
            "measured_kwh": self.measured_kwh,
            "planned_eur": self.planned_eur,
            "measured_eur": self.measured_eur,
            "delta_eur": self.delta_eur,
            "days_with_coverage": self.days_with_coverage,
            "reasons": list(self.reasons),
        }


def _known(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _order(codes: Iterable[str]) -> tuple[str, ...]:
    unique = set(codes)
    ordered = [c for c in _REASON_ORDER if c in unique]
    return tuple(ordered + sorted(unique - set(_REASON_ORDER)))


def _sum(values: Sequence[float]) -> float | None:
    return round(sum(values), 6) if values else None


def settle_room_day(
    planned_kwh_by_quarter: Mapping[int, Any],
    measured_kwh_by_quarter: Mapping[int, Any],
    prices: Mapping[int, Any],
    *,
    meter: bool = True,
    planning_on: bool = True,
) -> dict[str, Any]:
    """Settle one room-day; the mappings are keyed by quarter of the day.

    Planned kWh and EUR sum the quarters with a planned value (and a price for
    EUR), measured likewise. ``delta_eur`` (measured minus planned) compares
    only quarters that have all three. ``coverage`` is the share of the day's
    quarters with a measured value and a price. Returns ``planned_kwh``,
    ``measured_kwh``, ``planned_eur``, ``measured_eur``, ``delta_eur``,
    ``coverage``, ``covered`` and ``reasons``.
    """
    quarters = set(planned_kwh_by_quarter) | set(measured_kwh_by_quarter)
    planned_k, measured_k, planned_e, measured_e = [], [], [], []
    delta_p, delta_m = [], []
    covered = 0
    for q in sorted(quarters):
        plan = planned_kwh_by_quarter.get(q)
        meas = measured_kwh_by_quarter.get(q)
        price = prices.get(q)
        if _known(plan):
            planned_k.append(plan)
            if _known(price):
                planned_e.append(plan * price)
        if _known(meas):
            measured_k.append(meas)
            if _known(price):
                measured_e.append(meas * price)
                covered += 1
        if _known(plan) and _known(meas) and _known(price):
            delta_p.append(plan * price)
            delta_m.append(meas * price)
    coverage = round(covered / QUARTERS_PER_DAY, 4)
    reasons: set[str] = set()
    if not planning_on or not planned_k:
        reasons.add(REASON_PLANNING_OFF)
    if not meter:
        reasons.add(REASON_NO_ENERGY_METER)
        measured_k, measured_e, delta_p, delta_m, coverage = [], [], [], [], 0.0
    elif not measured_k:
        reasons.add(REASON_NO_COVERAGE)
    if (planned_k or measured_k) and not (planned_e or measured_e):
        reasons.add(REASON_NO_PRICES)
    delta = None
    if delta_p and delta_m:
        delta = round(sum(delta_m) - sum(delta_p), 6)
    return {
        "planned_kwh": _sum(planned_k) if planning_on else None,
        "measured_kwh": _sum(measured_k),
        "planned_eur": _sum(planned_e) if planning_on else None,
        "measured_eur": _sum(measured_e),
        "delta_eur": delta if planning_on else None,
        "coverage": coverage,
        "covered": coverage >= MIN_DAY_COVERAGE,
        "reasons": list(_order(reasons)),
    }


def settle_room_window(
    rows: Iterable[Mapping[str, Any]],
    *,
    planning_on: bool,
    meter: bool,
    newest_q: int | None = None,
) -> RoomSettlement:
    """The ``settlement_7d`` of one room from its climate shadow-log rows.

    ``rows`` are the compact rows of that room (``q``, ``wk``, ``ak``, ``p``);
    only the last ``WINDOW_DAYS`` days up to ``newest_q`` (default: the newest
    row) count. Totals sum the covered days only; with no covered day every
    value is ``None`` and ``reasons`` says why.
    """
    rows = [r for r in rows if isinstance(r.get("q"), int)]
    if newest_q is None and rows:
        newest_q = max(r["q"] for r in rows)
    by_day: dict[int, list[Mapping[str, Any]]] = {}
    for row in rows:
        if newest_q - row["q"] < WINDOW_DAYS * _MINUTES_PER_DAY:
            by_day.setdefault(row["q"] // _MINUTES_PER_DAY, []).append(row)
    days = [
        settle_room_day(
            {r["q"]: r.get("wk") for r in group},
            {r["q"]: r.get("ak") for r in group},
            {r["q"]: r.get("p") for r in group},
            meter=meter,
            planning_on=planning_on,
        )
        for _, group in sorted(by_day.items())
    ]
    good = [d for d in days if d["covered"]]
    reasons: set[str] = set()
    if not planning_on:
        reasons.add(REASON_PLANNING_OFF)
    if not meter:
        reasons.add(REASON_NO_ENERGY_METER)
    elif not good:
        reasons.add(REASON_NO_COVERAGE)
        if any(REASON_NO_PRICES in d["reasons"] for d in days):
            reasons.add(REASON_NO_PRICES)
    if (
        planning_on
        and meter
        and good
        and not any(d["planned_kwh"] is not None for d in good)
    ):
        reasons.add(REASON_PLANNING_OFF)

    def total(key: str) -> float | None:
        values = [d[key] for d in good if d[key] is not None]
        return _sum(values)

    return RoomSettlement(
        planned_kwh=total("planned_kwh") if planning_on else None,
        measured_kwh=total("measured_kwh"),
        planned_eur=total("planned_eur") if planning_on else None,
        measured_eur=total("measured_eur"),
        delta_eur=total("delta_eur") if planning_on else None,
        days_with_coverage=len(good),
        reasons=_order(reasons),
    )
