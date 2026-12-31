"""Input health checks: availability, units and signs, energy balance."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.health import HealthInputs
from custom_components.alpha_ems_manager.ems.health.checks_inputs import (
    BalanceSnapshot,
    EnergyBalanceCheck,
    SensorsAvailableCheck,
    SensorSnapshot,
    UnitsAndSignsCheck,
)
from custom_components.alpha_ems_manager.ems.health.types import (
    BALANCE_TOLERANCE_KWH,
    STALENESS_LIMIT_S,
    STALENESS_POWER_LIMIT_S,
)

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)


def _run(check, **values):
    return check.run(HealthInputs(now=NOW, values=values))


def _sensor(**kw):
    kw.setdefault("state", "100")
    kw.setdefault("last_updated", NOW)
    return SensorSnapshot(role=kw.pop("role", "grid_power"), **kw)


def test_fresh_sensor_ok():
    (r,) = _run(SensorsAvailableCheck(), sensors=[_sensor()])
    assert r.severity == "ok"


def test_missing_unavailable_and_stale_name_the_role():
    sensors = [
        _sensor(role="a", state=None),
        _sensor(role="b", state="unavailable"),
        _sensor(role="c", state="unknown"),
        _sensor(role="d", last_updated=NOW - timedelta(seconds=STALENESS_LIMIT_S + 1)),
        _sensor(role="e", last_updated=None),
    ]
    out = _run(SensorsAvailableCheck(), sensors=sensors)
    assert [(r.params["role"], r.severity) for r in out] == [
        (x, "problem") for x in "abcde"
    ]
    assert out[0].fix_key == "health.sensor_missing"
    assert out[3].fix_key == "health.sensor_stale"


def test_staleness_boundary_is_inclusive():
    s = _sensor(last_updated=NOW - timedelta(seconds=STALENESS_LIMIT_S))
    assert _run(SensorsAvailableCheck(), sensors=[s])[0].severity == "ok"


def _sev(**kw):
    return _run(SensorsAvailableCheck(), sensors=[_sensor(**kw)])[0]


def test_power_sensor_constant_but_reported_is_not_stale():
    r = _sev(
        role="solar power",
        state="0",
        last_updated=NOW - timedelta(hours=10),
        last_reported=NOW - timedelta(minutes=5),
    )
    assert r.severity == "ok"


def test_power_sensor_falls_back_to_last_updated_for_24h():
    ten = _sev(role="solar power", last_updated=NOW - timedelta(hours=10))
    old = _sev(role="solar power", last_updated=NOW - timedelta(hours=25))
    assert ten.severity == "ok"
    assert old.fix_key == "health.sensor_stale"


def test_power_sensor_not_reported_for_25h_is_stale():
    for role in ("battery power", "house load", "solar power", "grid power"):
        r = _sev(
            role=role,
            last_updated=NOW - timedelta(hours=25),
            last_reported=NOW - timedelta(hours=25),
        )
        assert r.fix_key == "health.sensor_stale"
    edge = _sev(
        role="grid power",
        last_reported=NOW - timedelta(seconds=STALENESS_POWER_LIMIT_S),
    )
    assert edge.severity == "ok"


def test_power_sensor_without_any_timestamp_is_stale():
    r = _sev(role="solar power", last_updated=None, last_reported=None)
    assert r.fix_key == "health.sensor_stale"


def test_unavailable_power_sensor_still_reported():
    r = _sev(role="solar power", state="unavailable", last_reported=NOW)
    assert r.fix_key == "health.sensor_unavailable"


def test_battery_charge_steady_but_reported_is_not_stale():
    r = _sev(
        role="battery charge",
        last_updated=NOW - timedelta(minutes=20),
        last_reported=NOW - timedelta(minutes=1),
    )
    assert (r.fix_key, r.severity) == ("health.sensors_ok", "ok")


def test_battery_charge_not_reported_for_over_limit_is_stale():
    old = NOW - timedelta(seconds=STALENESS_LIMIT_S + 1)
    r = _sev(role="battery charge", last_updated=old, last_reported=old)
    assert r.fix_key == "health.sensor_stale"


def test_battery_charge_falls_back_to_last_updated_for_short_limit():
    stale = _sev(
        role="battery charge",
        last_updated=NOW - timedelta(seconds=STALENESS_LIMIT_S + 1),
    )
    fresh = _sev(role="battery charge", last_updated=NOW - timedelta(minutes=5))
    assert stale.fix_key == "health.sensor_stale"
    assert fresh.severity == "ok"


def test_wrong_unit_detected():
    s = _sensor(unit="Wh", expected_units=("W", "kW"))
    (r,) = _run(UnitsAndSignsCheck(), sensors=[s])
    assert (r.fix_key, r.params) == (
        "health.unit_wrong",
        {"role": "grid_power", "unit": "Wh"},
    )
    assert (
        _run(
            UnitsAndSignsCheck(),
            sensors=[_sensor(unit="kW", expected_units=("W", "kW"))],
        )[0].severity
        == "ok"
    )


def test_swapped_sign_detected_and_noise_tolerated():
    swapped = _sensor(expected_sign=1, samples=(-500.0,) * 5)
    (r,) = _run(UnitsAndSignsCheck(), sensors=[swapped])
    assert r.fix_key == "health.sign_swapped"
    ok = _sensor(expected_sign=1, samples=(500.0,) * 5)
    assert _run(UnitsAndSignsCheck(), sensors=[ok])[0].severity == "ok"
    # 1 wrong of 5 (20%) is noise, 4 wrong of 5 (80%) is the boundary
    noisy = _sensor(expected_sign=1, samples=(500.0,) * 4 + (-500.0,))
    assert _run(UnitsAndSignsCheck(), sensors=[noisy])[0].severity == "ok"
    edge = _sensor(expected_sign=1, samples=(500.0,) + (-500.0,) * 4)
    assert _run(UnitsAndSignsCheck(), sensors=[edge])[0].severity == "problem"
    # too few samples or only noise: no verdict
    few = _sensor(expected_sign=1, samples=(-500.0,) * 4)
    quiet = _sensor(expected_sign=1, samples=(-10.0,) * 8)
    assert _run(UnitsAndSignsCheck(), sensors=[few, quiet])[0].severity == "ok"


def test_unavailable_sensor_not_judged_for_units():
    s = _sensor(state="unavailable", unit="Wh", expected_units=("W",))
    assert _run(UnitsAndSignsCheck(), sensors=[s])[0].severity == "ok"


def test_balanced_flows_pass():
    snap = BalanceSnapshot(total=(1.0, 2.0, None), components={"ev": (0.4, 1.0, 0.1)})
    (r,) = _run(EnergyBalanceCheck(), balance=snap)
    assert r.severity == "ok"


def test_double_counted_flow_fails_with_residual():
    snap = BalanceSnapshot(
        total=(1.0, 1.0), components={"ev": (1.0, 1.0), "ev_again": (1.0, 0.5)}
    )
    (r,) = _run(EnergyBalanceCheck(), balance=snap)
    assert r.severity == "problem"
    assert r.fix_key == "health.balance_open"
    assert r.params["residual_kwh"] == 1.0


def test_balance_tolerance_boundary():
    inside = BalanceSnapshot(total=(1.0,), components={"ev": (1.0 + 0.009,)})
    assert _run(EnergyBalanceCheck(), balance=inside)[0].severity == "ok"
    over = BalanceSnapshot(
        total=(1.0,), components={"ev": (1.0 + BALANCE_TOLERANCE_KWH + 0.01,)}
    )
    assert _run(EnergyBalanceCheck(), balance=over)[0].severity == "problem"


def test_residual_within_metering_band_is_ok_with_reason():
    # 3 % of a 2.0 kWh quarter is 0.06 kWh: above the flat 0.05, inside the band.
    snap = BalanceSnapshot(total=(2.0,), components={"ev": (2.0 + 0.055,)})
    (r,) = _run(EnergyBalanceCheck(), balance=snap)
    assert r.severity == "ok"
    assert r.fix_key == "health.balance_ok"
    assert r.params["reason"] == "metering_tolerance"
    assert r.params["residual_kwh"] == 0.055
    assert r.params["band_kwh"] == 0.06
    assert r.params["residual_kwh"] <= r.params["band_kwh"]


def test_residual_above_band_stays_open():
    snap = BalanceSnapshot(total=(2.0,), components={"ev": (2.0 + 0.07,)})
    (r,) = _run(EnergyBalanceCheck(), balance=snap)
    assert r.severity == "problem"
    assert r.fix_key == "health.balance_open"
    assert r.params["residual_kwh"] == 0.07
    assert "reason" not in r.params


def test_residual_at_flat_tolerance_has_no_reason():
    snap = BalanceSnapshot(total=(1.0,), components={"ev": (1.0 + 0.04,)})
    (r,) = _run(EnergyBalanceCheck(), balance=snap)
    assert r.fix_key == "health.balance_ok"
    assert r.params == {}


def test_band_uses_the_quarter_of_the_worst_residual():
    # The big quarter is balanced; the small one carries the residual, so the
    # band is 0.05 (flat) and not 3 % of the big quarter.
    snap = BalanceSnapshot(total=(10.0, 1.0), components={"ev": (10.0, 1.0 + 0.06)})
    (r,) = _run(EnergyBalanceCheck(), balance=snap)
    assert r.fix_key == "health.balance_open"


def test_length_mismatch_is_a_problem_and_no_input_is_silent():
    bad = BalanceSnapshot(total=(1.0, 2.0), components={"ev": (1.0,)})
    assert (
        _run(EnergyBalanceCheck(), balance=bad)[0].fix_key == "health.balance_invalid"
    )
    assert _run(EnergyBalanceCheck()) == []
