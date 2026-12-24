"""NL/EN text of the current decision with its euro benefit (pure Python).

The step costs come from the LP plan of the current quarter: the chosen step
versus the same quarter with the battery idle. Wear and the stored-energy
value (the LP's own shadow price) are model values, so the figure is always
called an estimate, and it is never shown on unconfirmed tariffs.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..optimizer.result import StepPlan
from ..tariffs.assessment import TariffAssessment
from .decision_benefit import ActionCost, DecisionBenefit, decision_benefit
from .explain import Action
from .recovery_label import RecoveryStep

#: Home Assistant states are limited to 255 characters.
MAX_STATE_CHARS = 255

#: Explanation of the diagnostics figure ``trading_gain_vs_self_consumption_eur``.
TRADING_GAIN_TEXT_EN = (
    "EUR gain of the plan over plain self-consumption (no grid charging, no "
    "export arbitrage), net of battery wear and conversion losses (estimate)."
)
TRADING_GAIN_TEXT_NL = (
    "Winst in EUR van de planning ten opzichte van gewoon zelfverbruik (geen "
    "laden van het net, geen export-arbitrage), na aftrek van batterijslijtage "
    "en omzettingsverliezen (schatting)."
)

HOLD_ALTERNATIVE = "hold"
_EPS_KWH = 1e-3


@dataclass(frozen=True)
class DecisionExplanation:
    """Both texts and the attribute values; the sensor picks the language."""

    action: str
    text_en: str
    text_nl: str
    benefit_eur: float | None
    alternative: str
    tariffs_confirmed: bool
    reasons: tuple[str, ...]
    #: Step-0 money terms in EUR; ``None`` when no figure may be claimed.
    chosen_cost_eur: float | None = None
    alternative_cost_eur: float | None = None
    #: Recovery mode, active reserve level and its source; ``None`` when no
    #: reserve level is known (reserve off).
    recovery_mode: str | None = None
    reserve_level: str | None = None
    level_source: str | None = None
    #: True when the battery is held at the emergency reserve (display only).
    held_at_reserve: bool = False


#: LP actions that the held-at-reserve state replaces (one shared rule).
HELD_OVERRIDE_ACTIONS = frozenset({Action.DISCHARGE, Action.SELF_CONSUME})


_ACTION_EN = {
    Action.CHARGE: "charging the battery",
    Action.DISCHARGE: "discharging the battery",
    Action.HOLD: "holding the battery",
    Action.CURTAIL: "curtailing solar power",
    Action.SELF_CONSUME: "discharging the battery for own consumption",
}
_ACTION_NL = {
    Action.CHARGE: "de batterij laden",
    Action.DISCHARGE: "de batterij ontladen",
    Action.HOLD: "de batterij vasthouden",
    Action.CURTAIL: "zonnestroom begrenzen",
    Action.SELF_CONSUME: "de batterij ontlaadt voor eigen verbruik",
}
_ALT_EN = {HOLD_ALTERNATIVE: "leaving the battery idle"}
_ALT_NL = {HOLD_ALTERNATIVE: "de batterij ongebruikt laten"}


def step_costs(
    step: StepPlan,
    *,
    soc0_kwh: float,
    import_price: float,
    export_price: float,
    wear_eur_per_ac_kwh: float,
) -> tuple[ActionCost, ActionCost]:
    """Chosen and battery-idle costs of one plan step, same LP prices.

    The idle alternative takes the battery flow out of the grid balance; the
    chosen step also carries the stored-energy value of its SoC change.
    """
    net_grid = step.import_kwh - step.export_kwh
    chosen = ActionCost(
        "plan",
        import_cost_eur=step.import_kwh * import_price,
        export_revenue_eur=step.export_kwh * export_price,
        wear_eur=step.discharge_ac_kwh * wear_eur_per_ac_kwh,
        terminal_value_eur=step.stored_energy_value_eur_kwh * (step.soc_kwh - soc0_kwh),
    )
    idle_net = net_grid - step.charge_ac_kwh + step.discharge_ac_kwh
    idle = ActionCost(
        HOLD_ALTERNATIVE,
        import_cost_eur=max(idle_net, 0.0) * import_price,
        export_revenue_eur=max(-idle_net, 0.0) * export_price,
    )
    return chosen, idle


def _euro(value: float, lang: str) -> str:
    text = f"{abs(value):.2f}"
    return "€" + (text.replace(".", ",") if lang == "nl" else text)


def _text(
    action: Action,
    benefit: DecisionBenefit,
    assessment: TariffAssessment,
    lang: str,
    recovery: RecoveryStep | None = None,
) -> str:
    nl = lang == "nl"
    now = (_ACTION_NL if nl else _ACTION_EN)[action]
    if recovery is not None and action is Action.CHARGE:
        return (
            f"Nu: {now}. Deze lading herstelt de reserve tot de ondergrens."
            if nl
            else f"Now: {now}. This charge restores the reserve to the floor."
        )
    if not assessment.confirmed:
        return (
            f"Nu: {now}. De prijzen zijn niet bevestigd, dus er is geen "
            "eurovoordeel berekend."
            if nl
            else f"Now: {now}. Prices are not confirmed, so no euro benefit "
            "is calculated."
        )
    if benefit.benefit_eur is None:
        return (
            f"Nu: {now}. Geen eurovoordeel beschikbaar."
            if nl
            else f"Now: {now}. No euro benefit available."
        )
    alts = _ALT_NL if nl else _ALT_EN
    alt = alts.get(benefit.alternative, benefit.alternative)
    amount = _euro(benefit.benefit_eur, lang)
    if benefit.benefit_eur < 0:
        return (
            f"Nu: {now}. Geschat {amount} slechter dan {alt} (schatting)."
            if nl
            else f"Now: {now}. Estimated {amount} worse than {alt} (estimate)."
        )
    return (
        f"Nu: {now}. Geschat voordeel {amount} ten opzichte van {alt} "
        "(schatting, op basis van de planning)."
        if nl
        else f"Now: {now}. Estimated benefit {amount} versus {alt} "
        "(estimate, based on the plan)."
    )


def explain_decision(
    action: Action,
    step: StepPlan,
    assessment: TariffAssessment,
    *,
    soc0_kwh: float,
    import_price: float,
    export_price: float,
    wear_eur_per_ac_kwh: float,
    recovery: RecoveryStep | None = None,
) -> DecisionExplanation:
    """Explain the plan's current step; texts never exceed the state limit.

    A ``self_consume`` action is the inverter's own discharge for the house
    load: no command and no alternative to compare against.
    """
    chosen, idle = step_costs(
        step,
        soc0_kwh=soc0_kwh,
        import_price=import_price,
        export_price=export_price,
        wear_eur_per_ac_kwh=wear_eur_per_ac_kwh,
    )
    # Holding has no other alternative to compare against.
    alternatives = [] if action in (Action.HOLD, Action.SELF_CONSUME) else [idle]
    benefit = decision_benefit(chosen, alternatives, assessment)
    is_recovery = recovery is not None and action is Action.CHARGE
    show = benefit.benefit_eur is not None and not is_recovery
    texts = {
        lang: _text(action, benefit, assessment, lang, recovery)[:MAX_STATE_CHARS]
        for lang in ("en", "nl")
    }
    return DecisionExplanation(
        action=action.value,
        text_en=texts["en"],
        text_nl=texts["nl"],
        benefit_eur=round(benefit.benefit_eur, 2) if show else None,
        alternative=benefit.alternative,
        tariffs_confirmed=assessment.confirmed,
        reasons=benefit.reasons,
        chosen_cost_eur=round(chosen.cost_eur, 4) if show else None,
        alternative_cost_eur=(
            round(chosen.cost_eur + benefit.benefit_eur, 4) if show else None
        ),
    )


def explain_held_at_reserve(
    next_moment: str | None = None, *, tariffs_confirmed: bool = False
) -> DecisionExplanation:
    """Explain a battery that is held at the emergency reserve.

    ``next_moment`` is a local time label of the next executable charge or
    discharge command target; it is left out of the texts when ``None``.
    """
    en = (
        "Now: the battery is held at the emergency reserve; the house runs on "
        "grid and solar power."
    )
    nl = (
        "Nu: de batterij wordt vastgehouden op de noodreserve; het huis draait "
        "op net en zonnestroom."
    )
    if next_moment:
        en += f" Next planned battery action: {next_moment}."
        nl += f" Volgende geplande batterijactie: {next_moment}."
    return DecisionExplanation(
        action=Action.HOLD.value,
        text_en=en[:MAX_STATE_CHARS],
        text_nl=nl[:MAX_STATE_CHARS],
        benefit_eur=None,
        alternative=HOLD_ALTERNATIVE,
        tariffs_confirmed=tariffs_confirmed,
        reasons=(),
        held_at_reserve=True,
    )


_REFUSED_PHRASE_EN = {
    "precautionary_buy_blocked": (
        "the planned top-up is too small to buy while the reserve is already met"
    ),
    "purchase_without_reason": "buying has no financial reason",
}
_REFUSED_PHRASE_NL = {
    "precautionary_buy_blocked": (
        "de geplande bijlading is te klein om in te kopen nu de reserve al op peil is"
    ),
    "purchase_without_reason": "inkopen heeft geen financiële reden",
}


def explain_refused_charge(
    reason: str | None, *, tariffs_confirmed: bool = False
) -> DecisionExplanation:
    """Explain a planned charge that execution refused (display only).

    ``reason`` is ``decision.refusal or decision.reason``; the texts use a human
    phrase, never the raw key. An unknown reason gets a generic phrase.
    """
    en = _REFUSED_PHRASE_EN.get(reason or "", "the plan is not executed")
    nl = _REFUSED_PHRASE_NL.get(reason or "", "het plan wordt niet uitgevoerd")
    return DecisionExplanation(
        action=Action.HOLD.value,
        text_en=f"Now: holding. The planned charge is not executed: {en}."[
            :MAX_STATE_CHARS
        ],
        text_nl=f"Nu: vasthouden. De geplande lading wordt niet uitgevoerd: {nl}."[
            :MAX_STATE_CHARS
        ],
        benefit_eur=None,
        alternative=HOLD_ALTERNATIVE,
        tariffs_confirmed=tariffs_confirmed,
        reasons=(),
    )


def explain_native_mode(reserve_held: bool | None = None) -> DecisionExplanation:
    """Explain that the inverter runs its own mode and the EMS does not steer.

    ``reserve_held`` is the fresh read-back verdict of the managed reserve;
    ``held_at_reserve`` is only True when it is True.
    """
    return DecisionExplanation(
        action="native",
        text_en=(
            "Now: the inverter runs its own mode; the EMS is not steering the battery."
        ),
        text_nl=(
            "Nu: de omvormer draait in zijn eigen modus; het EMS stuurt de "
            "batterij niet aan."
        ),
        benefit_eur=None,
        alternative=HOLD_ALTERNATIVE,
        tariffs_confirmed=False,
        reasons=(),
        held_at_reserve=reserve_held is True,
    )


def with_holding_benefit(text: str, benefit_eur: float | None, lang: str) -> str:
    """Append the holding benefit to ``text``; unchanged unless it is positive."""
    if benefit_eur is None or benefit_eur <= 0:
        return text
    amount = _euro(benefit_eur, lang)
    note = (
        f"Vasthouden levert geschat {amount} op ten opzichte van direct "
        "eigen verbruik (schatting)."
        if lang == "nl"
        else f"Holding is estimated to earn {amount} versus plain "
        "self-consumption (estimate)."
    )
    room = MAX_STATE_CHARS - len(note) - 1
    if room <= 0:
        return note[:MAX_STATE_CHARS]
    return f"{text[:room]} {note}"
