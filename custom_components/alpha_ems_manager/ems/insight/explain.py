"""Structured, translatable explanation of one planned step (pure Python).

Derived from the step's actions, the stored-energy shadow price and the
binding constraint names of a ``PlanResult``; nothing is re-solved. Only
keys and numbers are returned, the text is a translation concern.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ..optimizer.result import PlanResult, StepPlan


class Action(StrEnum):
    CHARGE = "charge"
    DISCHARGE = "discharge"
    HOLD = "hold"
    CURTAIL = "curtail"
    SELF_CONSUME = "self_consume"


REASON_KEYS: tuple[str, ...] = (
    "charge_cheap_vs_future",
    "charge_pv_surplus",
    "discharge_high_price",
    "self_consume_flat_price",
    "hold_value_above_price",
    "hold_no_spread",
    "curtail_negative_price",
    "curtail_export_limit",
    "curtail_no_room",
    "limited_by_soc_bound",
    # Runner-produced (``LiveSelector``), never returned by ``explain_step``.
    "blocked_unconfirmed_tariffs",
    "reserve_recovery_buy",
    "precautionary_buy_blocked",
    "below_minimum_delivery",
    "below_reserve",
    "purchase_without_reason",
    "reserve_source_fresh",
    "reserve_source_last_good",
    "reserve_source_fallback",
    "lp_not_steering",
    "holding_benefit",
    "held_at_reserve",
    # Plan-side: a planned hold that is not executed (worth nothing or refused).
    "hold_not_executed_no_benefit",
    # ... or refused because the daily write budget is spent.
    "hold_not_executed_write_budget",
)


@dataclass(frozen=True)
class Explanation:
    action: Action
    reason_key: str
    params: tuple[tuple[str, float], ...]
    binding: tuple[str, ...]
    #: Recovery mode (``normal``, ``elevated_risk``, ``outage_imminent``) of a
    #: ``reserve_recovery_buy`` reason; ``None`` for every other reason.
    mode: str | None = None


def _action(s: StepPlan, eps_kwh: float) -> Action:
    if s.curtailed_kwh > eps_kwh:
        return Action.CURTAIL
    if s.charge_ac_kwh > eps_kwh:
        return Action.CHARGE
    if s.discharge_ac_kwh > eps_kwh:
        return Action.DISCHARGE
    return Action.HOLD


def explain_step(
    result: PlanResult,
    step: int = 0,
    *,
    import_price: float,
    export_price: float,
    spread_eps: float = 0.005,
    eps_kwh: float = 1e-3,
    recovery_mode: str | None = None,
    eta_discharge: float = 1.0,
    wear_eur_per_dc_kwh: float = 0.0,
) -> Explanation:
    """Explain why ``result.steps[step]`` does what it does (first match wins).

    ``eta_discharge`` and ``wear_eur_per_dc_kwh`` convert the AC import price to
    the DC basis of the stored-energy value for the hold label; the defaults
    keep the unconverted comparison.

    With ``recovery_mode`` set, the step is a recovery row: a grid charge is
    ``reserve_recovery_buy`` carrying that mode, never ``charge_cheap_vs_future``.
    """
    s = result.steps[step]
    action = _action(s, eps_kwh)
    lam = s.stored_energy_value_eur_kwh
    binding = tuple(s.binding)
    price = (("price", import_price), ("value", lam))
    # lam is a DC value (includes discharge efficiency and wear); compare it
    # with the import price converted to the same DC basis.
    price_dc = import_price * eta_discharge - wear_eur_per_dc_kwh

    def out(key: str, params: tuple[tuple[str, float], ...] = ()) -> Explanation:
        return Explanation(action, key, params, binding)

    if action is Action.CURTAIL:
        if export_price < 0:
            return out("curtail_negative_price", (("price", export_price),))
        if "export_limit" in binding:
            return out("curtail_export_limit")
        return out("curtail_no_room")
    if action is Action.CHARGE:
        # Label by charge source, not by net PV versus load: any grid-bought
        # energy (StepPlan.grid_charge_kwh) is the economic decision to
        # explain; otherwise the charge came from PV.
        if s.grid_charge_kwh > eps_kwh and recovery_mode is not None:
            return Explanation(
                action, "reserve_recovery_buy", price, binding, recovery_mode
            )
        if s.grid_charge_kwh > eps_kwh:
            return out("charge_cheap_vs_future", price)
        return out("charge_pv_surplus")
    if action is Action.DISCHARGE:
        # No euro advantage over buying: the battery only covers own use.
        if abs(price_dc - lam) <= spread_eps:
            return out("self_consume_flat_price", price)
        return out("discharge_high_price", price)
    if "soc_max" in binding or "soc_min" in binding:
        return out("limited_by_soc_bound")
    if abs(price_dc - lam) <= spread_eps:
        return out("hold_no_spread", price)
    if lam > price_dc:
        return out("hold_value_above_price", price)
    return out("hold_no_spread", price)


def holding_benefit_explanation(
    action: Action, benefit_eur: float | None
) -> Explanation | None:
    """The ``holding_benefit`` reason, only while holding earns a positive euro figure.

    Runner-produced: ``explain_step`` never returns it. ``None`` for any other
    action, an unknown benefit or a benefit of zero or less.
    """
    if action is not Action.HOLD or benefit_eur is None or benefit_eur <= 0:
        return None
    return Explanation(action, "holding_benefit", (("benefit", benefit_eur),), ())
