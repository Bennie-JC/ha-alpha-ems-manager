"""Decision explanation text: euro figure only on confirmed tariffs (#1190)."""

from __future__ import annotations

import re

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
    out = with_multiday_tradeoff("x" * MAX_STATE_CHARS, _line("en"))
    assert len(out) <= MAX_STATE_CHARS
    assert out.endswith("(estimate).")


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
