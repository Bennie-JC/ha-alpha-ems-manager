"""A parked car's old SoC is accepted up to a limit and its age is exposed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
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


def _read_car(age_raw, unit=None, soc_age=timedelta(hours=3), entity=True):
    states = {
        "sensor.soc": SimpleNamespace(state="55", last_changed=NOW - soc_age),
        "binary_sensor.c": SimpleNamespace(state="on", last_changed=NOW),
        "sensor.age": SimpleNamespace(
            state=age_raw,
            attributes={"unit_of_measurement": unit} if unit else {},
            last_changed=NOW,
        ),
    }
    hass = MagicMock()
    hass.states.get.side_effect = states.get
    options = {**OPTS, **({"ev_soc_age_entity": "sensor.age"} if entity else {})}
    return ems_runner.read_ev_state(hass, options, NOW)


def test_car_age_timestamp_is_used_with_source_car():
    st = _read_car((NOW - timedelta(minutes=90)).isoformat())
    assert (st.soc_age_min, st.soc_age_source) == (90.0, "car")


def test_car_age_timestamp_in_another_timezone():
    local = (NOW - timedelta(minutes=30)).astimezone(timezone(timedelta(hours=2)))
    st = _read_car(local.isoformat())
    assert (st.soc_age_min, st.soc_age_source) == (30.0, "car")


def test_car_age_number_units():
    assert _read_car("45", "min").soc_age_min == 45.0
    assert _read_car("2", "h").soc_age_min == 120.0
    assert _read_car("600", "s").soc_age_min == 10.0
    assert _read_car("7").soc_age_min == 7.0
    assert _read_car("7").soc_age_source == "car"


def test_no_entity_falls_back_to_last_changed():
    st = _read_car("5", "min", entity=False)
    assert (st.soc_age_min, st.soc_age_source) == (180.0, "last_changed")


def test_unusable_car_age_falls_back_to_last_changed():
    future = (NOW + timedelta(minutes=5)).isoformat()
    naive = datetime(2027, 1, 5, 11, 0).isoformat()
    for raw, unit in (
        ("junk", None),
        ("unavailable", None),
        ("unknown", None),
        (None, None),
        ("-3", "min"),
        ("5", "days"),
        ("nan", "min"),
        (future, None),
        (naive, None),
    ):
        st = _read_car(raw, unit)
        assert (st.soc_age_min, st.soc_age_source) == (180.0, "last_changed"), raw


def test_no_soc_means_no_age_source():
    st = _read_car("5", "min")
    assert st.soc_age_source == "car"
    states = {"sensor.soc": SimpleNamespace(state="unavailable", last_changed=NOW)}
    hass = MagicMock()
    hass.states.get.side_effect = states.get
    st = ems_runner.read_ev_state(
        hass, {**OPTS, "ev_soc_age_entity": "sensor.age"}, NOW
    )
    assert st.soc_age_source is None


def test_car_age_does_not_hide_the_unchanged_minutes():
    st = _read_car("13", "min", soc_age=timedelta(hours=2))
    assert (st.soc_age_min, st.soc_age_source) == (13.0, "car")
    assert st.soc_unchanged_min == 120.0


def test_without_age_entity_unchanged_equals_age():
    st = _read_car("13", "min", soc_age=timedelta(hours=2), entity=False)
    assert st.soc_unchanged_min == st.soc_age_min == 120.0


def test_stale_soc_keeps_unchanged_from_last_changed(monkeypatch):
    real = ems_runner.assess_reading
    monkeypatch.setattr(
        ems_runner,
        "assess_reading",
        lambda *a, **k: real(*a, **{**k, "max_age_s": 1800.0}),
    )
    _, st = _read("55", timedelta(hours=3))
    assert st.soc_health == "stale"
    assert st.soc_unchanged_min == 180.0


def test_unavailable_soc_keeps_unchanged_but_missing_entity_is_none():
    _, st = _read("unavailable", timedelta(hours=1))
    assert st.soc_unchanged_min == 60.0
    hass = MagicMock()
    hass.states.get.return_value = None
    st = ems_runner.read_ev_state(hass, OPTS, NOW)
    assert st.soc_unchanged_min is None
    st = ems_runner.read_ev_state(hass, {"ev_charger_entity": "binary_sensor.c"}, NOW)
    assert st.soc_unchanged_min is None
