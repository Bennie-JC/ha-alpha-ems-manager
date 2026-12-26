"""Price source and forecast-quarter count on sensors and dashboard (#1422)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
)
from custom_components.alpha_ems_manager.dashboard.titles import TITLES
from tests.test_price_sensors import attrs_of, fixed_now, make_coordinator  # noqa: F401


def with_fill(fill):
    coord = make_coordinator()
    coord.ems_shadow = SimpleNamespace(price_fill=fill)
    return coord


@pytest.mark.parametrize("key", ["import_price", "export_price"])
@pytest.mark.parametrize(
    ("fill", "source", "count"),
    [
        ({"filled_quarters": 0, "total_quarters": 96}, "published", 0),
        ({"filled_quarters": 30, "total_quarters": 96}, "mixed", 30),
        ({"filled_quarters": 96, "total_quarters": 96}, "local_forecast", 96),
        ({"filled_quarters": 0, "total_quarters": 0}, "none", 0),
        (None, "none", 0),
    ],
)
def test_price_source_and_forecast_quarters(key, fill, source, count):
    attrs = attrs_of(key, with_fill(fill))
    assert attrs["price_source"] == source
    assert attrs["forecast_quarters"] == count


def test_attributes_stay_scalar():
    attrs = attrs_of(
        "import_price", with_fill({"filled_quarters": 3, "total_quarters": 9})
    )
    assert isinstance(attrs["price_source"], str)
    assert isinstance(attrs["forecast_quarters"], int)


@pytest.mark.parametrize("language", ["nl", "en"])
def test_dashboard_note_is_conditional_on_forecast_quarters(language):
    from custom_components.alpha_ems_manager import const

    def resolve(key):
        return "sensor.import_price" if key == const.SENSOR_IMPORT_PRICE else None

    config = build_dashboard(InstallationProfile(), resolve, language)
    found = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "markdown" and "forecast_quarters" in str(
                node.get("content")
            ):
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(config)
    assert len(found) == 1
    content = found[0]["content"]
    assert "state_attr('sensor.import_price', 'forecast_quarters')" in content
    note = TITLES[language]["card_price_source_note"]
    assert note in content
    assert "confirmed" in note or "bevestigde" in note


@pytest.mark.parametrize(
    ("fill", "estimated", "first"),
    [
        ({"filled_quarters": 0, "total_quarters": 96}, False, None),
        (
            {
                "filled_quarters": 30,
                "total_quarters": 96,
                "prices_estimated": True,
                "first_estimated_start": "2027-01-05T10:00:00+00:00",
            },
            True,
            "2027-01-05T10:00:00+00:00",
        ),
        (
            {
                "filled_quarters": 96,
                "total_quarters": 96,
                "prices_estimated": True,
                "first_estimated_start": "2027-01-05T00:00:00+00:00",
            },
            True,
            "2027-01-05T00:00:00+00:00",
        ),
        (
            {
                "filled_quarters": 0,
                "total_quarters": 0,
                "prices_estimated": True,
                "first_estimated_start": "x",
            },
            False,
            None,
        ),
        (None, False, None),
    ],
)
def test_estimated_attributes_are_scalars(fill, estimated, first):
    attrs = attrs_of("import_price", with_fill(fill))
    assert attrs["prices_estimated"] is estimated
    assert attrs["first_estimated_start"] == first
