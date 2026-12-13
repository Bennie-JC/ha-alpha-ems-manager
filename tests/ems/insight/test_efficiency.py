"""Round-trip efficiency consistency helper."""

from custom_components.alpha_ems_manager.ems.insight.efficiency import (
    efficiency_consistency,
)


def test_gap_is_learned_minus_configured():
    assert efficiency_consistency(90.0, 0.85, 85.0) == {
        "configured_pct": 90.0,
        "learned_pct": 85.0,
        "effective_pct": 85.0,
        "gap_pct": -5.0,
    }


def test_no_learned_value_gives_none_gap():
    out = efficiency_consistency(90.0, None, 90.0)
    assert out["learned_pct"] is None
    assert out["gap_pct"] is None
    assert out["effective_pct"] == 90.0


def test_garbage_inputs_never_raise():
    out = efficiency_consistency(None, float("nan"), None)
    assert set(out.values()) == {None}
