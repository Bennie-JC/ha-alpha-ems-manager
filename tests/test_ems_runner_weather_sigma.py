"""The learned sigma table reaches the band builders from the learned state."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.forecast.weather_sigma import (
    sigma_table_from_learned,
)
from custom_components.alpha_ems_manager.weather_select import learned_sigma_table

ERROR_TABLE = {
    "0": {"n": 100, "bias_k": 0.2, "sigma_k": 1.4},
    "6": {"n": 100, "bias_k": 0.1, "sigma_k": 2.0},
}


def test_runner_passes_learned_sigma_table():
    learned = LearnedState(weather={"error_table": ERROR_TABLE})
    coord = SimpleNamespace(ems_learned=learned)
    table = learned_sigma_table(coord)
    assert table is not None
    assert table == sigma_table_from_learned(ERROR_TABLE)


def test_runner_passes_none_without_learned_state():
    assert learned_sigma_table(SimpleNamespace()) is None
    assert learned_sigma_table(SimpleNamespace(ems_learned=None)) is None
    assert learned_sigma_table(SimpleNamespace(ems_learned=LearnedState())) is None
    empty = SimpleNamespace(ems_learned=LearnedState(weather={"obs": {}}))
    assert learned_sigma_table(empty) is None
