"""Terminal-value diagnostics for the insight report (pure Python, no I/O).

Two sensitivity indicators next to the ``plan_terminal_*`` fields:

* the share of the end-of-horizon valuation compared with the plan gain;
* the avoided import price at which a kWh stored at the plan end is worth
  what it costs.

Neither changes the plan. The gain is valued with ``stored_value_now`` and the
terminal value with the LP terminal curve; the share mixes the two on purpose.
"""

from __future__ import annotations

import math

from .decision_text import (
    TERMINAL_SHARE_TEXT_EN,
    TERMINAL_SHARE_TEXT_NL,
)

#: The explanation text appears when the share is above this value, i.e. when
#: the terminal value is more than twice the plan gain.
TERMINAL_SHARE_EXPLAIN_ABOVE = 2.0


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def terminal_share(terminal_value_eur: object, gain_eur: object) -> float | None:
    """Terminal value divided by the plan gain, or ``None``.

    It says how large the end-of-horizon valuation is compared with the plan
    gain; it may exceed 1. A share well above 1 means a modest change in the
    assumed later prices could remove the gain. It does NOT claim that the
    gain is built from the terminal value: the gain values plan and reference
    with the same terminal value. ``None`` when either input is missing or the
    gain is 0 or less.
    """
    terminal = _finite(terminal_value_eur)
    gain = _finite(gain_eur)
    if terminal is None or gain is None or gain <= 0:
        return None
    return terminal / gain


def breakeven_avoided_ac(
    slope_eur_kwh: object, wear_eur_per_dc_kwh: object, eta_discharge: object
) -> float | None:
    """Avoided import price (EUR per kWh AC) that makes a stored kWh break even.

    ``(slope + wear) / eta_d`` with the first terminal slope (DC, EUR per kWh).
    Approximate when the plan ends on another piece of the concave terminal
    value; ``plan_terminal_basis`` says which approximation the slope used.
    ``None`` without a slope or with ``eta_discharge`` of 0 or less.
    """
    slope = _finite(slope_eur_kwh)
    wear = _finite(wear_eur_per_dc_kwh)
    eta = _finite(eta_discharge)
    if slope is None or wear is None or eta is None or eta <= 0:
        return None
    return (slope + wear) / eta


def terminal_share_texts(share: float, breakeven: float | None) -> dict[str, str]:
    """EN and NL explanation with both numbers filled in."""
    be = "n/a" if breakeven is None else f"{breakeven:.3f}"
    return {
        "en": TERMINAL_SHARE_TEXT_EN.format(share=f"{share:.1f}", breakeven=be),
        "nl": TERMINAL_SHARE_TEXT_NL.format(share=f"{share:.1f}", breakeven=be),
    }
