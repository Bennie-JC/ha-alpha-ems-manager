"""Expected airco consumption today/tomorrow, independent of steering (#5001).

Mode: shadow. Synthetic data only: the statistic ids and every kWh figure here
are made up for the test.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.energy.airco_expectation import (
    day_quarter_starts,
    expected_airco_kwh,
)
from custom_components.alpha_ems_manager.ems_history import airco_temperature_factor
from custom_components.alpha_ems_manager.storage import DayRecord

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2026, 3, 10, 12, 7, tzinfo=TZ)
SENSORS = {d.key: d for d in sensor_module.EXPECTATION_AIRCO_SENSORS}
TODAY = SENSORS["expected_airco_today"]
TOMORROW = SENSORS["expected_airco_tomorrow"]
SYNTHETIC_ROLES = {"sensor.synthetic_ac_energy": "airco"}


@pytest.fixture(autouse=True)
def _pin_clock(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda *a, **k: NOW)
    previous = sensor_module.dt_util.DEFAULT_TIME_ZONE
    sensor_module.dt_util.set_default_time_zone(TZ)
    yield
    sensor_module.dt_util.set_default_time_zone(previous)


def _records(count: int, quarter_kwh: float = 0.1) -> list[DayRecord]:
    first = NOW.date() - timedelta(days=count)
    return [
        DayRecord(
            day=first + timedelta(days=i),
            tz_key="Europe/Amsterdam",
            role_kwh={"airco": [quarter_kwh] * 96},
        )
        for i in range(count)
    ]


def _coordinator(records, *, options=None, view=None):
    return SimpleNamespace(
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options=options or {}),
        data=None,
        last_update_success=True,
        store=SimpleNamespace(learned_days=lambda before=None: list(records)),
        display_plan_view=lambda: view,
    )


def _plan_view(today=None, tomorrow=None):
    def day(kwh):
        return None if kwh is None else SimpleNamespace(components_kwh={"airco": kwh})

    return SimpleNamespace(
        expectation=SimpleNamespace(today=day(today), tomorrow=day(tomorrow))
    )


# --- pure function -------------------------------------------------------


def test_sum_of_the_selected_quarters() -> None:
    means = [0.1 * i for i in range(10)]
    assert expected_airco_kwh(means, 2, 3) == pytest.approx(0.2 + 0.3 + 0.4)
    assert expected_airco_kwh(means, 8, 5) == pytest.approx(0.8 + 0.9)
    assert expected_airco_kwh(means, 0, 0) == 0.0


@pytest.mark.parametrize(
    ("now", "today_n", "tomorrow_n"),
    [
        (datetime(2026, 3, 10, 12, 7, tzinfo=TZ), 47, 96),
        (datetime(2026, 3, 10, 12, 0, tzinfo=TZ), 47, 96),
        (datetime(2026, 3, 10, 23, 50, tzinfo=TZ), 0, 96),
        (datetime(2026, 3, 28, 12, 0, tzinfo=TZ), 47, 92),
        (datetime(2026, 10, 24, 12, 0, tzinfo=TZ), 47, 100),
    ],
)
def test_quarters_of_today_and_tomorrow(now, today_n, tomorrow_n) -> None:
    starts, t_n, m_n = day_quarter_starts(now, TZ)
    assert (t_n, m_n) == (today_n, tomorrow_n)
    assert len(starts) == today_n + tomorrow_n
    assert starts[0] > now


# --- sensors, steering and planning off -----------------------------------


def test_history_value_without_any_steering_option() -> None:
    c = _coordinator(_records(20), options={"device_roles": SYNTHETIC_ROLES})
    assert c.entry.options.get("airco_control_enabled") is None
    assert c.entry.options.get("airco_planning_enabled") is None
    assert TODAY.value_fn(c) == pytest.approx(47 * 0.1)
    assert TOMORROW.value_fn(c) == pytest.approx(96 * 0.1)
    attrs = TODAY.attributes_fn(c)
    assert attrs["source"] == "history"
    assert attrs["reason"] == "no_temperature_forecast"
    assert attrs["sample_days"] == 20


def test_fewer_than_14_days_uses_the_flat_mean_and_says_so() -> None:
    c = _coordinator(_records(5))
    assert TOMORROW.value_fn(c) == pytest.approx(9.6)
    attrs = TOMORROW.attributes_fn(c)
    assert attrs["reason"] == "insufficient_history"
    assert attrs["sample_days"] == 5


def test_temperature_forecast_changes_the_value(monkeypatch) -> None:
    records = _records(20)
    learned_c = 10.0
    slope = 2.0
    temps = {r.day: learned_c for r in records}
    forecast = {NOW.date(): 0.0, NOW.date() + timedelta(days=1): 15.0}
    monkeypatch.setattr(
        sensor_module,
        "_add_back_temperatures",
        lambda *a, **k: (slope, temps, forecast),
    )
    c = _coordinator(records)
    total = 96 * 0.1
    cold = airco_temperature_factor(total, slope, 0.0, learned_c)
    mild = airco_temperature_factor(total, slope, 15.0, learned_c)
    assert cold > 1.0 > mild
    assert TODAY.value_fn(c) == pytest.approx(47 * 0.1 * cold)
    assert TOMORROW.value_fn(c) == pytest.approx(96 * 0.1 * mild)
    attrs = TOMORROW.attributes_fn(c)
    assert attrs["source"] == "history_temperature"
    assert attrs["reason"] is None


def test_failing_weather_layer_leaves_the_flat_history(monkeypatch) -> None:
    def boom(*a, **k):
        raise RuntimeError("weather down")

    c = _coordinator(_records(20))
    # The helper swallows its own errors; a raising one must not kill the sensor
    # either when the layer is replaced by a stub returning nothing.
    monkeypatch.setattr(
        sensor_module, "_add_back_temperatures", lambda *a, **k: (0.0, {}, {})
    )
    assert TOMORROW.value_fn(c) == pytest.approx(9.6)
    monkeypatch.setattr(sensor_module, "_add_back_temperatures", boom)
    assert TOMORROW.value_fn(c) is None  # outer guard: never raises
    assert TOMORROW.attributes_fn(c)["reason"] == "no_airco_history"


def test_zero_history_is_none_with_a_reason() -> None:
    for records in ([], _records(20, quarter_kwh=0.0)):
        c = _coordinator(records)
        assert TODAY.value_fn(c) is None
        attrs = TODAY.attributes_fn(c)
        assert attrs["reason"] == "no_airco_history"
        assert attrs["unavailable_reason"] == "no_airco_history"


def test_unreadable_store_never_raises() -> None:
    c = SimpleNamespace(
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options={}),
        data=None,
        display_plan_view=lambda: None,
    )
    assert TODAY.value_fn(c) is None
    assert TOMORROW.attributes_fn(c)["unavailable_reason"] == "no_airco_history"


def test_plan_component_wins_and_is_not_added_to_history() -> None:
    c = _coordinator(_records(20), view=_plan_view(today=1.5, tomorrow=6.25))
    assert TODAY.value_fn(c) == 1.5
    assert TOMORROW.value_fn(c) == 6.25
    attrs = TOMORROW.attributes_fn(c)
    assert attrs["source"] == "plan"
    assert attrs["reason"] is None


def test_plan_view_without_airco_falls_back_to_history() -> None:
    view = SimpleNamespace(
        expectation=SimpleNamespace(
            today=SimpleNamespace(components_kwh={"ev": 3.0}),
            tomorrow=SimpleNamespace(components_kwh={}),
        )
    )
    c = _coordinator(_records(20), view=view)
    assert TODAY.value_fn(c) == pytest.approx(4.7)
    assert TODAY.attributes_fn(c)["source"] == "history"


def test_a_failing_plan_view_falls_back_to_history() -> None:
    c = _coordinator(_records(20))

    def boom():
        raise RuntimeError("no view")

    c.display_plan_view = boom
    assert TOMORROW.value_fn(c) == pytest.approx(9.6)


def test_sensors_do_not_read_the_steering_options() -> None:
    class Options(dict):
        def get(self, key, default=None):
            assert key != "airco_control_enabled" and key != "airco_planning_enabled"
            return super().get(key, default)

    c = _coordinator(_records(20), options=Options())
    assert TODAY.value_fn(c) is not None


# --- registration ----------------------------------------------------------


def _keys(options):
    return {
        d.key
        for d in sensor_module._expectation_descriptions(options, SimpleNamespace())
    }


def test_registered_with_a_synthetic_airco_role_only() -> None:
    assert {"expected_airco_today", "expected_airco_tomorrow"} <= _keys(
        {"device_roles": SYNTHETIC_ROLES}
    )
    assert not {"expected_airco_today", "expected_airco_tomorrow"} & _keys({})
    assert not {"expected_airco_today"} & _keys(
        {"device_roles": {"sensor.synthetic_boiler": "boiler"}}
    )
    assert "expected_airco_today" in _keys({"airco_planning_enabled": True})


def test_sensor_attributes_are_plain_values() -> None:
    attrs = TODAY.attributes_fn(_coordinator(_records(20)))
    assert set(attrs) >= {"source", "reason", "sample_days"}
    assert isinstance(attrs["sample_days"], int)
    assert date(2026, 3, 10) == NOW.date()


@pytest.mark.parametrize(
    ("now", "quarters"),
    [
        (datetime(2026, 3, 28, 12, 0, tzinfo=TZ), 92),
        (datetime(2026, 10, 24, 12, 0, tzinfo=TZ), 100),
    ],
)
def test_tomorrow_covers_the_whole_dst_day(now, quarters, monkeypatch) -> None:
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda *a, **k: now)
    records = _records(20)
    for r in records:
        r.day -= timedelta(days=NOW.date().toordinal() - now.date().toordinal())
    c = _coordinator(records)
    assert TOMORROW.value_fn(c) == pytest.approx(quarters * 0.1)


# --- temperature correction status (#5204) -------------------------------

WEATHER = {"device_roles": SYNTHETIC_ROLES, "weather_entity": "weather.synthetic"}


def _with_heating(c, heating):
    c.ems_learned = SimpleNamespace(thermal={"heating": heating})
    return c


def _stub_addback(monkeypatch, result):
    monkeypatch.setattr(sensor_module, "_add_back_temperatures", lambda *a, **k: result)


def _temp_attrs(c):
    return {
        k: v for k, v in TODAY.attributes_fn(c).items() if k.startswith("temperature_")
    }


def test_no_weather_entity_is_reported(monkeypatch) -> None:
    _stub_addback(monkeypatch, (0.0, {}, {}))
    c = _coordinator(_records(20), options={"device_roles": SYNTHETIC_ROLES})
    assert _temp_attrs(c) == {
        "temperature_correction": "off",
        "temperature_correction_reason": "no_weather_entity",
    }
    attrs = TODAY.attributes_fn(c)
    assert attrs["reason"] == "no_temperature_forecast"
    assert attrs["display_reason"] == "no_temperature_forecast"


def test_failed_forecast_keeps_no_temperature_forecast_displayed(monkeypatch) -> None:
    _stub_addback(monkeypatch, (2.0, {NOW.date(): 5.0}, {}))
    c = _with_heating(
        _coordinator(_records(20), options=WEATHER), {"status": "ok", "days": 20}
    )
    attrs = TODAY.attributes_fn(c)
    assert attrs["temperature_correction_reason"] == "no_forecast_available"
    assert attrs["reason"] == "no_temperature_forecast"
    assert attrs["display_reason"] == "no_temperature_forecast"


def test_no_slope_displays_the_heating_fit_reason(monkeypatch) -> None:
    _stub_addback(monkeypatch, (0.0, {}, {}))
    c = _with_heating(
        _coordinator(_records(20), options=WEATHER),
        {"status": "no_slope", "days": 20},
    )
    attrs = TODAY.attributes_fn(c)
    assert attrs["reason"] == "no_temperature_forecast"
    assert attrs["display_reason"] == "heating_fit_no_slope"


def test_insufficient_history_display_reason_equals_reason(monkeypatch) -> None:
    _stub_addback(monkeypatch, (0.0, {}, {}))
    c = _with_heating(
        _coordinator(_records(5), options=WEATHER),
        {"status": "too_few_days", "days": 5},
    )
    assert TODAY.attributes_fn(c)["display_reason"] == "insufficient_history"


def test_too_few_days_shows_days_and_required(monkeypatch) -> None:
    _stub_addback(monkeypatch, (0.0, {}, {}))
    heating = {"status": "too_few_days", "days": 13}
    c = _with_heating(_coordinator(_records(20), options=WEATHER), heating)
    for sensor in (TODAY, TOMORROW):
        attrs = sensor.attributes_fn(c)
        assert attrs["temperature_correction"] == "off"
        assert attrs["temperature_correction_reason"] == "heating_fit_too_few_days"
        assert attrs["temperature_days"] == 13
        assert attrs["temperature_days_required"] == 14
        assert attrs["reason"] == "no_temperature_forecast"
        assert attrs["display_reason"] == "heating_fit_too_few_days"
        assert attrs["source"] == "history"
    assert TOMORROW.value_fn(c) == pytest.approx(9.6)  # flat value kept


def test_no_slope_is_reported(monkeypatch) -> None:
    _stub_addback(monkeypatch, (0.0, {}, {}))
    c = _with_heating(
        _coordinator(_records(20), options=WEATHER),
        {"status": "no_slope", "days": 20},
    )
    attrs = _temp_attrs(c)
    assert attrs["temperature_correction_reason"] == "heating_fit_no_slope"
    assert "temperature_days" not in attrs


def test_zero_slope_with_ok_fit_is_no_slope(monkeypatch) -> None:
    _stub_addback(monkeypatch, (0.0, {}, {}))
    c = _with_heating(
        _coordinator(_records(20), options=WEATHER), {"status": "ok", "days": 20}
    )
    assert _temp_attrs(c)["temperature_correction_reason"] == "heating_fit_no_slope"


@pytest.mark.parametrize("forecast", [{}, None])
def test_empty_forecast_keeps_the_flat_value(monkeypatch, forecast) -> None:
    _stub_addback(monkeypatch, (0.0, {}, {}))
    c = _with_heating(
        _coordinator(_records(20), options=WEATHER), {"status": "ok", "days": 20}
    )
    if forecast is None:  # fit ok and slope found, but no forecast came back
        _stub_addback(monkeypatch, (2.0, {NOW.date(): 5.0}, {}))
    assert _temp_attrs(c)["temperature_correction"] == "off"
    if forecast is None:
        assert _temp_attrs(c)["temperature_correction_reason"] == (
            "no_forecast_available"
        )
    assert TOMORROW.value_fn(c) == pytest.approx(9.6)


def test_missing_thermal_data_is_tolerated(monkeypatch) -> None:
    _stub_addback(monkeypatch, (0.0, {}, {}))
    c = _coordinator(_records(20), options=WEATHER)  # no ems_learned at all
    assert _temp_attrs(c) == {
        "temperature_correction": "off",
        "temperature_correction_reason": "no_forecast_available",
    }


def test_usable_forecast_and_slope_is_on_with_unchanged_value(monkeypatch) -> None:
    records = _records(20)
    temps = {r.day: 10.0 for r in records}
    forecast = {NOW.date(): 0.0, NOW.date() + timedelta(days=1): 15.0}
    _stub_addback(monkeypatch, (2.0, temps, forecast))
    c = _with_heating(
        _coordinator(records, options=WEATHER), {"status": "ok", "days": 20}
    )
    attrs = TOMORROW.attributes_fn(c)
    assert attrs["temperature_correction"] == "on"
    assert attrs["temperature_correction_reason"] is None
    assert "temperature_days" not in attrs
    assert attrs["source"] == "history_temperature"
    mild = airco_temperature_factor(96 * 0.1, 2.0, 15.0, 10.0)
    assert TOMORROW.value_fn(c) == pytest.approx(96 * 0.1 * mild)


def test_insufficient_history_still_gets_the_status(monkeypatch) -> None:
    _stub_addback(monkeypatch, (0.0, {}, {}))
    c = _with_heating(
        _coordinator(_records(5), options=WEATHER),
        {"status": "too_few_days", "days": 5},
    )
    attrs = TOMORROW.attributes_fn(c)
    assert attrs["reason"] == "insufficient_history"
    assert attrs["temperature_correction"] == "off"
    assert attrs["temperature_correction_reason"] == "heating_fit_too_few_days"


def test_unknown_state_paths_have_no_status_attributes(monkeypatch) -> None:
    c = _coordinator(_records(20, quarter_kwh=0.0))
    assert _temp_attrs(c) == {}

    def boom(*a, **k):
        raise RuntimeError("weather down")

    monkeypatch.setattr(sensor_module, "_add_back_temperatures", boom)
    c = _coordinator(_records(20), options=WEATHER)
    assert TODAY.value_fn(c) is None
    assert _temp_attrs(c) == {}


def test_status_function_never_raises(monkeypatch) -> None:
    def boom(*a, **k):
        raise RuntimeError("options unreadable")

    monkeypatch.setattr(sensor_module, "entry_options", boom)
    c = SimpleNamespace()
    assert sensor_module._airco_temperature_status(c, 0.0, {}, {}) == {}


def test_profiled_means_identical_before_and_after_the_status(monkeypatch) -> None:
    records = _records(20)
    local_days = [NOW.date()] * 4
    slots = [0, 1, 2, 3]

    def means():
        return sensor_module.profiled_role_means(
            records,
            "airco",
            local_days,
            slots,
            day_temps={},
            forecast_temps={},
            slope=0.0,
        )

    before = means()
    _stub_addback(monkeypatch, (0.0, {}, {}))
    c = _with_heating(
        _coordinator(records, options=WEATHER), {"status": "too_few_days", "days": 13}
    )
    TODAY.attributes_fn(c)
    TOMORROW.attributes_fn(c)
    assert means() == before
