"""Guard: the recorded attributes of every EMS sensor stay under the limit (#531)."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest

from custom_components.alpha_ems_manager.realized import DayAccounting
from custom_components.alpha_ems_manager.sensor import SENSORS, UNRECORDED_ATTRIBUTES

from .test_beta37_economic_value import summary

RECORDER_LIMIT = 16384
ECONOMIC_VALUE_TARGET = 8192

pytestmark = pytest.mark.usefixtures("setup_integration")


def _size(attributes: dict[str, Any]) -> int:
    return len(json.dumps(attributes, separators=(",", ":"), default=str))


def recorded_sizes(coordinator: Any, descriptions: Any = SENSORS) -> dict[str, int]:
    """Return the recorded attribute size of every description with attributes.

    Names in ``UNRECORDED_ATTRIBUTES`` are dropped only for descriptions that use
    the unrecorded entity class (``unrecorded=True``).
    """
    sizes: dict[str, int] = {}
    for description in descriptions:
        if description.attributes_fn is None:
            continue
        attributes = description.attributes_fn(coordinator)
        if description.unrecorded:
            attributes = {
                k: v for k, v in attributes.items() if k not in UNRECORDED_ATTRIBUTES
            }
        sizes[description.key] = _size(attributes)
    return sizes


def oversize(sizes: dict[str, int]) -> dict[str, int]:
    return {key: size for key, size in sizes.items() if size >= RECORDER_LIMIT}


def _full_accounting() -> dict[str, Any]:
    """A day-accounting block with every required field filled (invented)."""
    values: dict[str, Any] = {}
    for field in dataclasses.fields(DayAccounting):
        if (
            field.default is dataclasses.MISSING
            and field.default_factory is dataclasses.MISSING
        ):
            text = str(field.type)
            values[field.name] = (
                -1.2345 if "float" in text else 7 if "int" in text else "x" * 12
            )
    return DayAccounting(**values).as_dict()


@pytest.fixture
def coordinator(setup_integration, monkeypatch):
    coord = setup_integration.runtime_data
    payload = summary()
    payload["today_accounting"] = _full_accounting()
    monkeypatch.setattr(coord, "economic_value", lambda: payload)
    return coord


def test_every_sensor_with_attributes_stays_under_the_recorder_limit(coordinator):
    sizes = recorded_sizes(coordinator)
    assert "economic_value" in sizes
    assert not oversize(sizes), f"recorded attribute bytes per sensor: {sizes}"


def test_economic_value_recorded_attributes_are_under_the_target(coordinator):
    # Measured before the change: 12304 bytes recorded on this fixture (75% of the
    # limit); after moving the two largest nested blocks out it must stay < 8192.
    assert recorded_sizes(coordinator)["economic_value"] < ECONOMIC_VALUE_TARGET


def test_the_economic_value_attribute_names_are_unchanged(coordinator):
    description = next(d for d in SENSORS if d.key == "economic_value")
    attributes = description.attributes_fn(coordinator)
    assert {"today_accounting", "plan", "stored_value", "figure_basis"} <= set(
        attributes
    )
    assert description.unrecorded is True


def _mutated(key: str, attributes: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(
        dataclasses.replace(d, attributes_fn=lambda _c, a=attributes: a)
        if d.key == key
        else d
        for d in SENSORS
    )


def test_the_guard_fails_when_a_sensor_exceeds_the_limit(coordinator):
    mutated = _mutated("control_state", {"blob": "x" * RECORDER_LIMIT})
    assert set(oversize(recorded_sizes(coordinator, mutated))) == {"control_state"}


def test_an_unrecorded_name_is_not_dropped_for_a_plain_sensor(coordinator):
    # ``quarters`` is excluded only on descriptions with ``unrecorded=True``.
    plain = next(d for d in SENSORS if d.attributes_fn and not d.unrecorded)
    mutated = _mutated(plain.key, {"quarters": "x" * RECORDER_LIMIT})
    assert set(oversize(recorded_sizes(coordinator, mutated))) == {plain.key}
    unrecorded = _mutated("lp_plan_series", {"quarters": "x" * RECORDER_LIMIT})
    assert not oversize(recorded_sizes(coordinator, unrecorded))
