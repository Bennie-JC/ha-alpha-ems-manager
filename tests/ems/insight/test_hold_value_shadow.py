"""The hold value shadow: what the last-slot worthy rule would say with it."""

from __future__ import annotations

import ast
from pathlib import Path

from custom_components.alpha_ems_manager.ems.insight import hold_value_shadow as mod
from custom_components.alpha_ems_manager.ems.insight.hold_value_shadow import (
    worthy_shadow,
)

MIN_EUR = 0.10
MIN_Q = 4


def _run(protects=False, benefit=0.5, window=3600, real=False):
    return worthy_shadow(protects, benefit, window, MIN_EUR, MIN_Q, real)


def test_shadow_is_worthy_while_the_real_rule_is_not() -> None:
    out = _run()
    assert out["worthy_with_hold_value_shadow"] is True
    assert out["worthy_real"] is False
    assert out["differs"] is True
    assert out["hold_value_eur_shadow"] == 0.5


def test_no_hold_benefit_gives_none_with_a_reason() -> None:
    out = _run(benefit=None)
    assert out["hold_value_eur_shadow"] is None
    assert out["hold_value_reason"] == "no_hold_benefit"
    assert out["worthy_with_hold_value_shadow"] is False


def test_zero_benefit_is_a_value_not_missing() -> None:
    out = _run(benefit=0.0)
    assert out["hold_value_eur_shadow"] == 0.0
    assert out["hold_value_reason"] is None


def test_short_window_or_low_benefit_is_not_worthy() -> None:
    assert _run(window=3599)["worthy_with_hold_value_shadow"] is False
    assert _run(benefit=0.0999)["worthy_with_hold_value_shadow"] is False
    assert _run(benefit=MIN_EUR, window=3600)["worthy_with_hold_value_shadow"] is True


def test_protects_makes_both_worthy() -> None:
    out = _run(protects=True, benefit=None, real=True)
    assert out["worthy_with_hold_value_shadow"] is True
    assert out["differs"] is False


def test_the_module_imports_nothing_from_the_steering_modules() -> None:
    tree = ast.parse(Path(mod.__file__).read_text())
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
    for bad in ("backup_reserve", "ems_runner", "coordinator"):
        assert not any(bad in n for n in names), names


def test_old_and_corrected_values_are_always_reported() -> None:
    out = worthy_shadow(False, 0.15, 3600.0, 0.10, 4, False, 1.35, 0.15, True)
    assert out["hold_value_eur_old"] == 1.35
    assert out["hold_value_eur_corrected"] == 0.15
    assert out["option_on"] is True
    bare = worthy_shadow(False, 0.15, 3600.0, 0.10, 4)
    assert bare["hold_value_eur_old"] is None
    assert bare["option_on"] is False
