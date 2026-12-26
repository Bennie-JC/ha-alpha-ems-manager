"""Boiler thermal buffer load module (synthetic values)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.assets import BoilerBufferLoad
from custom_components.alpha_ems_manager.ems.assets.load import LoadModule
from custom_components.alpha_ems_manager.ems.forecast.thermal import (
    DEFAULT_COP_HEATING,
    cop_heating,
)

CAP = 200.0 * 4.186 / 3600.0


def make(**kw) -> BoilerBufferLoad:
    base = {
        "steps": 3,
        "step_hours": 0.25,
        "power_max_kw": 2.0,
        "volume_l": 200.0,
        "t_min_c": 45.0,
        "t_max_c": 65.0,
        "start_temp_c": 55.0,
        "loss_per_step": 0.01,
        "t_amb_c": (10.0, 15.0, 20.0),
        "draw_kwh_th": (0.0, 0.0, 0.0),
    }
    base.update(kw)
    return BoilerBufferLoad(**base)


def simulate(load: BoilerBufferLoad, p_el, draw=None):
    """Solve the equality rows forward for given p_el (hand-checked path)."""
    n = load.steps
    x = list(p_el) + [load.start_temp_c] + [0.0] * (2 * n)
    rows = [r for r in load.rows(n, 0) if r.lower == r.upper]
    for r in rows:
        tn, tc, pc = r.columns
        x[tn] = (r.lower - r.coeffs[1] * x[tc] - r.coeffs[2] * x[pc]) / r.coeffs[0]
    return x[n : 2 * n + 1]


def expected(load, p_el, draw):
    temp = [load.start_temp_c]
    for t in range(load.steps):
        c = cop_heating(load.t_amb_c[t], DEFAULT_COP_HEATING)
        temp.append(
            temp[-1]
            - 0.01 * (temp[-1] - load.t_amb_c[t])
            + (c * p_el[t] * 0.25 - draw[t]) / CAP
        )
    return temp


@pytest.mark.parametrize(
    ("p", "draw"),
    [
        ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
        ((2.0, 2.0, 2.0), (0.0, 0.0, 0.0)),
        ((0.0, 1.0, 0.0), (0.0, 0.3, 0.1)),
    ],
)
def test_dynamics_match_hand_computation(p, draw):
    load = make(draw_kwh_th=draw)
    got = simulate(load, p)
    want = expected(load, p, draw)
    assert got == pytest.approx(want, abs=1e-9)
    if p == (0.0, 0.0, 0.0) and not any(draw):
        # 55 - 0.01*(55-10) = 54.55 then 54.55 - 0.01*(54.55-15)
        assert got[1] == pytest.approx(54.55, abs=1e-9)
        assert got[2] == pytest.approx(54.55 - 0.01 * 39.55, abs=1e-9)


def test_protocol_and_lengths():
    load = make()
    assert isinstance(load, LoadModule)
    n = 3
    assert len(load.variables(n)) == len(load.bounds(n)) == len(load.costs(n))
    assert load.variables(n)[0].endswith("_0")
    a = load.contribution_kwh([1.0, 2.0, 0.0] + [0.0] * 8)
    b = load.contribution_kwh([2.0, 4.0, 0.0] + [0.0] * 8)
    assert [2 * v for v in a] == pytest.approx(b)
    assert a == pytest.approx([0.25, 0.5, 0.0])


def test_legionella_bound_and_no_slack():
    load = make(legionella_by_step=3, start_temp_c=60.0)
    n = 3
    assert load.bounds(n)[n + 3][0] == 60.0
    slack_col = 2 * n + 1 + 3
    assert load.bounds(n)[slack_col] == (0.0, 0.0)
    for r in load.rows(n, 0):
        assert slack_col not in r.columns
    assert load.costs(n)[slack_col] > 0  # priced, but fixed at zero


def test_rows_shift_by_offset():
    load = make()
    a = load.rows(3, 0)
    b = load.rows(3, 100)
    for ra, rb in zip(a, b, strict=True):
        assert tuple(c + 100 for c in ra.columns) == rb.columns
        assert (ra.coeffs, ra.lower, ra.upper) == (rb.coeffs, rb.lower, rb.upper)


@pytest.mark.parametrize(
    "kw",
    [
        {"t_min_c": 70.0},
        {"volume_l": 0.0},
        {"volume_l": float("nan")},
        {"power_max_kw": 0.0},
        {"t_amb_c": (1.0, 2.0)},
        {"draw_kwh_th": (0.0,)},
        {"legionella_min_c": 70.0},
        {"legionella_by_step": 0},
        {"legionella_by_step": 4},
        {"start_temp_c": float("inf")},
        {"legionella_by_step": 1, "start_temp_c": 30.0},
    ],
)
def test_validation(kw):
    with pytest.raises(ValueError, match=r"\w"):
        make(**kw)


def test_module_is_pure():
    import custom_components.alpha_ems_manager.ems.assets.boiler_buffer as m

    tree = ast.parse(Path(m.__file__).read_text())
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods.add(node.module or "")
    assert not any(x.startswith(("homeassistant", "highspy")) for x in mods)


def test_above_band_columns_priced_and_omitted_up_to_legionella() -> None:
    load = BoilerBufferLoad(
        steps=8,
        step_hours=0.25,
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=45.0,
        t_max_c=65.0,
        start_temp_c=50.0,
        loss_per_step=0.0,
        t_amb_c=(15.0,) * 8,
        draw_kwh_th=(0.0,) * 8,
        legionella_by_step=3,
    )
    n = 8
    assert len(load.variables(n)) == len(load.bounds(n)) == len(load.costs(n))
    w = load.price_costs(n, [0.2] * n)
    assert len(w) == len(load.variables(n))
    above = w[3 * n + 2 :]
    assert above[:3] == [0.0, 0.0, 0.0]
    assert all(x > 0 for x in above[3:])
    assert [b[1] for b in load.bounds(n)[3 * n + 2 :]][:3] == [0.0] * 3


# --- element steps (issue 3866) ---


def test_element_step_uses_efficiency_one_others_keep_cop():
    load = make(element_steps={1})
    rows = [r for r in load.rows(3, 0) if r.lower == r.upper]
    dt = 0.25
    assert -rows[1].coeffs[2] == pytest.approx(1.0 * dt / CAP)
    for t in (0, 2):
        cop = cop_heating(load.t_amb_c[t], DEFAULT_COP_HEATING)
        assert -rows[t].coeffs[2] == pytest.approx(cop * dt / CAP)


def test_non_element_steps_are_unchanged_with_and_without_learned_rate():
    plain, with_el = make(), make(element_steps={1})
    assert plain.rows(3, 0)[0].coeffs == with_el.rows(3, 0)[0].coeffs
    learned = make(heat_kwh_el_per_k=0.05, element_steps={1})
    base = make(heat_kwh_el_per_k=0.05)
    rl = [r for r in learned.rows(3, 0) if r.lower == r.upper]
    rb = [r for r in base.rows(3, 0) if r.lower == r.upper]
    assert -rb[0].coeffs[2] == pytest.approx(0.25 / 0.05)
    for t in (0, 2):
        assert rl[t].coeffs == rb[t].coeffs
    # The element step ignores the learned rate.
    assert -rl[1].coeffs[2] == pytest.approx(0.25 / CAP)
    assert rl[1].coeffs != rb[1].coeffs


def test_next_temp_element_step_uses_efficiency_one():
    load = make(element_steps={0}, loss_per_step=0.0)
    assert load._next_temp(0, 50.0, 2.0) == pytest.approx(50.0 + 2.0 * 0.25 / CAP)
    cop = cop_heating(15.0, DEFAULT_COP_HEATING)
    assert load._next_temp(1, 50.0, 2.0) == pytest.approx(50.0 + cop * 2.0 * 0.25 / CAP)


def test_step_temperature_is_the_load_formula_for_element_and_pump_steps() -> None:
    """#4203: the shared helper equals ``BoilerBufferLoad._next_temp``."""
    from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
        step_temperature,
    )

    load = BoilerBufferLoad(
        steps=4,
        step_hours=0.25,
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=45.0,
        t_max_c=65.0,
        start_temp_c=50.0,
        loss_per_step=0.003,
        t_amb_c=(15.0,) * 4,
        draw_kwh_th=(0.0, 0.2, 0.0, 0.0),
        element_steps=frozenset({0, 1}),
        heat_kwh_el_per_k=0.05,
    )
    for k in range(4):
        assert step_temperature(load, k, 52.0, 1.5) == load._next_temp(k, 52.0, 1.5)
    # Element step: efficiency 1.0; later steps use the learned rate.
    cap = 200.0 * 4.186 / 3600.0
    assert step_temperature(load, 0, 50.0, 2.0) == pytest.approx(
        50.0 - 0.003 * 35.0 + 0.5 / cap
    )
    assert step_temperature(load, 2, 50.0, 2.0) == pytest.approx(
        50.0 - 0.003 * 35.0 + 0.5 / 0.05
    )
