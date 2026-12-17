"""Wear model: base value, bounded monotone stress factor, provenance."""

import itertools
import math

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    FALLBACK_WEAR_EUR_PER_DC_KWH,
)
from custom_components.alpha_ems_manager.ems.optimizer import wear_model as wm
from custom_components.alpha_ems_manager.ems.optimizer.params import (
    PARAM_WEAR,
    provenance_report,
)

BASE_VALUE = FALLBACK_WEAR_EUR_PER_DC_KWH
KW = {"base": BASE_VALUE, "base_source": "fallback"}

BASE = {
    "c_rate": 0.2,
    "high_soc_fraction": 0.0,
    "low_soc_fraction": 0.0,
    "temperature_stress_c": 0.0,
}
GRID = {
    "c_rate": [0.0, 0.5, 0.75, 1.0, 3.0],
    "high_soc_fraction": [0.0, 0.3, 1.0],
    "low_soc_fraction": [0.0, 0.3, 1.0],
    "temperature_stress_c": [0.0, 10.0, 20.0, 60.0],
}


def test_no_evidence_keeps_the_resolved_base_and_its_source() -> None:
    for options in (None, {}):
        got = wm.wear_model(options, **KW)
        assert got["value"] == BASE_VALUE
        assert got["source"] == "fallback"
    derived = wm.wear_model({}, base=0.0965, base_source="derived")
    assert derived["value"] == 0.0965
    assert derived["source"] == "derived"


def test_unknown_inputs_are_not_computed_with_a_reason_never_zero() -> None:
    for exposure in (None, {}, {**BASE, "c_rate": None}, {**BASE, "c_rate": math.nan}):
        got = wm.wear_model({}, exposure, **KW)
        factor = got["stress_factor"]
        assert factor["label"] == "not computed"
        assert factor["reason"]
        assert got["value"] > 0
        assert got["source"] == "fallback"
    partial = {k: v for k, v in BASE.items() if k != "low_soc_fraction"}
    assert wm.stress_factor(partial) is None


def test_factor_is_bounded_and_monotone_in_each_input() -> None:
    for name, values in GRID.items():
        previous = 0.0
        for v in values:
            f = wm.stress_factor({**BASE, name: v})
            assert f is not None and 1.0 <= f <= 2.0
            assert f >= previous
            previous = f
    # Joint extremes stay within bounds.
    for combo in itertools.product(*GRID.values()):
        f = wm.stress_factor(dict(zip(GRID, combo, strict=True)))
        assert 1.0 <= f <= 2.0


def test_cap_applies_when_the_product_would_exceed_it(monkeypatch) -> None:
    monkeypatch.setitem(wm.EXPOSURE_BANDS, "c_rate", (0.0, 1.0, 5.0))
    assert wm.stress_factor({**BASE, "c_rate": 9.0}) == 2.0


def test_model_source_and_value_with_known_exposure() -> None:
    got = wm.wear_model({}, {**BASE, "c_rate": 3.0}, **KW)
    assert got["source"] == "model"
    assert got["stress_factor"] > 1.0
    base = BASE_VALUE
    assert got["value"] == pytest.approx(base * got["stress_factor"])
    assert got["bounds"] == {"min": base, "max": base * 2}


def test_a_stored_value_never_reports_override() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
        resolve_wear_dc,
    )

    exposure = {**BASE, "c_rate": 3.0}
    for stored, source in ((0.5, "floor"), (0.0, "fallback"), (0.01, "fallback")):
        options = {CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: stored}
        res = resolve_wear_dc(options, None, "option", 1.0, 1.0)
        assert res.source == source
        got = wm.wear_model(
            options, None, base=res.eur_per_dc_kwh, base_source=res.source
        )
        assert got["source"] == source
        assert got["value"] == res.eur_per_dc_kwh
        # The stress model applies to a stored value again.
        stressed = wm.wear_model(
            options, exposure, base=res.eur_per_dc_kwh, base_source=res.source
        )
        assert stressed["source"] == wm.SOURCE_MODEL
        assert stressed["value"] > res.eur_per_dc_kwh
        assert stressed["stress_factor"] > 1.0


def test_diagnostics_block_carries_bounds_and_factor() -> None:
    wear = provenance_report(None)[PARAM_WEAR]
    assert wear["source"] == "fallback"
    assert wear["value"] == BASE_VALUE / 2
    assert wear["bounds"]["max"] == 2 * wear["bounds"]["min"]
    assert wear["stress_factor"]["label"] == "not computed"


def test_module_has_no_regret_input() -> None:
    import inspect

    source = inspect.getsource(wm).lower()
    code = source.split('"""', 2)[2]
    assert "import" in code
    assert "regret" not in code.replace("never tuned on regret", "")
    assert "regret" not in inspect.signature(wm.wear_model).parameters
