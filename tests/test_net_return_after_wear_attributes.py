"""Recorded attributes of net_return_after_wear stay under the recorder limit."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor
from custom_components.alpha_ems_manager.sensor import (
    UNRECORDED_ATTRIBUTES,
    AlphaEmsUnrecordedSensor,
)
from custom_components.alpha_ems_manager.sensor_provider import (
    SIX_FIGURE_NAMES,
    SIX_FIGURE_SCOPES,
    flat_six_figures,
    unrecorded_six_figure_attributes,
)

LIMIT = 16384
REGIMES = ("netting_2026", "post_netting_2027")
_REASON = (
    "missing input: no-solar reference cost of 14 sealed days, the figure needs "
    "the cost of the house without solar and battery for every summed day"
)
#: Figures that carry no value in the fixture, so their reasons are present.
_NO_VALUE = ("solar_benefit_eur", "ems_extra_eur", "battery_loss_eur")


def _figure(name: str) -> dict:
    if name in _NO_VALUE:
        return {
            "value": None,
            "reason": _REASON,
            "days_used": 0,
            "missing_first": "2026-11-01",
            "missing_last": "2026-12-20",
        }
    return {
        "value": 1.25,
        "days_used": 30,
        "missing_first": "2026-11-01",
        "missing_last": "2026-12-20",
    }


def _six() -> dict:
    block = {"days": 30, **{n: _figure(n) for n in SIX_FIGURE_NAMES}}
    return {
        scope: {"by_regime": {r: dict(block) for r in REGIMES}}
        for scope in SIX_FIGURE_SCOPES
    }


def _full_attrs(monkeypatch: pytest.MonkeyPatch) -> dict:
    flat = flat_six_figures(_six())
    monkeypatch.setattr(sensor, "six_figures_attributes", lambda _c: dict(flat))
    monkeypatch.setattr(
        sensor,
        "_missing_days_attributes_of",
        lambda _c: {
            "missing_days": [f"2026-12-{d:02d}" for d in range(13, 21)],
            "missing_days_total": 40,
            "unfigured_days": [f"2026-11-{d:02d}" for d in range(1, 9)],
            "unfigured_days_total": 12,
        },
    )
    return sensor._net_return_after_wear_attributes(SimpleNamespace())


def _size(attrs: dict) -> int:
    return len(json.dumps(attrs, separators=(",", ":")))


def _recorded(attrs: dict, unrecorded=UNRECORDED_ATTRIBUTES) -> dict:
    return {k: v for k, v in attrs.items() if k not in unrecorded}


def _family(key: str) -> str:
    for suffix in (
        "_reason_code",
        "_reason",
        "_days_used",
        "_missing_first",
        "_missing_last",
    ):
        if key.endswith(suffix):
            suffix = suffix.lstrip("_")
            break
    else:
        suffix = "value"
    regime = any(f"_{r}_" in key for r in REGIMES)
    return f"{'regime_' if regime else ''}{suffix}"


#: The unrecorded set as it was before #5660.
_BEFORE = frozenset(
    {"quarters", "today_accounting", "plan", "prices", "lp_house_load_kw"}
    | {"plan_vs_executed"}
)


def _description():
    return next(
        d for d in sensor.SENSORS if d.key == sensor.SENSOR_NET_RETURN_AFTER_WEAR
    )


def test_recorded_attributes_fit_the_recorder(monkeypatch):
    attrs = _full_attrs(monkeypatch)
    assert _size(_recorded(attrs)) < LIMIT


def test_fixture_was_over_the_limit_before_the_change(monkeypatch):
    attrs = _full_attrs(monkeypatch)
    assert _size(_recorded(attrs, _BEFORE)) > LIMIT
    assert _size(_recorded(attrs)) < LIMIT


def test_every_excluded_family_is_needed_to_meet_the_limit(monkeypatch):
    attrs = _full_attrs(monkeypatch)
    excluded = {k for k in attrs if k in UNRECORDED_ATTRIBUTES and k not in _BEFORE}
    families = {_family(k) for k in excluded}
    assert families == {
        "regime_reason",
        "reason",
        "regime_reason_code",
        "missing_first",
        "missing_last",
    }
    for fam in families:
        keep = UNRECORDED_ATTRIBUTES - {k for k in excluded if _family(k) == fam}
        assert _size(_recorded(attrs, keep)) >= LIMIT, fam


def test_sensor_is_unrecorded_and_keeps_every_key(monkeypatch):
    assert _description().unrecorded is True
    assert issubclass(AlphaEmsUnrecordedSensor, sensor.AlphaEmsSensor)
    attrs = _full_attrs(monkeypatch)
    flat = flat_six_figures(_six())
    for key in flat:
        if key != "cells":
            assert key in attrs, key
    for scope in SIX_FIGURE_SCOPES:
        for name in _NO_VALUE:
            assert f"{scope}_{name}_reason" in attrs
    assert "cells" not in attrs
    # the excluded names really exist on the live state
    assert UNRECORDED_ATTRIBUTES & attrs.keys() >= (
        unrecorded_six_figure_attributes() & attrs.keys()
    )
    assert len(unrecorded_six_figure_attributes() & attrs.keys()) > 100


def test_list_attributes_hold_at_most_eight_items(monkeypatch):
    attrs = _full_attrs(monkeypatch)
    for key, value in attrs.items():
        if isinstance(value, (list, tuple)):
            assert len(value) <= 8, key
