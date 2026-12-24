"""Shadow EV plan: per-step maximum capped by the measured car power."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.easee_write import EvWriteState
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


def test_helper_flag_false_is_unchanged():
    assert effective_power_max_w(11000.0, 1400.0, 9.86, False) == (9860.0, "measured")


def test_helper_flag_true_uses_option():
    assert effective_power_max_w(11000.0, 1400.0, 5.0, True) == (11000.0, "option")


def test_spec_limit_lowered_by_ems_uses_option():
    state = EvState(True, power_median_kw=5.0, limit_lowered_by_ems=True)
    r = ev_spec_from_state(OPTS, state, NOW)
    assert r.spec.power_max_kw == pytest.approx(11.0)
    assert (r.power_cap_source, r.power_cap_w) == ("option", 11000.0)


class _SeqRunner(_Runner):
    _ev_limit_lowered_by_ems = ems_runner.ShadowRunner._ev_limit_lowered_by_ems

    def __init__(self):
        super().__init__()
        self.ev_write = EvWriteState()

    def step(self, kw):
        """One planning pass as ``_with_ev`` does it: flag, buffer, median, cap."""
        lowered = self._ev_limit_lowered_by_ems(OPTS)
        if lowered:
            self._ev_power_samples.clear()
        median = None if lowered else self._ev_power_median(_state(kw), OPTS)
        return effective_power_max_w(11000.0, 1400.0, median, lowered)


def test_sequence_lower_raise_charge_recovers_full_power():
    r = _SeqRunner()
    r.ev_write.last_written = (16.0, 16.0, 16.0)
    for _ in range(EV_POWER_SAMPLES):
        cap = r.step(9.0)
    assert cap == (9000.0, "measured")
    # The EMS lowers the limit: the car draws less, but the cap must not follow.
    r.ev_write.last_written = (8.0, 8.0, 8.0)
    for _ in range(EV_POWER_SAMPLES + 2):
        assert r.step(5.5) == (11000.0, "option")
    assert len(r._ev_power_samples) == 0
    # The EMS raises the limit again and the car charges at its full power.
    r.ev_write.last_written = (16.0, 16.0, 16.0)
    seen = [r.step(11.0) for _ in range(EV_POWER_SAMPLES)]
    assert seen[-1] == (11000.0, "option")
    assert all(s == (11000.0, "option") for s in seen)


def test_flag_survives_restart_via_restored_write_state():
    old = EvWriteState(
        last_written=(8.0, 8.0, 8.0),
        written_at=NOW,
    )
    r = _SeqRunner()
    assert r.ev_write.restore(old.snapshot(), NOW)
    assert r._ev_limit_lowered_by_ems(OPTS) is True
    assert r.step(5.0) == (11000.0, "option")


def test_flag_false_without_write_or_at_maximum():
    r = _SeqRunner()
    assert r._ev_limit_lowered_by_ems(OPTS) is False
    r.ev_write.last_written = (16.0, 16.0, 16.0)
    assert r._ev_limit_lowered_by_ems(OPTS) is False
    assert r._ev_limit_lowered_by_ems({"ev_max_current_a": 10.0}) is False


def test_runner_call_site_ignores_median_after_ems_lowered_limit(monkeypatch):
    import asyncio

    from .. import test_ev_shadow as t

    real = ems_runner.read_ev_state

    def fake(hass, options, now):
        return replace(
            real(hass, options, now), connected=True, power_kw=5.0, power_health="ok"
        )

    monkeypatch.setattr(ems_runner, "read_ev_state", fake)
    t._fixed_side_plan(monkeypatch, 3.0)
    opts = {**t.OPTS, "ev_power_min_w": 1400.0, "ev_power_max_w": 11000.0}
    coord = t._coord(options=opts)
    runner = coord.ems_shadow
    runner.ev_write.last_written = (8.0, 8.0, 8.0)
    for _ in range(EV_POWER_SAMPLES + 1):
        asyncio.run(runner.async_run(coord, t.NOW, t._view()))
    block = runner.ev_shadow_diagnostics(coord)
    assert block["power_cap_source"] == "option"
    assert block["power_cap_w"] == 11000.0
    assert len(runner._ev_power_samples) == 0
