"""Battery asset model."""

from __future__ import annotations

import dataclasses

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)

BANDS = (EfficiencyBand(2.0, 0.97, 0.97), EfficiencyBand(5.0, 0.94, 0.94))


def spec(**kw) -> BatterySpec:
    base = {
        "capacity_kwh": 10.0,
        "max_charge_kw": 5.0,
        "max_discharge_kw": 4.0,
        "bands": BANDS,
    }
    base.update(kw)
    return BatterySpec(**base)


def test_charge_segments():
    segs = spec().charge_segments(0.25)
    assert [s.max_ac_kwh for s in segs] == pytest.approx([0.5, 0.75])
    assert sum(s.max_ac_kwh for s in segs) == pytest.approx(5.0 * 0.25)


def test_discharge_segments_cut_at_limit():
    segs = spec().discharge_segments(0.25)
    assert [s.max_ac_kwh for s in segs] == pytest.approx([0.5, 0.5])
    assert sum(s.max_ac_kwh for s in segs) == pytest.approx(4.0 * 0.25)
    assert segs[1].eta_discharge == 0.94


def test_segments_drop_bands_above_limit():
    segs = spec(max_charge_kw=1.5, max_discharge_kw=1.5).charge_segments(1.0)
    assert len(segs) == 1 and segs[0].max_ac_kwh == pytest.approx(1.5)


def test_segments_bad_step():
    with pytest.raises(ValueError, match="step_h"):
        spec().charge_segments(0)


def test_roundtrip_efficiency():
    s = spec()
    assert s.roundtrip_efficiency_at(1.0) == pytest.approx(0.9409, abs=1e-9)
    assert s.roundtrip_efficiency_at(3.0) == pytest.approx(0.8836, abs=1e-9)
    assert s.roundtrip_efficiency_at(2.0) == pytest.approx(0.9409, abs=1e-9)
    assert s.roundtrip_efficiency_at(5.0) == pytest.approx(0.8836, abs=1e-9)


@pytest.mark.parametrize("kw", [0.0, -1.0, 6.0, float("nan")])
def test_roundtrip_out_of_range(kw):
    with pytest.raises(ValueError, match="kw"):
        spec().roundtrip_efficiency_at(kw)


def test_nominal_efficiencies_is_first_band():
    assert spec().nominal_efficiencies() == (0.97, 0.97)


def test_usable_kwh():
    s = spec(capacity_kwh=10.0, min_soc_frac=0.1, max_soc_frac=0.9)
    assert s.usable_kwh == pytest.approx(8.0)


def test_non_concave_bands_rejected():
    with pytest.raises(ValueError, match="non-increasing"):
        spec(bands=(EfficiencyBand(2.0, 0.90, 0.97), EfficiencyBand(5.0, 0.94, 0.97)))
    with pytest.raises(ValueError, match="non-increasing"):
        spec(bands=(EfficiencyBand(2.0, 0.97, 0.90), EfficiencyBand(5.0, 0.97, 0.94)))


@pytest.mark.parametrize("second", [2.0, 1.0])
def test_non_increasing_upper_kw_rejected(second):
    with pytest.raises(ValueError, match="strictly increasing"):
        spec(bands=(EfficiencyBand(2.0, 0.97, 0.97), EfficiencyBand(second, 0.9, 0.9)))


def test_last_band_must_cover_limits():
    with pytest.raises(ValueError, match="cover"):
        spec(max_charge_kw=6.0)
    with pytest.raises(ValueError, match="cover"):
        spec(max_discharge_kw=6.0)


@pytest.mark.parametrize("eta", [0.0, -0.1, 1.01])
def test_eta_range(eta):
    with pytest.raises(ValueError, match="eta"):
        spec(bands=(EfficiencyBand(5.0, eta, 0.9),))
    with pytest.raises(ValueError, match="eta"):
        spec(bands=(EfficiencyBand(5.0, 0.9, eta),))


def test_other_validation():
    with pytest.raises(ValueError, match="at least one"):
        spec(bands=())
    with pytest.raises(ValueError, match="capacity"):
        spec(capacity_kwh=0)
    with pytest.raises(ValueError, match="min_soc_frac"):
        spec(min_soc_frac=0.9, max_soc_frac=0.5)
    with pytest.raises(ValueError, match=">= 0"):
        spec(standby_kw=-0.1)
    with pytest.raises(ValueError, match=">= 0"):
        spec(wear_eur_per_dc_kwh=-0.1)
    with pytest.raises(ValueError, match="finite"):
        spec(max_charge_kw=float("nan"))


def test_single_wear_field_and_frozen():
    names = [f.name for f in dataclasses.fields(BatterySpec)]
    assert [n for n in names if "wear" in n] == ["wear_eur_per_dc_kwh"]
    with pytest.raises(dataclasses.FrozenInstanceError):
        spec().capacity_kwh = 1.0  # type: ignore[misc]


def test_defaults_are_valid():
    assert (
        BatterySpec(
            capacity_kwh=10.0,
        ).usable_kwh
        > 0
    )
