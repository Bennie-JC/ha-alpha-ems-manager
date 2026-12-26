"""The Dutch boiler card of the thermal view (#3238)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import const, sensor
from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
)
from custom_components.alpha_ems_manager.dashboard.titles import TITLES
from custom_components.alpha_ems_manager.sensor_provider import unavailable_reason

TEMP = "sensor.tank_temperature"


def _resolve(key: str) -> str:
    return f"sensor.syn_{key}"


def _card_text(profile: InstallationProfile, language: str = "nl") -> str:
    config = build_dashboard(profile, _resolve, language=language)
    views = {v.get("path"): v for v in config["views"]}
    return json.dumps(views.get("thermal", {}), ensure_ascii=False)


def test_planning_on_shows_all_five_items_with_existing_entities():
    profile = InstallationProfile(
        has_boiler=True, has_boiler_plan=True, boiler_temperature_entity=TEMP
    )
    text = _card_text(profile)
    assert TEMP in text  # temperature
    assert "sensor.syn_boiler_legionella_next" in text  # next run
    assert "sensor.syn_expected_boiler" in text  # demand
    assert "plan_rows" in text  # plan today and tomorrow
    assert "actual_kwh_today" in text  # actual kWh beside the plan
    assert "Vandaag" in text and "Morgen" in text


def test_planning_off_has_temperature_and_next_run_only():
    profile = InstallationProfile(
        has_boiler=True, has_boiler_plan=False, boiler_temperature_entity=TEMP
    )
    text = _card_text(profile)
    assert TEMP in text
    assert "sensor.syn_boiler_legionella_next" in text
    assert "expected_boiler" not in text
    assert "plan_rows" not in text


def test_no_boiler_has_no_card():
    assert _card_text(InstallationProfile(has_pv=True)) == "{}"


def test_boiler_without_temperature_entity_skips_it():
    text = _card_text(InstallationProfile(has_boiler=True))
    assert "sensor.syn_boiler_legionella_next" in text
    assert "sensor.tank" not in text


def test_english_titles_exist_and_dutch_differ():
    for key in ("card_boiler", "card_boiler_plan", "boiler_reason_cheap_hour"):
        assert TITLES["nl"][key] != TITLES["en"][key]


def _coordinator(last_cycle):
    return SimpleNamespace(
        legionella_tracker=SimpleNamespace(last_cycle=last_cycle, peak_c=61.5)
    )


def test_next_run_sensor_value_and_attributes():
    last = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
    desc = sensor.BOILER_LEGIONELLA_NEXT_SENSOR
    assert desc.value_fn(_coordinator(last)) == last + timedelta(days=7)
    attrs = desc.attributes_fn(_coordinator(last))
    assert attrs == {"last_cycle": last.isoformat(), "peak_c": 61.5}
    assert desc.value_fn(_coordinator(None)) is None


def test_unknown_next_run_has_a_reason():
    payload = unavailable_reason(
        _coordinator(None), const.SENSOR_BOILER_LEGIONELLA_NEXT
    )
    assert payload["code"] == "learning_in_progress"


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, False),
        ({const.CONF_BOILER_PLANNING_ENABLED: True}, True),
        ({const.CONF_BOILER_FORECAST_ENABLED: True}, True),
        ({const.CONF_BOILER_DEVICE: "water_heater.b"}, True),
    ],
)
def test_sensor_exists_exactly_when_has_boiler(options, expected):
    assert sensor._has_boiler_options(options) is expected


def test_actual_kwh_today_sums_the_boiler_series_and_is_none_without_role(monkeypatch):
    today = datetime(2026, 12, 20, 12, tzinfo=UTC)
    monkeypatch.setattr(sensor.dt_util, "now", lambda: today)
    record = SimpleNamespace(role_kwh={"boiler": [0.1, None, 0.25]})
    coord = SimpleNamespace(store=SimpleNamespace(days={today.date(): record}))
    assert sensor._boiler_actual_kwh_today(coord) == 0.35
    record.role_kwh = {}
    assert sensor._boiler_actual_kwh_today(coord) is None


def test_plan_rows_group_quarters_and_name_the_reason(monkeypatch):
    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems_bridge import BoilerInputs

    anchor = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    monkeypatch.setattr(sensor.dt_util, "now", lambda: anchor)
    monkeypatch.setattr(sensor.dt_util, "as_local", lambda d: d)
    n = 8
    kw = [0.0, 2.0, 2.0, 0.0, 0.0, 2.0, 0.0, 0.0]
    view = SimpleNamespace(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(loads={"boiler_buffer": kw}),
        import_price=(0.2,) * n,
        pv_kwh=(1.0,) * 5 + (0.0,) * 3,
        load_kwh=(0.5,) * n,
    )
    inputs = BoilerInputs(
        power_max_kw=2.0,
        volume_l=200,
        t_min_c=45,
        t_max_c=60,
        start_temp_c=30.0,
        loss_per_step=0.002,
        t_amb_c=(15.0,) * n,
        draw_kwh_th=(0.0,) * n,
        legionella_min_c=60.0,
        legionella_by_step=None,
    )
    monkeypatch.setattr(ems_runner, "boiler_from_options", lambda *a, **k: inputs)
    monkeypatch.setattr(sensor, "entry_options", lambda _c: {})
    coord = SimpleNamespace(display_plan_view=lambda: view)
    rows = sensor._boiler_plan_rows(coord)
    assert [(r["start"], r["end"]) for r in rows] == [
        ("10:15", "10:45"),
        ("11:15", "11:30"),
    ]
    assert rows[0]["kwh"] == 1.0 and rows[0]["day"] == "today"
    assert rows[0]["reason"] == "sun" and rows[1]["reason"] == "cheap_hour"
    assert rows[0]["from_c"] == 30.0 and rows[0]["to_c"] > rows[0]["from_c"]
    assert (
        sensor._boiler_plan_rows(SimpleNamespace(display_plan_view=lambda: None)) == []
    )


def _rows_for(monkeypatch, kw, **inputs_kw):
    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems_bridge import BoilerInputs

    anchor = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    monkeypatch.setattr(sensor.dt_util, "now", lambda: anchor)
    monkeypatch.setattr(sensor.dt_util, "as_local", lambda d: d)
    n = len(kw)
    view = SimpleNamespace(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(loads={"boiler_buffer": kw}),
        import_price=(0.2,) * n,
        pv_kwh=(0.0,) * n,
        load_kwh=(0.5,) * n,
    )
    base = {
        "power_max_kw": 2.0,
        "volume_l": 200,
        "t_min_c": 45,
        "t_max_c": 60,
        "start_temp_c": 46.0,
        "loss_per_step": 0.0,
        "t_amb_c": (15.0,) * n,
        "draw_kwh_th": (0.0,) * n,
        "legionella_min_c": 60.0,
        "legionella_by_step": None,
    }
    base.update(inputs_kw)
    inputs = BoilerInputs(**base)
    monkeypatch.setattr(ems_runner, "boiler_from_options", lambda *a, **k: inputs)
    monkeypatch.setattr(sensor, "entry_options", lambda _c: {})
    return sensor._boiler_plan_rows(SimpleNamespace(display_plan_view=lambda: view))


def test_plan_rows_element_step_rise_is_not_multiplied_by_cop(monkeypatch):
    # AC-1: 200 l, no loss, no draw, element at 2 kW for 1 h = 8.6 K.
    rows = _rows_for(monkeypatch, [2.0] * 4, element_steps=frozenset(range(4)))
    assert rows[0]["to_c"] - rows[0]["from_c"] == pytest.approx(
        2 / (200 * 4.186 / 3600), abs=0.05
    )


def test_plan_rows_heat_pump_steps_still_use_the_cop(monkeypatch):
    # AC-4
    from custom_components.alpha_ems_manager.ems.forecast.thermal import (
        DEFAULT_COP_HEATING,
        cop_heating,
    )

    rows = _rows_for(monkeypatch, [2.0] * 4, start_temp_c=20.0)
    rise = 2 * cop_heating(15.0, DEFAULT_COP_HEATING) / (200 * 4.186 / 3600)
    assert rows[0]["to_c"] - rows[0]["from_c"] == pytest.approx(rise, abs=0.05)


def test_plan_rows_never_show_above_t_max_plus_guard(monkeypatch):
    # AC-2: even a plan that over-drives the tank is clamped at 61 C.
    rows = _rows_for(monkeypatch, [2.0] * 16, element_steps=frozenset(range(16)))
    assert rows
    assert all(r["to_c"] <= 61.0 for r in rows)
