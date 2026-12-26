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


# --- #4203: the plan display models the temperature like the planner ----------


def _display_rows(monkeypatch, kw, inputs, step_h=0.25):
    """Run ``_boiler_plan_rows`` on a synthetic plan with a fixed clock."""
    from custom_components.alpha_ems_manager import ems_runner

    n = len(kw)
    anchor = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(sensor.dt_util, "now", lambda: anchor)
    monkeypatch.setattr(sensor.dt_util, "as_local", lambda d: d)
    view = SimpleNamespace(
        anchor=anchor,
        step_h=step_h,
        plan=SimpleNamespace(loads={"boiler_buffer": kw}),
        import_price=(0.2,) * n,
        pv_kwh=(0.0,) * n,
        load_kwh=(0.5,) * n,
    )
    monkeypatch.setattr(ems_runner, "boiler_from_options", lambda *a, **k: inputs)
    monkeypatch.setattr(sensor, "entry_options", lambda _c: {})
    return sensor._boiler_plan_rows(SimpleNamespace(display_plan_view=lambda: view))


def _inputs(n, **kw):
    from custom_components.alpha_ems_manager.ems_bridge import BoilerInputs

    base = {
        "power_max_kw": 2.0,
        "volume_l": 200,
        "t_min_c": 45,
        "t_max_c": 60,
        "start_temp_c": 30.0,
        "loss_per_step": 0.0,
        "t_amb_c": (15.0,) * n,
        "draw_kwh_th": (0.0,) * n,
        "legionella_min_c": 60.0,
        "legionella_by_step": None,
    }
    base.update(kw)
    return BoilerInputs(**base)


def test_ac1_element_step_rise_is_not_multiplied_by_the_cop(monkeypatch):
    n = 4
    inputs = _inputs(n, element_steps=frozenset(range(n)))
    rows = _display_rows(monkeypatch, [2.0] * n, inputs, step_h=0.25)
    # 4 quarters at 2 kW = 2 kWh, efficiency 1.0.
    expected = 2.0 / (200 * 4.186 / 3600.0)
    assert rows[0]["to_c"] - rows[0]["from_c"] == pytest.approx(expected, abs=0.05)
    assert expected == pytest.approx(8.6, abs=0.05)


def test_ac4_heat_pump_steps_keep_the_cop_path(monkeypatch):
    from custom_components.alpha_ems_manager.ems.forecast.thermal import (
        DEFAULT_COP_HEATING,
        cop_heating,
    )

    n = 2
    inputs = _inputs(n)
    rows = _display_rows(monkeypatch, [2.0] * n, inputs)
    cop = cop_heating(15.0, DEFAULT_COP_HEATING)
    expected = cop * 2.0 * 0.5 / (200 * 4.186 / 3600.0)
    assert cop > 1.5
    assert rows[0]["to_c"] - rows[0]["from_c"] == pytest.approx(expected, abs=0.1)


def test_ac2_ac3_solved_plan_display_equals_lp_and_stays_capped(monkeypatch):
    import numpy as np

    from tests.ems.test_boiler_lp import N, boiler, solve

    load = boiler(
        t_max_c=60.0,
        start_temp_c=30.0,
        legionella_by_step=47,
        legionella_min_c=60.0,
        element_steps=frozenset(range(47)),
    )
    raw = solve(load)
    assert raw.status.lower() == "optimal"
    kw = [float(x) for x in np.asarray(raw.load_kw["boiler"])]
    lp_temp = raw.load_values["boiler"][N : 2 * N + 1]
    inputs = _inputs(
        N,
        t_max_c=60.0,
        start_temp_c=30.0,
        legionella_by_step=47,
        element_steps=frozenset(range(47)),
    )
    rows = _display_rows(monkeypatch, kw, inputs)
    assert rows
    assert all(r["to_c"] <= 61.0 for r in rows)
    # Rebuild the displayed path per step and compare with the LP's own path.
    from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
        step_temperature,
    )

    temp = 30.0
    for k, p in enumerate(kw):
        temp = step_temperature(inputs, k, temp, p, 0.25)
        assert temp == pytest.approx(lp_temp[k + 1], abs=0.1)
    # Row ends equal the LP temperature at the last heating quarter of the run.
    ends = {r["end"]: r["to_c"] for r in rows}
    for end, to_c in ends.items():
        hh, mm = (int(x) for x in end.split(":"))
        k = (hh * 60 + mm) // 15
        assert to_c == pytest.approx(lp_temp[k], abs=0.1)


def test_display_clamps_at_t_max_plus_guard(monkeypatch):
    n = 8
    inputs = _inputs(n, start_temp_c=59.0, element_steps=frozenset(range(n)))
    rows = _display_rows(monkeypatch, [2.0] * n, inputs)
    assert rows[0]["to_c"] == 60.0 + const.BOILER_DISPLAY_GUARD_K


def test_ac5_row_keys_unchanged(monkeypatch):
    inputs = _inputs(4)
    rows = _display_rows(monkeypatch, [2.0] * 4, inputs)
    assert set(rows[0]) == {
        "day",
        "start",
        "end",
        "from_c",
        "to_c",
        "kwh",
        "price_eur_kwh",
        "reason",
    }
