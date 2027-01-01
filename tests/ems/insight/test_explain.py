from __future__ import annotations

from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.const import (
    ECONOMIC_REASON_RESERVE_RECOVERY,
    canonical_reserve_reason,
)
from custom_components.alpha_ems_manager.ems.insight import explain
from custom_components.alpha_ems_manager.ems.insight.explain import (
    REASON_KEYS,
    Action,
    explain_step,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)


def plan(binding=(), lam=0.2, **kw) -> PlanResult:
    base = {
        "step": 0, "import_kwh": 0.0, "export_kwh": 0.0, "charge_ac_kwh": 0.0,
        "discharge_ac_kwh": 0.0, "pv_used_kwh": 0.0, "curtailed_kwh": 0.0,
        "spill_kwh": 0.0, "soc_kwh": 5.0, "stored_energy_value_eur_kwh": lam,
        "binding": tuple(binding),
    }  # fmt: skip
    base.update(kw)
    return PlanResult(
        status="optimal", objective_eur=0.0,
        breakdown=ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        steps=(StepPlan(**base),), end_soc_kwh=5.0, curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )  # fmt: skip


CASES = [
    ("curtail_negative_price", Action.CURTAIL, {"curtailed_kwh": 1.0}, 0.3, -0.02),
    ("curtail_export_limit", Action.CURTAIL,
     {"curtailed_kwh": 1.0, "binding": ("export_limit",)}, 0.3, 0.05),
    ("curtail_no_room", Action.CURTAIL, {"curtailed_kwh": 1.0}, 0.3, 0.05),
    ("charge_pv_surplus", Action.CHARGE,
     {"charge_ac_kwh": 1.0, "pv_used_kwh": 1.0}, 0.3, 0.05),
    ("charge_cheap_vs_future", Action.CHARGE,
     {"charge_ac_kwh": 1.0, "import_kwh": 1.0}, 0.1, 0.05),
    ("discharge_high_price", Action.DISCHARGE,
     {"discharge_ac_kwh": 1.0}, 0.4, 0.05),
    ("self_consume_flat_price", Action.DISCHARGE,
     {"discharge_ac_kwh": 1.0}, 0.2, 0.05),
    ("limited_by_soc_bound", Action.HOLD, {"binding": ("soc_max",)}, 0.3, 0.05),
    ("limited_by_soc_bound", Action.HOLD, {"binding": ("soc_min",)}, 0.3, 0.05),
    ("hold_no_spread", Action.HOLD, {"lam": 0.301}, 0.3, 0.05),
    ("hold_value_above_price", Action.HOLD, {"lam": 0.5}, 0.3, 0.05),
    ("hold_no_spread", Action.HOLD, {"lam": 0.1}, 0.3, 0.05),
]  # fmt: skip


@pytest.mark.parametrize(("key", "action", "kw", "imp", "exp"), CASES)
def test_decision_table(key, action, kw, imp, exp):
    res = plan(**kw)
    e = explain_step(res, import_price=imp, export_price=exp)
    assert (e.reason_key, e.action) == (key, action)
    assert e.reason_key in REASON_KEYS
    assert set(e.binding) <= set(res.steps[0].binding)
    assert e.binding == res.steps[0].binding
    assert hash(e) == hash(explain_step(res, import_price=imp, export_price=exp))


@pytest.mark.parametrize(
    ("imp", "key"),
    [
        (0.3 + 0.0049, "self_consume_flat_price"),
        (0.3 - 0.0049, "self_consume_flat_price"),
        (0.3 + 0.0061, "discharge_high_price"),
        (0.3 - 0.0061, "discharge_high_price"),
    ],
)
def test_discharge_flat_price_boundary_with_efficiency_and_wear(imp, key):
    # price_dc = imp * 0.9 - 0.02; lam is set so that imp == 0.3 is the centre.
    eta, wear = 0.9, 0.02
    lam = 0.3 * eta - wear
    res = plan(discharge_ac_kwh=1.0, lam=lam)
    e = explain_step(
        res, import_price=imp, export_price=0.05,
        eta_discharge=eta, wear_eur_per_dc_kwh=wear,
    )  # fmt: skip
    assert e.reason_key == key and e.action is Action.DISCHARGE
    assert dict(e.params)["price"] == imp
    assert key in REASON_KEYS


def test_discharge_flat_price_needs_conversion():
    # Unconverted the price looks far above lam; converted it is flat.
    res = plan(discharge_ac_kwh=1.0, lam=0.3 * 0.9 - 0.02)
    raw = explain_step(res, import_price=0.3, export_price=0.05)
    assert raw.reason_key == "discharge_high_price"


def test_power_limit_stays_visible():
    e = explain_step(
        plan(binding=("ac_limit",), discharge_ac_kwh=1.0),
        import_price=0.3, export_price=0.05,
    )  # fmt: skip
    assert e.reason_key == "discharge_high_price" and e.binding == ("ac_limit",)


@pytest.mark.parametrize(
    ("kw", "key"),
    [
        ({"charge_ac_kwh": 0.5, "pv_used_kwh": 1.0, "import_kwh": 0.8},
         "charge_pv_surplus"),
        ({"charge_ac_kwh": 1.0, "import_kwh": 1.0, "pv_used_kwh": 0.0},
         "charge_cheap_vs_future"),
        ({"charge_ac_kwh": 1.0, "pv_used_kwh": 0.4}, "charge_cheap_vs_future"),
    ],
)  # fmt: skip
def test_charge_labelled_by_source(kw, key):
    e = explain_step(plan(**kw), import_price=0.3, export_price=0.05)
    assert e.reason_key == key


# Keys the runner sets itself (``LiveSelector``); ``explain_step`` never returns them.
RUNNER_PRODUCED = {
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
    # #3965: set by the coordinator when a planned hold is not executed.
    "hold_not_executed_no_benefit",
    "hold_not_executed_write_budget",
}


def test_all_keys_reachable():
    assert {c[0] for c in CASES} | RUNNER_PRODUCED == set(REASON_KEYS)
    assert not {c[0] for c in CASES} & RUNNER_PRODUCED


def test_no_homeassistant_import():
    assert "homeassistant" not in Path(explain.__file__).read_text()


def test_old_reason_names_render_as_the_canonical_key():
    assert canonical_reserve_reason("reserve_recovery") == "reserve_recovery_buy"
    assert (
        canonical_reserve_reason("precautionary_blocked") == "precautionary_buy_blocked"
    )
    assert canonical_reserve_reason("reserve_recovery") in REASON_KEYS
    assert canonical_reserve_reason("cheap_window") == "cheap_window"
    assert ECONOMIC_REASON_RESERVE_RECOVERY in REASON_KEYS


@pytest.mark.parametrize("mode", ["normal", "elevated_risk", "outage_imminent"])
def test_recovery_row_is_reserve_recovery_buy_with_its_mode(mode):
    from custom_components.alpha_ems_manager.ems.insight.render import render_reason

    e = explain_step(
        plan(charge_ac_kwh=1.0),
        import_price=0.3,
        export_price=0.05,
        recovery_mode=mode,
    )
    assert e.reason_key == "reserve_recovery_buy"
    assert e.mode == mode
    assert "charge_cheap_vs_future" not in e.reason_key
    assert f"mode {mode}" in render_reason(e, {})


def test_a_trade_row_keeps_charge_cheap_vs_future_without_a_mode():
    e = explain_step(plan(charge_ac_kwh=1.0), import_price=0.3, export_price=0.05)
    assert e.reason_key == "charge_cheap_vs_future" and e.mode is None


def test_holding_benefit_named_only_when_holding_with_a_positive_benefit():
    from custom_components.alpha_ems_manager.ems.insight.explain import (
        holding_benefit_explanation,
    )

    e = holding_benefit_explanation(Action.HOLD, 0.42)
    assert e is not None
    assert e.reason_key == "holding_benefit"
    assert dict(e.params) == {"benefit": 0.42}
    assert e.reason_key in REASON_KEYS
    for action, value in (
        (Action.HOLD, 0.0),
        (Action.HOLD, -0.1),
        (Action.HOLD, None),
        (Action.CHARGE, 0.42),
        (Action.DISCHARGE, 0.42),
    ):
        assert holding_benefit_explanation(action, value) is None


def test_decision_text_names_the_holding_benefit_only_when_positive():
    from custom_components.alpha_ems_manager.ems.insight.decision_text import (
        MAX_STATE_CHARS,
        with_holding_benefit,
    )

    assert "€0.42" in with_holding_benefit("Now: holding.", 0.42, "en")
    assert "€0,42" in with_holding_benefit("Nu: vasthouden.", 0.42, "nl")
    assert with_holding_benefit("Now: holding.", 0.0, "en") == "Now: holding."
    assert with_holding_benefit("Now: holding.", None, "en") == "Now: holding."
    long = with_holding_benefit("Sentence here. " * 20 + "Last.", 1.0, "en")
    assert len(long) <= MAX_STATE_CHARS and long.endswith(".")


# --- #3912: hold label compares like with like (AC price vs DC value) ---
ETA = 0.94
WEAR = 0.01564
PRICE_DC = 0.2920 * ETA - WEAR  # EUR per DC kWh


def _hold(lam, **kw):
    return explain_step(
        plan(lam=lam), import_price=0.2920, export_price=0.05, **kw
    ).reason_key


def test_hold_value_above_converted_price_is_labelled_value_above_price():
    # AC-1: the live case (value 0.2802, price 0.2920) used to read no_spread
    assert _hold(0.2802, eta_discharge=ETA, wear_eur_per_dc_kwh=WEAR) == (
        "hold_value_above_price"
    )


@pytest.mark.parametrize("offset", [0.0, 0.004, -0.004, 0.0049])
def test_hold_value_within_spread_of_converted_price_is_no_spread(offset):
    # AC-2: equal (and just inside the spread_eps edge) counts as no spread
    lam = PRICE_DC + offset
    assert (
        _hold(lam, eta_discharge=ETA, wear_eur_per_dc_kwh=WEAR, spread_eps=0.005)
        == "hold_no_spread"
    )


def test_hold_value_just_above_the_spread_edge_is_value_above_price():
    lam = PRICE_DC + 0.005 + 1e-4
    assert (
        _hold(lam, eta_discharge=ETA, wear_eur_per_dc_kwh=WEAR, spread_eps=0.005)
        == "hold_value_above_price"
    )


@pytest.mark.parametrize("offset", [-0.0051, -0.05])
def test_hold_value_below_converted_price_is_no_spread(offset):
    # AC-3
    assert (
        _hold(PRICE_DC + offset, eta_discharge=ETA, wear_eur_per_dc_kwh=WEAR)
        == "hold_no_spread"
    )


@pytest.mark.parametrize(
    ("lam", "key"),
    [
        (0.2802, "hold_no_spread"),  # old behaviour: within eps of the AC price
        (0.5, "hold_value_above_price"),
        (0.1, "hold_no_spread"),
    ],
)
def test_hold_without_conversion_parameters_behaves_as_before(lam, key):
    # AC-4
    assert _hold(lam) == key
    assert _hold(lam, eta_discharge=1.0, wear_eur_per_dc_kwh=0.0) == key


def test_conversion_does_not_change_the_price_params():
    e = explain_step(
        plan(lam=0.2802),
        import_price=0.2920,
        export_price=0.05,
        eta_discharge=ETA,
        wear_eur_per_dc_kwh=WEAR,
    )
    assert e.params == (("price", 0.2920), ("value", 0.2802))
