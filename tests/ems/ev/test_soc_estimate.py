"""Frozen car SoC detection and estimate from session energy."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.ev import const as c
from custom_components.alpha_ems_manager.ems.ev.soc_estimate import (
    estimate_frozen_soc,
)

START = datetime(2026, 12, 26, 2, 0)
NOW = START + timedelta(minutes=17)


def _call(**over):
    kw = {
        "soc_pct": 65.0,
        "soc_changed_at": START - timedelta(hours=3),
        "running_since": START,
        "now": NOW,
        "session_kwh": 3.0,
        "battery_kwh": 60.0,
        "efficiency": 0.9,
    }
    kw.update(over)
    return estimate_frozen_soc(**kw)


def test_ac1_night_session_estimates_above_measured():
    r = _call()
    assert r.source == c.SOC_SOURCE_ESTIMATED
    assert r.reason == c.SOC_ESTIMATE_OK
    assert 65.0 < r.soc_pct <= 100.0
    assert r.soc_pct == pytest.approx(65.0 + 3.0 / (60 / 100 / 0.9))


def test_ac2_changed_in_session_is_measured():
    r = _call(soc_changed_at=START + timedelta(minutes=5))
    assert (r.soc_pct, r.source, r.reason) == (
        65.0,
        c.SOC_SOURCE_MEASURED,
        c.SOC_ESTIMATE_CHANGED_IN_SESSION,
    )


@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"now": START + timedelta(minutes=9)}, c.SOC_ESTIMATE_NOT_FROZEN),
        ({"session_kwh": 0.49}, c.SOC_ESTIMATE_NO_ENERGY),
        ({"running_since": None}, c.SOC_ESTIMATE_NO_SESSION),
    ],
)
def test_ac3_not_frozen_or_no_energy(over, reason):
    r = _call(**over)
    assert (r.soc_pct, r.source, r.reason) == (65.0, c.SOC_SOURCE_MEASURED, reason)


def test_ac3_boundaries_are_inclusive():
    r = _call(now=START + timedelta(minutes=10), session_kwh=0.5)
    assert r.source == c.SOC_SOURCE_ESTIMATED


def test_ac4_clamped_at_100_and_not_below_measured():
    assert _call(soc_pct=99.0, session_kwh=30.0).soc_pct == 100.0
    assert _call(kwh_per_pct=1e12).soc_pct >= 65.0


def test_kwh_per_pct_overrides_model():
    assert _call(kwh_per_pct=1.0).soc_pct == pytest.approx(68.0)


@pytest.mark.parametrize(
    "over",
    [{"battery_kwh": None, "efficiency": None}, {"battery_kwh": 0.0}],
)
def test_ac5_no_battery(over):
    r = _call(**over)
    assert (r.soc_pct, r.reason) == (None, c.SOC_ESTIMATE_NO_BATTERY)


@pytest.mark.parametrize(
    "over",
    [
        {"soc_pct": math.nan},
        {"soc_pct": None},
        {"session_kwh": math.nan},
        {"session_kwh": -1.0},
        {"battery_kwh": -5.0},
        {"efficiency": math.nan},
        {"kwh_per_pct": -1.0, "battery_kwh": None},
        {"now": None},
    ],
)
def test_ac5_bad_input_never_raises(over):
    r = _call(**over)
    assert r.soc_pct is None or math.isfinite(r.soc_pct)


def test_ac6_no_homeassistant_import():
    import custom_components.alpha_ems_manager.ems.ev.soc_estimate as m

    src = Path(m.__file__).read_text()
    assert "homeassistant" not in src
