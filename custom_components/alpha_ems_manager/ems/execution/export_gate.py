"""Pure predicate: may the planner plan battery-to-grid export?

No Home Assistant import. Only the user's selling permission or a *persistent,
structural* refusal of a Live ``net_export`` (or, in Active, a closed extended
dispatch gate) closes the bound; per-quarter checks
(quarter open, SoC, reserve headroom, remaining allowance, power bounds) stay
execution-only. Unknown is
open: a signal that is not readable (``None``) never closes the gate, because
execution fails closed on its own and counting unknown as closed would suppress
real exports whenever a read is momentarily unavailable.
"""

from __future__ import annotations

from collections.abc import Sequence

#: Mirrors ``CONTROL_MODE_ACTIVE``; kept literal so this module stays import-free.
_MODE_ACTIVE = "active"


#: Closing reasons. The strings equal the ``EXPORT_REFUSE_*`` values execution
#: reports for the same refusal (a test pins the equality), so the planner and
#: ``authorize_export`` speak one vocabulary.
REASON_OPTION_OFF = "battery_export_not_allowed"
REASON_EXECUTION_DISABLED = "execution_disabled"
REASON_MISSING_ENTITY = "missing_control_entity"
REASON_NO_FAILSAFE = "no_failsafe_automation"
REASON_CONFLICTING_FEATURE = "conflicting_feature_active"


#: The extended dispatch gate's reason while it is open (``Mode1Gate.reason``).
GATE_OPEN_REASON = "open"


def gate_block_reason(extended_gate_reason: str | None) -> str | None:
    """Return the extended dispatch gate's refusal, or None when it lets export by.

    Fails closed: any non-empty reason other than :data:`GATE_OPEN_REASON`,
    including one this code has never seen, is returned unchanged. ``None`` or an
    empty string means the caller has no gate verdict to apply (not active mode).
    """
    if (
        isinstance(extended_gate_reason, str)
        and extended_gate_reason
        and extended_gate_reason != GATE_OPEN_REASON
    ):
        return extended_gate_reason
    return None


def option_block_reason(allow_battery_export: bool | None) -> str | None:
    """Return the refusal for the user's selling permission, or None.

    Only a positive False refuses; unknown (``None``) stays open for the planner.
    ``authorize_export`` passes the plain bool, which fails closed by default.
    """
    return REASON_OPTION_OFF if allow_battery_export is False else None


def battery_export_block_reason(
    *,
    mode: str | None,
    execution_enabled: bool | None,
    missing_entities: Sequence[str] | None,
    failsafe_available: bool | None,
    conflicting_feature: bool | None,
    allow_battery_export: bool | None = True,
    extended_gate_reason: str | None = None,
) -> str | None:
    """Return why battery export is refused, or None when it is allowed.

    **The one shared rule.** The planner bound calls this directly and
    ``authorize_export`` calls :func:`option_block_reason` for the option, so the
    plan never holds export that execution would refuse for the same reason.

    ``allow_battery_export`` is a user permission, not a safety state, so when it
    is False the gate closes in every mode (Off and Shadow plans are advisory but
    must not show sales the user disallowed). In Active only, the extended
    dispatch gate then closes it for any reason other than ``open`` (fail
    closed, unknown reasons included, via :func:`gate_block_reason`), and so do
    the structural refusals. The gate is asked before the structural refusals,
    exactly as ``authorize_export`` does, so both sides name the same reason.
    Shadow, observe and Off ignore ``extended_gate_reason``: their plans are
    advisory and execution does not run there.
    """
    reason = option_block_reason(allow_battery_export)
    if reason is not None:
        return reason
    if mode != _MODE_ACTIVE:
        return None
    reason = gate_block_reason(extended_gate_reason)
    if reason is not None:
        return reason
    if execution_enabled is False:
        return REASON_EXECUTION_DISABLED
    if missing_entities:
        return REASON_MISSING_ENTITY
    if failsafe_available is False:
        return REASON_NO_FAILSAFE
    if conflicting_feature is True:
        return REASON_CONFLICTING_FEATURE
    return None


def battery_export_plannable(
    *,
    mode: str | None,
    execution_enabled: bool | None,
    missing_entities: Sequence[str] | None,
    failsafe_available: bool | None,
    conflicting_feature: bool | None,
    allow_battery_export: bool | None = True,
    extended_gate_reason: str | None = None,
) -> bool:
    """Return False when battery export is positively known refused.

    See :func:`battery_export_block_reason` for the rules.
    """
    return (
        battery_export_block_reason(
            mode=mode,
            execution_enabled=execution_enabled,
            missing_entities=missing_entities,
            failsafe_available=failsafe_available,
            conflicting_feature=conflicting_feature,
            allow_battery_export=allow_battery_export,
            extended_gate_reason=extended_gate_reason,
        )
        is None
    )
