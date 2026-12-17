"""Pure marginal-wear model: factor g, learned usage ratio, sourced terms."""

from __future__ import annotations

import math
from itertools import pairwise

import pytest

from custom_components.alpha_ems_manager.const import (
    DEFAULT_BATTERY_WARRANTY_CYCLES,
    WARRANTY_TERMS,
)
from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
    TIME_BOUND_MIN_DAYS,
    usage_ratio,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    MARGINAL_FACTOR_CAP,
    MARGINAL_FACTOR_FLOOR,
    derive_wear_eur_per_dc_kwh,
    marginal_wear_factor,
    warranty_terms,
)

CAP = 10.0
CYCLES = 3110
YEARS = 10


def _days(n: int, ratio: float, steps: int = 96) -> dict[str, dict]:
    # ratio -> equivalent cycles per year -> daily DC throughput (2 x capacity)
    kwh = ratio * CYCLES / YEARS * 2 * CAP / 365
    return {
        f"d{i:03d}": {"step_quarters": steps, "throughput_kwh": kwh} for i in range(n)
    }


LOW, MID, NEAR = 0.3, 0.6, 0.95


def test_factor_positive_at_zero_and_one_at_one() -> None:
    assert marginal_wear_factor(0.0) == MARGINAL_FACTOR_FLOOR > 0
    assert marginal_wear_factor(1.0) == 1.0


def test_factor_monotonic_and_capped() -> None:
    xs = [i / 100 for i in range(0, 301)]
    ys = [marginal_wear_factor(x) for x in xs]
    assert all(b >= a for a, b in pairwise(ys))
    assert max(ys) <= MARGINAL_FACTOR_CAP
    assert marginal_wear_factor(1.5) > 1.0
    assert marginal_wear_factor(1000) == MARGINAL_FACTOR_CAP


@pytest.mark.parametrize(
    "bad", [math.nan, math.inf, -math.inf, -0.1, None, "x", True, object()]
)
def test_factor_bad_input_is_plain_average(bad) -> None:
    assert marginal_wear_factor(bad) == 1.0


@pytest.mark.parametrize(("ratio", "want"), [(LOW, 0.3), (MID, 0.6), (NEAR, 0.95)])
def test_usage_ratio_scenarios(ratio, want) -> None:
    got = usage_ratio(_days(TIME_BOUND_MIN_DAYS, ratio), CAP, CYCLES, YEARS)
    assert got == pytest.approx(want, abs=0.01)


def test_usage_ratio_none_below_min_days_and_unusable_inputs() -> None:
    assert usage_ratio(_days(TIME_BOUND_MIN_DAYS - 1, MID), CAP, CYCLES) is None
    # days with too few measured quarters do not count
    assert usage_ratio(_days(40, MID, steps=71), CAP, CYCLES) is None
    full = _days(TIME_BOUND_MIN_DAYS, MID)
    assert usage_ratio(full, None, CYCLES) is None
    assert usage_ratio(full, 0, CYCLES) is None
    assert usage_ratio(full, CAP, 0) is None
    assert usage_ratio(full, CAP, None) is None
    assert usage_ratio(full, CAP, CYCLES, 0) is None
    assert usage_ratio(full, CAP, CYCLES, math.nan) is None


def test_marginal_value_at_near_limit_not_below_mid() -> None:
    def marginal(r):
        ratio = usage_ratio(_days(TIME_BOUND_MIN_DAYS, r), CAP, CYCLES, YEARS)
        return marginal_wear_factor(ratio) * derive_wear_eur_per_dc_kwh(
            5000, 0, 40, CYCLES, CAP
        )

    assert marginal(NEAR) >= marginal(MID) >= marginal(LOW)
    assert marginal(NEAR) > marginal(MID)


def test_warranty_terms_five_entries_and_sources() -> None:
    terms = warranty_terms({})
    assert set(terms) == {
        "warranty_years",
        "guaranteed_throughput_cycles",
        "end_of_warranty_capacity_percent",
        "residual_value_percent",
        "product_family",
    }
    for t in terms.values():
        assert t.value is not None
        assert t.source
        assert t.status in {"confirmed", "assumption"}
    for name, value in (
        ("warranty_years", 10),
        ("guaranteed_throughput_cycles", 3110),
        ("end_of_warranty_capacity_percent", 70),
    ):
        assert terms[name].value == value
        assert terms[name].status == "confirmed"
        assert "SMILE-G3" in terms[name].source
    assert terms["residual_value_percent"].value == 0
    assert terms["residual_value_percent"].status == "assumption"
    assert terms["product_family"].value == "SMILE-G3"
    assert terms["product_family"].status == "assumption"


@pytest.mark.parametrize("cycles", [3110, 4000])
def test_user_cycles_are_a_user_option_assumption(cycles) -> None:
    t = warranty_terms({"battery_warranty_cycles": cycles})[
        "guaranteed_throughput_cycles"
    ]
    assert (t.value, t.source, t.status) == (cycles, "user option", "assumption")


def test_default_cycles_equal_table() -> None:
    # The rated cycle life is the default input; the sourced warranty throughput
    # stays in the table as information only.
    assert DEFAULT_BATTERY_WARRANTY_CYCLES == 10000
    assert WARRANTY_TERMS["guaranteed_throughput_cycles"]["value"] == 3110


def test_end_capacity_does_not_change_euro_value() -> None:
    base = derive_wear_eur_per_dc_kwh(5000, 0, 40, CYCLES, CAP)
    assert base == pytest.approx(5000 * 0.6 / (CYCLES * CAP))
    # the euro formula has no end-capacity input; the terms stay separate values
    t = warranty_terms({"battery_residual_value_percent": 40})
    assert (
        t["end_of_warranty_capacity_percent"].value != t["residual_value_percent"].value
    )
    assert (
        derive_wear_eur_per_dc_kwh(
            5000, 0, t["residual_value_percent"].value, CYCLES, CAP
        )
        == base
    )
