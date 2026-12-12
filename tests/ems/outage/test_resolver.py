"""Tests for the outage device-over-area resolver."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.outage.policy_schema import (
    KIND_AREA,
    KIND_DEVICE,
    OutagePolicy,
    TargetPolicy,
)
from custom_components.alpha_ems_manager.ems.outage.resolver import (
    ResolvedDevice,
    resolve_device,
    resolve_devices,
)


def _t(tid, kind, prio, actions=()):
    return TargetPolicy(tid, kind, prio, frozenset(actions))


POLICY = OutagePolicy(
    targets=(
        _t("kitchen", KIND_AREA, "p3", ("limit", "off")),
        _t("oven", KIND_DEVICE, "p1", ("limit",)),
        _t("hall", KIND_AREA, "p0", ("limit", "off")),
    )
)


def test_device_priority_overrides_area() -> None:
    res = resolve_device(POLICY, "oven", "kitchen", ["kitchen"], ["oven"])
    assert res == ResolvedDevice("p1", frozenset({"limit"}))


def test_device_without_own_setting_uses_selected_area() -> None:
    res = resolve_device(POLICY, "lamp", "kitchen", ["kitchen"], ["lamp"])
    assert res == ResolvedDevice("p3", frozenset({"limit", "off"}))


def test_unselected_device_is_none_even_if_area_selected() -> None:
    assert resolve_device(POLICY, "lamp", "kitchen", ["kitchen"], []) is None
    assert resolve_device(POLICY, "oven", "kitchen", ["kitchen"], []) is None


def test_selected_device_in_unselected_area_uses_device_alone() -> None:
    res = resolve_device(POLICY, "oven", "kitchen", [], ["oven"])
    assert res == ResolvedDevice("p1", frozenset({"limit"}))
    assert resolve_device(POLICY, "lamp", "kitchen", [], ["lamp"]) is None


def test_selected_device_without_any_setting_is_none() -> None:
    assert resolve_device(POLICY, "x", None, ["kitchen"], ["x"]) is None


def test_p0_never_resolves_to_off() -> None:
    res = resolve_device(POLICY, "lamp", "hall", ["hall"], ["lamp"])
    assert res == ResolvedDevice("p0", frozenset({"limit"}))
    bad = OutagePolicy(targets=(_t("d", KIND_DEVICE, "p0", ("off", "pause")),))
    assert resolve_device(bad, "d", None, [], ["d"]).allowed_actions == {"pause"}


def test_output_is_sorted_and_deterministic() -> None:
    areas = {"z": "kitchen", "a": "kitchen", "m": None, "oven": "kitchen"}
    r1 = resolve_devices(POLICY, areas, ["kitchen"], ["z", "oven", "a"])
    r2 = resolve_devices(
        POLICY, dict(reversed(areas.items())), ["kitchen"], {"a", "oven", "z"}
    )
    assert list(r1) == ["a", "m", "oven", "z"]
    assert r1 == r2
    assert r1["m"] is None
    assert r1["oven"].priority == "p1"
    assert r1["a"].priority == "p3"
