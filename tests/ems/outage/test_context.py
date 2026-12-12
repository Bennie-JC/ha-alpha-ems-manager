import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.outage import context as c
from custom_components.alpha_ems_manager.ems.outage.context import (
    DecisionContext,
    build_context,
)
from custom_components.alpha_ems_manager.ems.outage.detection import SourceReading

WINTER = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
SUMMER = datetime(2026, 7, 15, 12, 0, tzinfo=UTC)


def _r(value, available=True):
    return SourceReading(value=value, age_s=1.0, available=available)


def test_full_context_and_hashable():
    end = WINTER + timedelta(hours=2)
    ctx = build_context(
        {
            c.CONTEXT_PRESENCE: _r("off"),
            c.CONTEXT_INDOOR_TEMP: _r(19.5),
            c.CONTEXT_OUTDOOR_TEMP: _r(-1.0),
            c.CONTEXT_LOAD: _r(0.8),
        },
        WINTER,
        announced_end=end,
        solar_forecast_kwh=3.2,
    )
    assert ctx.presence is False
    assert (ctx.indoor_temp_c, ctx.outdoor_temp_c) == (19.5, -1.0)
    assert ctx.frost_risk is True
    assert ctx.measured_load_kw == 0.8
    assert ctx.solar_forecast_kwh == 3.2
    assert ctx.announced_end == end
    assert ctx.is_night is False
    assert isinstance(hash(ctx), int)
    with pytest.raises(dataclasses.FrozenInstanceError):
        ctx.presence = True  # type: ignore[misc]


def test_fields_are_scalars_only():
    banned = ("list", "dict", "set", "tuple", "Mapping", "Sequence")
    names = {f.name for f in dataclasses.fields(DecisionContext)}
    assert names == {
        "now",
        "is_night",
        "presence",
        "indoor_temp_c",
        "outdoor_temp_c",
        "frost_risk",
        "measured_load_kw",
        "solar_forecast_kwh",
        "announced_end",
    }
    for f in dataclasses.fields(DecisionContext):
        assert not any(b in str(f.type) for b in banned), f.name


@pytest.mark.parametrize("missing", [{}, {c.CONTEXT_PRESENCE: _r(None, False)}])
def test_presence_unknown_is_present(missing):
    assert build_context(missing, SUMMER).presence is True


def test_outdoor_unknown_frost_in_november_to_march():
    for month in (11, 12, 1, 2, 3):
        assert build_context({}, datetime(2026, month, 10, 12, tzinfo=UTC)).frost_risk
    for month in range(4, 11):
        assert not build_context(
            {}, datetime(2026, month, 10, 12, tzinfo=UTC)
        ).frost_risk


def test_outdoor_unavailable_reading_is_unknown():
    ctx = build_context({c.CONTEXT_OUTDOOR_TEMP: _r(15.0, False)}, WINTER)
    assert ctx.outdoor_temp_c is None and ctx.frost_risk is True


def test_outdoor_known_overrides_season():
    assert build_context({c.CONTEXT_OUTDOOR_TEMP: _r(10.0)}, WINTER).frost_risk is False
    assert build_context({c.CONTEXT_OUTDOOR_TEMP: _r(1.0)}, SUMMER).frost_risk is True


def test_load_unknown_is_none():
    assert build_context({}, WINTER).measured_load_kw is None
    assert (
        build_context({c.CONTEXT_LOAD: _r(1.0, False)}, WINTER).measured_load_kw is None
    )
    assert build_context({c.CONTEXT_LOAD: _r("x")}, WINTER).measured_load_kw is None


def test_indoor_unknown_is_none():
    assert build_context({}, WINTER).indoor_temp_c is None


def test_solar_and_announced_end_default_none():
    ctx = build_context({}, WINTER)
    assert ctx.solar_forecast_kwh is None and ctx.announced_end is None


@pytest.mark.parametrize(
    ("hour", "night"), [(5, True), (6, False), (21, False), (22, True), (0, True)]
)
def test_is_night(hour, night):
    assert build_context({}, WINTER.replace(hour=hour)).is_night is night
