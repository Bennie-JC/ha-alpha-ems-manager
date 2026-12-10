"""Airco signature learned from its sub-meter role series.

Pure module: no Home Assistant imports. Fits ``airco_kwh = k0 + k_h*HDD +
k_c*CDD`` per local day with the shared signature model, independent of the
total load. A day whose role kWh is ``None`` is excluded, never zero-filled.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .signature import SignatureModel
from .signature_features import DailyRow

DEFAULT_PRIOR: dict[str, float] = {"k0": 0.0, "k_h": 0.0, "k_c": 0.0}


@dataclass(frozen=True)
class AircoDay:
    """A daily feature row plus the airco role kWh (``None`` if incomplete)."""

    row: DailyRow
    airco_kwh: float | None


def _prior_value(prior: Mapping[str, Any] | None, key: str) -> float:
    value = (prior or {}).get(key, DEFAULT_PRIOR[key])
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return DEFAULT_PRIOR[key]
    return float(value)


def learn_airco_signature(
    rows: Sequence[AircoDay],
    prior: Mapping[str, Any] | None = None,
    t_heat_c: float = 15.0,
    t_cool_c: float = 22.0,
) -> dict[str, Any] | None:
    """Fit the airco signature; ``None`` when there is no airco role data.

    The result is a JSON-serialisable dict for ``LearnedState.thermal["airco"]``.
    While the evidence rules of the signature model do not pass, ``status`` is
    ``default`` and the coefficients come from ``prior`` (keys ``k0``, ``k_h``,
    ``k_c``; missing keys are 0).
    """
    usable = [r for r in rows if r.airco_kwh is not None]
    if not usable:
        return None
    model = SignatureModel(t_heat_c, t_cool_c)
    for item in sorted(usable, key=lambda r: r.row.day):
        model.update(item.row.day, item.row.mean_temp_c, item.airco_kwh)
    learned = model.status == "learned"
    if learned:
        # Read the clamped, evidence-gated coefficients through predict().
        k0 = model.predict(t_heat_c)
        k_h = model.predict(t_heat_c - 1.0) - k0
        k_c = model.predict(t_cool_c + 1.0) - model.predict(t_cool_c)
    else:
        k0, k_h, k_c = (_prior_value(prior, k) for k in ("k0", "k_h", "k_c"))
    return {
        "status": "learned" if learned else "default",
        "k0": round(k0, 6),
        "k_h": round(k_h, 6),
        "k_c": round(k_c, 6),
        "t_heat": float(t_heat_c),
        "t_cool": float(t_cool_c),
        "days": len(model.rows),
    }
