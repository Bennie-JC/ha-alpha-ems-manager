"""Audit step: rebuild the import/export price per quarter and check parity.

Input: the per-quarter frame of ``audit_loader`` (market price in
``price_eur_kwh``; the prices the EMS used in the optional diagnostics columns
``import_eur_kwh_used`` / ``export_eur_kwh_used``) and the supplier terms.

The "actual" prices are rebuilt from the market price and the supplier terms:

* local date before ``rules_from`` (2026): net metering with the annual cap.
  Export is credited at the import price up to the year's own imports, the rest
  at the supplier feed-in price. The cap is a pluggable function
  (``annual_cap_fractions``); a chronological cap plugs in through the
  ``cap_fractions`` argument of ``rebuild_prices`` without other changes.
* local date on or after ``rules_from`` (2027-01-01): per-quarter post-netting
  supplier terms (feed-in compensation, fee, refund, floor).

Supplier terms are read from a file OUTSIDE the repository (``load_terms``
refuses a path inside the work tree); ``terms.example.json`` holds invented
generic values for the schema only. Nothing here assumes a supplier: every
term is required.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from . import integration_shim

# Max |used - actual| in EUR/kWh at which a quarter still counts as parity.
PRICE_TOLERANCE_EUR_KWH = 1e-4
_EPS = 1e-12

MARKET_COLUMN = "price_eur_kwh"
USED_COLUMNS = ("import_eur_kwh_used", "export_eur_kwh_used")
PRICE_COLUMNS = (
    "import_eur_kwh_used",
    "import_eur_kwh_actual",
    "export_eur_kwh_used",
    "export_eur_kwh_actual",
    "import_delta",
    "export_delta",
    "price_delta",
    "price_parity_ok",
)

_REQUIRED_TERMS = (
    "vat",
    "purchase_margin_eur_kwh",
    "export_adjustment_eur_kwh",
    "feed_in_fee_eur_kwh",
    "export_tax_refund_eur_kwh",
    "export_floor_fraction",
    "energy_tax_eur_kwh",
    "rules_from",
)


@dataclass(frozen=True)
class SupplierTerms:
    """Supplier terms, EUR/kWh excl. VAT; ``energy_tax_eur_kwh`` is per local year."""

    vat: float
    purchase_margin_eur_kwh: float
    export_adjustment_eur_kwh: float  # feed-in compensation; may be negative
    feed_in_fee_eur_kwh: float
    export_tax_refund_eur_kwh: float
    export_floor_fraction: float
    energy_tax_eur_kwh: dict[int, float]
    rules_from: date
    export_floor_eur_kwh: float | None = None


def parse_terms(raw: dict) -> SupplierTerms:
    """Validate decoded terms; a missing term is an error, never a default."""
    if not isinstance(raw, dict):
        raise ValueError("terms: expected an object")
    missing = [k for k in _REQUIRED_TERMS if k not in raw]
    if missing:
        raise ValueError(f"terms: missing {', '.join(missing)}")
    try:
        tax = {int(y): float(v) for y, v in raw["energy_tax_eur_kwh"].items()}
        floor = raw.get("export_floor_eur_kwh")
        return SupplierTerms(
            vat=float(raw["vat"]),
            purchase_margin_eur_kwh=float(raw["purchase_margin_eur_kwh"]),
            export_adjustment_eur_kwh=float(raw["export_adjustment_eur_kwh"]),
            feed_in_fee_eur_kwh=float(raw["feed_in_fee_eur_kwh"]),
            export_tax_refund_eur_kwh=float(raw["export_tax_refund_eur_kwh"]),
            export_floor_fraction=float(raw["export_floor_fraction"]),
            energy_tax_eur_kwh=tax,
            rules_from=date.fromisoformat(str(raw["rules_from"])),
            export_floor_eur_kwh=None if floor is None else float(floor),
        )
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("terms: invalid value") from exc


def load_terms(path: Path) -> SupplierTerms:
    """Read supplier terms from ``path``, which must be outside the repository."""
    path = Path(path).resolve()
    root = integration_shim.repo_root().resolve()
    if path == root or root in path.parents:
        raise ValueError("terms file must live outside the repository")
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path.name}: cannot read terms") from exc
    return parse_terms(raw)


def _shared_quarter_prices(market, rules_kwargs: dict):
    """The single call site of the shared price function (#1404/#1406).

    ``quarter_prices`` is the function ``from_options`` prices every quarter with.
    """
    integration_shim.load()
    from custom_components.alpha_ems_manager.ems.tariffs.model import (
        TariffRules,
        quarter_prices,
    )

    imp, exp = quarter_prices([float(m) for m in market], TariffRules(**rules_kwargs))
    return np.asarray(imp, dtype=float), np.asarray(exp, dtype=float)


def annual_cap_fractions(
    frame: pd.DataFrame, local_years: pd.Index, mask: np.ndarray
) -> np.ndarray:
    """Share of each quarter's export credited at the import price (annual cap).

    Per local year over the quarters selected by ``mask``:
    ``min(1, imports / exports)``, 1 when the year has no export. Not
    chronological: #1526 and #1527 replace this function.
    """
    imp = frame["grid_import_kwh"].fillna(0.0).to_numpy(dtype=float)
    exp = frame["grid_export_kwh"].fillna(0.0).to_numpy(dtype=float)
    out = np.ones(len(frame))
    for year in np.unique(np.asarray(local_years)[mask]):
        sel = mask & (np.asarray(local_years) == year)
        e = exp[sel].sum()
        out[sel] = min(1.0, imp[sel].sum() / e) if e > 0 else 1.0
    return out


CapFractions = Callable[[pd.DataFrame, pd.Index, np.ndarray], np.ndarray]


def rebuild_prices(
    frame: pd.DataFrame,
    terms: SupplierTerms,
    cap_fractions: CapFractions = annual_cap_fractions,
) -> pd.DataFrame:
    """Per quarter ``(import_actual, export_actual)`` from market price and terms.

    A quarter without a market price, or whose local year has no energy tax in
    ``terms``, gets NaN (it can be neither rebuilt nor checked).
    """
    idx = frame.index
    local = idx.tz_convert("Europe/Amsterdam") if idx.tz is not None else idx
    years = pd.Index(local.year)
    post = np.asarray(local.date >= terms.rules_from)
    market = frame[MARKET_COLUMN].to_numpy(dtype=float)
    imp = np.full(len(frame), np.nan)
    exp = np.full(len(frame), np.nan)
    feed_in = np.full(len(frame), np.nan)
    for year in np.unique(years):
        tax = terms.energy_tax_eur_kwh.get(int(year))
        base = (years == year) & ~np.isnan(market)
        if tax is None or not base.any():
            continue
        common = {
            "energy_tax": tax,
            "purchase_margin": terms.purchase_margin_eur_kwh,
            "export_adjustment": terms.export_adjustment_eur_kwh,
            "vat": terms.vat,
        }
        for is_post in (False, True):
            sel = base & (post == is_post)
            if not sel.any():
                continue
            if is_post:
                kwargs = {
                    **common,
                    "export_tax_refund": terms.export_tax_refund_eur_kwh,
                    "export_floor": terms.export_floor_eur_kwh,
                    "feed_in_fee": terms.feed_in_fee_eur_kwh,
                    "export_floor_fraction": terms.export_floor_fraction,
                }
            else:
                kwargs = common  # supplier feed-in price: no refund, fee or floor
            i, e = _shared_quarter_prices(market[sel], kwargs)
            imp[sel], exp[sel] = i, e
    pre = ~post & ~np.isnan(imp)
    if pre.any():  # net metering: the credited share is paid at the import price
        f = cap_fractions(frame, years, pre)
        feed_in[pre] = exp[pre]
        exp[pre] = f[pre] * imp[pre] + (1.0 - f[pre]) * feed_in[pre]
    return pd.DataFrame(
        {"import_eur_kwh_actual": imp, "export_eur_kwh_actual": exp}, index=idx
    )


def check_price_parity(
    frame: pd.DataFrame,
    terms: SupplierTerms,
    tolerance: float = PRICE_TOLERANCE_EUR_KWH,
    cap_fractions: CapFractions = annual_cap_fractions,
) -> pd.DataFrame:
    """Used vs. rebuilt prices per quarter, with the deltas and ``price_parity_ok``.

    ``*_delta`` is used minus actual. ``price_delta`` is the larger absolute
    delta. A quarter missing a used or an actual price is not ok (NaN delta).
    """
    actual = rebuild_prices(frame, terms, cap_fractions)
    out = pd.DataFrame(index=frame.index)
    for c in USED_COLUMNS:
        out[c] = frame[c].astype(float) if c in frame else np.nan
    out["import_eur_kwh_actual"] = actual["import_eur_kwh_actual"]
    out["export_eur_kwh_actual"] = actual["export_eur_kwh_actual"]
    out["import_delta"] = out["import_eur_kwh_used"] - out["import_eur_kwh_actual"]
    out["export_delta"] = out["export_eur_kwh_used"] - out["export_eur_kwh_actual"]
    out["price_delta"] = (
        out[["import_delta", "export_delta"]].abs().max(axis=1, skipna=False)
    )
    out["price_parity_ok"] = (
        (out["price_delta"] <= tolerance + _EPS).fillna(False).astype(bool)
    )
    return out[list(PRICE_COLUMNS)]


def price_summary(prices: pd.DataFrame) -> dict:
    """Counts and the largest delta only (no per-quarter values)."""
    unpriced = prices["price_delta"].isna()
    delta = prices["price_delta"].dropna()
    return {
        "quarters_checked": int((~unpriced).sum()),
        "quarters_unpriced": int(unpriced.sum()),
        "quarters_parity_failed": int((~unpriced & ~prices["price_parity_ok"]).sum()),
        "price_delta_max_eur_kwh": round(float(delta.max()), 6) if len(delta) else None,
    }
