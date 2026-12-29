"""Shadow of the last-slot worthy rule with the hold value as the benefit.

Display only: the real rule in the coordinator reads ``decision_explanation``
whose benefit is ``None`` for a hold, so it passes only through ``protects``.
This helper shows what the same rule would have said if the hold benefit
(``what_if.holding``) were used. It steers nothing, writes nothing and imports
nothing: the thresholds are passed in by the caller.
"""

from __future__ import annotations

from typing import Any


def worthy_shadow(
    protects: bool,
    hold_benefit_eur: Any,
    window_seconds: float,
    min_benefit_eur: float,
    min_quarters: int,
    real_worthy: bool | None = None,
    value_old_eur: Any = None,
    value_corrected_eur: Any = None,
    option_on: bool = False,
) -> dict[str, Any]:
    """Return the shadow hold value, the shadow decision and the real one.

    ``hold_value_eur_old`` (per-quarter cap summed) and ``hold_value_eur_corrected``
    (one shared budget) are always reported, in both option states.
    """
    value: float | None = None
    reason: str | None = "no_hold_benefit"
    if isinstance(hold_benefit_eur, (int, float)) and not isinstance(
        hold_benefit_eur, bool
    ):
        value = float(hold_benefit_eur)
        reason = None
    window_ok = window_seconds >= min_quarters * 900
    shadow = bool(protects) or (
        value is not None and value >= min_benefit_eur and window_ok
    )
    return {
        "hold_value_eur_shadow": value,
        "hold_value_reason": reason,
        "hold_value_eur_old": value_old_eur,
        "hold_value_eur_corrected": value_corrected_eur,
        "option_on": bool(option_on),
        "worthy_with_hold_value_shadow": shadow,
        "worthy_real": real_worthy,
        "protects": bool(protects),
        "window_seconds": float(window_seconds),
        "min_benefit_eur": min_benefit_eur,
        "min_quarters": min_quarters,
        "differs": real_worthy is not None and shadow != real_worthy,
        "steers_nothing": True,
    }
