"""Tariff model: derives import and export prices from the raw day-ahead spot price."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from .frame import DT_H


@dataclass(frozen=True)
class TariffParams:
    """Tariff parameters (EUR/kWh unless noted).

    Frank Energie import markup 0.015 excl. VAT (0.01815 incl.) is verified against
    Frank's ``allInPrice`` (2026-12-01, 5 decimals). The 2027 energy tax is a
    PROPOSAL (ASSUMPTION), the 2026 value is the enacted one.

    import = (spot + import_markup + energy_tax) * (1 + vat)
    export = (spot + export_markup [if export_apply_markup]) * (1 + vat [if export_apply_vat])

    With ``net_metering`` (2026 scenario) exported kWh are, per calendar year, valued
    at the import price instead of the export price, up to the imported volume.
    """

    import_markup_eur_kwh: float = 0.015  # verified, excl. VAT
    energy_tax_eur_kwh: float = 0.0880  # excl. VAT; 2027 value is a PROPOSAL (ASSUMPTION)
    vat: float = 0.21  # ASSUMPTION
    export_markup_eur_kwh: float = 0.0182  # added to spot on export (no tax, no VAT)
    export_apply_markup: bool = True  # ASSUMPTION
    export_apply_vat: bool = False  # ASSUMPTION no VAT on export
    net_metering: bool = False  # ASSUMPTION False = 2027 scenario
    # Not controllable by a strategy; identical for every strategy (default 0).
    fixed_cost_eur_day: float = 0.0  # ASSUMPTION supplier fixed costs
    tax_reduction_eur_day: float = 0.0  # ASSUMPTION annual tax reduction per day

    @classmethod
    def scenario(cls, name: str, **overrides) -> "TariffParams":
        if name == "2027":
            base = cls()
        elif name == "2026":
            base = cls(energy_tax_eur_kwh=0.0916, net_metering=True)
        else:
            raise ValueError(f"unknown scenario {name!r} (use '2026' or '2027')")
        return replace(base, **overrides)

    def import_price(self, spot):
        return (spot + self.import_markup_eur_kwh + self.energy_tax_eur_kwh) * (1 + self.vat)

    def export_price(self, spot):
        price = spot + (self.export_markup_eur_kwh if self.export_apply_markup else 0.0)
        return price * (1 + self.vat) if self.export_apply_vat else price

    def netting_gain(self, spot):
        """Extra value per netted kWh: import price minus export price."""
        return self.import_price(spot) - self.export_price(spot)

    def net_metering_credit(self, years, imp_kw, exp_kw, p_imp, p_exp) -> float:
        """Annual netting credit in EUR (0 unless ``net_metering``).

        Per calendar year the exported energy is netted proportionally up to the
        imported energy: ``f = min(1, import_kWh / export_kWh)`` and the credit is
        ``f * sum(export_kWh_t * (import_price_t - export_price_t))``.
        """
        if not self.net_metering:
            return 0.0
        df = pd.DataFrame(
            {
                "y": np.asarray(years),
                "imp": np.asarray(imp_kw) * DT_H,
                "exp": np.asarray(exp_kw) * DT_H,
                "gain": np.asarray(exp_kw) * DT_H * (np.asarray(p_imp) - np.asarray(p_exp)),
            }
        )
        total = 0.0
        for _, g in df.groupby("y"):
            exp = g["exp"].sum()
            if exp > 0:
                total += min(1.0, g["imp"].sum() / exp) * g["gain"].sum()
        return float(total)

    def fixed_costs(self, n_days: float) -> float:
        return float(n_days * (self.fixed_cost_eur_day - self.tax_reduction_eur_day))
