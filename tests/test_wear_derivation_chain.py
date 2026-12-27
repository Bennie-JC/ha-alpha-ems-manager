"""wear_cost.wear_derivation_chain: one source per wear figure (display only)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_EXPECTED_LIFE_CYCLES,
    CONF_BATTERY_INVESTMENT_EUR,
    CONF_BATTERY_SUBSIDY_EUR,
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_BATTERY_WARRANTY_CYCLES,
    CONF_BATTERY_WEAR_BASIS,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    build_wear_derivation_chain,
    marginal_factor_binding,
    resolve_wear_dc,
)

FIELDS = {
    "battery_investment_eur",
    "battery_subsidy_eur",
    "residual_value_percent",
    "net_investment_eur",
    "learned_capacity_kwh",
    "usable_fraction",
    "used_capacity_kwh",
    "expected_life_cycles",
    "wear_basis",
    "average_eur_per_dc_kwh",
    "marginal_factor",
    "marginal_factor_binding",
    "wear_basis_eur_per_dc_kwh",
    "capacity_raise_factor",
    "floor_eur_per_dc_kwh",
    "floor_binding",
    "applied_eur_per_dc_kwh",
}


def _chain(options=None, raise_=None, cpy=None, capacity=10.0, usable=8.9):
    res = resolve_wear_dc(
        options,
        capacity,
        "system",
        1.0,
        1.0,
        raise_,
        cpy,
        nominal_capacity_kwh=capacity,
        learned_capacity_kwh=capacity,
        usable_capacity_kwh=usable,
    )
    return res, build_wear_derivation_chain(
        res.inputs, res.inputs.get("applied_eur_per_dc_kwh")
    )


@pytest.mark.parametrize(
    ("cpy", "expected"),
    [(10.0, "floor"), (200.0, "calendar"), (333.4, "cycles"), (400.0, "cycles")],
)
def test_marginal_factor_binding(cpy, expected):
    # 1000 cycles over 3 years: the calendar allows 333.3 cycles per year.
    assert marginal_factor_binding(cpy, 1000.0, 3.0, 0.25) == expected


def test_marginal_factor_binding_unusable_input():
    assert marginal_factor_binding(None, 1000.0, 3.0, 0.25) is None


def test_chain_has_exactly_the_17_fields_with_vocabulary():
    _, chain = _chain()
    assert set(chain) == FIELDS
    for entry in chain.values():
        assert set(entry) == {"value", "source", "confirmed"}
        assert entry["source"] in {"option", "default", "learned", "derived"}
        assert isinstance(entry["confirmed"], bool)


def test_learned_capacity_unconfirmed_and_cycles_source():
    _, chain = _chain()
    assert chain["learned_capacity_kwh"]["source"] == "learned"
    assert chain["learned_capacity_kwh"]["confirmed"] is False
    assert chain["expected_life_cycles"]["source"] == "default"
    for key in (CONF_BATTERY_EXPECTED_LIFE_CYCLES, CONF_BATTERY_WARRANTY_CYCLES):
        _, chain = _chain({key: 8000})
        assert chain["expected_life_cycles"]["source"] == "option"
        assert chain["expected_life_cycles"]["confirmed"] is True
        assert chain["expected_life_cycles"]["value"] == 8000.0
    _, chain = _chain({CONF_BATTERY_EXPECTED_LIFE_CYCLES: 5})  # out of range
    assert chain["expected_life_cycles"]["source"] == "default"


def test_investment_sources_and_net_confirmation():
    _, chain = _chain()
    assert chain["battery_investment_eur"]["source"] == "default"
    assert chain["net_investment_eur"]["confirmed"] is False
    assert chain["net_investment_eur"]["value"] == 9750.0
    _, chain = _chain({CONF_BATTERY_INVESTMENT_EUR: 10000, CONF_BATTERY_SUBSIDY_EUR: 0})
    assert chain["battery_subsidy_eur"] == {
        "value": 0.0,
        "source": "option",
        "confirmed": True,
    }
    assert chain["net_investment_eur"]["confirmed"] is True


def test_current_basis_matches_resolution_and_identity():
    res, chain = _chain(cpy=150.0)
    i = res.inputs
    v = {k: e["value"] for k, e in chain.items()}
    assert v["net_investment_eur"] == i["net_investment_eur"]
    assert v["average_eur_per_dc_kwh"] == i["average_eur_per_dc_kwh"]
    assert v["marginal_factor"] == i["marginal_factor"]
    assert v["wear_basis_eur_per_dc_kwh"] == i["wear_basis_eur_per_dc_kwh"]
    assert v["applied_eur_per_dc_kwh"] == res.eur_per_dc_kwh
    assert v["usable_fraction"] == pytest.approx(0.89)
    assert v["wear_basis_eur_per_dc_kwh"] == pytest.approx(
        v["average_eur_per_dc_kwh"] * v["marginal_factor"]
    )
    assert v["capacity_raise_factor"] is None
    assert v["floor_binding"] is False


@pytest.mark.parametrize("basis", ["marginal", "throughput_bound"])
def test_other_bases_have_no_marginal_factor(basis):
    res, chain = _chain({CONF_BATTERY_WEAR_BASIS: basis}, cpy=10.0)
    assert chain["wear_basis"]["value"] == basis
    assert chain["wear_basis"]["source"] == "option"
    assert chain["marginal_factor"]["value"] is None
    assert chain["marginal_factor_binding"]["value"] == "not_applicable"
    assert (
        chain["wear_basis_eur_per_dc_kwh"]["value"]
        == res.inputs["wear_basis_eur_per_dc_kwh"]
    )


def test_floor_binding_and_capacity_raise_identity():
    res, chain = _chain(raise_=1.2, cpy=365.0)
    v = {k: e["value"] for k, e in chain.items()}
    assert v["capacity_raise_factor"] == pytest.approx(1.2)
    assert v["applied_eur_per_dc_kwh"] == pytest.approx(
        v["wear_basis_eur_per_dc_kwh"] * 1.2
    )
    res, chain = _chain({CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 5.0}, raise_=1.2)
    v = {k: e["value"] for k, e in chain.items()}
    assert v["floor_binding"] is True
    assert (
        v["applied_eur_per_dc_kwh"] == v["floor_eur_per_dc_kwh"] == res.eur_per_dc_kwh
    )
    assert chain["floor_eur_per_dc_kwh"]["source"] == "option"
    assert chain["floor_eur_per_dc_kwh"]["confirmed"] is True


def test_chain_never_names_warranty_reference_or_flip_point():
    _, chain = _chain()
    text = json.dumps(chain).lower()
    assert "3110" not in text
    for word in ("reference", "advice", "flip", "warning", "warranty"):
        assert word not in text


@pytest.mark.parametrize("opts", [{CONF_BATTERY_INVESTMENT_EUR: 0}, None])
def test_fallback_branch_has_none_for_underived_figures(opts):
    res, chain = _chain(opts, capacity=0.0, usable=None)
    assert set(chain) == FIELDS
    assert chain["average_eur_per_dc_kwh"]["value"] is None
    assert chain["marginal_factor"]["value"] is None
    assert chain["marginal_factor_binding"]["value"] is None
    assert chain["usable_fraction"]["value"] is None
    assert chain["applied_eur_per_dc_kwh"]["value"] == res.eur_per_dc_kwh


def test_builder_is_display_only():
    root = Path(__file__).parents[1] / "custom_components/alpha_ems_manager"
    users = [
        p.name
        for p in root.rglob("*.py")
        if "build_wear_derivation_chain" in p.read_text()
    ]
    assert sorted(users) == ["diagnostics.py", "wear_derivation.py"]


def _plan_rows(plan):
    return [
        (
            s.step,
            round(s.charge_ac_kwh, 9),
            round(s.discharge_ac_kwh, 9),
            round(s.soc_kwh, 9),
            round(s.import_kwh, 9),
            round(s.export_kwh, 9),
        )
        for s in plan.steps
    ]


def test_plan_and_wear_unchanged_with_and_without_the_builder(monkeypatch):
    """Real runner path + real ``solve_plan`` (default config): the same battery
    rows, reserve and wear whether the chain builder exists or not."""
    from custom_components.alpha_ems_manager import ems_bridge, ems_runner
    from custom_components.alpha_ems_manager.ems.optimizer import wear_derivation
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan
    from tests.test_boiler_shadow_pin import _coord, _opts
    from tests.test_ems_shadow_runner import NOW, _view

    def boom(*_a, **_k):
        raise AssertionError("the plan path must not call the chain builder")

    # Builder patched out everywhere it is imported: the plan path must not need it.
    monkeypatch.setattr(wear_derivation, "build_wear_derivation_chain", boom)
    from custom_components.alpha_ems_manager import diagnostics

    monkeypatch.setattr(diagnostics, "build_wear_derivation_chain", boom)
    coord = _coord(_opts(False, False))
    snapshot = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    problem = ems_runner.build_problem_inputs(snapshot).inputs.problem
    without = solve_plan(problem)
    wear_without = ems_bridge.resolved_wear_dc(coord)
    monkeypatch.undo()

    # Builder live: build the chain from the same wear inputs, then plan again.
    coord = _coord(_opts(False, False))
    snapshot = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    problem = ems_runner.build_problem_inputs(snapshot).inputs.problem
    wear_with = ems_bridge.resolved_wear_dc(coord)
    build_wear_derivation_chain(wear_with.inputs, wear_with.eur_per_dc_kwh)
    with_builder = solve_plan(problem)

    assert _plan_rows(with_builder) == _plan_rows(without)
    assert with_builder.end_soc_kwh == without.end_soc_kwh
    assert wear_with.eur_per_dc_kwh == wear_without.eur_per_dc_kwh
    assert wear_with.inputs == wear_without.inputs
