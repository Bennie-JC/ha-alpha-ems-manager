"""LoadSpec validation and the LoadModule protocol."""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager.ems.assets import (
    LoadModule,
    LoadRow,
    LoadSpec,
)


def spec(**kw):
    base = {"name": "boiler", "steps": 4, "power_min_kw": 0.0, "power_max_kw": 5.0}
    base.update(kw)
    return LoadSpec(**base)


def test_valid_spec_and_bounds():
    s = spec(allowed=[True, False, True, True])
    assert s.allowed == (True, False, True, True)
    assert s.power_bounds_kw() == [(0.0, 5.0), (0.0, 0.0), (0.0, 5.0), (0.0, 5.0)]


@pytest.mark.parametrize(
    ("kw", "field"),
    [
        ({"power_min_kw": 6.0}, "power_min_kw"),
        ({"power_min_kw": -1.0}, "power_min_kw"),
        ({"power_max_kw": -1.0, "power_min_kw": -2.0}, "power_min_kw"),
        ({"power_max_kw": math.nan}, "power_max_kw"),
        ({"power_min_kw": math.nan}, "power_min_kw"),
        ({"power_max_kw": math.inf}, "power_max_kw"),
        ({"allowed": (True,)}, "allowed"),
        ({"allowed": (1, 0, 1, 1)}, "allowed"),
        ({"steps": 0}, "steps"),
        ({"name": ""}, "name"),
        ({"energy_min_kwh": 3.0, "energy_max_kwh": 1.0}, "energy_min_kwh"),
        ({"energy_max_kwh": math.nan}, "energy_max_kwh"),
        ({"step_hours": 0.0}, "step_hours"),
    ],
)
def test_invalid_specs_name_the_field(kw, field):
    with pytest.raises(ValueError, match=field):
        spec(**kw)


def test_feasibility():
    assert spec(energy_min_kwh=2.0, energy_max_kwh=4.0).is_feasible()
    # 4 steps x 5 kW x 0.25 h = 5 kWh at most
    assert not spec(energy_min_kwh=6.0).is_feasible()
    assert not spec(power_min_kw=1.0, energy_max_kwh=0.5).is_feasible()
    assert not spec(allowed=[False] * 4, energy_min_kwh=0.1).is_feasible()


class Dummy:
    def __init__(self, s: LoadSpec) -> None:
        self.spec = s

    def variables(self, n):
        return [f"p{t}" for t in range(n)]

    def bounds(self, n):
        return self.spec.power_bounds_kw()[:n]

    def rows(self, n, offset):
        cols = tuple(range(offset, offset + n))
        return [LoadRow(cols, (self.spec.step_hours,) * n, 0.0, 5.0)]

    def contribution_kwh(self, solution):
        return [p * self.spec.step_hours for p in solution]


def test_dummy_satisfies_protocol():
    d = Dummy(spec())
    assert isinstance(d, LoadModule)
    assert not isinstance(object(), LoadModule)
    assert d.rows(4, 10)[0].columns == (10, 11, 12, 13)
    assert d.contribution_kwh([4.0, 0.0, 0.0, 0.0]) == [1.0, 0.0, 0.0, 0.0]


def test_no_solver_import():
    from pathlib import Path

    import custom_components.alpha_ems_manager.ems.assets.load as mod

    text = Path(mod.__file__).read_text(encoding="utf-8")
    assert "highspy" not in text.replace("no solver imports", "")
