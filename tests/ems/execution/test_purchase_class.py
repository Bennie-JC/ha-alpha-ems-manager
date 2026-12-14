"""Pure purchase classification: price independent, no price layer."""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.const import (
    ECONOMIC_REASON_RESERVE_RECOVERY,
    MIN_SAFETY_BUY_KWH,
    RESERVE_REASON_ALIASES,
    RESERVE_REASONS,
    PurchaseClass,
    canonical_reserve_reason,
)
from custom_components.alpha_ems_manager.ems.execution import purchase_class
from custom_components.alpha_ems_manager.ems.execution.purchase_class import (
    classify_purchase,
)

FLOOR = 2.0


def test_below_floor_and_buy_up_to_shortfall_is_recovery():
    assert classify_purchase(1.0, FLOOR, 1.0) == (PurchaseClass.RESERVE_RECOVERY, 1.0)


def test_recovery_tail_below_the_minimum_is_trimmed():
    cls, kept = classify_purchase(1.0, FLOOR, 1.0 + MIN_SAFETY_BUY_KWH)
    assert cls is PurchaseClass.RESERVE_RECOVERY
    assert kept == pytest.approx(1.0)


def test_target_smaller_than_shortfall_is_kept_whole():
    assert classify_purchase(0.0, FLOOR, 0.5) == (PurchaseClass.RESERVE_RECOVERY, 0.5)


def test_excess_of_the_minimum_over_the_shortfall_is_financial():
    target = 1.0 + MIN_SAFETY_BUY_KWH + 0.01
    assert classify_purchase(1.0, FLOOR, target) == (PurchaseClass.FINANCIAL, target)


@pytest.mark.parametrize("soc", [FLOOR, FLOOR + 3.0])
def test_floor_met_and_tiny_target_is_blocked(soc):
    cls, kept = classify_purchase(soc, FLOOR, MIN_SAFETY_BUY_KWH - 0.01)
    assert cls is PurchaseClass.PRECAUTIONARY_BLOCKED and kept == 0.0


@pytest.mark.parametrize("soc", [FLOOR, FLOOR + 3.0])
def test_floor_met_and_target_of_the_minimum_is_financial(soc):
    assert classify_purchase(soc, FLOOR, MIN_SAFETY_BUY_KWH) == (
        PurchaseClass.FINANCIAL,
        MIN_SAFETY_BUY_KWH,
    )


@pytest.mark.parametrize("soc", [None, math.nan, math.inf, -math.inf])
def test_unknown_soc_is_financial_never_recovery(soc):
    for target in (0.01, 0.5, 4.0):
        assert classify_purchase(soc, FLOOR, target) == (
            PurchaseClass.FINANCIAL,
            target,
        )


def test_non_finite_floor_is_financial():
    assert classify_purchase(1.0, math.nan, 0.1)[0] is PurchaseClass.FINANCIAL


def test_recovery_reuses_the_economic_reason():
    assert PurchaseClass.RESERVE_RECOVERY == ECONOMIC_REASON_RESERVE_RECOVERY


def test_one_vocabulary_and_old_names_alias_to_it():
    assert PurchaseClass.RESERVE_RECOVERY == "reserve_recovery_buy"
    assert PurchaseClass.PRECAUTIONARY_BLOCKED == "precautionary_buy_blocked"
    assert canonical_reserve_reason("reserve_recovery") == "reserve_recovery_buy"
    assert RESERVE_REASON_ALIASES["precautionary_blocked"] in RESERVE_REASONS
    assert canonical_reserve_reason("financial") == "financial"


def test_module_reads_no_price_layer():
    tree = ast.parse(Path(purchase_class.__file__).read_text(encoding="utf-8"))
    names = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert names <= {"__future__", "const"}
