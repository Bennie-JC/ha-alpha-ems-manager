"""The component and plan expectation sensors read the central expectation only.

Synthetic data only. The sensors never recompute: each state is a field of
``coordinator.plan_view.expectation`` for today (the plan's remaining part).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_EV_CHARGER_ENTITY,
    CONF_EV_PLANNING_ENABLED,
    DOMAIN,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view

from .entity_ids import (
    EV_PLAN_ENTITY_IDS,
    EXPECTATION_ENTITIES,
    EXPECTATION_OPTIONAL_ENTITIES,
)

TZ = ZoneInfo("Europe/Amsterdam")
N = 192
NOW = datetime(2026, 6, 10, 10, 7, tzinfo=TZ)
ACTUAL_SO_FAR = 1.5

BY_KEY = {
    d.key: d
    for d in (
        *sensor_module.EXPECTATION_SENSORS,
        sensor_module.EXPECTATION_HEATING_COOLING_SENSOR,
        sensor_module.EXPECTATION_BOILER_SENSOR,
        sensor_module.EXPECTATION_EV_SENSOR,
    )
}

MEASURED_KEYS = ("measured_load_so_far", "actual_load_so_far")


@pytest.fixture(autouse=True)
def _provider_from_forecast(monkeypatch):
    """Serve the household load provider from the fake's measured-so-far value."""
    from custom_components.alpha_ems_manager.sensor_provider import HouseholdLoad

    def load(coordinator):
        forecast = getattr(coordinator, "today_forecast", None)
        value = getattr(forecast, "actual_so_far_kwh", None)
        return HouseholdLoad(total_kwh=value, base_kwh=value, ev_kwh=0.0)

    monkeypatch.setattr(sensor_module, "household_load_today", load)
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.data_provider.measured.household_load_today",
        load,
    )


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch):
    """The LP-series totals read the clock: pin it to the fixed NOW."""
    real = sensor_module.period_totals
    monkeypatch.setattr(
        sensor_module,
        "period_totals",
        lambda view, rows, tz, now: real(view, rows, TZ, NOW),
    )
    real_costs = sensor_module.period_costs
    monkeypatch.setattr(
        sensor_module,
        "period_costs",
        lambda view, rows, tz, now, **kw: real_costs(view, rows, TZ, NOW, **kw),
    )


def _view(loads: dict[str, tuple[float, ...]] | None = None):
    steps = tuple(StepPlan(i, 0.3, 0.0, 0, 0, 0.2, 0, 0, 0, 0) for i in range(N))
    plan = PlanResult(
        "optimal",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        steps,
        0.0,
        0.0,
        0.0,
        loads=loads or {},
    )
    problem = SimpleNamespace(
        step_h=0.25,
        import_price=[0.3] * N,
        export_price=[0.05] * N,
        load_kwh=[0.1] * N,
        pv_kwh=[0.2] * N,
        soc0_kwh=1.0,
    )
    return build_plan_view(plan, problem, NOW, TZ)


def _coordinator(view, ev: bool = False):
    return SimpleNamespace(
        lp_plan_view=lambda: view,
        display_plan_view=lambda: view,
        today_forecast=SimpleNamespace(
            actual_so_far_kwh=ACTUAL_SO_FAR, forecast_remaining_kwh=None
        ),
        tomorrow_forecast=None,
        ev_configured=ev,
        data={},
    )


def _value(coordinator, key: str):
    return BY_KEY[key].value_fn(coordinator)


FULL_LOADS = {
    "ev": (4.0,) * 8 + (0.0,) * (N - 8),
    "boiler": (1.0,) * N,
    "airco": (0.5,) * N,
    "washer": (0.2,) * N,  # not one of the named categories: "other"
}


def test_each_sensor_equals_its_expectation_field() -> None:
    view = _view(FULL_LOADS)
    day = view.expectation.today
    coordinator = _coordinator(view)
    assert _value(coordinator, "expected_base_load") == pytest.approx(
        day.base_kwh, abs=0.005
    )
    assert _value(coordinator, "expected_pv") == pytest.approx(day.pv_kwh, abs=0.005)
    assert _value(coordinator, "expected_heating_cooling") == pytest.approx(
        day.components_kwh["airco"], abs=0.005
    )
    assert _value(coordinator, "expected_boiler") == pytest.approx(
        day.components_kwh["boiler"], abs=0.005
    )
    assert _value(coordinator, "expected_ev_need") == pytest.approx(
        day.components_kwh["ev"], abs=0.005
    )
    assert day.pv_kwh > 0 and day.components_kwh["ev"] > 0


def test_parts_add_up_to_the_total_sensor() -> None:
    view = _view(FULL_LOADS)
    day = view.expectation.today
    coordinator = _coordinator(view)
    parts = (
        _value(coordinator, "expected_base_load")
        + _value(coordinator, "expected_heating_cooling")
        + _value(coordinator, "expected_boiler")
        + _value(coordinator, "expected_ev_need")
        + day.components_kwh["other"]
        + sum(day.flow.residual)
    )
    # The total sensor is measured so far plus the plan's remaining total, so the
    # plan part is the state minus what was measured.
    total_sensor = sensor_module._today_value(coordinator)
    assert parts == pytest.approx(total_sensor - ACTUAL_SO_FAR, abs=0.02)


def test_sensors_are_unknown_without_a_plan() -> None:
    coordinator = _coordinator(None)
    for key in BY_KEY:
        if key.startswith("expected_base_load_"):
            continue  # plan independent (#1364), see the blocked-state tests
        assert _value(coordinator, key) is None
        attrs = BY_KEY[key].attributes_fn(coordinator)
        if key in ("expected_boiler", "expected_ev_need"):
            assert attrs["unavailable_reason"] in ("not_configured", "not_planned")
            attrs = {k: v for k, v in attrs.items() if not k.startswith("unavail")}
        if key == "expected_boiler":
            # Without a plan the card attributes are empty (#3238).
            assert attrs == {"plan_rows": [], "actual_kwh_today": None}
            attrs = {}
        assert attrs == {}


def test_forecast_only_day_is_unknown_when_remaining_forecast_is_none() -> None:
    coordinator = _coordinator(None)
    assert coordinator.today_forecast.forecast_remaining_kwh is None
    assert sensor_module._forecast_only_day(coordinator, 0) is None


def test_a_component_the_plan_does_not_carry_reads_unknown_not_zero() -> None:
    coordinator = _coordinator(_view({"boiler": (1.0,) * N}))
    assert _value(coordinator, "expected_boiler") > 0
    assert _value(coordinator, "expected_ev_need") is None
    assert _value(coordinator, "expected_heating_cooling") is None


def test_tomorrow_is_an_attribute_and_the_state_covers_the_plan_remainder() -> None:
    view = _view(FULL_LOADS)
    attrs = BY_KEY["expected_base_load"].attributes_fn(_coordinator(view))
    assert attrs["covers"] == "plan_remaining_today"
    assert attrs["tomorrow_kwh"] == pytest.approx(
        view.expectation.tomorrow.base_kwh, abs=0.005
    )


@pytest.mark.parametrize(
    ("options", "ev", "expected"),
    [
        ({}, False, set()),
        (
            {CONF_AIRCO_PLANNING_ENABLED: True},
            False,
            {
                "expected_heating_cooling",
                "expected_airco_today",
                "expected_airco_tomorrow",
            },
        ),
        (
            {"device_roles": {"sensor.synthetic_ac_energy": "airco"}},
            False,
            {"expected_airco_today", "expected_airco_tomorrow"},
        ),
        ({CONF_BOILER_PLANNING_ENABLED: True}, False, {"expected_boiler"}),
        (
            {CONF_EV_CHARGER_ENTITY: "sensor.charger"},
            False,
            set(),
        ),
        (
            {CONF_EV_CHARGER_ENTITY: "sensor.charger", CONF_EV_PLANNING_ENABLED: True},
            False,
            {
                "expected_ev_need",
                "expected_ev_today",
                "expected_ev_tomorrow",
                "ev_connection_status",
            },
        ),
        ({}, True, set()),
        (
            {CONF_EV_PLANNING_ENABLED: True},
            True,
            {
                "expected_ev_need",
                "expected_ev_today",
                "expected_ev_tomorrow",
                "ev_connection_status",
            },
        ),
        ({CONF_EV_PLANNING_ENABLED: True}, False, set()),
        (
            {CONF_AIRCO_PLANNING_ENABLED: False, CONF_BOILER_PLANNING_ENABLED: False},
            False,
            set(),
        ),
    ],
)
def test_optional_sensors_follow_the_equipment(options, ev, expected) -> None:
    found = {
        d.key
        for d in sensor_module._expectation_descriptions(
            options, _coordinator(None, ev)
        )
    }
    always = {
        d.key
        for d in (
            *sensor_module.EXPECTATION_SENSORS,
            *sensor_module.EXPECTATION_TOTAL_SENSORS,
        )
    }
    assert found == always | expected


async def test_a_bare_installation_registers_only_the_always_on_pair(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    registered = {
        e.entity_id
        for e in er.async_get(hass).entities.values()
        if e.platform == DOMAIN
    }
    assert registered >= EXPECTATION_ENTITIES
    assert not registered & EXPECTATION_OPTIONAL_ENTITIES


# --- totals, import/export, cost and reliability (#1018) -------------------------

TOTAL_KEYS = (
    "measured_load_so_far",
    "actual_load_so_far",
    "expected_remaining_load",
    "expected_net_import",
    "expected_net_export",
    "expected_energy_cost",
    "forecast_reliability",
)
TOTAL_BY_KEY = {d.key: d for d in sensor_module.EXPECTATION_TOTAL_SENSORS}


def _total(coordinator, key: str):
    return TOTAL_BY_KEY[key].value_fn(coordinator)


def _with_pv(coordinator, has_pv: bool = True, trend=None):
    coordinator.config = SimpleNamespace(has_pv=has_pv)
    coordinator.forecast_error_trend = trend
    return coordinator


def _view_with_flows(import_kwh: float, export_kwh: float, pv: float = 0.0):
    steps = tuple(
        StepPlan(i, import_kwh, export_kwh, 0, 0, 0.2, 0, 0, 0, pv) for i in range(N)
    )
    plan = PlanResult(
        "optimal",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        steps,
        0.0,
        0.0,
        0.0,
        loads={},
    )
    problem = SimpleNamespace(
        step_h=0.25,
        import_price=[0.3] * N,
        export_price=[0.05] * N,
        load_kwh=[0.1] * N,
        pv_kwh=[0.2] * N,
        soc0_kwh=1.0,
    )
    return build_plan_view(plan, problem, NOW, TZ)


def test_the_total_sensors_are_the_seven_expected_keys() -> None:
    assert tuple(TOTAL_BY_KEY) == TOTAL_KEYS
    # The base-load sensor keeps its key (and unique id) but its name, and so
    # its entity id on a new installation, is "Base load so far" (#1176).
    ids = {f"sensor.alpha_ems_{k}" for k in TOTAL_KEYS if k != "actual_load_so_far"}
    assert ids | {"sensor.alpha_ems_base_load_so_far"} <= EXPECTATION_ENTITIES


def test_remaining_and_actual_equal_their_sources() -> None:
    view = _view(FULL_LOADS)
    coordinator = _with_pv(_coordinator(view))
    assert _total(coordinator, "expected_remaining_load") == pytest.approx(
        view.expectation.today.total_kwh, abs=0.005
    )
    assert _total(coordinator, "measured_load_so_far") == ACTUAL_SO_FAR


def test_today_total_is_actual_plus_remaining() -> None:
    view = _view(FULL_LOADS)
    coordinator = _with_pv(_coordinator(view))
    assert sensor_module._today_value(coordinator) == pytest.approx(
        _total(coordinator, "measured_load_so_far")
        + _total(coordinator, "expected_remaining_load"),
        abs=0.01,
    )
    # The expectation's own ``remaining_kwh`` would subtract the actual twice.
    assert _total(coordinator, "expected_remaining_load") == pytest.approx(
        view.expectation.today.total_kwh, abs=0.005
    )


@pytest.mark.parametrize("actual", [None, -3.0, 0.0, 7.25])
def test_invariant_holds_for_odd_actuals(actual) -> None:
    coordinator = _with_pv(_coordinator(_view(FULL_LOADS)))
    coordinator.today_forecast = SimpleNamespace(
        actual_so_far_kwh=actual, forecast_remaining_kwh=None
    )
    measured = _total(coordinator, "measured_load_so_far")
    assert measured is None or measured >= 0.0
    assert sensor_module._today_value(coordinator) == pytest.approx(
        (measured or 0.0) + _total(coordinator, "expected_remaining_load"),
        abs=0.01,
    )


def test_remaining_is_never_negative() -> None:
    view = _view(FULL_LOADS)
    negative = SimpleNamespace(
        today=SimpleNamespace(total_kwh=-0.4, components_kwh={}),
        tomorrow=None,
    )
    coordinator = _with_pv(
        SimpleNamespace(
            lp_plan_view=lambda: SimpleNamespace(expectation=negative),
            display_plan_view=lambda: SimpleNamespace(expectation=negative),
            today_forecast=None,
            data={},
        )
    )
    assert view is not None
    assert _total(coordinator, "expected_remaining_load") == 0.0
    # No measured data in this double: unknown, not a negative number.
    assert _total(coordinator, "measured_load_so_far") is None


def test_net_import_export_cost_equal_the_expectation_fields() -> None:
    importing = _view_with_flows(0.4, 0.1, pv=0.2)
    day = importing.expectation.today
    coordinator = _with_pv(_coordinator(importing))
    assert day.net_import_kwh > 0
    assert _total(coordinator, "expected_net_import") == pytest.approx(
        day.net_import_kwh, abs=0.005
    )
    assert _total(coordinator, "expected_net_export") == 0.0
    assert _total(coordinator, "expected_energy_cost") == pytest.approx(
        day.cost_eur, abs=0.005
    )
    exporting = _view_with_flows(0.0, 0.5, pv=0.5)
    day = exporting.expectation.today
    coordinator = _with_pv(_coordinator(exporting))
    assert day.net_import_kwh < 0
    assert _total(coordinator, "expected_net_import") == 0.0
    assert _total(coordinator, "expected_net_export") == pytest.approx(
        -day.net_import_kwh, abs=0.005
    )
    assert _total(coordinator, "expected_energy_cost") == pytest.approx(
        day.cost_eur, abs=0.005
    )


def test_energy_cost_without_a_series_has_no_cost_attributes() -> None:
    """Without a series there are no cost attributes (the state falls back)."""
    view = _view_with_flows(0.4, 0.1, pv=0.2)
    coordinator = _with_pv(_coordinator(view))
    coordinator.display_plan_view = lambda: None
    attrs = TOTAL_BY_KEY["expected_energy_cost"].attributes_fn(coordinator)
    assert not {"tomorrow_eur", "horizon_eur", "wear_eur", "terminal_value_eur"} & set(
        attrs
    )


def test_without_pv_no_import_or_export_is_claimed() -> None:
    view = _view_with_flows(0.4, 0.1)
    for has_pv in (False, None):
        coordinator = _with_pv(_coordinator(view), has_pv=has_pv)
        assert _total(coordinator, "expected_net_import") is None
        assert _total(coordinator, "expected_net_export") is None
    bare = _coordinator(view)  # no config at all
    assert _total(bare, "expected_net_import") is None
    assert _total(bare, "expected_net_export") is None
    assert _total(_with_pv(_coordinator(view)), "expected_net_import") is not None


def test_total_sensors_are_unknown_without_a_plan() -> None:
    coordinator = _with_pv(_coordinator(None))
    for key in TOTAL_KEYS:
        if key not in ("forecast_reliability", *MEASURED_KEYS):
            assert _total(coordinator, key) is None


def test_measured_sensors_do_not_need_a_plan() -> None:
    coordinator = _with_pv(_coordinator(None))
    assert coordinator.display_plan_view() is None
    assert _total(coordinator, "measured_load_so_far") == 1.5
    assert _total(coordinator, "actual_load_so_far") == 1.5


class _Trend:
    def __init__(self, summary):
        self._summary = summary

    def summary(self, now):
        return self._summary


def _trend(bias, n=96, windows=None):
    window = None if bias is False else {"mae": 0.2, "bias_pct": bias, "n": n}
    return _Trend(
        {
            "active": {"load": "load_champion"},
            "quantities": {
                "load": {"load_champion": windows or {"7d": window}},
            },
        }
    )


def _win(bias, n):
    return {"mae": 0.2, "bias_pct": bias, "n": n}


@pytest.mark.parametrize(
    ("bias", "expected"),
    [
        (-12.5, 87.5),
        (4.0, 96.0),
        (0.0, 100.0),
        (250.0, 0.0),
        (None, None),
        (False, None),
    ],
)
def test_reliability_derives_from_the_error_trend(bias, expected) -> None:
    coordinator = _with_pv(_coordinator(None), trend=_trend(bias))
    assert _total(coordinator, "forecast_reliability") == expected


MIN_N = sensor_module.FORECAST_RELIABILITY_MIN_SAMPLES


def _attrs(coordinator):
    return TOTAL_BY_KEY["forecast_reliability"].attributes_fn(coordinator)


def test_reliability_boundary_on_the_7d_window() -> None:
    at = _with_pv(_coordinator(None), trend=_trend(5.0, n=MIN_N))
    assert _total(at, "forecast_reliability") == 95.0
    assert _attrs(at)["samples"] == MIN_N
    assert _attrs(at)["window"] == "7d"
    assert _attrs(at)["unavailable_reason"] is None
    assert _attrs(at)["unavailable_reason_text"] is None
    below = _with_pv(_coordinator(None), trend=_trend(5.0, n=MIN_N - 1))
    assert _total(below, "forecast_reliability") is None
    assert _attrs(below)["unavailable_reason"] == "too_few_samples"
    assert "samples" not in _attrs(below)
    assert _attrs(at)["reason"] is None
    assert _attrs(below)["reason"] == "too_few_samples"
    assert _attrs(below)["samples_7d"] == MIN_N - 1
    assert _attrs(below)["samples_30d"] == 0


def test_reliability_reason_for_a_missing_bias() -> None:
    coordinator = _with_pv(_coordinator(None), trend=_trend(None, n=MIN_N))
    assert _total(coordinator, "forecast_reliability") is None
    attrs = _attrs(coordinator)
    assert attrs["reason"] == "trend_bias_missing"
    assert attrs["samples_7d"] == MIN_N


def test_reliability_reason_for_a_missing_active_predictor() -> None:
    trend = _Trend(
        {
            "active": {},
            "quantities": {
                "load": {"a": {"7d": _win(1.0, MIN_N)}, "b": {"7d": _win(1.0, MIN_N)}}
            },
        }
    )
    coordinator = _with_pv(_coordinator(None), trend=trend)
    assert _total(coordinator, "forecast_reliability") is None
    attrs = _attrs(coordinator)
    assert attrs["reason"] == "active_predictor_missing"
    assert attrs["samples_7d"] == 0


def test_reliability_falls_back_to_the_30d_window() -> None:
    windows = {"7d": _win(1.0, MIN_N - 1), "30d": _win(-8.0, MIN_N)}
    coordinator = _with_pv(_coordinator(None), trend=_trend(0, windows=windows))
    assert _total(coordinator, "forecast_reliability") == 92.0
    assert _attrs(coordinator)["window"] == "30d"
    assert _attrs(coordinator)["samples"] == MIN_N
    windows["30d"] = _win(-8.0, MIN_N - 1)
    assert _total(coordinator, "forecast_reliability") is None


def test_reliability_never_publishes_without_a_bias() -> None:
    windows = {"7d": _win(None, 5000), "30d": _win(None, 5000)}
    coordinator = _with_pv(_coordinator(None), trend=_trend(0, windows=windows))
    assert _total(coordinator, "forecast_reliability") is None
    windows["30d"] = _win(2.0, 5000)
    assert _total(coordinator, "forecast_reliability") == 98.0


def test_reliability_is_unknown_without_a_trend_or_with_a_broken_one() -> None:
    assert _total(_with_pv(_coordinator(None)), "forecast_reliability") is None

    class Broken:
        def summary(self, now):
            raise RuntimeError

    coordinator = _with_pv(_coordinator(None), trend=Broken())
    assert _total(coordinator, "forecast_reliability") is None


def test_total_sensors_are_registered_on_a_bare_installation_set() -> None:
    found = {
        d.key for d in sensor_module._expectation_descriptions({}, _coordinator(None))
    }
    assert set(TOTAL_KEYS) <= found


def test_sensor_states_unchanged_by_the_view_carrying_actual() -> None:
    def states(view_actual: float) -> dict:
        view = _view(FULL_LOADS)
        if view_actual:
            plan_view = view
            exp = plan_view.expectation
            assert exp is not None
            object.__setattr__(exp, "actual_so_far_kwh", view_actual)
        coordinator = _with_pv(_coordinator(view))
        coordinator.today_forecast = SimpleNamespace(actual_so_far_kwh=3.0)
        return {
            k: _total(coordinator, k)
            for k in ("measured_load_so_far", "expected_remaining_load")
        } | {"today": sensor_module._today_value(coordinator)}

    assert states(0.0) == states(3.0)
    assert states(3.0)["measured_load_so_far"] == 3.0


# ---- Measured total includes the EV once; base load excludes it (#1176) ----


def _base_coordinator(view, baseline: float):
    coordinator = _with_pv(_coordinator(view))
    day = SimpleNamespace(baseline_total_kwh=baseline)
    coordinator.store = SimpleNamespace(days=SimpleNamespace(get=lambda _d: day))
    return coordinator


def test_expected_total_counts_the_ev_once(monkeypatch) -> None:
    """Synthetic day: 10.0 measured (EV 3.0), plan remaining 5.0 (EV 2.0)."""
    from custom_components.alpha_ems_manager.ems_history import FLEX_ROLES
    from custom_components.alpha_ems_manager.sensor_provider import HouseholdLoad

    monkeypatch.setattr(
        sensor_module,
        "household_load_today",
        lambda _c: HouseholdLoad(total_kwh=10.0, base_kwh=7.0, ev_kwh=3.0),
    )
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.data_provider.measured.household_load_today",
        lambda _c: HouseholdLoad(total_kwh=10.0, base_kwh=7.0, ev_kwh=3.0),
    )
    day = SimpleNamespace(total_kwh=5.0, components_kwh={"ev": 2.0})
    view = SimpleNamespace(
        expectation=SimpleNamespace(today=day, tomorrow=None),
    )
    coordinator = _base_coordinator(view, baseline=6.0)
    # Not 18.0 (EV added twice) and not 12.0 (EV missing).
    assert sensor_module._today_value(coordinator) == 15.0
    assert _total(coordinator, "measured_load_so_far") == 10.0
    attrs = TOTAL_BY_KEY["measured_load_so_far"].attributes_fn(coordinator)
    assert attrs["includes_ev"] is True and attrs["ev_kwh"] == 3.0
    # Base load: baseline only, EV and flexible roles left out.
    # The base load is the measured base (total minus EV), not the plan.
    assert _total(coordinator, "actual_load_so_far") == 7.0
    base = TOTAL_BY_KEY["actual_load_so_far"]
    assert base.attributes_fn(coordinator)["excludes"] == [
        "ev",
        "airco",
        "boiler",
        "deferrable",
    ]
    assert "ev" not in FLEX_ROLES


def test_base_load_is_unknown_without_measured_data() -> None:
    coordinator = _with_pv(_coordinator(_view(FULL_LOADS)))
    coordinator.today_forecast = None
    assert _total(coordinator, "actual_load_so_far") is None
    assert TOTAL_BY_KEY["actual_load_so_far"].attributes_fn(coordinator) == {}


def test_expectation_descriptions_have_stable_english_ids() -> None:
    """The literal English name decides the entity id, not the translated name."""
    from homeassistant.util import slugify

    options = {
        "airco_planning_enabled": True,
        "boiler_planning_enabled": True,
        "ev_planning_enabled": True,
    }
    found = sensor_module._expectation_descriptions(options, _coordinator(None, True))
    expected = (
        EXPECTATION_ENTITIES
        | EXPECTATION_OPTIONAL_ENTITIES
        | {
            e
            for e in EV_PLAN_ENTITY_IDS
            if "expected_ev" in e or e.endswith("ev_connection_status")
        }
    )
    assert {f"sensor.alpha_ems_{slugify(d.name)}" for d in found} == expected
    for description in found:
        assert description.translation_key == description.key, description.key


# ---- Legacy fallback: today and tomorrow share one basis (#1362) ----


def test_legacy_today_is_measured_plus_remaining_and_tomorrow_the_baseline(
    monkeypatch,
) -> None:
    """Synthetic day: measured 64.0 (EV 36.0), remaining 2.0, tomorrow 26.0."""
    from custom_components.alpha_ems_manager.sensor_provider import HouseholdLoad

    monkeypatch.setattr(
        sensor_module,
        "household_load_today",
        lambda _c: HouseholdLoad(total_kwh=64.0, base_kwh=28.0, ev_kwh=36.0),
    )
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.data_provider.measured.household_load_today",
        lambda _c: HouseholdLoad(total_kwh=64.0, base_kwh=28.0, ev_kwh=36.0),
    )
    coordinator = SimpleNamespace(
        ems_shadow=SimpleNamespace(_ev_plan=None),
        store=SimpleNamespace(days={}),
        display_plan_view=lambda: None,
        today_forecast=SimpleNamespace(
            forecast_total_kwh=30.0, forecast_remaining_kwh=2.0
        ),
        tomorrow_forecast=SimpleNamespace(available=True, total_kwh=26.0),
        data={"today_baseline": SimpleNamespace(available=True)},
    )
    # Not max(30.0, 64.0) = 64.0: the rest of the day is added.
    assert sensor_module._today_value(coordinator) == 66.0
    assert sensor_module._tomorrow_value(coordinator) == 26.0
    today = sensor_module._source_attributes(coordinator, 0)
    assert today == {
        "source": "legacy_forecast",
        "includes": ["base", "ev"],
        "base_kwh": 30.0,
        "ev_kwh": 36.0,
        "components": {},
        "measured_so_far_kwh": 64.0,
        "covers": "plan_remaining_today",
        "excludes": ["boiler", "airco", "other"],
        "flexible_kwh": 36.0,
        "residual_kwh": 0.0,
    }
    # Tomorrow is base + EV too; no plan and no history means EV = 0.
    tomorrow = sensor_module._source_attributes(coordinator, 1)
    assert tomorrow["includes"] == ["base", "ev"]
    assert tomorrow["base_kwh"] == 26.0
    assert tomorrow["ev_kwh"] == 0.0
    assert tomorrow["components"] == {}
    assert tomorrow["measured_so_far_kwh"] == 0.0


def test_base_load_baseline_excludes_an_ev_session() -> None:
    """The learned baseline behind the without-EV sensors never holds the EV (#1364)."""
    from datetime import date

    from custom_components.alpha_ems_manager.storage import DayRecord

    n = 96
    record = DayRecord(
        day=date(2026, 6, 9),
        tz_key="Europe/Amsterdam",
        interval_count=n,
        measured=[0.2 + (1.0 if 40 <= i < 48 else 0.0) for i in range(n)],
        ev=[1.0 if 40 <= i < 48 else 0.0 for i in range(n)],
        ev_expected=[True] * n,
    )
    total = sum(record.baseline_at(i) for i in range(n))
    assert total == pytest.approx(0.2 * n)
    assert record.baseline_at(44) == pytest.approx(0.2)


def test_base_load_sensors_register_on_every_installation() -> None:
    keys = {d.key for d in sensor_module.EXPECTATION_SENSORS}
    assert {"expected_base_load_today", "expected_base_load_tomorrow"} <= keys
    for key in ("expected_base_load_today", "expected_base_load_tomorrow"):
        assert BY_KEY[key].name.endswith("without EV")
    # No plan view at all: the values still come from the learned forecast.
    coordinator = _coordinator(None)
    coordinator.today_forecast = SimpleNamespace(forecast_total_kwh=7.5)
    coordinator.tomorrow_forecast = SimpleNamespace(
        available=True, total_kwh=9.0, source_days=4
    )
    assert _value(coordinator, "expected_base_load_today") == pytest.approx(7.5)
    assert _value(coordinator, "expected_base_load_tomorrow") == pytest.approx(9.0)


# --- expected EV today / tomorrow from the EV expectation (#1366) -------------

EV_DAY = {d.key: d for d in sensor_module.EXPECTATION_EV_DAY_SENSORS}


def _ev_coordinator(plan=None, days=None):
    return SimpleNamespace(
        ems_shadow=SimpleNamespace(_ev_plan=plan),
        store=SimpleNamespace(days=days if days is not None else {}),
    )


@pytest.fixture
def _pin_now(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda: NOW)


@pytest.mark.usefixtures("_pin_now")
def test_planned_charge_gives_tomorrow_the_planned_kwh() -> None:
    # Plan starts 2026-06-10 00:00 local; tomorrow 08:00-10:00 at 4 kW = 8 kWh.
    start = datetime(2026, 6, 10, 0, 0, tzinfo=TZ)
    kw = [0.0] * N
    for i in range(96 + 32, 96 + 40):
        kw[i] = 4.0
    coordinator = _ev_coordinator((start, tuple(kw)))
    tomorrow = EV_DAY["expected_ev_tomorrow"]
    assert tomorrow.value_fn(coordinator) == pytest.approx(8.0)
    attrs = tomorrow.attributes_fn(coordinator)
    assert attrs["source"] == "plan"
    assert attrs["reason"] == "planned"
    assert attrs["reliability_percent"] is None
    # Nothing planned today and no reliable pattern: unknown, not a zero.
    assert EV_DAY["expected_ev_today"].value_fn(coordinator) is None


@pytest.mark.usefixtures("_pin_now")
def test_a_session_today_without_a_plan_gives_tomorrow_no_value() -> None:
    today = NOW.date()
    days = {today: SimpleNamespace(ev_total_kwh=12.0)}
    coordinator = _ev_coordinator(None, days)
    assert EV_DAY["expected_ev_tomorrow"].value_fn(coordinator) is None
    attrs = EV_DAY["expected_ev_tomorrow"].attributes_fn(coordinator)
    assert attrs["source"] == "none"
    assert attrs["reliability_percent"] is None
    assert attrs["unavailable_reason"] == "pattern_unreliable"
    assert EV_DAY["expected_ev_today"].value_fn(coordinator) is None


@pytest.mark.usefixtures("_pin_now")
def test_a_reliable_weekday_pattern_shows_its_reliability() -> None:
    tomorrow = NOW.date() + timedelta(days=1)
    days = {
        tomorrow - timedelta(days=7 * k): SimpleNamespace(ev_total_kwh=10.0)
        for k in range(1, 8)
    }
    coordinator = _ev_coordinator(None, days)
    sensor = EV_DAY["expected_ev_tomorrow"]
    assert sensor.value_fn(coordinator) == pytest.approx(10.0)
    attrs = sensor.attributes_fn(coordinator)
    assert attrs["source"] == "pattern"
    assert attrs["reliability_percent"] == 100


def test_expected_ev_need_keeps_its_key_and_the_new_sensors_need_an_ev() -> None:
    assert sensor_module.EXPECTATION_EV_SENSOR.key == "expected_ev_need"
    without = {
        d.key for d in sensor_module._expectation_descriptions({}, _coordinator(None))
    }
    assert not without & set(EV_DAY)


# --- total = base + EV in every path (#1368) -----------------------------------


def _fallback_coordinator(plan=None, days=None):
    return SimpleNamespace(
        ems_shadow=SimpleNamespace(_ev_plan=plan),
        store=SimpleNamespace(days=days if days is not None else {}),
        display_plan_view=lambda: None,
        today_forecast=SimpleNamespace(
            forecast_total_kwh=30.0, forecast_remaining_kwh=2.0
        ),
        tomorrow_forecast=SimpleNamespace(available=True, total_kwh=26.0),
        data={"today_baseline": SimpleNamespace(available=True)},
    )


@pytest.mark.usefixtures("_pin_now")
def test_fallback_totals_are_base_plus_ev_on_both_days(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.sensor_provider import HouseholdLoad

    monkeypatch.setattr(
        sensor_module,
        "household_load_today",
        lambda _c: HouseholdLoad(total_kwh=10.0, base_kwh=7.0, ev_kwh=3.0),
    )
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.data_provider.measured.household_load_today",
        lambda _c: HouseholdLoad(total_kwh=10.0, base_kwh=7.0, ev_kwh=3.0),
    )
    # A plan charges 4 kW for 2 h tomorrow (8 kWh) and 1 kW for 1 h now (1 kWh).
    start = datetime(2026, 6, 10, 0, 0, tzinfo=TZ)
    kw = [0.0] * N
    for i in range(0, 4):
        kw[i] = 1.0
    for i in range(96 + 32, 96 + 40):
        kw[i] = 4.0
    coordinator = _fallback_coordinator((start, tuple(kw)))
    for day, total, ev, base, measured in (
        (0, 13.0, 4.0, 9.0, 10.0),
        (1, 34.0, 8.0, 26.0, 0.0),
    ):
        value = (
            sensor_module._today_value if day == 0 else sensor_module._tomorrow_value
        )
        attrs = sensor_module._source_attributes(coordinator, day)
        assert value(coordinator) == pytest.approx(total)
        assert attrs["ev_kwh"] == pytest.approx(ev)
        assert attrs["base_kwh"] == pytest.approx(base)
        assert attrs["base_kwh"] + attrs["ev_kwh"] == pytest.approx(total)
        assert attrs["measured_so_far_kwh"] == pytest.approx(measured)
        assert attrs["includes"] == ["base", "ev"]


@pytest.mark.usefixtures("_pin_now")
def test_tomorrow_after_a_charging_day_without_a_plan_has_no_ev() -> None:
    days = {NOW.date(): SimpleNamespace(ev_total_kwh=12.0)}
    coordinator = _fallback_coordinator(None, days)
    assert sensor_module._tomorrow_value(coordinator) == 26.0
    attrs = sensor_module._source_attributes(coordinator, 1)
    assert attrs["ev_kwh"] == 0.0 and attrs["base_kwh"] == 26.0


def test_expected_house_load_names_say_incl_ev() -> None:
    import json
    from pathlib import Path

    root = Path(sensor_module.__file__).parent / "translations"
    for lang in ("en", "nl"):
        entity = json.loads((root / f"{lang}.json").read_text())["entity"]["sensor"]
        for key in ("expected_house_load_today", "expected_house_load_tomorrow"):
            assert "incl. EV" in entity[key]["name"], (lang, key)


def test_household_load_keeps_quarters_where_ev_exceeds_the_house_reading() -> None:
    """#1368 check: an EV quarter above the house reading is not dropped."""
    from custom_components.alpha_ems_manager.sensor_provider import (
        household_load_from_record,
    )

    total = [1.0, 1.0, 2.0, 0.5]
    ev = [0.0, 1.5, 0.5, 0.0]  # quarter 1: EV 1.5 > house 1.0
    # ``is_ev_unsplit`` is read per quarter since #3308; every EV sample is present.
    record = SimpleNamespace(
        interval_count=4,
        total_load_at=lambda i: total[i],
        is_ev_unsplit=lambda i: False,
        ev=ev,
    )
    load = household_load_from_record(record)
    assert load.total_kwh == pytest.approx(4.5)
    assert load.ev_kwh == pytest.approx(2.0)
    assert load.base_kwh == pytest.approx(3.0)
    assert load.sums_ok is True


@pytest.mark.usefixtures("_pin_now")
def test_base_load_sensors_stay_without_ev_when_tomorrow_has_an_ev_plan() -> None:
    """The base sensors do not change when the EV track is non-zero (#1368)."""
    start = datetime(2026, 6, 10, 0, 0, tzinfo=TZ)
    kw = [0.0] * N
    for i in range(96 + 32, 96 + 40):
        kw[i] = 4.0
    coordinator = _fallback_coordinator((start, tuple(kw)))
    coordinator.tomorrow_forecast.source_days = 4
    # The expected-house-load total does carry the 8 kWh of EV ...
    assert sensor_module._tomorrow_value(coordinator) == pytest.approx(34.0)
    # ... the base sensor stays the learned baseline only.
    assert sensor_module._base_tomorrow_value(coordinator) == pytest.approx(26.0)
    assert _value(coordinator, "expected_base_load_tomorrow") == pytest.approx(26.0)


# --- forecast_total_kwh follows the state; baseline kept apart (#3986) ---------


def _entity(coordinator, key: str):
    """The real entity class around a description, no hass needed for reads."""
    coordinator.last_update_success = True
    coordinator.entry = SimpleNamespace(entry_id="e1", title="Alpha EMS")
    entity = sensor_module.AlphaEmsSensor.__new__(sensor_module.AlphaEmsSensor)
    entity.coordinator = coordinator
    entity.entity_description = next(d for d in sensor_module.SENSORS if d.key == key)
    return entity


def _total_coordinator(view, *, available=True, baseline=True, adapted=False):
    coordinator = _coordinator(view)
    coordinator.today_forecast = SimpleNamespace(
        actual_so_far_kwh=ACTUAL_SO_FAR,
        forecast_remaining_kwh=3.0,
        forecast_total_kwh=4.5,
        adapted=adapted,
        adaptation_ratio=1.5 if adapted else 1.0,
    )
    coordinator.tomorrow_forecast = SimpleNamespace(
        available=available,
        total_kwh=7.25,
        source_days=5,
        day_type="weekday",
        day_type_pooled=False,
        windows_used=(),
        interval_count=96,
    )
    coordinator.confidence = None
    coordinator.data = {
        "today_baseline": (
            SimpleNamespace(
                available=available,
                total_kwh=3.0,
                source_days=5,
                day_type="weekday",
                interval_count=96,
            )
            if baseline
            else None
        )
    }
    return coordinator


@pytest.mark.usefixtures("_pin_now")
def test_attribute_total_equals_state_under_an_lp_plan() -> None:
    coordinator = _total_coordinator(_view())
    for key, base in (
        ("expected_house_load_today", 4.5),
        ("expected_house_load_tomorrow", 7.25),
    ):
        entity = _entity(coordinator, key)
        state = entity.native_value
        attrs = entity.extra_state_attributes
        assert state is not None
        assert attrs["forecast_total_kwh"] == pytest.approx(state, abs=0.01)
        assert attrs["forecast_total_kwh"] != base
        assert attrs["baseline_forecast_total_kwh"] == base


@pytest.mark.usefixtures("_pin_now")
def test_today_pins_unadapted_adapted_and_alias_totals() -> None:
    coordinator = _total_coordinator(_view(), adapted=True)
    entity = _entity(coordinator, "expected_house_load_today")
    attrs = entity.extra_state_attributes
    assert attrs["adaptation_ratio"] == 1.5
    assert attrs["unadapted_baseline_total_kwh"] == 3.0
    assert attrs["adapted_forecast_total_kwh"] == 4.5
    assert attrs["baseline_forecast_total_kwh"] == 4.5
    assert attrs["forecast_total_kwh"] == pytest.approx(entity.native_value, abs=0.01)


@pytest.mark.usefixtures("_pin_now")
def test_baseline_attribute_is_none_when_the_forecast_is_withheld() -> None:
    coordinator = _total_coordinator(None, available=False)
    for key in ("expected_house_load_today", "expected_house_load_tomorrow"):
        attrs = _entity(coordinator, key).extra_state_attributes
        assert attrs["baseline_forecast_total_kwh"] is None
    today = _entity(coordinator, "expected_house_load_today").extra_state_attributes
    assert today["adapted_forecast_total_kwh"] is None
    assert today["unadapted_baseline_total_kwh"] is None


@pytest.mark.usefixtures("_pin_now")
def test_attribute_total_equals_state_without_a_plan(monkeypatch) -> None:
    coordinator = _total_coordinator(None)
    for key in ("expected_house_load_today", "expected_house_load_tomorrow"):
        entity = _entity(coordinator, key)
        assert entity.native_value is not None
        attrs = entity.extra_state_attributes
        assert attrs["forecast_total_kwh"] == entity.native_value


@pytest.mark.usefixtures("_pin_now")
def test_lp_early_return_total_follows_state_and_baseline_is_none() -> None:
    today = _total_coordinator(_view(), baseline=False)
    tomorrow = _total_coordinator(_view())
    tomorrow.tomorrow_forecast = None
    for coordinator, key in (
        (today, "expected_house_load_today"),
        (tomorrow, "expected_house_load_tomorrow"),
    ):
        entity = _entity(coordinator, key)
        attrs = entity.extra_state_attributes
        assert entity.native_value is not None
        assert attrs["forecast_total_kwh"] == entity.native_value
        assert attrs["baseline_forecast_total_kwh"] is None
        if key == "expected_house_load_today":
            assert attrs["adapted_forecast_total_kwh"] is None
            assert attrs["unadapted_baseline_total_kwh"] is None
        assert attrs["source"] == "lp"


SCOPE_NAMES = {"base", "ev", "boiler", "airco", "other"}


def _assert_scope(attrs: dict) -> None:
    inc, exc = set(attrs["includes"]), set(attrs["excludes"])
    assert inc | exc == SCOPE_NAMES and not inc & exc
    assert "heating_cooling" not in inc | exc
    assert "base" in inc


@pytest.mark.usefixtures("_pin_now")
def test_house_load_scope_and_identity_on_the_lp_source() -> None:
    coordinator = _total_coordinator(_view(FULL_LOADS))
    for key, covers in (
        ("expected_house_load_today", "plan_remaining_today"),
        ("expected_house_load_tomorrow", "whole_day"),
    ):
        entity = _entity(coordinator, key)
        attrs = entity.extra_state_attributes
        assert attrs["covers"] == covers
        _assert_scope(attrs)
        parts = sum(attrs["components"].values()) + attrs["ev_kwh"]
        assert attrs["flexible_kwh"] == pytest.approx(parts, abs=0.01)
        assert attrs["flexible_kwh"] > 0
        assert entity.native_value == pytest.approx(
            attrs["base_kwh"] + attrs["flexible_kwh"] + attrs["residual_kwh"],
            abs=0.01,
        )


@pytest.mark.usefixtures("_pin_now")
def test_house_load_identity_with_a_nonzero_residual() -> None:
    """A separate() clamp case: negative meter noise ends up in the residual."""
    from custom_components.alpha_ems_manager.ems.energy.load_flow import separate

    flow = separate([-0.01, 0.5], {"boiler": [0.0, 0.2]})
    assert flow.residual[0] == pytest.approx(-0.01)
    day = SimpleNamespace(
        total_kwh=sum(flow.total),
        base_kwh=sum(flow.base),
        components_kwh={"boiler": 0.2},
        flow=flow,
    )
    view = SimpleNamespace(expectation=SimpleNamespace(today=day, tomorrow=day))
    coordinator = _total_coordinator(view)
    coordinator.lp_plan_view = lambda: None
    for key in ("expected_house_load_today", "expected_house_load_tomorrow"):
        entity = _entity(coordinator, key)
        attrs = entity.extra_state_attributes
        assert attrs["residual_kwh"] == pytest.approx(-0.01)
        assert attrs["flexible_kwh"] == pytest.approx(0.2)
        assert entity.native_value == pytest.approx(
            attrs["base_kwh"] + attrs["flexible_kwh"] + attrs["residual_kwh"],
            abs=0.01,
        )


@pytest.mark.usefixtures("_pin_now")
def test_house_load_scope_and_identity_on_the_legacy_source() -> None:
    coordinator = _total_coordinator(None)
    for key, covers in (
        ("expected_house_load_today", "plan_remaining_today"),
        ("expected_house_load_tomorrow", "whole_day"),
    ):
        entity = _entity(coordinator, key)
        attrs = entity.extra_state_attributes
        assert attrs["source"] == "legacy_forecast"
        assert attrs["covers"] == covers
        _assert_scope(attrs)
        assert attrs["residual_kwh"] == 0.0
        assert attrs["flexible_kwh"] == attrs["ev_kwh"]
        assert entity.native_value == pytest.approx(
            attrs["base_kwh"] + attrs["flexible_kwh"] + attrs["residual_kwh"],
            abs=0.01,
        )


@pytest.mark.usefixtures("_pin_now")
def test_base_load_sensors_describe_their_scope() -> None:
    coordinator = _total_coordinator(_view())
    for key in ("expected_base_load", "expected_base_load_tomorrow"):
        d = next((d for d in sensor_module.SENSORS if d.key == key), None)
        if d is None:
            continue
        entity = _entity(coordinator, key)
        attrs = entity.extra_state_attributes
        assert attrs["covers"] == "learned_baseline"
        assert attrs["includes"] == ["base"]
        assert attrs["excludes"] == ["ev", "boiler", "airco", "other"]
        assert attrs["flexible_kwh"] == 0.0
        assert "residual_kwh" not in attrs
        assert "measured_so_far_kwh" not in attrs
        assert entity.native_value == attrs["base_kwh"]


@pytest.mark.usefixtures("_pin_now")
def test_measured_so_far_stays_on_the_today_sensor_only() -> None:
    coordinator = _total_coordinator(_view())
    coordinator.data["measured_so_far_kwh"] = ACTUAL_SO_FAR
    today = _entity(coordinator, "expected_house_load_today").extra_state_attributes
    tomorrow = _entity(
        coordinator, "expected_house_load_tomorrow"
    ).extra_state_attributes
    assert today["measured_so_far_kwh"] == pytest.approx(ACTUAL_SO_FAR)
    assert "measured_so_far_kwh" not in tomorrow


def test_airco_sensors_expose_the_temperature_correction_status() -> None:
    """Both airco expectation sensors carry the status attributes (#5204)."""
    from tests.test_airco_expectation import (
        SYNTHETIC_ROLES,
        _coordinator,
        _records,
    )

    c = _coordinator(_records(20), options={"device_roles": SYNTHETIC_ROLES})
    for description in sensor_module.EXPECTATION_AIRCO_SENSORS:
        attrs = description.attributes_fn(c)
        assert attrs["temperature_correction"] == "off"
        assert attrs["temperature_correction_reason"] == "no_weather_entity"
