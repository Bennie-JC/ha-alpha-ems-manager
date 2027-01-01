"""NL/EN text of the current decision with its euro benefit (pure Python).

The step costs come from the LP plan of the current quarter: the chosen step
versus the same quarter with the battery idle. Wear and the stored-energy
value (the LP's own shadow price) are model values, so the figure is always
called an estimate, and it is never shown on unconfirmed tariffs.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from ..optimizer.result import StepPlan
from ..tariffs.assessment import TariffAssessment
from .decision_benefit import (
    NO_ALTERNATIVE_REASON,
    RECOVERY_REASON,
    ActionCost,
    DecisionBenefit,
    decision_benefit,
)
from .explain import Action
from .recovery_label import RecoveryStep

#: Home Assistant states are limited to 255 characters.
MAX_STATE_CHARS = 255

#: Explanation of the diagnostics figure ``trading_gain_vs_self_consumption_eur``.
TRADING_GAIN_TEXT_EN = (
    "EUR gain of the plan over plain self-consumption (no grid charging, no "
    "export arbitrage), net of battery wear and conversion losses (estimate). "
    "The figure includes the value of the end-of-horizon SoC; it is not the sum "
    "of the plan's charge and discharge rows."
)
TRADING_GAIN_TEXT_NL = (
    "Winst in EUR van de planning ten opzichte van gewoon zelfverbruik (geen "
    "laden van het net, geen export-arbitrage), na aftrek van batterijslijtage "
    "en omzettingsverliezen (schatting). "
    "De waarde van de eind-SoC aan het einde van de horizon zit in het bedrag; "
    "het is niet de som van de laad- en ontlaadrijen van het plan."
)

#: Explanation of ``plan_terminal_share`` (placeholders: share, breakeven). The
#: share is terminal value over plan gain; it does not say the gain is built
#: from the terminal value (plan and reference use the same terminal value).
TERMINAL_SHARE_TEXT_EN = (
    "The end-of-horizon valuation is {share} times the plan gain. A share well "
    "above 1 means a modest change in the assumed later prices could remove "
    "the gain (the gain is not built from that valuation). A kWh stored at "
    "the plan end breaks even at an avoided import price of {breakeven} EUR "
    "per kWh AC (approximate)."
)
TERMINAL_SHARE_TEXT_NL = (
    "De waardering aan het einde van de horizon is {share} keer de "
    "planwinst. Een aandeel ruim boven 1 betekent dat een bescheiden "
    "verandering in de aangenomen latere prijzen de winst kan wegnemen (de "
    "winst is niet opgebouwd uit die waardering). Een kWh die aan het einde "
    "van het plan is opgeslagen is quitte bij een vermeden inkoopprijs van "
    "{breakeven} EUR per kWh AC (bij benadering)."
)

HOLD_ALTERNATIVE = "hold"
#: Display name of the alternative to a hold: discharging in this quarter.
DISCHARGE_NOW_ALTERNATIVE = "discharge_now"
#: Action wording key of a hold that waits for a better price tomorrow.
HOLD_FOR_TOMORROW = "hold_for_tomorrow"
SELF_CONSUME_ALTERNATIVE = "self_consume"
#: Names ``rejected_alternatives`` can return.
BEST_ALTERNATIVE_NAMES = (
    HOLD_ALTERNATIVE,
    SELF_CONSUME_ALTERNATIVE,
    DISCHARGE_NOW_ALTERNATIVE,
)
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
    #: Cheapest rejected feasible alternative (display only; never a gate input).
    best_alternative: str | None = None
    best_alternative_benefit_eur: float | None = None
    best_alternative_cost_eur: float | None = None
    best_alternative_reason: str | None = None
    #: Complete texts (display only). Empty means "same as ``text_*``".
    text_full_en: str = ""
    text_full_nl: str = ""
    #: Display-only values of a hold, mapped in the sensor attributes only.
    #: NEVER a gate input: execution code reads ``benefit_eur``, ``reasons``
    #: and ``alternative`` above, which stay untouched. ``display_alternative``
    #: being set (not None) means the four ``display_*`` values replace them.
    display_benefit_eur: float | None = None
    display_alternative: str | None = None
    display_alternative_cost_eur: float | None = None
    display_chosen_cost_eur: float | None = None
    display_reasons: tuple[str, ...] | None = None


def full_text(explanation: DecisionExplanation, lang: str) -> str:
    """Complete text of ``explanation``; falls back to the short ``text_*``."""
    if lang == "nl":
        return explanation.text_full_nl or explanation.text_nl
    return explanation.text_full_en or explanation.text_en


_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_ELLIPSIS = "..."


def fit_state_text(parts: Sequence[str], limit: int = MAX_STATE_CHARS) -> str:
    """Join whole sentences of ``parts`` in order within ``limit`` characters.

    Never slices a sentence: trailing sentences that do not fit are dropped.
    The first sentence is always kept; only when it alone is too long it is cut
    at the last word boundary and closed with an ellipsis.
    """
    sentences = [
        sentence
        for part in parts
        for sentence in _SENTENCE_SPLIT.split(part.strip())
        if sentence
    ]
    if not sentences:
        return ""
    out = sentences[0]
    if len(out) > limit:
        room = limit - len(_ELLIPSIS)
        cut = out[:room]
        if not out[room].isspace() and " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        return cut.rstrip(" ,;:-") + _ELLIPSIS
    for sentence in sentences[1:]:
        if len(out) + 1 + len(sentence) > limit:
            break
        out = f"{out} {sentence}"
    return out


def append_note(
    explanation: DecisionExplanation, note_en: str | None, note_nl: str | None
) -> DecisionExplanation:
    """Append a note per language: short form fitted, full form complete."""
    if not note_en and not note_nl:
        return explanation
    full_en = " ".join(p for p in (full_text(explanation, "en"), note_en) if p)
    full_nl = " ".join(p for p in (full_text(explanation, "nl"), note_nl) if p)
    return replace(
        explanation,
        text_en=fit_state_text([full_en]),
        text_nl=fit_state_text([full_nl]),
        text_full_en=full_en,
        text_full_nl=full_nl,
    )


#: LP actions that the held-at-reserve state replaces (one shared rule).
HELD_OVERRIDE_ACTIONS = frozenset({Action.DISCHARGE, Action.SELF_CONSUME})


_ACTION_EN = {
    Action.CHARGE: "charging the battery",
    Action.DISCHARGE: "discharging the battery",
    Action.HOLD: "holding the battery",
    Action.CURTAIL: "curtailing solar power",
    Action.SELF_CONSUME: "discharging the battery for own consumption",
    HOLD_FOR_TOMORROW: "holding the battery for tomorrow",
}
_ACTION_NL = {
    Action.CHARGE: "de batterij laden",
    Action.DISCHARGE: "de batterij ontladen",
    Action.HOLD: "de batterij vasthouden",
    Action.CURTAIL: "zonnestroom begrenzen",
    Action.SELF_CONSUME: "de batterij ontlaadt voor eigen verbruik",
    HOLD_FOR_TOMORROW: "de batterij vasthouden voor morgen",
}
_ALT_EN = {
    HOLD_ALTERNATIVE: "leaving the battery idle",
    SELF_CONSUME_ALTERNATIVE: "letting the battery cover only the house load",
    DISCHARGE_NOW_ALTERNATIVE: "discharging now",
}
_ALT_NL = {
    HOLD_ALTERNATIVE: "de batterij ongebruikt laten",
    SELF_CONSUME_ALTERNATIVE: "de batterij alleen het huisverbruik laten dekken",
    DISCHARGE_NOW_ALTERNATIVE: "nu ontladen",
}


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


def rejected_alternatives(
    action: Action,
    step: StepPlan,
    *,
    soc0_kwh: float,
    import_price: float,
    export_price: float,
    wear_eur_per_ac_kwh: float,
) -> list[ActionCost]:
    """Rejected feasible alternatives of the chosen step (hold first).

    hold: battery flow 0, house net ``n = I - X - C + D``. self_consume-only
    (only when D > 0, C == 0 and the chosen action is not self_consume): the
    discharge shrinks to ``min(D, max(n, 0))`` with its wear and its share of
    the stored-energy value. The chosen action's own name is never listed.
    """
    discharge = step.discharge_ac_kwh
    net = step.import_kwh - step.export_kwh - step.charge_ac_kwh + discharge
    out: list[ActionCost] = []
    if action is not Action.HOLD:
        out.append(
            ActionCost(
                HOLD_ALTERNATIVE,
                import_cost_eur=max(net, 0.0) * import_price,
                export_revenue_eur=max(-net, 0.0) * export_price,
            )
        )
    if action is not Action.SELF_CONSUME and discharge > 0 and step.charge_ac_kwh == 0:
        used = min(discharge, max(net, 0.0))
        grid = net - used
        out.append(
            ActionCost(
                SELF_CONSUME_ALTERNATIVE,
                import_cost_eur=max(grid, 0.0) * import_price,
                export_revenue_eur=max(-grid, 0.0) * export_price,
                wear_eur=used * wear_eur_per_ac_kwh,
                terminal_value_eur=step.stored_energy_value_eur_kwh
                * (step.soc_kwh - soc0_kwh)
                * (used / discharge),
            )
        )
    return out


def _euro(value: float, lang: str) -> str:
    text = f"{abs(value):.2f}"
    return "€" + (text.replace(".", ",") if lang == "nl" else text)


def _text(
    action: Action,
    benefit: DecisionBenefit,
    assessment: TariffAssessment,
    lang: str,
    recovery: RecoveryStep | None = None,
    best: DecisionBenefit | None = None,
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
    alts = _ALT_NL if nl else _ALT_EN
    # A self-consume step claims no euro figure in the text (the card shows it).
    if (
        best is not None
        and action is not Action.SELF_CONSUME
        and best.benefit_eur is not None
        and round(best.benefit_eur, 2) > 0
    ):
        best_alt = alts.get(best.alternative, best.alternative)
        best_amount = _euro(best.benefit_eur, lang)
        return (
            f"Nu: {now}. Beste verworpen alternatief: {best_alt}; de "
            f"gekozen stap is geschat {best_amount} beter (schatting, op "
            "basis van de planning)."
            if nl
            else f"Now: {now}. Best rejected alternative: {best_alt}; the "
            f"chosen step is estimated {best_amount} better (estimate, "
            "based on the plan)."
        )
    if benefit.benefit_eur is None:
        return (
            f"Nu: {now}. Geen eurovoordeel beschikbaar."
            if nl
            else f"Now: {now}. No euro benefit available."
        )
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
    best = decision_benefit(
        chosen,
        rejected_alternatives(
            action,
            step,
            soc0_kwh=soc0_kwh,
            import_price=import_price,
            export_price=export_price,
            wear_eur_per_ac_kwh=wear_eur_per_ac_kwh,
        ),
        assessment,
    )
    full = {
        lang: _text(action, benefit, assessment, lang, recovery, best)
        for lang in ("en", "nl")
    }
    texts = {lang: fit_state_text([full[lang]]) for lang in full}
    best_show = best.benefit_eur is not None and not is_recovery
    if is_recovery:
        best_reason: str | None = RECOVERY_REASON
    else:
        best_reason = best.reasons[0] if best.reasons else None
    return DecisionExplanation(
        action=action.value,
        text_en=texts["en"],
        text_nl=texts["nl"],
        text_full_en=full["en"],
        text_full_nl=full["nl"],
        benefit_eur=round(benefit.benefit_eur, 2) if show else None,
        alternative=benefit.alternative,
        tariffs_confirmed=assessment.confirmed,
        reasons=benefit.reasons,
        chosen_cost_eur=round(chosen.cost_eur, 4) if show else None,
        alternative_cost_eur=(
            round(chosen.cost_eur + benefit.benefit_eur, 4) if show else None
        ),
        best_alternative=best.alternative or None,
        best_alternative_benefit_eur=(
            round(best.benefit_eur, 2) if best_show else None
        ),
        best_alternative_cost_eur=(
            round(chosen.cost_eur + best.benefit_eur, 4) if best_show else None
        ),
        best_alternative_reason=best_reason,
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
        text_en=fit_state_text([en]),
        text_nl=fit_state_text([nl]),
        text_full_en=en,
        text_full_nl=nl,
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
    "below_minimum_delivery": "the planned charge is too small to deliver",
    "below_reserve": "the battery is below its reserve",
    "purchase_without_reason": "buying has no financial reason",
}
_REFUSED_PHRASE_NL = {
    "precautionary_buy_blocked": (
        "de geplande bijlading is te klein om in te kopen nu de reserve al op peil is"
    ),
    "below_minimum_delivery": "de geplande lading is te klein om te leveren",
    "below_reserve": "de batterij zit onder de reserve",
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
    full_en = f"Now: holding. The planned charge is not executed: {en}."
    full_nl = f"Nu: vasthouden. De geplande lading wordt niet uitgevoerd: {nl}."
    return DecisionExplanation(
        action=Action.HOLD.value,
        text_en=fit_state_text([full_en]),
        text_nl=fit_state_text([full_nl]),
        text_full_en=full_en,
        text_full_nl=full_nl,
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
    en = "Now: the inverter runs its own mode; the EMS is not steering the battery."
    nl = (
        "Nu: de omvormer draait in zijn eigen modus; het EMS stuurt de "
        "batterij niet aan."
    )
    return DecisionExplanation(
        action="native",
        text_en=en,
        text_nl=nl,
        text_full_en=en,
        text_full_nl=nl,
        benefit_eur=None,
        alternative=HOLD_ALTERNATIVE,
        tariffs_confirmed=False,
        reasons=(),
        held_at_reserve=reserve_held is True,
    )


def holding_benefit_note(benefit_eur: float | None, lang: str) -> str | None:
    """Sentence on the holding benefit; ``None`` unless it is positive."""
    if benefit_eur is None or benefit_eur <= 0:
        return None
    amount = _euro(benefit_eur, lang)
    if lang == "nl":
        return (
            f"Vasthouden levert geschat {amount} op ten opzichte van nu "
            "ontladen (schatting)."
        )
    return f"Holding is estimated to earn {amount} versus discharging now (estimate)."


def with_holding_benefit(text: str, benefit_eur: float | None, lang: str) -> str:
    """Append the holding benefit to ``text``; unchanged unless it is positive."""
    note = holding_benefit_note(benefit_eur, lang)
    if note is None:
        return text
    return fit_state_text([text, note])


def _multiday_figures(
    steps: Sequence[StepPlan],
    import_price: Sequence[float],
    step_dates: Sequence[object],
    wear_eur_per_ac_kwh: float,
    efficiency: float,
    deliverable_ac_kwh: float | None = None,
) -> tuple[float, float, float, float] | None:
    """``(p_today, p_tomorrow, kwh_moved, net_eur)`` or ``None`` (see the line).

    ``deliverable_ac_kwh`` (display only) caps the moved energy at what the
    battery can deliver above its reserve and then prices today's side at the
    first step of today in which the plan discharges (the discharge that is
    given up now), when there is one. ``None`` keeps the uncapped figures.
    """
    n = min(len(steps), len(import_price), len(step_dates))
    if n < 2:
        return None
    today = step_dates[0]
    later = [d for d in step_dates[:n] if d != today]
    if not later:
        return None
    tomorrow = later[0]
    today_idx = [i for i in range(n) if step_dates[i] == today]
    tom_idx = [i for i in range(n) if step_dates[i] == tomorrow]
    try:
        used = [float(import_price[i]) for i in today_idx + tom_idx]
        if not all(math.isfinite(v) for v in used):
            return None
        p_today = max(float(import_price[i]) for i in today_idx)
        p_tom = max(float(import_price[i]) for i in tom_idx)
        kwh = sum(float(steps[i].discharge_ac_kwh) for i in tom_idx)
        if deliverable_ac_kwh is not None:
            cap = float(deliverable_ac_kwh)
            if not math.isfinite(cap):
                return None
            kwh = min(kwh, max(0.0, cap))
            first = next(
                (i for i in today_idx if float(steps[i].discharge_ac_kwh) > 0), None
            )
            if first is not None:
                p_today = float(import_price[first])
        wear = float(wear_eur_per_ac_kwh)
        eff = float(efficiency)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (p_today, p_tom, kwh, wear, eff)):
        return None
    if kwh <= 0 or not 0 < eff <= 1 or wear < 0:
        return None
    net = kwh * (p_tom * eff - p_today - wear)
    if net <= 0 or p_tom <= p_today:
        return None
    return p_today, p_tom, kwh, net


def multiday_tradeoff_net_eur(
    steps: Sequence[StepPlan],
    import_price: Sequence[float],
    step_dates: Sequence[object],
    *,
    wear_eur_per_ac_kwh: float,
    efficiency: float,
    deliverable_ac_kwh: float | None = None,
) -> float | None:
    """Net value of the multiday trade-off line; ``None`` when no line is shown."""
    figures = _multiday_figures(
        steps,
        import_price,
        step_dates,
        wear_eur_per_ac_kwh,
        efficiency,
        deliverable_ac_kwh,
    )
    return None if figures is None else figures[3]


def multiday_tradeoff_line(
    steps: Sequence[StepPlan],
    import_price: Sequence[float],
    step_dates: Sequence[object],
    *,
    wear_eur_per_ac_kwh: float,
    efficiency: float,
    lang: str,
    deliverable_ac_kwh: float | None = None,
) -> str | None:
    """One display-only line on holding today for a better price tomorrow.

    ``step_dates`` holds the local date of every plan step; the first one is
    today. Compares today's best remaining import price with the best price on
    the next date, moves the plan's discharge of that date back to today and
    values it after ``efficiency`` and wear. ``None`` unless the net value is
    positive and every input is finite. ``deliverable_ac_kwh`` is the optional
    display cap described at ``_multiday_figures``.
    """
    figures = _multiday_figures(
        steps,
        import_price,
        step_dates,
        wear_eur_per_ac_kwh,
        efficiency,
        deliverable_ac_kwh,
    )
    if figures is None:
        return None
    p_today, p_tom, kwh, net = figures
    num = (
        (lambda v: f"{v:.2f}".replace(".", ","))
        if lang == "nl"
        else (lambda v: f"{v:.2f}")
    )
    if lang == "nl":
        return (
            f"Vasthouden voor morgen: beste prijs vandaag nog €{num(p_today)}/kWh, "
            f"morgen €{num(p_tom)}/kWh; {num(kwh)} kWh verschoven, "
            f"netto ca. {_euro(net, lang)} na rendement en slijtage (schatting)."
        )
    return (
        f"Holding for tomorrow: best price left today €{num(p_today)}/kWh, "
        f"tomorrow €{num(p_tom)}/kWh; {num(kwh)} kWh moved, "
        f"net about {_euro(net, lang)} after efficiency and wear (estimate)."
    )


def with_multiday_tradeoff(text: str, line: str | None) -> str:
    """Append ``line`` to ``text`` within the state limit; unchanged if None."""
    if not line:
        return text
    return fit_state_text([text, line])


def with_hold_display(
    explanation: DecisionExplanation,
    benefit_eur: float | None,
    *,
    for_tomorrow: bool,
    chosen_cost_eur: float,
) -> DecisionExplanation:
    """One amount and one alternative for a hold; display fields only.

    The text names exactly one euro amount, ``benefit_eur`` (rounded to cents),
    and the alternative ``discharge_now``; the ``display_*`` values and the
    ``best_*`` values come from the same source. Stored ``benefit_eur``,
    ``alternative`` and ``reasons`` stay as they are (gate inputs). Unchanged
    unless the tariffs are confirmed and the amount is positive.
    """
    if (
        not explanation.tariffs_confirmed
        or benefit_eur is None
        or not math.isfinite(benefit_eur)
        or round(benefit_eur, 2) <= 0
    ):
        return explanation
    amount = round(benefit_eur, 2)
    key = HOLD_FOR_TOMORROW if for_tomorrow else Action.HOLD
    texts = {}
    for lang in ("en", "nl"):
        nl = lang == "nl"
        now = (_ACTION_NL if nl else _ACTION_EN)[key]
        alt = (_ALT_NL if nl else _ALT_EN)[DISCHARGE_NOW_ALTERNATIVE]
        basis = (
            ("na rendement en slijtage" if nl else "after efficiency and wear")
            if for_tomorrow
            else ("schatting" if nl else "estimate")
        )
        texts[lang] = (
            f"Nu: {now}, {_euro(amount, lang)} voordeel ten opzichte van "
            f"{alt} ({basis})."
            if nl
            else f"Now: {now}, {_euro(amount, lang)} better than {alt} ({basis})."
        )
    alt_cost = round(chosen_cost_eur + amount, 4)
    return replace(
        explanation,
        text_en=fit_state_text([texts["en"]]),
        text_nl=fit_state_text([texts["nl"]]),
        text_full_en=texts["en"],
        text_full_nl=texts["nl"],
        display_benefit_eur=amount,
        display_alternative=DISCHARGE_NOW_ALTERNATIVE,
        display_alternative_cost_eur=alt_cost,
        display_chosen_cost_eur=round(chosen_cost_eur, 4),
        display_reasons=tuple(
            r for r in explanation.reasons if r != NO_ALTERNATIVE_REASON
        ),
        best_alternative=DISCHARGE_NOW_ALTERNATIVE,
        best_alternative_benefit_eur=amount,
        best_alternative_cost_eur=alt_cost,
        best_alternative_reason=None,
    )
