"""Charger capability detection from configured entities (pure)."""

from __future__ import annotations

from dataclasses import dataclass

from .const import (
    CONTROL_CURRENT,
    CONTROL_NONE,
    CONTROL_POWER,
    CONTROL_SWITCH_ONLY,
)


@dataclass(frozen=True)
class ChargerCapabilities:
    """What a generic charger can do."""

    can_start_stop: bool = False
    can_set_current: bool = False
    can_set_power: bool = False
    phases: int = 1
    min_a: float | None = None
    max_a: float | None = None


def derive_capabilities(
    *,
    switch: str | None = None,
    number: str | None = None,
    number_unit: str | None = None,
    select: str | None = None,
    phases: int = 1,
    min_a: float | None = None,
    max_a: float | None = None,
) -> ChargerCapabilities:
    """Derive capabilities from configured entities.

    ``number_unit`` is ``A`` (current) or ``W``/``kW`` (power). A select entity
    (e.g. a mode selector) counts as start/stop when there is no switch.
    """
    unit = (number_unit or "").strip().lower()
    has_number = bool(number)
    return ChargerCapabilities(
        can_start_stop=bool(switch) or bool(select),
        can_set_current=has_number and unit == "a",
        can_set_power=has_number and unit in ("w", "kw"),
        phases=phases if phases in (1, 2, 3) else 1,
        min_a=min_a,
        max_a=max_a,
    )


def choose_control(caps: ChargerCapabilities) -> str:
    """Pick ``current``, ``power``, ``switch_only`` or ``none``."""
    if caps.can_set_current:
        return CONTROL_CURRENT
    if caps.can_set_power:
        return CONTROL_POWER
    if caps.can_start_stop:
        return CONTROL_SWITCH_ONLY
    return CONTROL_NONE
