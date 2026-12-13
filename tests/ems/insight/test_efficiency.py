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


def test_battery_efficiency_provider_reports_learned_vs_configured() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.sensor_provider import (
        battery_efficiency,
        unavailable_reason,
    )

    coordinator = SimpleNamespace(
        config=SimpleNamespace(battery_round_trip_efficiency_percent=90.0),
        learned_battery=SimpleNamespace(round_trip=0.85),
    )
    report = battery_efficiency(coordinator)
    assert report["learned_pct"] == 85.0
    assert report["configured_pct"] == 90.0
    assert report["gap_pct"] == -5.0

    unlearned = SimpleNamespace(
        config=SimpleNamespace(battery_round_trip_efficiency_percent=90.0),
        learned_battery=SimpleNamespace(round_trip=None),
    )
    report = battery_efficiency(unlearned)
    assert report["learned_pct"] is None
    assert report["gap_pct"] is None
    reason = unavailable_reason(unlearned, "battery_efficiency")
    assert reason is not None and reason["code"] == "no_learned_efficiency"
