"""Battery parameters and the pure conversion functions of the battery physics."""

from __future__ import annotations

from dataclasses import dataclass

INF = float("inf")


@dataclass(frozen=True)
class BatteryParams:
    """Battery model parameters.

    ASSUMPTION: every default below is a placeholder to be replaced by measured /
    datasheet values of the real system (AlphaESS).

    Efficiencies are piecewise constant per AC power band: ``((upper_kw, eff), ...)``
    ordered by ascending ``upper_kw``; a band covers ``(previous_upper, upper]``.
    Charging: stored DC = AC * eff.  Discharging: delivered AC = DC * eff.
    """

    capacity_kwh: float = 21.6  # ASSUMPTION usable capacity (reference install, CHANGELOG.md)
    max_charge_kw: float = 10.0  # ASSUMPTION unverified test-fixture value
    max_discharge_kw: float = 10.0  # ASSUMPTION unverified test-fixture value
    charge_eff_bands: tuple = ((0.5, 0.89), (INF, 0.94))  # ASSUMPTION RT ~0.79 low / ~0.88 mid
    discharge_eff_bands: tuple = ((0.5, 0.89), (INF, 0.94))  # ASSUMPTION RT ~0.79 low / ~0.88 mid
    standby_w: float = 40.0  # ASSUMPTION constant AC draw while installed (const.py:331)
    soc_min_frac: float = 0.20  # ASSUMPTION fraction of usable capacity (4.32 kWh floor)
    soc_max_frac: float = 1.0  # ASSUMPTION
    initial_soc_frac: float = 0.5  # ASSUMPTION
    degradation_eur_kwh: float = 0.04  # ASSUMPTION EUR/kWh DC discharged; sensitivity 0.01-0.07
    # Shared AC limit (kW) of a DC-coupled hybrid inverter: PV minus battery charge plus battery
    # discharge, as seen at the AC port, stays within +-limit. ``None`` = no shared limit (the
    # battery and PV are then independent, the behaviour before this field existed).
    inverter_ac_kw: float | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.soc_min_frac < self.soc_max_frac <= 1:
            raise ValueError("need 0 <= soc_min_frac < soc_max_frac <= 1")
        if not self.soc_min_frac <= self.initial_soc_frac <= self.soc_max_frac:
            raise ValueError("initial_soc_frac outside SoC limits")
        if self.inverter_ac_kw is not None and not self.inverter_ac_kw > 0:
            raise ValueError("inverter_ac_kw must be > 0 (or None for no shared limit)")
        for bands in (self.charge_eff_bands, self.discharge_eff_bands):
            uppers = [u for u, _ in bands]
            if not bands or uppers != sorted(uppers) or any(not 0 < e <= 1 for _, e in bands):
                raise ValueError("efficiency bands must be ascending with 0 < eff <= 1")

    @property
    def soc_min_kwh(self) -> float:
        return self.soc_min_frac * self.capacity_kwh

    @property
    def soc_max_kwh(self) -> float:
        return self.soc_max_frac * self.capacity_kwh

    @property
    def initial_soc_kwh(self) -> float:
        return self.initial_soc_frac * self.capacity_kwh

    @property
    def standby_kw(self) -> float:
        return self.standby_w / 1000.0

    def lp_efficiency(self, mode: str = "top") -> tuple[float, float]:
        """Constant (charge, discharge) efficiencies used by the LP simplification."""
        if mode == "top":
            return self.charge_eff_bands[-1][1], self.discharge_eff_bands[-1][1]
        if mode == "mean":
            return (
                sum(e for _, e in self.charge_eff_bands) / len(self.charge_eff_bands),
                sum(e for _, e in self.discharge_eff_bands) / len(self.discharge_eff_bands),
            )
        raise ValueError(f"unknown lp efficiency mode {mode!r}")


def band_efficiency(bands: tuple, p_kw: float) -> float:
    """Efficiency for AC power magnitude ``p_kw`` (> 0)."""
    for upper, eff in bands:
        if p_kw <= upper:
            return eff
    return bands[-1][1]


def max_ac_for_dc(bands: tuple, dc_kw: float, charging: bool) -> float:
    """Largest AC power whose DC counterpart does not exceed ``dc_kw``.

    Charging: ``dc = ac * eff`` (monotone). Discharging: ``dc = ac / eff`` (jumps
    down at a band edge, so all bands are tried and the largest valid AC wins).
    """
    if dc_kw <= 0:
        return 0.0
    best = 0.0
    lower = 0.0
    for upper, eff in bands:
        ac = min(upper, dc_kw / eff if charging else dc_kw * eff)
        if ac > lower:
            best = max(best, ac)
        lower = upper
    return best
