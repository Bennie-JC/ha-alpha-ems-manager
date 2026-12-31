"""Expected backup duration in hours (pure arithmetic, no Home Assistant)."""

from __future__ import annotations

from collections.abc import Sequence


def expected_backup_load_kw(
    load_kwh_per_step: Sequence[float] | None,
    step_minutes: float,
    critical_load_kw: float | None,
) -> float | None:
    """Return the backup load: the critical load when set, else the 24 h mean."""
    if critical_load_kw is not None and critical_load_kw > 0:
        return float(critical_load_kw)
    if not load_kwh_per_step or step_minutes <= 0:
        return None
    steps = max(1, round(24 * 60 / step_minutes))
    window = list(load_kwh_per_step)[:steps]
    mean_kwh = sum(window) / len(window)
    return mean_kwh * 60.0 / step_minutes


def backup_hours(
    *,
    soc_frac: float,
    capacity_kwh: float,
    physical_floor_frac: float,
    backup_load_kw: float | None,
    discharge_efficiency: float,
    backup_max_kw: float | None = None,
) -> float | None:
    """Return the hours the battery can carry the backup load, or None."""
    if backup_load_kw is None or backup_load_kw <= 0:
        return None
    load_kw = backup_load_kw
    if backup_max_kw is not None and backup_max_kw > 0:
        load_kw = min(load_kw, backup_max_kw)
    usable_kwh = (
        max(0.0, soc_frac - physical_floor_frac)
        * max(0.0, capacity_kwh)
        * max(0.0, discharge_efficiency)
    )
    return round(usable_kwh / load_kw, 1)


def _capped_load_kw(
    backup_load_kw: float | None, backup_max_kw: float | None
) -> float | None:
    """Return the load used for a duration: the lower of load and the cap."""
    if backup_load_kw is None or backup_load_kw <= 0:
        return None
    if backup_max_kw is not None and backup_max_kw > 0:
        return min(backup_load_kw, backup_max_kw)
    return backup_load_kw


def reserve_hours(
    reserve_kwh: float,
    backup_load_kw: float | None,
    backup_max_kw: float | None = None,
) -> float | None:
    """Return the hours the energy held in the reserve carries the load."""
    load_kw = _capped_load_kw(backup_load_kw, backup_max_kw)
    if load_kw is None:
        return None
    return round(max(0.0, reserve_kwh) / load_kw, 1)


def usable_reserve_hours(
    *,
    reserve_frac: float,
    protection_floor_frac: float,
    capacity_kwh: float,
    discharge_efficiency: float,
    backup_load_kw: float | None,
    backup_max_kw: float | None = None,
) -> float | None:
    """Return the hours the reserve delivers above the owner protection floor."""
    load_kw = _capped_load_kw(backup_load_kw, backup_max_kw)
    if load_kw is None:
        return None
    usable_kwh = (
        max(0.0, reserve_frac - protection_floor_frac)
        * max(0.0, capacity_kwh)
        * max(0.0, discharge_efficiency)
    )
    return round(usable_kwh / load_kw, 1)
