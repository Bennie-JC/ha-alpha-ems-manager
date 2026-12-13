"""Load-flow separation and its sum invariant (synthetic data only)."""

from __future__ import annotations

import dataclasses

import pytest

from custom_components.alpha_ems_manager.ems.energy.load_flow import (
    LoadFlow,
    assert_sums,
    separate,
)

TOTAL = [1.0, 2.0, 0.5, 1.5]


def _quarters_sum(flow: LoadFlow) -> list[float]:
    return [
        flow.base[i] + sum(s[i] for s in flow.components.values()) + flow.residual[i]
        for i in range(len(flow.total))
    ]


def test_all_components_sum_to_total():
    comps = {
        "ev": [0.5, 1.0, 0.0, 0.5],
        "airco": [0.1, 0.2, 0.1, 0.0],
        "boiler": [0.0, 0.3, 0.1, 0.2],
        "other": [0.1, 0.1, 0.1, 0.1],
    }
    flow = separate(TOTAL, comps)
    assert _quarters_sum(flow) == pytest.approx(TOTAL, abs=1e-9)
    assert flow.base == pytest.approx((0.3, 0.4, 0.2, 0.7))
    assert assert_sums(flow) <= 1e-9


@pytest.mark.parametrize("name", ["ev", "airco", "boiler"])
def test_single_component(name):
    flow = separate(TOTAL, {name: [0.2, 0.2, 0.2, 0.2]})
    assert list(flow.components) == [name]
    assert _quarters_sum(flow) == pytest.approx(TOTAL, abs=1e-9)


def test_no_components():
    flow = separate(TOTAL)
    assert flow.base == tuple(TOTAL)
    assert flow.components == {}
    assert flow.residual == (0.0,) * 4
    assert assert_sums(flow) == 0.0


def test_missing_component_sample_gives_none_not_zero():
    flow = separate(TOTAL, {"ev": [0.1, None, 0.1, 0.1]})
    assert flow.base[1] is None
    assert flow.residual[1] is None
    assert flow.components["ev"][1] is None
    assert None not in (flow.base[0], flow.base[2], flow.base[3])
    assert assert_sums(flow) <= 1e-9


def test_missing_total_gives_none():
    flow = separate([1.0, None], {"ev": [0.1, 0.1]})
    assert flow.base[1] is None and flow.total[1] is None


def test_large_negative_residual_gives_none():
    flow = separate([1.0, 1.0], {"ev": [1.5, 0.5]})
    assert flow.base == (None, 0.5)
    assert flow.residual[0] is None


def test_small_negative_residual_clamps_and_still_sums():
    flow = separate([1.0], {"ev": [1.005]})
    assert flow.base == (0.0,)
    assert flow.residual[0] == pytest.approx(-0.005)
    assert _quarters_sum(flow) == pytest.approx([1.0], abs=1e-9)
    assert assert_sums(flow) <= 1e-9


def test_length_mismatch_raises():
    with pytest.raises(ValueError, match="expected 4"):
        separate(TOTAL, {"ev": [0.1]})


def test_assert_sums_detects_broken_flow():
    flow = separate(TOTAL, {"ev": [0.1] * 4})
    broken = dataclasses.replace(flow, base=(9.0, *flow.base[1:]))
    assert assert_sums(broken, tol=100.0) == pytest.approx(8.9, abs=0.5)
    with pytest.raises(ValueError, match="deviates"):
        assert_sums(broken)


def test_flow_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        separate(TOTAL).base = ()  # type: ignore[misc]
