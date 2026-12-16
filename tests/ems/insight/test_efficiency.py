"""Round-trip efficiency consistency helper."""

import pytest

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


def _coordinator(raw, conf, learned, override=None):
    from types import SimpleNamespace

    return SimpleNamespace(
        config=SimpleNamespace(
            battery_round_trip_efficiency_percent=90.0,
            battery_efficiency_override_percent=override,
        ),
        learned_battery=SimpleNamespace(
            round_trip=learned,
            round_trip_raw=raw,
            confidence={"round_trip": conf},
            windows_valid=6,
        ),
    )


def test_learned_value_at_the_bound_is_rejected_and_not_used() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import (
        resolve_coordinator_efficiency,
    )
    from custom_components.alpha_ems_manager.sensor_provider import battery_efficiency

    coordinator = _coordinator(raw=0.998, conf=0.0, learned=0.97)
    report = battery_efficiency(coordinator)
    resolution = resolve_coordinator_efficiency(coordinator)
    assert report["effective_pct"] == resolution.value_pct == 90.0
    assert report["source"] == "default"
    assert report["learned_rejected"] == 99.8
    assert report["rejected_reason"] == "at_bound"


def _with_reason(coordinator, reason, **over):
    from types import SimpleNamespace

    lb = coordinator.learned_battery
    coordinator.learned_battery = SimpleNamespace(
        **{**vars(lb), "rejected_reason": reason, **over}
    )
    return coordinator


def test_ac_out_of_range_reports_the_composed_value_and_is_not_used() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import (
        resolve_coordinator_efficiency,
    )
    from custom_components.alpha_ems_manager.sensor import (
        _battery_efficiency_attributes,
        _battery_efficiency_value,
    )
    from custom_components.alpha_ems_manager.sensor_provider import battery_efficiency

    # Visible raw 0.96 is inside its range, the composed 0.9604 is not.
    coordinator = _with_reason(
        _coordinator(raw=0.96, conf=0.0, learned=0.9604), "ac_out_of_range"
    )
    report = battery_efficiency(coordinator)
    assert report["rejected_reason"] == "ac_out_of_range"
    assert report["learned_rejected"] == 96.04
    assert (
        report["effective_pct"]
        == 90.0
        == resolve_coordinator_efficiency(coordinator).value_pct
    )
    assert _battery_efficiency_value(coordinator) == 90.0
    attrs = _battery_efficiency_attributes(coordinator)
    assert attrs["rejected_reason"] == "ac_out_of_range"
    assert attrs["learned_rejected"] == 96.04
    # Without the field the same visible value reports no rejection (old data).
    legacy = battery_efficiency(_coordinator(raw=0.96, conf=0.0, learned=0.9604))
    assert legacy["rejected_reason"] is None and legacy["learned_rejected"] is None


def test_estimate_reason_wins_and_restored_estimate_falls_back() -> None:
    from custom_components.alpha_ems_manager.sensor_provider import battery_efficiency

    at_bound = battery_efficiency(
        _with_reason(_coordinator(raw=0.995, conf=0.0, learned=0.97), "at_bound")
    )
    assert (at_bound["learned_rejected"], at_bound["rejected_reason"]) == (
        99.5,
        "at_bound",
    )
    # A restored estimate has no field: the visible raw value decides.
    assert (
        battery_efficiency(_coordinator(raw=0.995, conf=0.0, learned=0.97))[
            "rejected_reason"
        ]
        == "at_bound"
    )
    assert (
        battery_efficiency(_coordinator(raw=0.97, conf=0.0, learned=0.9))[
            "rejected_reason"
        ]
        is None
    )


def test_diagnostics_report_carries_the_ac_out_of_range_reason() -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        _battery_efficiency_report,
    )

    coordinator = _with_reason(
        _coordinator(raw=0.96, conf=0.0, learned=0.9604), "ac_out_of_range"
    )
    coordinator.config.battery_charge_energy_entity = None
    coordinator.config.battery_discharge_energy_entity = None
    report = _battery_efficiency_report(coordinator)
    assert report["rejected_reason"] == "ac_out_of_range"
    assert report["learned_rejected"] == 96.04
    assert report["learned_raw"] == 96.0
    assert report["resolved"]["value"] == 90.0


def test_visible_98_percent_is_not_reported_as_rejected() -> None:
    from custom_components.alpha_ems_manager.sensor import (
        _battery_efficiency_attributes,
    )
    from custom_components.alpha_ems_manager.sensor_provider import battery_efficiency

    # A visible 0.98 is inside the visible range: kept, no at_bound report.
    coordinator = _coordinator(raw=0.98, conf=0.8, learned=0.918)
    report = battery_efficiency(coordinator)
    assert report["learned_rejected"] is None
    assert report["rejected_reason"] is None
    attrs = _battery_efficiency_attributes(coordinator)
    assert attrs["learned_rejected"] is None
    assert attrs["rejected_reason"] is None
    # ... while 99.5 % still is at the bound.
    bound = battery_efficiency(_coordinator(raw=0.995, conf=0.0, learned=0.97))
    assert bound["learned_rejected"] == 99.5
    assert bound["rejected_reason"] == "at_bound"


def test_accepted_learned_value_is_effective_and_nothing_rejected() -> None:
    from custom_components.alpha_ems_manager.sensor_provider import battery_efficiency

    report = battery_efficiency(_coordinator(raw=0.85, conf=0.8, learned=0.85))
    assert report["effective_pct"] == 85.0
    assert report["source"] == "learned"
    assert report["learned_rejected"] is None
    assert report["rejected_reason"] is None


def test_sensor_state_is_the_applied_value_while_learned_value_is_rejected() -> None:
    from custom_components.alpha_ems_manager.sensor import (
        _battery_efficiency_attributes,
        _battery_efficiency_value,
    )

    coordinator = _coordinator(raw=0.7, conf=0.0, learned=0.75)
    # The state is the value the plan applies (#2088), here the configured default.
    assert _battery_efficiency_value(coordinator) == 90.0
    attrs = _battery_efficiency_attributes(coordinator)
    assert attrs["source"] == "default"
    assert attrs["learned_rejected"] == 70.0
    assert attrs["rejected_reason"] == "at_bound"


@pytest.mark.parametrize(
    ("case", "state", "applied_source", "reason", "learned_attr"),
    [
        ("accepted", 85.0, "learned", None, 85.0),
        ("low_confidence", 90.0, "default", "learned_rejected", 85.0),
        ("override", 80.0, "override", "learned_rejected", 85.0),
        ("none_learned", 90.0, "default", "no_learned_efficiency", None),
    ],
)
def test_sensor_state_and_reason_per_case(
    case, state, applied_source, reason, learned_attr
) -> None:
    from custom_components.alpha_ems_manager.sensor import (
        _battery_efficiency_attributes,
        _battery_efficiency_value,
    )
    from custom_components.alpha_ems_manager.sensor_provider import (
        battery_efficiency,
        unavailable_reason,
    )

    coordinator = {
        "accepted": _coordinator(raw=0.85, conf=0.8, learned=0.85),
        "low_confidence": _coordinator(raw=0.85, conf=0.2, learned=0.85),
        "override": _coordinator(raw=0.85, conf=0.8, learned=0.85, override=80.0),
        "none_learned": _coordinator(raw=None, conf=None, learned=None),
    }[case]
    assert _battery_efficiency_value(coordinator) == state
    report = battery_efficiency(coordinator)
    assert report["applied_source"] == applied_source
    assert report["confidence"] == (
        None if case == "none_learned" else report["confidence"]
    )
    attrs = _battery_efficiency_attributes(coordinator)
    assert attrs["learned"] == learned_attr
    assert attrs["applied_source"] == applied_source
    assert attrs["applied_pct"] == report["applied_pct"]
    # The state is the applied value in every case (#2088), so it is never
    # unknown and carries no unavailable reason; the cause stays readable below.
    assert attrs["unavailable_reason"] is None
    assert state == report["applied_pct"]
    found = unavailable_reason(coordinator, "battery_efficiency")
    assert found is not None
    if reason:
        assert found["code"] == reason and found["text"]


def test_diagnostics_report_carries_the_rejected_value() -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        _battery_efficiency_report,
    )

    coordinator = _coordinator(raw=0.998, conf=0.0, learned=0.97)
    # The counter-side report reads these; the stub did not carry them.
    coordinator.config.battery_charge_energy_entity = None
    coordinator.config.battery_discharge_energy_entity = None
    report = _battery_efficiency_report(coordinator)
    assert report["learned_rejected"] == 99.8
    assert report["rejected_reason"] == "at_bound"
    assert report["resolved"]["value"] == 90.0


def test_resolution_expressed_as_sourced() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.efficiency_resolve import (
        resolve_efficiency,
    )
    from custom_components.alpha_ems_manager.ems.provenance import Sourced

    assert resolve_efficiency(
        90.0, None, 0.85, 0.8, windows_valid=6
    ).as_sourced() == Sourced(85.0, "learned", 0.8)
    assert resolve_efficiency(90.0, None, None, None).as_sourced().source == (
        "default_unconfirmed"
    )
