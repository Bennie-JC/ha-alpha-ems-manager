"""Charge need from SoC, kWh or km (synthetic numbers)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.ev import const as c
from custom_components.alpha_ems_manager.ems.ev.need import required_energy_kwh


def test_soc_30_to_80_on_60_kwh_at_090():
    n = required_energy_kwh(soc=0.3, target_soc=0.8, battery_kwh=60, efficiency=0.9)
    assert n.source == "soc"
    assert n.reason == c.REASON_OK
    assert n.kwh == pytest.approx(30 / 0.9)


@pytest.mark.parametrize("soc", [0.8, 0.95, 1.0])
def test_soc_at_or_above_target_is_zero(soc):
    n = required_energy_kwh(soc=soc, target_soc=0.8, battery_kwh=60)
    assert n.kwh == 0.0
    assert n.reason == c.REASON_ALREADY_AT_TARGET


def test_target_is_not_capped_by_any_limit():
    n = required_energy_kwh(soc=0.5, target_soc=1.0, battery_kwh=50, efficiency=1.0)
    assert n.kwh == pytest.approx(25.0)


def test_charge_limit_is_no_longer_an_input():
    with pytest.raises(TypeError):
        required_energy_kwh(soc=0.5, target_soc=1.0, battery_kwh=50, charge_limit=0.9)


def test_manual_kwh_without_soc():
    n = required_energy_kwh(manual_kwh=18, efficiency=0.9)
    assert (n.source, n.kwh) == ("manual_kwh", pytest.approx(20.0))


def test_manual_km_without_soc():
    n = required_energy_kwh(manual_km=100, kwh_per_100km=18, efficiency=0.9)
    assert (n.source, n.kwh) == ("manual_km", pytest.approx(20.0))


def test_manual_km_needs_consumption():
    n = required_energy_kwh(manual_km=100)
    assert n.kwh == 0.0
    assert n.reason == c.REASON_INVALID_CONSUMPTION


def test_soc_wins_over_manual():
    n = required_energy_kwh(soc=0.5, battery_kwh=40, manual_kwh=5, efficiency=1.0)
    assert n.source == "soc"
    assert n.kwh == pytest.approx(12.0)


def test_nothing_given():
    n = required_energy_kwh()
    assert (n.kwh, n.reason) == (0.0, c.REASON_NO_INPUT)


BAD = [float("nan"), float("inf"), -1.0, True, "x", None]


@pytest.mark.parametrize("bad", BAD)
@pytest.mark.parametrize("field", ["soc", "target_soc", "battery_kwh", "efficiency"])
def test_bad_soc_inputs_give_zero(bad, field):
    kw = {"soc": 0.3, "target_soc": 0.8, "battery_kwh": 60.0}
    kw[field] = bad
    n = required_energy_kwh(**kw)
    if bad is None and field in ("soc",):
        assert n.source != "soc"
    elif bad is None and field == "efficiency":
        assert n.kwh == 0.0 and n.reason != c.REASON_OK
    else:
        assert n.kwh == 0.0
        assert n.reason != c.REASON_OK


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1.0, True, "x"])
@pytest.mark.parametrize("field", ["manual_kwh", "manual_km", "kwh_per_100km"])
def test_bad_manual_inputs_give_zero(bad, field):
    kw = {"manual_kwh": None, "manual_km": 50.0, "kwh_per_100km": 18.0}
    if field == "manual_kwh":
        kw = {"manual_kwh": bad}
    else:
        kw[field] = bad
    n = required_energy_kwh(**kw)
    assert n.kwh == 0.0
    assert n.reason != c.REASON_OK


def test_soc_out_of_range_and_zero_battery():
    assert required_energy_kwh(soc=1.5, battery_kwh=60).kwh == 0.0
    assert (
        required_energy_kwh(soc=0.3, battery_kwh=0).reason == c.REASON_INVALID_BATTERY
    )
    assert required_energy_kwh(soc=0.3, battery_kwh=60, efficiency=0).kwh == 0.0


def test_learned_kwh_per_pct_replaces_the_model():
    n = required_energy_kwh(
        soc=0.2, target_soc=0.8, battery_kwh=95, efficiency=0.9, kwh_per_pct=0.977
    )
    assert n.source == "learned_efficiency"
    assert n.reason == c.REASON_OK
    assert n.kwh == pytest.approx(60 * 0.977)


def test_learned_kwh_per_pct_uses_the_target_uncapped():
    n = required_energy_kwh(soc=0.5, target_soc=1.0, battery_kwh=95, kwh_per_pct=1.0)
    assert n.kwh == pytest.approx(50.0)
    done = required_energy_kwh(soc=0.85, target_soc=0.8, kwh_per_pct=1.0)
    assert (done.kwh, done.reason) == (0.0, c.REASON_ALREADY_AT_TARGET)


@pytest.mark.parametrize("bad", [None, 0, -1.0, float("nan"), True, "1"])
def test_unusable_kwh_per_pct_keeps_the_model(bad):
    n = required_energy_kwh(
        soc=0.3, target_soc=0.8, battery_kwh=60, efficiency=0.9, kwh_per_pct=bad
    )
    assert n.source == "soc"
    assert n.kwh == pytest.approx(30 / 0.9)


def test_kwh_per_pct_is_ignored_without_soc():
    n = required_energy_kwh(manual_kwh=18, efficiency=0.9, kwh_per_pct=1.0)
    assert (n.source, n.kwh) == ("manual_kwh", pytest.approx(20.0))
