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
    has_backup: bool,
    backup_max_kw: float | None = None,
) -> float | None:
    """Return the hours the battery can carry the backup load, or None."""
    if not has_backup or backup_load_kw is None or backup_load_kw <= 0:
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
