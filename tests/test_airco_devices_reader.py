"""The airco list reader: list wins, old key falls back, never writes."""

from __future__ import annotations

import copy

from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_DEVICE,
    CONF_AIRCO_DEVICES,
)
from custom_components.alpha_ems_manager.ems.execution.airco_devices import (
    read_airco_devices,
)


def test_list_only() -> None:
    assert read_airco_devices({CONF_AIRCO_DEVICES: ["climate.a", "climate.b"]}) == [
        "climate.a",
        "climate.b",
    ]


def test_old_key_only() -> None:
    assert read_airco_devices({CONF_AIRCO_DEVICE: "climate.a"}) == ["climate.a"]


def test_neither() -> None:
    assert read_airco_devices({}) == []
    assert read_airco_devices({CONF_AIRCO_DEVICE: ""}) == []
    assert read_airco_devices({CONF_AIRCO_DEVICE: None}) == []


def test_both_list_wins() -> None:
    opts = {CONF_AIRCO_DEVICES: ["climate.b"], CONF_AIRCO_DEVICE: "climate.a"}
    assert read_airco_devices(opts) == ["climate.b"]


def test_empty_list_falls_back() -> None:
    opts = {CONF_AIRCO_DEVICES: [], CONF_AIRCO_DEVICE: "climate.a"}
    assert read_airco_devices(opts) == ["climate.a"]


def test_read_only_and_idempotent() -> None:
    opts = {CONF_AIRCO_DEVICE: "climate.a"}
    before = copy.deepcopy(opts)
    first = read_airco_devices(opts)
    assert read_airco_devices(opts) == first
    assert opts == before
    assert CONF_AIRCO_DEVICES not in opts
    first.append("x")
    assert read_airco_devices(opts) == ["climate.a"]
