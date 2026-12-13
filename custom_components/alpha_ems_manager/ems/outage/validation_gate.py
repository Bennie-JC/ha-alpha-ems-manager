"""Validation gate for outage automatic control.

Pure code: no Home Assistant imports. Automatic control may only be switched
on when validation evidence exists: a shadow export is present, enough distinct
shadow days were observed and the owner has approved private simulation.
Without all of them it stays OFF.
"""

from __future__ import annotations

from collections.abc import Mapping

from .const import (
    OPT_OUTAGE_SHADOW_DAYS_REQUIRED,
    OUTAGE_SHADOW_DAYS_DEFAULT,
    OUTAGE_SHADOW_DAYS_MIN,
)


def required_shadow_days(options: object = None) -> int:
    """Required shadow days from ``options``, never below the fixed minimum."""
    raw = (
        options.get(OPT_OUTAGE_SHADOW_DAYS_REQUIRED)
        if isinstance(options, Mapping)
        else None
    )
    if isinstance(raw, bool) or not isinstance(raw, int):
        return OUTAGE_SHADOW_DAYS_DEFAULT
    return max(raw, OUTAGE_SHADOW_DAYS_MIN)


def shadow_day_count(approval: object) -> int:
    """Number of distinct shadow days in a loaded approval mapping (0 if none)."""
    days = approval.get("shadow_days") if isinstance(approval, Mapping) else None
    return len(set(days)) if isinstance(days, (list, tuple)) else 0


def gate_open(
    *,
    shadow_export_present: bool,
    simulation_approved: bool,
    shadow_forced: bool = False,
    shadow_days: int = 0,
    required_days: int = OUTAGE_SHADOW_DAYS_DEFAULT,
) -> bool:
    """Return True only when all the validation evidence exists.

    That is a shadow export, the owner's approval and at least ``required_days``
    distinct shadow days (never fewer than the fixed minimum).

    A latched failsafe (``shadow_forced``) keeps the gate closed whatever else holds.
    """
    return (
        shadow_forced is not True
        and shadow_export_present is True
        and simulation_approved is True
        and shadow_days >= max(required_days, OUTAGE_SHADOW_DAYS_MIN)
    )


def can_enable_auto_control(
    *,
    shadow_export_present: bool,
    simulation_approved: bool,
    shadow_forced: bool = False,
    shadow_days: int = 0,
    required_days: int = OUTAGE_SHADOW_DAYS_DEFAULT,
) -> bool:
    """Return True when the owner may switch automatic control on."""
    return gate_open(
        shadow_export_present=shadow_export_present,
        simulation_approved=simulation_approved,
        shadow_forced=shadow_forced,
        shadow_days=shadow_days,
        required_days=required_days,
    )


def effective_auto_control(
    stored: object,
    *,
    shadow_export_present: bool,
    simulation_approved: bool,
    shadow_forced: bool = False,
    shadow_days: int = 0,
    required_days: int = OUTAGE_SHADOW_DAYS_DEFAULT,
) -> bool:
    """Return the runtime value: a stored True with a closed gate is OFF."""
    return stored is True and gate_open(
        shadow_export_present=shadow_export_present,
        simulation_approved=simulation_approved,
        shadow_forced=shadow_forced,
        shadow_days=shadow_days,
        required_days=required_days,
    )
