"""Pure purchase classification: price independent, no price layer."""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.const import (
    ECONOMIC_REASON_RESERVE_RECOVERY,
    MIN_SAFETY_BUY_KWH,
    REASON_PURCHASE_WITHOUT_REASON,
    RESERVE_REASON_ALIASES,
    RESERVE_REASONS,
    PurchaseClass,
    canonical_reserve_reason,
)
from custom_components.alpha_ems_manager.ems.execution import purchase_class
from custom_components.alpha_ems_manager.ems.execution.purchase_class import (
    PurchaseMarket,
    PurchaseVerdict,
    classify_purchase,
    financial_buy_allowed,
    purchase_verdict,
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


def test_module_reads_only_the_tariff_break_even_and_the_shortfall_helper():
    tree = ast.parse(Path(purchase_class.__file__).read_text(encoding="utf-8"))
    names = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert names <= {
        "__future__",
        "const",
        "dataclasses",
        "emergency_reserve.shortfall",
        "tariffs.model",
    }


# --- price-aware rule: eta 0.9/0.9, wear 0.03, hurdle 0.01 -------------------
ETA = 0.9
WEAR = 0.03
HURDLE = 0.01
CAPACITY = 10.0
# off: protection only; on-not-raised: reserve below protection; on-raised: higher.
RESERVE_FLOORS = {"off": 3.0, "on-not-raised": 3.0, "on-raised": 5.0}


def market(prices):
    """Market of the first price against the best of the later ones."""
    return PurchaseMarket(prices[0], max(prices[1:]), ETA, ETA, WEAR, HURDLE)


def test_worked_example_numbers():
    # 0.34 * 0.81 - 0.10 - 0.9 * 0.03 = 0.1484 >= 0.01: buys.
    assert pytest.approx(0.1484) == 0.34 * ETA * ETA - 0.10 - ETA * WEAR
    # 0.32 * 0.81 - 0.30 - 0.027 = -0.0678 < 0.01: refuses.
    assert pytest.approx(-0.0678) == 0.32 * ETA * ETA - 0.30 - ETA * WEAR


@pytest.mark.parametrize("state", RESERVE_FLOORS)
def test_cheap_now_dear_later_buys(state):
    floor = RESERVE_FLOORS[state]
    verdict = purchase_verdict(
        floor + 2.0, floor, 1.0, market([0.10, 0.10, 0.32, 0.34])
    )
    assert verdict == PurchaseVerdict(PurchaseClass.FINANCIAL, 1.0, None)


@pytest.mark.parametrize("state", RESERVE_FLOORS)
def test_flat_prices_refuse_with_a_named_reason(state):
    floor = RESERVE_FLOORS[state]
    verdict = purchase_verdict(
        floor + 2.0, floor, 1.0, market([0.30, 0.30, 0.31, 0.32])
    )
    assert verdict.kept_kwh == 0.0
    assert verdict.refusal == REASON_PURCHASE_WITHOUT_REASON


def test_break_even_boundary_includes_the_hurdle():
    needed = (0.10 + HURDLE + ETA * WEAR) / (ETA * ETA)
    assert financial_buy_allowed(PurchaseMarket(0.10, needed, ETA, ETA, WEAR, HURDLE))
    assert not financial_buy_allowed(
        PurchaseMarket(0.10, needed - 0.001, ETA, ETA, WEAR, HURDLE)
    )


@pytest.mark.parametrize(
    "m",
    [
        PurchaseMarket(0.1, None, ETA, ETA),
        PurchaseMarket(0.1, math.nan, ETA, ETA),
        PurchaseMarket(0.1, 1.0, 0.0, ETA),
        PurchaseMarket(0.1, 1.0, ETA, 1.5),
    ],
)
def test_unusable_market_refuses(m):
    assert not financial_buy_allowed(m)


@pytest.mark.parametrize("state", RESERVE_FLOORS)
def test_recovery_stops_at_the_floor_from_a_low_soc(state):
    # SoC at 60 % of the floor: only the shortfall is recovered, even with flat
    # prices and a larger target (18 % of the pack under a 30 % floor).
    floor = RESERVE_FLOORS[state]
    soc = 0.6 * floor
    flat = market([0.30, 0.30, 0.31, 0.32])
    verdict = purchase_verdict(soc, floor, 0.4 * floor + MIN_SAFETY_BUY_KWH, flat)
    assert verdict.purchase_class is PurchaseClass.RESERVE_RECOVERY
    assert verdict.kept_kwh == pytest.approx(0.4 * floor)
    assert verdict.refusal is None
    # A bigger target is not a recovery; with flat prices it is refused.
    big = purchase_verdict(soc, floor, floor + 4.0, flat)
    assert big.refusal == REASON_PURCHASE_WITHOUT_REASON and big.kept_kwh == 0.0


def test_recovery_with_trading_is_not_recovery():
    flat = market([0.30, 0.30, 0.31, 0.32])
    verdict = purchase_verdict(1.8, 3.0, 1.0, flat, trading=True)
    assert verdict.refusal == REASON_PURCHASE_WITHOUT_REASON
    dear = market([0.10, 0.10, 0.32, 0.34])
    assert (
        purchase_verdict(1.8, 3.0, 1.0, dear, trading=True).purchase_class
        is PurchaseClass.FINANCIAL
    )
