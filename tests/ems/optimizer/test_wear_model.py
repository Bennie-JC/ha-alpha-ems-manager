"""Wear model: base value, bounded monotone stress factor, provenance."""

import itertools
import math

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
)
from custom_components.alpha_ems_manager.ems.optimizer import wear_model as wm
from custom_components.alpha_ems_manager.ems.optimizer.params import (
    PARAM_WEAR,
    provenance_report,
    resolve_parameter,
)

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


def test_no_evidence_equals_default_and_stays_unconfirmed() -> None:
    for options in (None, {}):
        got = wm.wear_model(options)
        assert got["value"] == DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH
        assert got["source"] == "default_unconfirmed"
        assert got["value"] == resolve_parameter(options, PARAM_WEAR).value


def test_unknown_inputs_are_not_computed_with_a_reason_never_zero() -> None:
    for exposure in (None, {}, {**BASE, "c_rate": None}, {**BASE, "c_rate": math.nan}):
        got = wm.wear_model({}, exposure)
        factor = got["stress_factor"]
        assert factor["label"] == "not computed"
        assert factor["reason"]
        assert got["value"] > 0
        assert got["source"] == "default_unconfirmed"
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
    got = wm.wear_model({}, {**BASE, "c_rate": 3.0})
    assert got["source"] == "model"
    assert got["stress_factor"] > 1.0
    base = DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH
    assert got["value"] == pytest.approx(base * got["stress_factor"])
    assert got["bounds"] == {"min": base, "max": base * 2}


def test_override_wins_and_reports_override() -> None:
    options = {CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0123}
    got = wm.wear_model(options, {**BASE, "c_rate": 3.0})
    assert got["value"] == 0.0123
    assert got["source"] == "override"
    assert wm.wear_model({CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0})["value"] == 0


def test_diagnostics_block_carries_bounds_and_factor() -> None:
    wear = provenance_report(None)[PARAM_WEAR]
    assert wear["source"] == "default_unconfirmed"
    assert wear["bounds"]["max"] == 2 * wear["bounds"]["min"]
    assert wear["stress_factor"]["label"] == "not computed"


def test_module_has_no_regret_input() -> None:
    import inspect

    source = inspect.getsource(wm).lower()
    code = source.split('"""', 2)[2]
    assert "import" in code
    assert "regret" not in code.replace("never tuned on regret", "")
    assert "regret" not in inspect.signature(wm.wear_model).parameters
