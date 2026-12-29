"""source_kind of the expected EV day sensors: plan, user_set or history (#4999)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2026, 6, 9, 12, 0, tzinfo=TZ)
EV_DAY = {d.key: d for d in sensor_module.EXPECTATION_EV_DAY_SENSORS}


@pytest.fixture(autouse=True)
def _pin_now(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda *a, **k: NOW)


def _plan(day_offset=1, kw=4.0, quarters=8):
    start = datetime(2026, 6, 9, 0, 0, tzinfo=TZ)
    series = [0.0] * 192
    first = 96 * day_offset + 32
    for i in range(first, first + quarters):
        series[i] = kw
    return start, tuple(series)


def _pattern_days():
    tomorrow = NOW.date() + timedelta(days=1)
    return {
        tomorrow - timedelta(days=7 * k): SimpleNamespace(ev_total_kwh=10.0)
        for k in range(1, 8)
    }


def _coordinator(*, plan=None, target_source=None, reason="charging", days=None):
    view = SimpleNamespace(reason=reason, plan_target_source=target_source, status=None)
    return SimpleNamespace(
        ems_shadow=SimpleNamespace(_ev_plan=plan, ev_view=view),
        store=SimpleNamespace(days=days or {}),
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options={}),
        data=None,
        last_update_success=True,
    )


@pytest.mark.parametrize(
    ("target_source", "kind"),
    [
        ("car_limit", "plan"),
        ("option", "plan"),
        (None, "plan"),
        ("override", "user_set"),
    ],
)
@pytest.mark.parametrize(
    ("key", "offset", "kwh"),
    [("expected_ev_tomorrow", 1, 8.0), ("expected_ev_today", 0, 8.0)],
)
def test_connected_plan_maps_target_source_to_kind(
    target_source, kind, key, offset, kwh
):
    c = _coordinator(plan=_plan(offset), target_source=target_source)
    assert EV_DAY[key].value_fn(c) == pytest.approx(kwh)
    attrs = EV_DAY[key].attributes_fn(c)
    assert attrs["source_kind"] == kind
    assert attrs["source"] == "plan"
    assert attrs["reason"] == "planned"


def test_today_and_tomorrow_read_their_own_day_of_the_plan():
    c = _coordinator(plan=_plan(1))
    assert EV_DAY["expected_ev_tomorrow"].value_fn(c) == pytest.approx(8.0)
    assert EV_DAY["expected_ev_today"].value_fn(c) is None


def test_no_car_reliable_pattern_is_history():
    c = _coordinator(reason="not_connected", days=_pattern_days())
    sensor = EV_DAY["expected_ev_tomorrow"]
    assert sensor.value_fn(c) == pytest.approx(10.0)
    attrs = sensor.attributes_fn(c)
    assert attrs["source"] == "pattern"
    assert attrs["source_kind"] == "history"
    assert attrs["reason"] == "reliable_pattern"
    assert attrs["reliability_percent"] == 100
    assert "applicable" not in attrs


def test_connected_reliable_pattern_is_history_too():
    c = _coordinator(days=_pattern_days())
    assert EV_DAY["expected_ev_tomorrow"].attributes_fn(c)["source_kind"] == "history"


def test_no_car_unreliable_pattern_is_empty_with_not_connected():
    c = _coordinator(reason="not_connected")
    sensor = EV_DAY["expected_ev_tomorrow"]
    assert sensor.value_fn(c) is None
    attrs = sensor.attributes_fn(c)
    assert attrs["unavailable_reason"] == "not_connected"
    assert "source_kind" not in attrs


@pytest.mark.parametrize("target_source", ["override", "car_limit"])
def test_stale_plan_without_a_car_never_yields_plan(target_source):
    c = _coordinator(plan=_plan(1), target_source=target_source, reason="not_connected")
    sensor = EV_DAY["expected_ev_tomorrow"]
    assert sensor.value_fn(c) is None
    assert "source_kind" not in sensor.attributes_fn(c)
    c.store.days = _pattern_days()
    assert sensor.value_fn(c) == pytest.approx(10.0)
    assert sensor.attributes_fn(c)["source_kind"] == "history"


def test_no_value_has_no_source_kind():
    c = _coordinator()
    assert "source_kind" not in EV_DAY["expected_ev_today"].attributes_fn(c)
