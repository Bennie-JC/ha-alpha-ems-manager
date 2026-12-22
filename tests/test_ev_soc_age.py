"""A parked car's old SoC is accepted up to a limit and its age is exposed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import _soc_fraction

NOW = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
OPTS = {"ev_soc_entity": "sensor.soc", "ev_charger_entity": "binary_sensor.c"}


def _read(raw, age, opts=None):
    changed = NOW - age
    states = {
        "sensor.soc": SimpleNamespace(state=raw, last_changed=changed),
        "binary_sensor.c": SimpleNamespace(state="on", last_changed=NOW),
    }
    hass = MagicMock()
    hass.states.get.side_effect = states.get
    options = {**OPTS, **(opts or {})}
    state = ems_runner.read_ev_state(hass, options, NOW)
    return options, state


def test_three_hour_old_soc_is_used_with_its_age():
    options, st = _read("55", timedelta(hours=3))
    assert (st.soc, st.soc_health) == (55.0, "ok")
    assert st.soc_age_min == 180.0
    assert _soc_fraction(options, st) == (0.55, None)


def test_soc_older_than_the_limit_is_stale_and_not_zero():
    options, st = _read("55", timedelta(hours=25))
    assert st.soc is None and st.soc_health == "stale"
    assert st.soc_age_min is None
    assert _soc_fraction(options, st) == (None, "soc_stale")


def test_option_limit_in_minutes_overrides_the_default():
    _, st = _read("55", timedelta(minutes=61), {"ev_soc_max_age_min": 60})
    assert st.soc_health == "stale"
    _, st = _read("55", timedelta(minutes=59), {"ev_soc_max_age_min": 60})
    assert st.soc_health == "ok"
    _, st = _read("55", timedelta(hours=3), {"ev_soc_max_age_min": "junk"})
    assert st.soc_health == "ok"


def test_default_limit_boundary_and_fresh_reading():
    assert _read("55", timedelta(minutes=10))[1].soc_age_min == 10.0
    assert _read("55", timedelta(hours=24))[1].soc_health == "ok"
    assert _read("55", timedelta(hours=24, seconds=1))[1].soc_health == "stale"


def test_unavailable_is_unknown_and_never_zero():
    for raw in ("unavailable", "unknown", None):
        options, st = _read(raw, timedelta(hours=1))
        assert st.soc is None and st.soc_age_min is None
        assert st.soc_health == "unavailable"
        assert _soc_fraction(options, st) == (None, "soc_unavailable")


def test_fixed_30_minute_limit_would_turn_the_three_hour_case_red(monkeypatch):
    real = ems_runner.assess_reading
    monkeypatch.setattr(
        ems_runner,
        "assess_reading",
        lambda *a, **k: real(*a, **{**k, "max_age_s": 1800.0}),
    )
    _, st = _read("55", timedelta(hours=3))
    assert st.soc_health == "stale"
