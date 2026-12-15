"""Airco signature learned from its sub-meter role series.

Pure module: no Home Assistant imports. Fits ``airco_kwh = k0 + k_h*HDD +
k_c*CDD`` per local day with the shared signature model, independent of the
total load. A day whose role kWh is ``None`` is excluded, never zero-filled.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .load_components import fit_heating
from .signature import SignatureModel
from .signature_features import DailyRow

DEFAULT_PRIOR: dict[str, float] = {"k0": 0.0, "k_h": 0.0, "k_c": 0.0}

#: Upper bound (kWh per degree-day) of the base-load temperature coefficients.
BASE_MAX_SLOPE_KWH_PER_K = 0.25
#: Days at which the base temperature term is trusted at half weight.
BASE_SHRINK_DAYS = 30.0

VARIANT_AIRCO_BASE = "airco_base"
VARIANT_TOTAL = "total"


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


@dataclass(frozen=True)
class BaseDay:
    """A daily row plus the base-load kWh (``None`` if any sample was missing)."""

    row: DailyRow
    base_kwh: float | None


@dataclass(frozen=True)
class LoadDay:
    """One learning day: temperature row, base kWh and airco kWh (``None`` = gap)."""

    row: DailyRow
    base_kwh: float | None
    airco_kwh: float | None


def _bounded(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return max(-BASE_MAX_SLOPE_KWH_PER_K, min(BASE_MAX_SLOPE_KWH_PER_K, value))


def fit_base_signature(
    rows: Sequence[BaseDay], flex: Collection[str] = ()
) -> dict[str, Any] | None:
    """Fit the base-load signature (total - EV - role series) per local day.

    ``None`` without usable days. Days whose base kWh is ``None`` (any classified
    role sample missing) are excluded. The temperature term is weak: each slope
    is clamped to ``BASE_MAX_SLOPE_KWH_PER_K`` and shrunk by ``n / (n +
    BASE_SHRINK_DAYS)``; without evidence of temperature spread the signature
    model gives zero slopes, so the term vanishes.
    """
    usable = [r for r in rows if r.base_kwh is not None]
    if not usable:
        return None
    model = SignatureModel()
    for item in sorted(usable, key=lambda r: r.row.day):
        model.update(item.row.day, item.row.mean_temp_c, item.base_kwh)
    stored = model.rows
    if not stored:
        return None
    n = len(stored)
    if model.status == "learned":
        k0 = model.predict(model.t_heat)
        shrink = n / (n + BASE_SHRINK_DAYS)
        k_h = model.predict(model.t_heat - 1.0) - k0
        k_c = model.predict(model.t_cool + 1.0) - model.predict(model.t_cool)
        k_h = _bounded(k_h * shrink)
        k_c = _bounded(k_c * shrink)
    else:
        # No temperature evidence: the level is the plain mean, slopes vanish.
        k0 = sum(e for _d, _t, e in stored) / n
        k_h = k_c = 0.0
    return {
        "status": model.status,
        "k0": round(k0, 6),
        "k_h": round(k_h, 6),
        "k_c": round(k_c, 6),
        "t_heat": model.t_heat,
        "t_cool": model.t_cool,
        "days": n,
        "last_day": stored[-1][0].isoformat(),
        "roles": sorted(flex),
    }


def learn_load_models(
    days: Sequence[LoadDay],
    flex: Collection[str],
    previous_thermal: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Fit the base and airco models; return the updated ``thermal`` section.

    Existing keys of ``previous_thermal`` are kept; ``base`` and ``airco`` are
    replaced when a fit exists. The airco model is only fitted when ``airco`` is
    a classified role.
    """
    thermal: dict[str, Any] = dict(previous_thermal or {})
    base_days = [BaseDay(d.row, d.base_kwh) for d in days]
    base = fit_base_signature(base_days, flex)
    if base is not None:
        thermal["base"] = base
        thermal["heating"] = fit_heating(base_days)
    if "airco" in flex:
        prior = thermal.get("airco")
        airco = learn_airco_signature(
            [AircoDay(d.row, d.airco_kwh) for d in days],
            prior if isinstance(prior, Mapping) else None,
        )
        if airco is not None:
            thermal["airco"] = airco
    return thermal


@dataclass(frozen=True)
class LoadModelChoice:
    """The one load model variant in use: never the airco model plus the total."""

    variant: str
    #: The model that feeds ``load_kwh`` (base model or total model).
    load_model: Any
    #: The airco model that goes to the LP asset (``None`` for the total variant).
    airco_model: Any = None


def select_load_models(
    modelled_roles: Collection[str],
    airco_model: Mapping[str, Any] | None,
    base_model: Mapping[str, Any] | None,
    total_model: Any,
) -> LoadModelChoice:
    """Pick (airco LP asset + base model) or the single total model, never both.

    The airco variant needs the airco role to be modelled as an LP asset and a
    learned airco model plus a base model; anything else keeps the total model.
    """
    if (
        "airco" in modelled_roles
        and airco_model
        and airco_model.get("status") == "learned"
        and base_model
    ):
        return LoadModelChoice(VARIANT_AIRCO_BASE, base_model, airco_model)
    return LoadModelChoice(VARIANT_TOTAL, total_model, None)
