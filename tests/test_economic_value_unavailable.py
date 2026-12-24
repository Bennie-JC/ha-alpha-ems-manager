"""``coordinator.economic_value()`` without LP steering: the unavailable answer."""

from types import SimpleNamespace

from custom_components.alpha_ems_manager.const import (
    CONF_STEERING,
    ECONOMIC_VALUE_UNAVAILABLE_NO_PLAN,
)
from custom_components.alpha_ems_manager.coordinator import (
    AlphaEmsCoordinator,
)


def _non_lp_coordinator(steering):
    options = {CONF_STEERING: steering}
    return SimpleNamespace(entry=SimpleNamespace(options=options))


def test_economic_value_without_lp_steering_is_the_exact_unavailable_dict():
    for steering in ("legacy", "dp"):
        coord = _non_lp_coordinator(steering)
        assert AlphaEmsCoordinator.economic_value(coord) == {
            "available": False,
            "state": None,
            "unavailable_reason": ECONOMIC_VALUE_UNAVAILABLE_NO_PLAN,
        }


def test_economic_value_returns_a_fresh_dict_per_call():
    coord = _non_lp_coordinator("legacy")
    first = AlphaEmsCoordinator.economic_value(coord)
    first["extra"] = 1
    second = AlphaEmsCoordinator.economic_value(coord)
    assert second is not first
    assert "extra" not in second
