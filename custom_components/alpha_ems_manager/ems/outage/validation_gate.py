"""Validation gate for outage automatic control.

Pure code: no Home Assistant imports. Automatic control may only be switched
on when validation evidence exists: a shadow export is present and the owner
has approved private simulation. Without both it stays OFF.
"""

from __future__ import annotations


def gate_open(*, shadow_export_present: bool, simulation_approved: bool) -> bool:
    """Return True only when both pieces of validation evidence exist."""
    return shadow_export_present is True and simulation_approved is True


def can_enable_auto_control(
    *, shadow_export_present: bool, simulation_approved: bool
) -> bool:
    """Return True when the owner may switch automatic control on."""
    return gate_open(
        shadow_export_present=shadow_export_present,
        simulation_approved=simulation_approved,
    )


def effective_auto_control(
    stored: object, *, shadow_export_present: bool, simulation_approved: bool
) -> bool:
    """Return the runtime value: a stored True with a closed gate is OFF."""
    return stored is True and gate_open(
        shadow_export_present=shadow_export_present,
        simulation_approved=simulation_approved,
    )
