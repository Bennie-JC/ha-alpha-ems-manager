"""Decision benefit: chosen action versus the best alternative."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight.decision_benefit import (
    ActionCost,
    decision_benefit,
)
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    TariffAssessment,
)

mod = importlib.import_module(
    "custom_components.alpha_ems_manager.ems.insight.decision_benefit"
)
OK = TariffAssessment(True)


def test_positive_benefit_equals_cost_difference_and_names_alternative() -> None:
    chosen = ActionCost("charge", 1.0, 0.5, 0.1, 0.4)  # cost 0.2
    idle = ActionCost("idle", 1.0)  # cost 1.0
    other = ActionCost("export", 2.0, 0.5)  # cost 1.5
    r = decision_benefit(chosen, [other, idle], OK)
    assert r.benefit_eur == pytest.approx(0.8)
    assert r.alternative == "idle"
    assert r.reasons == ()


def test_equal_cost_gives_zero() -> None:
    r = decision_benefit(ActionCost("a", 1.0), [ActionCost("idle", 1.0)], OK)
    assert r.benefit_eur == 0.0
    assert r.reasons == ()


def test_unconfirmed_tariffs_give_none_with_reasons_never_zero() -> None:
    bad = TariffAssessment(False, ("missing_vat", "no_tariff_options"))
    r = decision_benefit(ActionCost("a", 0.0), [ActionCost("idle", 5.0)], bad)
    assert r.benefit_eur is None
    assert r.reasons == ("missing_vat", "no_tariff_options")
    # equal cost must not turn into 0.0 either
    r = decision_benefit(ActionCost("a", 1.0), [ActionCost("idle", 1.0)], bad)
    assert r.benefit_eur is None


def test_solver_tolerance_negative_is_clamped_and_noted() -> None:
    r = decision_benefit(ActionCost("a", 1.0 + 1e-9), [ActionCost("idle", 1.0)], OK)
    assert r.benefit_eur == 0.0
    assert r.reasons == (mod.CLAMPED_REASON,)


def test_clearly_worse_choice_is_reported_not_hidden() -> None:
    r = decision_benefit(ActionCost("a", 2.0), [ActionCost("idle", 1.0)], OK)
    assert r.benefit_eur == pytest.approx(-1.0)
    assert r.reasons == (mod.NEGATIVE_BENEFIT_REASON,)


def test_no_alternative_claims_nothing() -> None:
    r = decision_benefit(ActionCost("a", 1.0), [], OK)
    assert r.benefit_eur is None
    assert r.reasons == (mod.NO_ALTERNATIVE_REASON,)


def test_deterministic_and_tie_goes_to_first_alternative() -> None:
    alts = [ActionCost("x", 3.0), ActionCost("y", 3.0)]
    a = decision_benefit(ActionCost("c", 1.0), alts, OK)
    assert a == decision_benefit(ActionCost("c", 1.0), alts, OK)
    assert a.alternative == "x"


def test_module_does_not_import_home_assistant() -> None:
    tree = ast.parse(Path(mod.__file__).read_text())
    names = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            names += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            names.append(n.module or "")
    assert not [n for n in names if n.split(".")[0] == "homeassistant"]
