from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.outage.const import OUTAGE_STALENESS_S
from custom_components.alpha_ems_manager.ems.outage.detection import SourceReading
from custom_components.alpha_ems_manager.ems.outage.inputs import read_inputs

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
MAP = {"v1": "sensor.test_voltage_l1"}


def _st(state, age=5):
    return SimpleNamespace(state=state, last_updated=NOW - timedelta(seconds=age))


def _one(state, age=5):
    return read_inputs({"sensor.test_voltage_l1": _st(state, age)}, MAP, NOW)["v1"]


def test_fresh_numeric_is_available_typed_reading():
    r = _one("230.5", 5)
    assert isinstance(r, SourceReading)
    assert (r.value, r.age_s, r.available) == (230.5, 5.0, True)


def test_age_boundary_at_limit_available_beyond_unavailable():
    assert _one("230", OUTAGE_STALENESS_S).available is True
    assert _one("230", OUTAGE_STALENESS_S + 0.1).available is False


@pytest.mark.parametrize(
    "raw", ["unavailable", "unknown", "abc", "", "nan", "inf", "None", None]
)
def test_bad_states_are_unavailable(raw):
    assert _one(raw).available is False


def test_missing_entity_is_unavailable():
    r = read_inputs({}, MAP, NOW)["v1"]
    assert r == SourceReading(value=None, age_s=None, available=False, reason="missing")


def test_future_timestamp_is_unavailable():
    assert _one("230", -10).available is False


def test_malformed_state_object_does_not_raise():
    r = read_inputs({"sensor.test_voltage_l1": object()}, MAP, NOW)["v1"]
    assert r.available is False


def test_custom_staleness_and_keys_follow_entity_map():
    out = read_inputs(
        {"sensor.test_a": _st("1", 50)}, {"a": "sensor.test_a"}, NOW, staleness_s=10
    )
    assert set(out) == {"a"} and out["a"].available is False
