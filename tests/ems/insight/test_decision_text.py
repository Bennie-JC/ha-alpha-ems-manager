"""Decision explanation text: euro figure only on confirmed tariffs (#1190)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight.decision_text import (
    MAX_STATE_CHARS,
    explain_decision,
    explain_held_at_reserve,
    step_costs,
)
from custom_components.alpha_ems_manager.ems.insight.explain import Action
from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    TariffAssessment,
)

CONFIRMED = TariffAssessment(True)
UNCONFIRMED = TariffAssessment(False, ("energy_tax_unconfirmed",))


def _step(**kw: float) -> StepPlan:
    base: dict[str, float] = {
        "step": 0,
        "import_kwh": 0.0,
        "export_kwh": 0.0,
        "charge_ac_kwh": 0.0,
        "discharge_ac_kwh": 0.0,
        "pv_used_kwh": 0.0,
        "curtailed_kwh": 0.0,
        "spill_kwh": 0.0,
        "soc_kwh": 5.0,
        "stored_energy_value_eur_kwh": 0.0,
    }
    base.update(kw)
    return StepPlan(**base)  # type: ignore[arg-type]


def _explain(step: StepPlan, action: Action, assessment: TariffAssessment, **kw):
    args = {
        "soc0_kwh": 5.0,
        "import_price": 0.30,
        "export_price": 0.10,
        "wear_eur_per_ac_kwh": 0.0,
    }
    args.update(kw)
    return explain_decision(action, step, assessment, **args)


def test_discharge_benefit_is_avoided_import_in_cents() -> None:
    step = _step(discharge_ac_kwh=1.0, soc_kwh=4.0)
    out = _explain(step, Action.DISCHARGE, CONFIRMED)
    assert out.benefit_eur == 0.30
    assert out.alternative == "hold"
    assert "€0.30" in out.text_en and "estimate" in out.text_en
    assert "€0,30" in out.text_nl and "schatting" in out.text_nl
    assert "leaving the battery idle" in out.text_en


def test_charge_benefit_includes_stored_energy_value() -> None:
    step = _step(
        import_kwh=1.0, charge_ac_kwh=1.0, soc_kwh=6.0, stored_energy_value_eur_kwh=0.5
    )
    out = _explain(step, Action.CHARGE, CONFIRMED, import_price=0.10)
    # Idle: no import. Chosen: 0.10 paid, 1 kWh stored worth 0.5.
    assert out.benefit_eur == 0.40


def test_unconfirmed_tariffs_show_no_euro_amount() -> None:
    step = _step(discharge_ac_kwh=1.0, soc_kwh=4.0)
    out = _explain(step, Action.DISCHARGE, UNCONFIRMED)
    assert out.benefit_eur is None
    assert out.tariffs_confirmed is False
    assert out.reasons == ("energy_tax_unconfirmed",)
    for text in (out.text_en, out.text_nl):
        assert "€" not in text and not re.search(r"\d+[.,]\d\d", text)
    assert "not confirmed" in out.text_en
    assert "niet bevestigd" in out.text_nl


def test_hold_has_no_alternative_and_no_figure() -> None:
    out = _explain(_step(), Action.HOLD, CONFIRMED)
    assert out.benefit_eur is None
    assert "€" not in out.text_en


def test_negative_benefit_is_reported_as_worse() -> None:
    step = _step(discharge_ac_kwh=1.0, soc_kwh=4.0, stored_energy_value_eur_kwh=1.0)
    out = _explain(step, Action.DISCHARGE, CONFIRMED)
    assert out.benefit_eur is not None and out.benefit_eur < 0
    assert "worse" in out.text_en


def test_state_never_exceeds_limit() -> None:
    out = _explain(_step(discharge_ac_kwh=1.0), Action.DISCHARGE, CONFIRMED)
    assert len(out.text_en) <= MAX_STATE_CHARS
    assert len(out.text_nl) <= MAX_STATE_CHARS


def test_idle_alternative_moves_battery_flow_to_grid() -> None:
    chosen, idle = step_costs(
        _step(import_kwh=2.0, charge_ac_kwh=2.0, soc_kwh=7.0),
        soc0_kwh=5.0,
        import_price=0.2,
        export_price=0.1,
        wear_eur_per_ac_kwh=0.0,
    )
    assert chosen.import_cost_eur == 0.4
    assert idle.import_cost_eur == 0.0 and idle.export_revenue_eur == 0.0


def test_recovery_charge_states_reserve_restore_without_euro() -> None:
    from custom_components.alpha_ems_manager.ems.insight.recovery_label import (
        RecoveryStep,
    )

    step = _step(charge_ac_kwh=1.0, soc_kwh=6.0)
    plain = _explain(step, Action.CHARGE, CONFIRMED)
    out = _explain(step, Action.CHARGE, CONFIRMED, recovery=RecoveryStep(2.0, 2.0))
    assert "restores the reserve" in out.text_en
    assert "reserve" in out.text_nl
    assert "€" not in out.text_en + out.text_nl
    assert out.benefit_eur is None
    assert len(out.text_en) <= MAX_STATE_CHARS
    assert len(out.text_nl) <= MAX_STATE_CHARS
    assert "reserve" not in plain.text_en


def test_recovery_ignored_unless_charge() -> None:
    from custom_components.alpha_ems_manager.ems.insight.recovery_label import (
        RecoveryStep,
    )

    step = _step(discharge_ac_kwh=1.0, soc_kwh=4.0)
    base = _explain(step, Action.DISCHARGE, CONFIRMED)
    out = _explain(step, Action.DISCHARGE, CONFIRMED, recovery=RecoveryStep(1.0, 1.0))
    assert out == base


def test_held_at_reserve_text_has_no_discharge_wording_and_fits_the_state() -> None:
    plain = explain_held_at_reserve()
    named = explain_held_at_reserve("2030-01-10 03:00", tariffs_confirmed=True)
    assert plain.action == "hold" and plain.held_at_reserve is True
    assert plain.benefit_eur is None and named.tariffs_confirmed is True
    assert "2030-01-10 03:00" in named.text_en and "2030-01-10 03:00" in named.text_nl
    for found in (plain, named):
        assert len(found.text_en) <= MAX_STATE_CHARS
        assert len(found.text_nl) <= MAX_STATE_CHARS
        assert "discharg" not in found.text_en and "ontlaad" not in found.text_nl


# --- multi-day trade-off line (#3782) ---------------------------------------

from datetime import date  # noqa: E402

from custom_components.alpha_ems_manager.ems.insight.decision_text import (  # noqa: E402
    multiday_tradeoff_line,
    multiday_tradeoff_net_eur,
    with_multiday_tradeoff,
)

_D1, _D2 = date(2026, 12, 20), date(2026, 12, 21)


def _plan(discharge_tomorrow: float = 1.0):
    steps = [_step(step=i) for i in range(2)] + [
        _step(step=i, discharge_ac_kwh=discharge_tomorrow) for i in range(2, 4)
    ]
    return steps, [0.20, 0.18, 0.40, 0.35], [_D1, _D1, _D2, _D2]


def _line(lang="en", **over):
    steps, prices, dates = over.pop("plan", _plan())
    kw = {"wear_eur_per_ac_kwh": 0.02, "efficiency": 0.9, "lang": lang}
    kw.update(over)
    return multiday_tradeoff_line(steps, prices, dates, **kw)


def test_tradeoff_line_names_kwh_both_prices_and_net_value() -> None:
    # 2 kWh * (0.40 * 0.9 - 0.20 - 0.02) = 0.28
    assert _line("en") == (
        "Holding for tomorrow: best price left today €0.20/kWh, tomorrow "
        "€0.40/kWh; 2.00 kWh moved, net about €0.28 after efficiency and "
        "wear (estimate)."
    )
    assert _line("nl") == (
        "Vasthouden voor morgen: beste prijs vandaag nog €0,20/kWh, morgen "
        "€0,40/kWh; 2,00 kWh verschoven, netto ca. €0,28 na rendement en "
        "slijtage (schatting)."
    )


def test_tradeoff_line_absent_without_tomorrow_or_gain() -> None:
    steps, prices, _ = _plan()
    assert _line(plan=(steps, prices, [_D1] * 4)) is None
    assert _line(plan=(steps[:1], prices[:1], [_D1])) is None
    assert _line(plan=(steps, [0.5, 0.5, 0.4, 0.4], [_D1, _D1, _D2, _D2])) is None
    assert _line(plan=_plan(0.0)) is None
    assert _line(wear_eur_per_ac_kwh=0.5) is None


def test_tradeoff_line_absent_on_non_finite_input() -> None:
    nan, inf = float("nan"), float("inf")
    steps, _, dates = _plan()
    assert _line(wear_eur_per_ac_kwh=nan) is None
    assert _line(efficiency=nan) is None
    assert _line(efficiency=0.0) is None
    assert _line(plan=(steps, [0.2, 0.2, inf, 0.3], dates)) is None
    assert _line(plan=(steps, [0.2, nan, 0.4, 0.3], dates)) is None
    assert _line(plan=(steps, [0.2, 0.2, 0.4, None], dates)) is None
    assert _line(plan=_plan(nan)) is None


def test_with_multiday_tradeoff_is_byte_identical_without_a_line() -> None:
    assert with_multiday_tradeoff("abc", None) == "abc"


def test_with_multiday_tradeoff_stays_within_the_state_limit() -> None:
    base = "Now: holding the battery."
    out = with_multiday_tradeoff(base, _line("en"))
    assert len(out) <= MAX_STATE_CHARS
    assert out.endswith("(estimate).")
    assert out.startswith(base)
    # a base that already fills the limit keeps itself, never a cut line
    long = " ".join([f"Sentence number {i} is here." for i in range(20)])
    out = with_multiday_tradeoff(long, _line("en"))
    assert len(out) <= MAX_STATE_CHARS and out.endswith(".")


def test_terminal_share_texts_define_share_without_claiming_the_gain_is_built_from_it():
    from custom_components.alpha_ems_manager.ems.insight.decision_text import (
        TERMINAL_SHARE_TEXT_EN,
        TERMINAL_SHARE_TEXT_NL,
    )

    for text in (TERMINAL_SHARE_TEXT_EN, TERMINAL_SHARE_TEXT_NL):
        assert "{share}" in text and "{breakeven}" in text
        text.format(share="6.1", breakeven="0.159")
    assert "not built from" in TERMINAL_SHARE_TEXT_EN
    assert "niet opgebouwd" in TERMINAL_SHARE_TEXT_NL


# --- best rejected alternative (display only, #4525) -------------------------

_BA = {"soc0_kwh": 5.0, "wear_eur_per_ac_kwh": 0.01}


def test_best_alternative_export_is_self_consume() -> None:
    # I=0 X=1.5 D=2.0 dS=-2 pi=.30 pe=.25 w=.01 v=.10
    # chosen = 0 + 0.02 - 0.375 + 0.20 = -0.155
    # hold: n = 0-1.5-0+2.0 = 0.5 -> cost 0.5*0.30 = 0.15
    # self_consume: D'=min(2,0.5)=0.5, g=0 -> 0.005 + 0.05 (v*dS*D'/D) = 0.055
    # best = self_consume, benefit = 0.055 + 0.155 = 0.21
    step = _step(
        export_kwh=1.5,
        discharge_ac_kwh=2.0,
        soc_kwh=3.0,
        stored_energy_value_eur_kwh=0.10,
    )
    out = _explain(
        step, Action.DISCHARGE, CONFIRMED, import_price=0.30, export_price=0.25, **_BA
    )
    assert out.best_alternative == "self_consume"
    assert out.best_alternative_benefit_eur == 0.21
    assert out.best_alternative_cost_eur == 0.055
    assert out.best_alternative_reason is None
    # existing fields: hold comparison, 0.15 + 0.155 = 0.305 (float 0.30499.. -> 0.3)
    assert out.alternative == "hold"
    assert out.benefit_eur == 0.3
    assert out.alternative_cost_eur == 0.15


def test_best_alternative_is_hold_without_house_import_need() -> None:
    # n = 0 - 1.0 - 0 + 1.0 = 0 -> D'=0: self_consume cost = 0 + 0 - v*dS*0 = 0
    # hold cost = 0; tie goes to hold.
    step = _step(
        export_kwh=1.0,
        discharge_ac_kwh=1.0,
        soc_kwh=4.0,
        stored_energy_value_eur_kwh=0.10,
    )
    out = _explain(
        step, Action.DISCHARGE, CONFIRMED, import_price=0.30, export_price=0.25, **_BA
    )
    assert out.best_alternative == "hold"


def test_best_alternative_discharge_to_import() -> None:
    # I=0 X=0 D=1.5, dS=-1.5, pi=.30, w=.01, v=.10, chosen action discharge
    # chosen = 0.015 + 0.15 = 0.165 ; hold: n=1.5 -> 0.45
    # self_consume: D'=1.5 same as chosen -> cost 0.165 ; best = self_consume, benefit 0
    step = _step(discharge_ac_kwh=1.5, soc_kwh=3.5, stored_energy_value_eur_kwh=0.10)
    out = _explain(step, Action.DISCHARGE, CONFIRMED, import_price=0.30, **_BA)
    assert out.best_alternative == "self_consume"
    assert out.best_alternative_benefit_eur == 0.0
    assert out.best_alternative_cost_eur == 0.165


def test_best_alternative_self_consume_names_hold() -> None:
    # D=1 dS=-1 pi=.30 w=.01 v=.10: chosen = 0.01 + 0.10 = 0.11; hold = 0.30
    step = _step(discharge_ac_kwh=1.0, soc_kwh=4.0, stored_energy_value_eur_kwh=0.10)
    out = _explain(step, Action.SELF_CONSUME, CONFIRMED, import_price=0.30, **_BA)
    assert out.best_alternative == "hold"
    assert out.best_alternative_benefit_eur == 0.19
    assert out.best_alternative_cost_eur == 0.3


def test_best_alternative_charge_names_hold() -> None:
    # I=2 C=2 dS=+2 pi=.10 v=.25: chosen = 0.20 - 0.50 = -0.30; hold n=0 -> 0
    step = _step(
        import_kwh=2.0, charge_ac_kwh=2.0, soc_kwh=7.0, stored_energy_value_eur_kwh=0.25
    )
    out = _explain(step, Action.CHARGE, CONFIRMED, import_price=0.10, **_BA)
    assert out.best_alternative == "hold"
    assert out.best_alternative_benefit_eur == 0.30
    assert out.best_alternative_cost_eur == 0.0


def test_best_alternative_pure_hold_has_no_alternative() -> None:
    out = _explain(_step(), Action.HOLD, CONFIRMED, **_BA)
    assert out.best_alternative is None
    assert out.best_alternative_benefit_eur is None
    assert out.best_alternative_cost_eur is None
    assert out.best_alternative_reason == "no_alternative"


def test_best_alternative_unconfirmed_tariffs_give_no_figure() -> None:
    step = _step(discharge_ac_kwh=1.0, soc_kwh=4.0, stored_energy_value_eur_kwh=0.10)
    out = _explain(step, Action.DISCHARGE, UNCONFIRMED, import_price=0.30, **_BA)
    assert out.best_alternative_benefit_eur is None
    assert out.best_alternative_cost_eur is None
    assert out.best_alternative_reason == "energy_tax_unconfirmed"


def test_best_alternative_recovery_charge_has_reason_only() -> None:
    from custom_components.alpha_ems_manager.ems.insight.recovery_label import (
        RecoveryStep,
    )

    step = _step(import_kwh=2.0, charge_ac_kwh=2.0, soc_kwh=7.0)
    out = _explain(step, Action.CHARGE, CONFIRMED, recovery=RecoveryStep(2.0, 2.0))
    assert out.best_alternative_benefit_eur is None
    assert out.best_alternative_cost_eur is None
    assert out.best_alternative_reason == "recovery_charge"


def test_best_alternative_negative_benefit_keeps_reason_and_number() -> None:
    # charge at pi=.30 with v=0: chosen 0.60... hold 0 -> benefit -0.60
    step = _step(import_kwh=2.0, charge_ac_kwh=2.0, soc_kwh=7.0)
    out = _explain(step, Action.CHARGE, CONFIRMED, import_price=0.30, **_BA)
    assert out.best_alternative_benefit_eur == -0.6
    assert out.best_alternative_reason == "chosen_worse_than_alternative"


def test_explain_decision_best_alternative_leaves_old_fields_and_step_alone() -> None:
    step = _step(export_kwh=1.5, discharge_ac_kwh=2.0, soc_kwh=3.0)
    snapshot = repr(step)
    out = _explain(
        step, Action.DISCHARGE, CONFIRMED, import_price=0.30, export_price=0.25
    )
    assert repr(step) == snapshot
    assert out.alternative == "hold"
    import custom_components.alpha_ems_manager.ems.insight.decision_text as mod

    assert "optimizer.model" not in Path(mod.__file__).read_text()


def test_every_best_alternative_name_has_an_en_and_nl_text() -> None:
    from custom_components.alpha_ems_manager.ems.insight import decision_text as dt

    assert dt.BEST_ALTERNATIVE_NAMES
    for name in dt.BEST_ALTERNATIVE_NAMES:
        assert dt._ALT_EN.get(name), name
        assert dt._ALT_NL.get(name), name


def test_state_text_names_the_best_rejected_alternative() -> None:
    step = _step(
        export_kwh=1.5,
        discharge_ac_kwh=2.0,
        soc_kwh=3.0,
        stored_energy_value_eur_kwh=0.10,
    )
    out = _explain(
        step, Action.DISCHARGE, CONFIRMED, import_price=0.30, export_price=0.25, **_BA
    )
    assert out.best_alternative == "self_consume"
    assert "letting the battery cover only the house load" in out.text_en
    assert "€0.21" in out.text_en
    assert "alleen het huisverbruik" in out.text_nl
    assert "€0,21" in out.text_nl
    assert "self_consume" not in out.text_en + out.text_nl
    assert len(out.text_en) <= 255 and len(out.text_nl) <= 255


def test_state_text_unchanged_without_a_positive_best_alternative() -> None:
    from custom_components.alpha_ems_manager.ems.insight.decision_benefit import (
        DecisionBenefit,
    )
    from custom_components.alpha_ems_manager.ems.insight.decision_text import _text

    ben = DecisionBenefit(0.3, "hold", ())
    for best in (
        None,
        DecisionBenefit(None, "", ("no_alternative",)),
        DecisionBenefit(0.0, "hold", ("clamped_solver_tolerance",)),
    ):
        for lang in ("en", "nl"):
            assert _text(Action.DISCHARGE, ben, CONFIRMED, lang, None, best) == _text(
                Action.DISCHARGE, ben, CONFIRMED, lang
            )


def test_state_text_skips_a_best_alternative_that_rounds_to_zero() -> None:
    from custom_components.alpha_ems_manager.ems.insight.decision_benefit import (
        DecisionBenefit,
    )
    from custom_components.alpha_ems_manager.ems.insight.decision_text import _text

    ben = DecisionBenefit(0.3, "hold", ())
    tiny = DecisionBenefit(0.001, "self_consume", ())
    assert "Best rejected" not in _text(
        Action.DISCHARGE, ben, CONFIRMED, "en", None, tiny
    )


# --- never cut mid-sentence; full text attributes (#4586) ---

import ast  # noqa: E402
from dataclasses import replace as _replace  # noqa: E402

from custom_components.alpha_ems_manager.ems.insight import (  # noqa: E402
    decision_text as _dt,
)
from custom_components.alpha_ems_manager.ems.insight.decision_text import (  # noqa: E402
    append_note,
    explain_native_mode,
    explain_refused_charge,
    fit_state_text,
    full_text,
    holding_benefit_note,
    with_holding_benefit,
)

_ENDS = (".", "!", "?")


def _sentences(n: int, size: int) -> list[str]:
    return [f"S{i} {'w' * size}." for i in range(n)]


@pytest.mark.parametrize("total", [254, 255, 256])
def test_fit_state_text_limit_edges(total: int) -> None:
    first = "A" + "a" * 99 + "."
    second = "B" + "b" * (total - len(first) - 3) + "."
    out = fit_state_text([first, second])
    assert len(out) <= MAX_STATE_CHARS
    assert out.endswith(_ENDS)
    if total <= MAX_STATE_CHARS:
        assert out == f"{first} {second}"
    else:
        assert out == first


def test_fit_state_text_cuts_only_an_oversized_first_sentence_at_a_word() -> None:
    out = fit_state_text(["word " * 100 + "end."])
    assert len(out) <= MAX_STATE_CHARS
    assert out.endswith("...")
    assert "wor..." not in out


def test_beta113_text_is_not_cut_mid_word() -> None:
    base = (
        "Now: holding the battery. Estimated benefit EUR 0.12 versus discharging "
        "the battery for own consumption (estimate, based on the plan). "
        "Expected remaining discharge today is covered by the plan opzichten."
    )
    line = (
        "Vasthouden voor morgen: beste prijs vandaag nog €0,10/kWh, morgen "
        "€0,25/kWh; 3,00 kWh verschoven, netto ca. €0,30 na rendement en "
        "slijtage (schatting)."
    )
    out = fit_state_text([base, line])
    assert len(out) <= MAX_STATE_CHARS and out.endswith(_ENDS)


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_append_note_keeps_full_text_and_fits_short(lang: str) -> None:
    base = " ".join(_sentences(3, 60))
    ex = explain_held_at_reserve()
    ex = _replace(ex, text_en=base, text_nl=base, text_full_en="", text_full_nl="")
    notes = ["Gate note " + "g" * 80 + ".", "Holding " + "h" * 80 + "."]
    for note in notes:
        ex = append_note(ex, note, note)
    short = ex.text_en if lang == "en" else ex.text_nl
    assert len(short) <= MAX_STATE_CHARS and short.endswith(_ENDS)
    full = full_text(ex, lang)
    for sentence in _sentences(3, 60) + notes:
        assert sentence in full
    assert full.startswith(short)
    assert len(full) > MAX_STATE_CHARS


def test_append_note_none_is_a_no_op_and_short_stays_equal_to_full() -> None:
    ex = explain_held_at_reserve()
    assert append_note(ex, None, None) is ex
    out = append_note(ex, "Note one.", "Notitie een.")
    assert out.text_en == out.text_full_en
    assert out.text_nl == out.text_full_nl


@pytest.mark.parametrize(
    "ex",
    [
        explain_held_at_reserve("18:30"),
        explain_refused_charge("precautionary_buy_blocked"),
        explain_native_mode(),
        explain_decision(
            Action.HOLD,
            _step(),
            CONFIRMED,
            soc0_kwh=5.0,
            import_price=0.3,
            export_price=0.05,
            wear_eur_per_ac_kwh=0.02,
        ),
    ],
)
def test_full_text_equals_short_text_when_nothing_dropped(ex) -> None:
    assert ex.text_full_en == ex.text_en
    assert ex.text_full_nl == ex.text_nl


def test_full_text_falls_back_to_short_text() -> None:
    ex = explain_held_at_reserve()
    bare = _replace(ex, text_full_en="", text_full_nl="")
    assert full_text(bare, "en") == bare.text_en
    assert full_text(bare, "nl") == bare.text_nl


def test_wrappers_never_slice() -> None:
    base = " ".join(_sentences(5, 50))
    for out in (
        with_holding_benefit(base, 1.5, "en"),
        with_holding_benefit(base, 1.5, "nl"),
        with_multiday_tradeoff(base, "Holding for tomorrow: " + "x" * 120 + "."),
    ):
        assert len(out) <= MAX_STATE_CHARS and out.endswith(_ENDS)
    assert with_holding_benefit(base, 0, "en") == base
    assert holding_benefit_note(None, "en") is None


def test_no_state_slice_remains_in_the_note_sites() -> None:
    import custom_components.alpha_ems_manager.ems_runner as runner

    def slices(path: str, skip: set[str]) -> list[str]:
        tree = ast.parse(Path(path).read_text())
        hits: list[str] = []
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            if fn.name in skip:
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Subscript) and isinstance(
                    node.slice, ast.Slice
                ):
                    src = ast.unparse(node)
                    if "MAX_STATE_CHARS" in src or "room" in src:
                        hits.append(f"{fn.name}: {src}")
        return hits

    # fit_state_text is the one place that may cut (an oversized first sentence)
    assert slices(_dt.__file__, {"fit_state_text"}) == []
    assert slices(runner.__file__, set()) == []
    assert not hasattr(runner, "_with_gate_note")


# -- #4587: discharge_now display name and the hold display ------------------


def test_discharge_now_is_a_registered_alternative_name() -> None:
    from custom_components.alpha_ems_manager.ems.insight import decision_text as dt

    assert "discharge_now" in dt.BEST_ALTERNATIVE_NAMES
    assert dt._ALT_EN["discharge_now"] == "discharging now"
    assert dt._ALT_NL["discharge_now"] == "nu ontladen"
    assert dt.HOLD_ALTERNATIVE == "hold"


def _hold_explanation(confirmed=True):
    from custom_components.alpha_ems_manager.ems.insight.decision_text import (
        DecisionExplanation,
    )

    return DecisionExplanation(
        action="hold",
        text_en="Now: holding the battery. No euro benefit available.",
        text_nl="Nu: de batterij vasthouden. Geen eurovoordeel beschikbaar.",
        benefit_eur=None,
        alternative="",
        tariffs_confirmed=confirmed,
        reasons=("no_alternative",),
    )


def test_with_hold_display_sets_display_fields_only() -> None:
    from custom_components.alpha_ems_manager.ems.insight.decision_text import (
        with_hold_display,
    )

    base = _hold_explanation()
    found = with_hold_display(base, 1.183, for_tomorrow=True, chosen_cost_eur=0.5)
    assert found.text_nl == (
        "Nu: de batterij vasthouden voor morgen, €1,18 voordeel ten opzichte van "
        "nu ontladen (na rendement en slijtage)."
    )
    assert found.text_en == (
        "Now: holding the battery for tomorrow, €1.18 better than "
        "discharging now (after efficiency and wear)."
    )
    today = with_hold_display(base, 1.06, for_tomorrow=False, chosen_cost_eur=0.5)
    assert today.text_nl == (
        "Nu: de batterij vasthouden, €1,06 voordeel ten opzichte van "
        "nu ontladen (schatting)."
    )
    assert today.text_en == (
        "Now: holding the battery, €1.06 better than discharging now (estimate)."
    )
    assert today.text_en.count("€") == 1 and today.text_nl.count("€") == 1
    assert found.display_benefit_eur == 1.18
    assert found.display_alternative_cost_eur == 1.68
    assert found.display_reasons == ()
    assert (found.benefit_eur, found.alternative, found.reasons) == (
        None,
        "",
        ("no_alternative",),
    )


@pytest.mark.parametrize("amount", [None, 0.0, 0.004, -1.0, float("nan")])
def test_with_hold_display_ignores_no_positive_amount(amount) -> None:
    from custom_components.alpha_ems_manager.ems.insight.decision_text import (
        with_hold_display,
    )

    base = _hold_explanation()
    assert (
        with_hold_display(base, amount, for_tomorrow=False, chosen_cost_eur=0) == base
    )


def test_with_hold_display_names_no_amount_with_unconfirmed_tariffs() -> None:
    from custom_components.alpha_ems_manager.ems.insight.decision_text import (
        with_hold_display,
    )

    base = _hold_explanation(confirmed=False)
    assert with_hold_display(base, 1.0, for_tomorrow=True, chosen_cost_eur=0) == base


# --- display cap at the deliverable energy (#5020) ----------------------------


def test_deliverable_cap_below_equal_above_and_none() -> None:
    # discharge tomorrow 2 kWh; per kWh: 0.40 * 0.9 - 0.20 - 0.02 = 0.14
    steps, prices, dates = _plan()
    kw = {"wear_eur_per_ac_kwh": 0.02, "efficiency": 0.9}

    def net(cap):
        return multiday_tradeoff_net_eur(
            steps, prices, dates, deliverable_ac_kwh=cap, **kw
        )

    assert net(None) == pytest.approx(0.28)
    assert net(5.0) == pytest.approx(0.28)  # above: unchanged
    assert net(2.0) == pytest.approx(0.28)  # equal: unchanged
    assert net(1.0) == pytest.approx(0.14)  # below: capped
    assert net(0.0) is None and net(-1.0) is None  # nothing to hold: hidden
    assert net(float("nan")) is None


def test_tradeoff_line_names_the_capped_kwh() -> None:
    assert "1.00 kWh moved, net about €0.14" in _line("en", deliverable_ac_kwh=1.0)
    assert _line("en", deliverable_ac_kwh=0.0) is None


def test_today_price_is_the_first_discharge_step_when_capped() -> None:
    steps, prices, dates = _plan()
    steps[1] = _step(step=1, discharge_ac_kwh=0.5)
    prices = [0.30, 0.10, 0.40, 0.35]  # max today 0.30, given up now 0.10
    kw = {"wear_eur_per_ac_kwh": 0.02, "efficiency": 0.9}
    # uncapped call keeps the maximum remaining price: 2 * (0.36 - 0.30 - 0.02)
    assert multiday_tradeoff_net_eur(steps, prices, dates, **kw) == pytest.approx(0.08)
    # capped: 1 kWh * (0.36 - 0.10 - 0.02)
    assert multiday_tradeoff_net_eur(
        steps, prices, dates, deliverable_ac_kwh=1.0, **kw
    ) == pytest.approx(0.24)
    # no discharge today: today's side keeps the maximum price
    steps, prices, dates = _plan()
    assert multiday_tradeoff_net_eur(
        steps, [0.3, 0.1, 0.4, 0.35], dates, deliverable_ac_kwh=1.0, **kw
    ) == pytest.approx(0.04)
