"""Sign-convention and unit detection from short history samples."""

from __future__ import annotations

import math
from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.ems.discovery import (
    BatteryInfo,
    Confidence,
    GridMeterInfo,
    InstallationProfile,
    SignDetection,
    Source,
    apply_sign_detection,
    convert_samples,
    detect_battery_sign,
    detect_grid_sign,
    detect_unit,
    discovered,
    unit_factor,
)
from custom_components.alpha_ems_manager.ems.discovery.signs import (
    MIN_SAMPLES_CERTAIN,
)

N = MIN_SAMPLES_CERTAIN + 6
STEP = 300.0


def _series(values):
    return [(i * STEP, v) for i, v in enumerate(values)]


def _day(n=N):
    """PV and load with a non-flat surplus that changes sign."""
    pv = [max(0.0, 3000 * math.sin(i / 4)) for i in range(n)]
    load = [500 + 300 * ((i * 7) % 5) for i in range(n)]
    return (
        _series(pv),
        _series(load),
        [
            p - h
            for p, h in zip(
                (v for _, v in _series(pv)), (v for _, v in _series(load)), strict=True
            )
        ],
    )


@pytest.mark.parametrize(
    ("sign", "expected"), [(1, "export_positive"), (-1, "import_positive")]
)
def test_grid_sign_detected(sign, expected):
    pv, load, surplus = _day()
    grid = _series([sign * s for s in surplus])
    res = detect_grid_sign(grid, pv, load)
    assert res.convention == expected
    assert res.confidence is Confidence.CERTAIN
    assert not res.needs_confirmation


@pytest.mark.parametrize(
    ("sign", "expected"), [(1, "charge_positive"), (-1, "discharge_positive")]
)
def test_battery_sign_detected(sign, expected):
    power = [sign * (2000 if (i // 5) % 2 == 0 else -1500) for i in range(N)]
    soc = [50.0]
    for p in power[1:]:
        soc.append(soc[-1] + sign * p * 0.0005)
    res = detect_battery_sign(_series(power), _series(soc))
    assert res.convention == expected
    assert res.confidence is Confidence.CERTAIN


def test_datetime_timestamps_supported():
    pv, load, surplus = _day()
    t0 = datetime(2026, 1, 1, tzinfo=UTC).timestamp()
    conv = lambda s: [(datetime.fromtimestamp(t0 + t, UTC), v) for t, v in s]  # noqa: E731
    res = detect_grid_sign(conv(_series(surplus)), conv(pv), conv(load))
    assert res.convention == "export_positive"


def test_too_little_data_is_uncertain():
    pv, load, surplus = _day(5)
    res = detect_grid_sign(_series(surplus[:5]), pv[:5], load[:5])
    assert res.confidence is Confidence.UNCERTAIN
    assert res.needs_confirmation


def test_few_samples_cap_at_likely():
    pv, load, surplus = _day(12)
    res = detect_grid_sign(_series(surplus[:12]), pv[:12], load[:12])
    assert res.confidence is Confidence.LIKELY
    assert res.needs_confirmation


def test_flat_data_is_uncertain_without_value():
    pv, load, _ = _day()
    res = detect_grid_sign(_series([0.0] * N), pv, load)
    assert res.convention is None
    assert res.confidence is Confidence.UNCERTAIN
    flat_soc = detect_battery_sign(_series([500.0] * N), _series([50.0] * N))
    assert flat_soc.convention is None and flat_soc.needs_confirmation


def test_empty_and_unaligned_data_uncertain():
    assert detect_grid_sign([], [], []).confidence is Confidence.UNCERTAIN
    pv, load, surplus = _day()
    far = [(t + 10_000_000, v) for t, v in _series(surplus)]
    assert detect_grid_sign(far, pv, load).convention is None


def test_uncorrelated_grid_is_uncertain():
    pv, load, _ = _day()
    noise = _series([((i * 37) % 11) * 100.0 for i in range(N)])
    assert detect_grid_sign(noise, pv, load).confidence is not Confidence.CERTAIN


@pytest.mark.parametrize(
    ("unit", "factor"),
    [
        ("W", 1.0),
        ("kW", 1000.0),
        ("MW", 1e6),
        ("Wh", 0.001),
        ("kWh", 1.0),
        ("MWh", 1000.0),
    ],
)
def test_unit_factors(unit, factor):
    assert unit_factor(unit) == factor


def test_unknown_unit_and_conversion():
    assert unit_factor("bar") is None
    assert unit_factor(None) is None
    assert convert_samples([(0, 1.0)], "bar") == []
    assert convert_samples([(0, 1.5), (1, 2.0)], "kW") == [(0, 1500.0), (1, 2000.0)]


def test_kw_series_gives_same_sign_as_w_series():
    pv, load, surplus = _day()
    grid_kw = [(t, v / 1000) for t, v in _series(surplus)]
    res = detect_grid_sign(convert_samples(grid_kw, "kW"), pv, load)
    assert res.convention == "export_positive"


def test_unit_change_detected():
    res = detect_unit([(0, "W"), (10, "W"), (20, "kW")])
    assert res.changed and res.unit == "kW" and res.factor == 1000.0
    assert res.kind == "power" and res.known
    same = detect_unit([(0, "kW"), (10, "kW")])
    assert not same.changed and same.factor == 1000.0
    assert detect_unit([]).known is False
    unknown = detect_unit([(0, "foo")])
    assert not unknown.known and unknown.factor is None


def _profile(grid_conf=None, batt_conf=None):
    src = Source("entity", "sensor.x")
    g = (
        discovered("import_positive", grid_conf, src, safety_critical=True)
        if grid_conf
        else None
    )
    b = (
        discovered("charge_positive", batt_conf, src, safety_critical=True)
        if batt_conf
        else None
    )
    return InstallationProfile(
        grid_meter=GridMeterInfo(ref="g", sign_convention=g),
        batteries=(BatteryInfo(ref="b1", sign_convention=b), BatteryInfo(ref="b2")),
    )


def test_apply_updates_uncertain_fields_and_keeps_confirmation():
    prof = _profile(Confidence.UNCERTAIN, Confidence.UNCERTAIN)
    from custom_components.alpha_ems_manager.ems.discovery.signs import SignResult

    det = SignDetection(
        grid=SignResult("export_positive", Confidence.LIKELY, 0.6, 12),
        battery=SignResult("discharge_positive", Confidence.CERTAIN, 0.9, 40),
    )
    out = apply_sign_detection(prof, det)
    assert out is not prof
    assert prof.grid_meter.sign_convention.value == "import_positive"  # frozen input
    g = out.grid_meter.sign_convention
    assert g.value == "export_positive" and g.needs_confirmation
    assert g.safety_critical and g.source.kind == "history"
    assert all(b.sign_convention.value == "discharge_positive" for b in out.batteries)
    assert not out.batteries[0].sign_convention.needs_confirmation
    assert out.confirmations_needed() == ("grid_meter.sign_convention",)


def test_apply_without_value_leaves_profile_and_does_not_downgrade():
    from custom_components.alpha_ems_manager.ems.discovery.signs import SignResult

    prof = _profile(Confidence.CERTAIN, Confidence.UNCERTAIN)
    det = SignDetection(
        grid=SignResult("export_positive", Confidence.LIKELY, 0.6, 12),
        battery=SignResult(None, Confidence.UNCERTAIN, 0.0, 3),
    )
    out = apply_sign_detection(prof, det)
    assert out.grid_meter == prof.grid_meter
    assert out.batteries == prof.batteries
    assert apply_sign_detection(prof, SignDetection()) == prof


def test_apply_without_sections_is_noop():
    from custom_components.alpha_ems_manager.ems.discovery.signs import SignResult

    prof = InstallationProfile()
    det = SignDetection(grid=SignResult("export_positive", Confidence.CERTAIN, 1, 30))
    assert apply_sign_detection(prof, det) == prof
