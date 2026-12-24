"""Shadow EV plan: per-step maximum capped by the measured car power."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.ev.const import EV_POWER_SAMPLES
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (
    EvState,
    effective_power_max_w,
    ev_spec_from_state,
)

NOW = datetime(2027, 1, 5, 10, 7, tzinfo=ZoneInfo("Europe/Amsterdam"))
OPTS = {
    "ev_planning_enabled": True,
    "ev_departure_time": "17:00:00",
    "ev_required_energy_kwh": 10.0,
    "ev_power_min_w": 1400.0,
    "ev_power_max_w": 11000.0,
}


def test_helper_caps_at_median_below_option():
    assert effective_power_max_w(11000.0, 1400.0, 9.86) == (9860.0, "measured")


def test_helper_never_below_min():
    assert effective_power_max_w(11000.0, 1400.0, 0.5) == (1400.0, "measured")


@pytest.mark.parametrize("median", [11.0, 12.5])
def test_helper_median_at_or_above_option_keeps_option(median):
    assert effective_power_max_w(11000.0, 1400.0, median) == (11000.0, "option")


@pytest.mark.parametrize("median", [None, 0.0, -1.0, float("nan"), float("inf")])
def test_helper_unusable_median_keeps_option(median):
    assert effective_power_max_w(11000.0, 1400.0, median) == (11000.0, "option")


def test_spec_uses_median_as_step_maximum():
    r = ev_spec_from_state(OPTS, EvState(True, power_median_kw=9.86), NOW)
    assert r.spec.power_max_kw == pytest.approx(9.86)
    assert (r.power_cap_source, r.power_cap_w) == ("measured", 9860.0)


def test_spec_median_above_option_keeps_option():
    r = ev_spec_from_state(OPTS, EvState(True, power_median_kw=12.0), NOW)
    assert r.spec.power_max_kw == pytest.approx(11.0)
    assert r.power_cap_source == "option"


def test_spec_without_median_is_identical_to_before():
    base = ev_spec_from_state(OPTS, EvState(True), NOW)
    assert base.spec.power_max_kw == pytest.approx(11.0)
    assert base.power_cap_source == "option"
    assert (
        base.spec
        == ev_spec_from_state(OPTS, EvState(True, power_median_kw=None), NOW).spec
    )


def test_spec_not_connected_has_no_cap():
    r = ev_spec_from_state(OPTS, EvState(False, power_median_kw=5.0), NOW)
    assert r.spec is None and r.power_cap_source is None


class _Runner:
    _ev_power_median = ems_runner.ShadowRunner._ev_power_median

    def __init__(self):
        from collections import deque

        self._ev_power_samples = deque(maxlen=EV_POWER_SAMPLES)


def _state(kw, health="ok", connected=True):
    return EvState(connected, power_kw=kw, power_health=health)


def test_runner_median_needs_full_buffer_then_uses_median():
    r = _Runner()
    seen = [r._ev_power_median(_state(k), OPTS) for k in (9, 9, 10, 9, 20)]
    assert seen == [None] * (EV_POWER_SAMPLES - 1) + [9.0]


@pytest.mark.parametrize(
    "bad",
    [
        _state(9.0, health="stale"),
        _state(1.0),
        _state(None),
        _state(9, connected=False),
    ],
)
def test_runner_buffer_cleared_without_usable_power(bad):
    r = _Runner()
    for _ in range(EV_POWER_SAMPLES):
        r._ev_power_median(_state(9.0), OPTS)
    assert r._ev_power_median(bad, OPTS) is None
    assert len(r._ev_power_samples) == 0
    assert r._ev_power_median(_state(9.0), OPTS) is None


def test_runner_median_feeds_plan_and_diagnostics(monkeypatch):
    import asyncio

    from .. import test_ev_shadow as t

    kws = iter([9.0] * 10)
    real = ems_runner.read_ev_state

    def fake(hass, options, now):
        return replace(
            real(hass, options, now),
            connected=True,
            power_kw=next(kws),
            power_health="ok",
        )

    monkeypatch.setattr(ems_runner, "read_ev_state", fake)
    t._fixed_side_plan(monkeypatch, 3.0)
    opts = {**t.OPTS, "ev_power_min_w": 1400.0, "ev_power_max_w": 11000.0}
    coord = t._coord(options=opts)
    for _ in range(EV_POWER_SAMPLES):
        asyncio.run(coord.ems_shadow.async_run(coord, t.NOW, t._view()))
        runner = coord.ems_shadow
        if runner._ev_spec is not None:
            assert runner.ev_shadow_diagnostics(coord)["power_cap_source"] in (
                "option",
                "measured",
            )
    block = runner.ev_shadow_diagnostics(coord)
    assert block["power_cap_source"] == "measured"
    assert block["power_cap_w"] == 9000.0
    assert runner._ev_spec.power_max_kw == pytest.approx(9.0)
    coord.hass.services.async_call.assert_not_called()
