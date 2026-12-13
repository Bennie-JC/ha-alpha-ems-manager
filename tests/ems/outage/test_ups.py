import pytest

from custom_components.alpha_ems_manager.ems.outage.detection import SourceReading
from custom_components.alpha_ems_manager.ems.outage.ups import (
    KEY_NETWORK_POWER,
    KEY_UPS_CHARGE,
    KEY_UPS_LOAD,
    KEY_UPS_RUNTIME,
    UpsTelemetry,
    build_ups_telemetry,
    convert,
)


def _r(value, available=True):
    return SourceReading(value=value, age_s=5.0, available=available)


def test_all_fields_normalised():
    t = build_ups_telemetry(
        {
            KEY_UPS_RUNTIME: _r(30),
            KEY_UPS_LOAD: _r(250),
            KEY_UPS_CHARGE: _r(80),
            KEY_NETWORK_POWER: _r(40),
        }
    )
    assert t == UpsTelemetry(1800.0, 250.0, 80.0, 40.0)


def test_empty_readings_are_all_unknown_not_zero():
    t = build_ups_telemetry({})
    assert t == UpsTelemetry(None, None, None, None)


@pytest.mark.parametrize(
    "key", [KEY_UPS_RUNTIME, KEY_UPS_LOAD, KEY_UPS_CHARGE, KEY_NETWORK_POWER]
)
@pytest.mark.parametrize(
    "reading",
    [
        SourceReading(value=12.0, age_s=9999.0, available=False),  # stale
        SourceReading(value=None, age_s=None, available=False),  # missing
        SourceReading(value=float("nan")),
        SourceReading(value="abc"),
        SourceReading(value=True),
    ],
)
def test_missing_or_stale_gives_none(key, reading):
    t = build_ups_telemetry({key: reading})
    assert (
        getattr(
            t,
            {
                KEY_UPS_RUNTIME: "runtime_s",
                KEY_UPS_LOAD: "load_w",
                KEY_UPS_CHARGE: "charge_pct",
                KEY_NETWORK_POWER: "network_power_w",
            }[key],
        )
        is None
    )


def test_zero_reading_stays_zero():
    t = build_ups_telemetry({KEY_UPS_LOAD: _r(0), KEY_UPS_RUNTIME: _r(0)})
    assert t.load_w == 0.0 and t.runtime_s == 0.0


def test_power_unit_conversion():
    t = build_ups_telemetry(
        {KEY_UPS_LOAD: _r(0.25), KEY_NETWORK_POWER: _r(0.04)},
        {KEY_UPS_LOAD: "kW", KEY_NETWORK_POWER: "kw"},
    )
    assert t.load_w == pytest.approx(250.0)
    assert t.network_power_w == pytest.approx(40.0)
    assert (
        build_ups_telemetry({KEY_UPS_LOAD: _r(250)}, {KEY_UPS_LOAD: "W"}).load_w
        == 250.0
    )


def test_time_unit_conversion():
    assert (
        build_ups_telemetry({KEY_UPS_RUNTIME: _r(90)}, {KEY_UPS_RUNTIME: "s"}).runtime_s
        == 90.0
    )
    assert (
        build_ups_telemetry(
            {KEY_UPS_RUNTIME: _r(2)}, {KEY_UPS_RUNTIME: "min"}
        ).runtime_s
        == 120.0
    )
    assert build_ups_telemetry({KEY_UPS_RUNTIME: _r(2)}).runtime_s == 120.0


def test_unknown_unit_gives_none():
    t = build_ups_telemetry({KEY_UPS_LOAD: _r(5)}, {KEY_UPS_LOAD: "BTU"})
    assert t.load_w is None
    assert convert(1, "h", {"s": 1.0}) is None


def test_negative_and_out_of_range_rejected():
    t = build_ups_telemetry(
        {KEY_UPS_RUNTIME: _r(-1), KEY_UPS_LOAD: _r(-5), KEY_UPS_CHARGE: _r(120)}
    )
    assert t == UpsTelemetry(None, None, None, None)
