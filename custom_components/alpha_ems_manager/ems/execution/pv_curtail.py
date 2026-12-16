"""Decide whether the PV switch may be commanded off (curtail), from read data.

Pure: no Home Assistant import, no I/O, no clock. The caller maps live state to
plain values. PV-off is curtailment, so every condition fails closed: an
unreadable or missing input means no PV-off.

Two questions are answered here:

* :func:`battery_unable_to_take`: can the battery not absorb the PV surplus? It is
  computed from read data only (the read-back charge limit, the readable maximum
  SoC and the current SoC); there are no constants.
* :func:`pv_off_refusal`: why PV must not be commanded off now, or ``None``.
"""

from __future__ import annotations

PV_OFF_REFUSE_FLAG_CLOSED = "pv_switch_flag_closed"
PV_OFF_REFUSE_NO_CURTAIL_ROW = "no_curtail_row"
PV_OFF_REFUSE_EXPORT_NOT_NEGATIVE = "export_value_not_negative"
PV_OFF_REFUSE_BATTERY_CAN_TAKE = "battery_can_take_the_energy"
PV_OFF_REFUSE_BATTERY_UNREADABLE = "battery_limits_unreadable"
PV_OFF_REFUSE_FIRST_USE_FAILED = "first_use_readback_failed"


def _finite(value: float | None) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def battery_unable_to_take(
    soc_percent: float | None,
    max_soc_percent: float | None,
    charge_limit_kw: float | None,
    pv_surplus_kw: float | None,
) -> bool | None:
    """Whether the battery cannot take the PV surplus; ``None`` when unreadable.

    Unable when the SoC is at or above the readable maximum SoC, or when the
    read-back charge limit is at or below the PV surplus. ``None`` (not "unable")
    when any input is missing or not finite, so the caller refuses.
    """
    soc = _finite(soc_percent)
    ceiling = _finite(max_soc_percent)
    limit = _finite(charge_limit_kw)
    surplus = _finite(pv_surplus_kw)
    if soc is None or ceiling is None or limit is None or surplus is None:
        return None
    return soc >= ceiling or limit <= surplus


def pv_off_refusal(
    *,
    flag_open: bool,
    curtail_row: bool,
    export_value_eur_kwh: float | None,
    unable: bool | None,
    first_use_failed: bool = False,
) -> str | None:
    """Why PV must not be commanded off now, or ``None`` if it may be."""
    if not flag_open:
        return PV_OFF_REFUSE_FLAG_CLOSED
    if first_use_failed:
        return PV_OFF_REFUSE_FIRST_USE_FAILED
    if not curtail_row:
        return PV_OFF_REFUSE_NO_CURTAIL_ROW
    value = _finite(export_value_eur_kwh)
    if value is None or value >= 0.0:
        return PV_OFF_REFUSE_EXPORT_NOT_NEGATIVE
    if unable is None:
        return PV_OFF_REFUSE_BATTERY_UNREADABLE
    if not unable:
        return PV_OFF_REFUSE_BATTERY_CAN_TAKE
    return None
