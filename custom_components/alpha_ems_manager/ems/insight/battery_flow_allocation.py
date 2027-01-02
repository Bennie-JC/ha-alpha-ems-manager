"""Per-quarter battery flow allocation record (pure, record only).

Turns the inputs of one closed quarter into a plain dict: how much of the
battery charge came from grid versus own PV, and how much of the discharge
went to the house versus the grid. Nothing calls this module yet and nothing
branches on its output.

* Charge figures are DC (the metered ``measured.charge_kwh``). There is no
  metered AC figure for the quarter, so ``charge_ac_kwh`` is always ``None``
  with reason ``ac_charge_not_metered``; the key stays for a later source.
* The discharge split is ``battery_inventory_buckets.draw`` on the bucket
  state from BEFORE the quarter was applied (``pre_state``). The builder
  never reads a store and discards the state ``draw`` returns.
* ``battery_to_grid_kwh = min(export_kwh, discharge_dc_kwh)`` is an upper
  bound, defined as in the realized day book, but on the DC discharge (the
  day book applies the discharge efficiency; this record does not).
* Unknown figures are ``None`` with a ``reason``, never 0. Every figure is
  labelled ``estimated``.
"""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from ..tariffs.netting_period import NETTING_END
from .battery_inventory_buckets import BucketState, draw

SCHEMA = "battery_flow_allocation_v1"
LABEL = "estimated"
REGIME_NETTING = "netting"
REGIME_POST_NETTING = "post_netting"

REASON_AC_NOT_METERED = "ac_charge_not_metered"
REASON_NO_METER_COVERAGE = "no_meter_coverage"
REASON_UNKNOWN_DISCHARGE = "unknown_discharge"
REASON_UNKNOWN_EXPORT = "unknown_export"
REASON_DRAW_SHORTFALL = "draw_shortfall"
REASON_UNKNOWN_IMPORT_PRICE = "unknown_import_price"
REASON_UNKNOWN_EXPORT_PRICE = "unknown_export_price"
REASON_UNKNOWN_SHARE = "unknown_grid_share"
#: SoC unknown at the quarter start / end boundary. The legacy ``unknown_soc``
#: is no longer written; records stored earlier keep it.
REASON_UNKNOWN_SOC_START = "unknown_soc_start"
REASON_UNKNOWN_SOC_END = "unknown_soc_end"
#: ``soc_source`` values: the boundary sample itself, or the nearest sample.
SOC_SOURCE_BOUNDARY = "boundary"
SOC_SOURCE_NEAREST = "nearest"
#: Reason-only records of a closed quarter that was skipped (all register fields None).
REASON_UNKNOWN_FLOW = "unknown_flow"
REASON_CATCHUP_WINDOW = "catchup_window_exceeded"
REASON_SOC_UNVERIFIED = "soc_unverified"
REASON_NOT_FED = "not_fed"
#: Measured charge plus discharge of the quarter is at or below
#: ``idle_noise_kwh`` (const ``BATTERY_IDLE_QUARTER_NOISE_KWH``): export is recorded as 0, not unknown.
REASON_IDLE_NOISE = "idle_noise"
#: Counter-delta fill: no usable counter for that direction / the counter
#: samples do not reach the quarter end yet (a later pass may complete it).
REASON_COUNTER_UNAVAILABLE = "counter_unavailable"
REASON_COUNTER_PENDING = "counter_pending"
#: ``source`` values of a record.
SOURCE_METER = "meter"
SOURCE_COUNTER_DELTA = "counter_delta"
#: Writer guard: a record with unknown loss and no reason gets this code.
REASON_MISSING = "reason_missing"

_REGISTER_FIELDS = (
    "grid_charge_kwh",
    "pv_charge_kwh",
    "battery_to_grid_kwh",
    "battery_to_house_kwh",
)


def is_reason_only(entry: object) -> bool:
    """True when a record carries no register figure (all four fields None)."""
    return isinstance(entry, dict) and all(
        entry.get(name) is None for name in _REGISTER_FIELDS
    )


def ensure_reason(entry: dict[str, Any]) -> dict[str, Any]:
    """Return ``entry`` with a reason when its loss is unknown and none is set.

    A record with a finite ``loss_dc_kwh``, a non-empty ``reason`` or no
    ``loss_dc_kwh`` key at all (a pre-loss record; the reader labels it) is
    returned unchanged; otherwise a copy with ``reason = reason_missing`` is returned.
    """
    if "loss_dc_kwh" not in entry:
        return entry
    loss = entry["loss_dc_kwh"]
    known = (
        isinstance(loss, (int, float))
        and not isinstance(loss, bool)
        and math.isfinite(loss)
    )
    reason = entry.get("reason")
    if known or (isinstance(reason, str) and reason.strip()):
        return entry
    return {**entry, "reason": REASON_MISSING}


_TZ = ZoneInfo("Europe/Amsterdam")
_EPS = 1e-6
_ROUND = 6


def _ok(x: object) -> bool:
    return (
        isinstance(x, (int, float))
        and not isinstance(x, bool)
        and math.isfinite(x)
        and x >= 0
    )


def _num(x: object) -> bool:
    """Finite number, not bool, any sign (prices may be negative)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _r(x: float) -> float:
    return round(float(x), _ROUND)


def _regime(quarter_start: datetime) -> str:
    if quarter_start.tzinfo is not None:
        day: date = quarter_start.astimezone(_TZ).date()
    else:
        day = quarter_start.date()
    return REGIME_NETTING if day < NETTING_END else REGIME_POST_NETTING


def build_allocation_record(
    quarter_start: datetime,
    charge_dc_kwh: float | None,
    grid_share: float | None,
    discharge_dc_kwh: float | None,
    pre_state: BucketState,
    export_kwh: float | None,
    import_price: float | None,
    export_price: float | None,
    *,
    soc_start_kwh: float | None = None,
    soc_end_kwh: float | None = None,
    soc_start_source: str | None = None,
    soc_end_source: str | None = None,
    counter_charge_kwh: float | None = None,
    counter_discharge_kwh: float | None = None,
    source: str = SOURCE_METER,
    idle_noise_kwh: float | None = None,
) -> dict:
    """Return the allocation record of one closed quarter (no side effects).

    ``loss_dc_kwh`` is the measured battery (DC) side loss
    ``charge - discharge - (soc_end - soc_start)``; ``None`` with a reason when
    any input is unknown, never 0. It may be slightly negative (metering noise)
    and is stored unclamped. Inverter loss is not included. ``soc_source`` is
    ``nearest`` when either boundary SoC is the nearest sample within the bound,
    ``boundary`` when both are boundary samples, ``None`` when a SoC is unknown.

    ``source`` says where the register figures come from (``meter`` or
    ``counter_delta``); ``counter_charge_kwh`` and ``counter_discharge_kwh`` are
    the raw counter estimates of the quarter (``None`` when not estimated).
    ``idle_noise_kwh`` (passed by the caller, this module stays free of const)
    is the charge-plus-discharge ceiling of an idle quarter: at or below it an
    unknown export is recorded as 0 with ``idle_noise``; ``None`` disables it.
    """
    reasons: list[str] = []

    charge_dc = grid_charge = pv_charge = None
    if not _ok(charge_dc_kwh):
        reasons.append(REASON_NO_METER_COVERAGE)
    elif not (_ok(grid_share) and float(grid_share) <= 1.0):
        reasons.append(REASON_UNKNOWN_SHARE)
        charge_dc = _r(charge_dc_kwh)
    else:
        charge_dc = _r(charge_dc_kwh)
        grid_charge = _r(float(charge_dc_kwh) * float(grid_share))
        pv_charge = _r(charge_dc - grid_charge)

    discharge = from_grid = from_pv = to_grid = to_house = None
    if not _ok(discharge_dc_kwh):
        reasons.append(REASON_UNKNOWN_DISCHARGE)
    else:
        discharge = _r(discharge_dc_kwh)
        res = draw(pre_state, float(discharge_dc_kwh))
        if res.grid_kwh is None or res.pv_kwh is None:
            reasons.append(res.reason or REASON_UNKNOWN_DISCHARGE)
        elif res.reason is not None or (
            abs(res.grid_kwh + res.pv_kwh - float(discharge_dc_kwh)) > _EPS
        ):
            reasons.append(res.reason or REASON_DRAW_SHORTFALL)
        else:
            from_grid = _r(res.grid_kwh)
            from_pv = _r(discharge - from_grid)
        if _ok(export_kwh):
            to_grid = _r(min(float(export_kwh), float(discharge_dc_kwh)))
            to_house = _r(max(0.0, discharge - to_grid))

    export = None
    if _ok(export_kwh):
        export = _r(export_kwh)
    elif (
        idle_noise_kwh is not None
        and _ok(charge_dc_kwh)
        and _ok(discharge_dc_kwh)
        and float(charge_dc_kwh) + float(discharge_dc_kwh) <= idle_noise_kwh + _EPS
    ):
        # Noise-level flow: the battery cannot have exported a measurable amount.
        export = 0.0
        to_grid = 0.0
        to_house = discharge
        reasons.append(REASON_IDLE_NOISE)
    else:
        reasons.append(REASON_UNKNOWN_EXPORT)

    import_p = float(import_price) if _num(import_price) else None
    if import_p is None:
        reasons.append(REASON_UNKNOWN_IMPORT_PRICE)
    export_p = float(export_price) if _num(export_price) else None
    if export_p is None:
        reasons.append(REASON_UNKNOWN_EXPORT_PRICE)

    soc_start = _r(soc_start_kwh) if _ok(soc_start_kwh) else None
    soc_end = _r(soc_end_kwh) if _ok(soc_end_kwh) else None
    if soc_start is None:
        reasons.append(REASON_UNKNOWN_SOC_START)
    if soc_end is None:
        reasons.append(REASON_UNKNOWN_SOC_END)
    soc_source = None
    if soc_start is not None and soc_end is not None:
        soc_source = (
            SOC_SOURCE_NEAREST
            if SOC_SOURCE_NEAREST in (soc_start_source, soc_end_source)
            else SOC_SOURCE_BOUNDARY
        )
    loss = None
    if (
        charge_dc is not None
        and discharge is not None
        and soc_start is not None
        and soc_end is not None
    ):
        loss = _r(
            float(charge_dc_kwh)
            - float(discharge_dc_kwh)
            - (float(soc_end_kwh) - float(soc_start_kwh))
        )

    return {
        "schema": SCHEMA,
        "quarter_start": quarter_start.isoformat(),
        "label": LABEL,
        "charge_ac_kwh": None,
        "charge_ac_reason": REASON_AC_NOT_METERED,
        "charge_dc_kwh": charge_dc,
        "grid_charge_kwh": grid_charge,
        "pv_charge_kwh": pv_charge,
        "discharge_dc_kwh": discharge,
        "discharge_from_grid_kwh": from_grid,
        "discharge_from_pv_kwh": from_pv,
        "battery_to_grid_kwh": to_grid,
        "battery_to_house_kwh": to_house,
        "export_kwh": export,
        "import_price_eur_kwh": import_p,
        "export_price_eur_kwh": export_p,
        "soc_start_kwh": soc_start,
        "soc_end_kwh": soc_end,
        "loss_dc_kwh": loss,
        "soc_source": soc_source,
        "source": source,
        "counter_battery_charge_kwh": _r(counter_charge_kwh)
        if _ok(counter_charge_kwh)
        else None,
        "counter_battery_discharge_kwh": _r(counter_discharge_kwh)
        if _ok(counter_discharge_kwh)
        else None,
        "regime": _regime(quarter_start),
        "reason": ",".join(dict.fromkeys(reasons)) or None,
    }
