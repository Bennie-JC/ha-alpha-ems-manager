"""One effective trade hurdle instead of stacked margins.

The legacy settings carry a fixed gain per planning run
(``minimum_trade_gain_eur``) and a grid-charge margin per kWh next to battery
wear. Added up they count the same risk several times. Here they collapse into
one per-kWh term on grid-sourced charging: the hurdle plus the wear the LP
already charges per charged kWh equals ``max(margin, wear)``, never a sum.
"""

from __future__ import annotations


def wear_dc_from_ac_option(
    option_eur_per_ac_kwh: float, eta_charge: float, eta_discharge: float
) -> float:
    """Convert the legacy wear option into the LP's DC-discharge-side wear.

    Legacy charges ``option * (charge_ac + discharge_ac)``. Per DC kWh cycled
    that is ``option * (1 / eta_charge + eta_discharge)``, applied once on the
    discharge side, which is where the LP counts wear.
    """
    if not (0 < eta_charge <= 1 and 0 < eta_discharge <= 1):
        raise ValueError("efficiencies must lie in (0, 1]")
    return max(0.0, option_eur_per_ac_kwh) * (eta_discharge + 1.0 / eta_charge)


def _per_kwh_trade(min_trade_gain_eur: float, cycle_kwh: float) -> float:
    # Deliberate approximation: the fixed per-run gain spread over one full
    # usable cycle (``cycle_kwh`` = ``BatterySpec.usable_kwh``).
    if cycle_kwh <= 0:
        raise ValueError("cycle_kwh must be > 0")
    return min_trade_gain_eur / cycle_kwh


def _check(*values: float) -> None:
    if any(v < 0 for v in values):
        raise ValueError("margins, wear and gain must be >= 0")


def effective_hurdle(
    min_trade_gain_eur: float,
    cycle_kwh: float,
    grid_charge_margin_eur_kwh: float,
    wear_eur_per_dc_kwh: float,
    eta_charge: float,
) -> float:
    """Extra cost (EUR per AC kWh charged from the grid) on top of wear."""
    _check(min_trade_gain_eur, grid_charge_margin_eur_kwh, wear_eur_per_dc_kwh)
    if not 0 < eta_charge <= 1:
        raise ValueError("eta_charge must lie in (0, 1]")
    margin = max(
        _per_kwh_trade(min_trade_gain_eur, cycle_kwh), grid_charge_margin_eur_kwh
    )
    return max(0.0, margin - wear_eur_per_dc_kwh * eta_charge)


def charge_net_benefit_eur(
    charge_ac_kwh: float,
    charge_cost_eur_per_kwh: float,
    discharge_value_eur_per_kwh: float,
    wear_eur_per_dc_kwh: float,
    eta_charge: float,
    eta_discharge: float,
) -> float:
    """Expected net benefit (EUR) of one grid-charge run.

    Discharge value of the energy that comes back out, minus the cost of the
    AC energy bought. Wear is counted once, on the stored DC kWh
    (``charged_ac * eta_charge``), exactly as :func:`effective_hurdle` does.
    """
    _check(
        charge_ac_kwh,
        charge_cost_eur_per_kwh,
        discharge_value_eur_per_kwh,
        wear_eur_per_dc_kwh,
    )
    if not 0 < eta_charge <= 1 or not 0 < eta_discharge <= 1:
        raise ValueError("efficiencies must lie in (0, 1]")
    stored_dc = charge_ac_kwh * eta_charge
    delivered_ac = stored_dc * eta_discharge
    return (
        delivered_ac * discharge_value_eur_per_kwh
        - charge_ac_kwh * charge_cost_eur_per_kwh
        - wear_eur_per_dc_kwh * stored_dc
    )


def charge_net_benefit_ok(net_eur: float, min_net_eur: float) -> bool:
    """True when the run clears the minimum; ``min_net_eur <= 0`` is off."""
    return min_net_eur <= 0 or net_eur >= min_net_eur


def explain(
    min_trade_gain_eur: float,
    cycle_kwh: float,
    grid_charge_margin_eur_kwh: float,
    wear_eur_per_dc_kwh: float,
    eta_charge: float,
    hold_threshold_eur_kwh: float = 0.0,
    export_margin_eur_kwh: float = 0.0,
) -> str:
    """Name the binding margin.

    One of ``trade_gain``, ``grid_charge_margin``, ``wear``, ``hold_threshold``
    or ``export_margin``. The hold threshold (per kWh stored) and the export
    margin (per kWh exported) bind when they exceed every margin of the
    grid-charge hurdle; the hold threshold wins a tie. Returns ``none`` when
    every margin is zero.
    """
    _check(hold_threshold_eur_kwh, export_margin_eur_kwh)
    hurdle = effective_hurdle(
        min_trade_gain_eur,
        cycle_kwh,
        grid_charge_margin_eur_kwh,
        wear_eur_per_dc_kwh,
        eta_charge,
    )
    trade = _per_kwh_trade(min_trade_gain_eur, cycle_kwh)
    wear = wear_eur_per_dc_kwh * eta_charge
    base = max(trade, grid_charge_margin_eur_kwh, wear)
    if max(base, hold_threshold_eur_kwh, export_margin_eur_kwh) <= 0:
        return "none"
    if (
        hold_threshold_eur_kwh > base
        and hold_threshold_eur_kwh >= export_margin_eur_kwh
    ):
        return "hold_threshold"
    if export_margin_eur_kwh > base:
        return "export_margin"
    if hurdle <= 0:
        return "wear"
    return "trade_gain" if trade >= grid_charge_margin_eur_kwh else "grid_charge_margin"


def charge_gain_per_ac_kwh(
    charge_price: float,
    discharge_price: float,
    eta_charge: float,
    eta_discharge: float,
    wear_eur_per_dc_kwh: float,
) -> float:
    """Net EUR per AC kWh charged now and discharged at ``discharge_price``.

    The spread after round-trip efficiency and wear; positive means the charge
    pays for itself. Used to let a small charge block through when it does.
    """
    if not (0 < eta_charge <= 1 and 0 < eta_discharge <= 1):
        raise ValueError("efficiencies must lie in (0, 1]")
    return (
        discharge_price * eta_charge * eta_discharge
        - charge_price
        - max(0.0, wear_eur_per_dc_kwh) * eta_charge
    )


def effective_export_margin(
    configured_eur_kwh: float, per_step_eur_kwh: float = 0.0
) -> float:
    """Export margin (EUR per AC kWh of battery export) for one step.

    The single ``max`` of the configured margin and any per-step margin, never
    a sum; no wear is added on top (the LP already charges wear per kWh).
    """
    _check(configured_eur_kwh, per_step_eur_kwh)
    return max(configured_eur_kwh, per_step_eur_kwh)
