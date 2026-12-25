"""The projection floor follows the plan's write floor (#2241).

The minimum-SoC forecast compares the plan trajectory with the floor the plan
really holds: ``plan.reserve.write_floor_percent``. Three different values are
set apart (policy floor, live decision, write floor) so a wrong source fails.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.coordinator import (
    AlphaEmsCoordinator,
    _plan_floor_energy_kwh,
)
from custom_components.alpha_ems_manager.ems.reserve_model.rounding import (
    rounded_cutoff_percent,
)
from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView

HEAD = datetime(2027, 1, 5, 23, 30, tzinfo=UTC)
CAPACITY = 10.0


def _limits(max_soc: float = 100.0) -> SimpleNamespace:
    return SimpleNamespace(
        max_soc_percent=max_soc,
        energy_for_soc=lambda pct: pct / 100.0 * CAPACITY,
        soc_for_energy=lambda energy: energy / CAPACITY * 100.0,
    )


def _rounded(write_floor):
    return None if write_floor is None else rounded_cutoff_percent(write_floor)


def _view(energies: tuple[float, ...], soc0: float) -> LpPlanView:
    return LpPlanView(
        anchor=HEAD,
        step_h=0.25,
        plan=SimpleNamespace(steps=tuple(SimpleNamespace(soc_kwh=e) for e in energies)),
        import_price=(),
        export_price=(),
        load_kwh=(),
        pv_kwh=(),
        soc0_kwh=soc0,
    )


def _coordinator(view, *, hard_kwh=1.0, write_floor=None, targets=(), reserve=True):
    reserve_obj = (
        SimpleNamespace(
            write_floor_percent=write_floor,
            rounded_write_floor_percent=_rounded(write_floor),
            effective_min_soc_percent=17.0,
            configured_min_soc_percent=10.0,
        )
        if reserve
        else None
    )
    plan = SimpleNamespace(
        state=SimpleNamespace(limits=_limits(), floor_energy_kwh=hard_kwh),
        reserve=reserve_obj,
    )
    fake = SimpleNamespace(
        battery_plan=plan,
        execution_targets=targets,
        lp_plan_view=lambda: view,
        # A live reserve decision that differs from every other source.
        reserve_decision=SimpleNamespace(write_floor_percent=45.0),
    )
    return fake


def _project(fake):
    return AlphaEmsCoordinator.plan_projection(fake, HEAD)


def test_helper_converts_unrounded() -> None:
    plan = SimpleNamespace(reserve=SimpleNamespace(write_floor_percent=33.4))
    assert _plan_floor_energy_kwh(plan, _limits()) == pytest.approx(3.34)


def test_helper_none_without_reserve() -> None:
    assert _plan_floor_energy_kwh(SimpleNamespace(reserve=None), _limits()) is None
    assert _plan_floor_energy_kwh(SimpleNamespace(), _limits()) is None


@pytest.mark.parametrize(
    ("state", "write_floor", "expected_floor_kwh"),
    [
        # Reserve off: write floor equals the protection floor (hard minimum).
        ("off", 10.0, 1.0),
        ("on_not_raised", 30.0, 3.0),
        ("on_raised", 45.0, 4.5),
    ],
)
def test_floor_follows_write_floor(state, write_floor, expected_floor_kwh) -> None:
    # The plan rests exactly on the write floor from the second step on.
    view = _view((5.0, expected_floor_kwh, expected_floor_kwh), soc0=6.0)
    projection = _project(_coordinator(view, write_floor=write_floor))
    # Step 1 (index 1) first reaches the floor; ends at HEAD + 2 quarters.
    assert projection["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"


def test_reserve_off_floor_is_the_hard_minimum() -> None:
    # AC-1: write floor == hard minimum, so the result matches the old floor.
    view = _view((5.0, 1.0), soc0=6.0)
    with_reserve = _project(_coordinator(view, hard_kwh=1.0, write_floor=10.0))
    without = _project(_coordinator(view, hard_kwh=1.0, reserve=False))
    assert with_reserve == without
    assert with_reserve["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"


def test_not_reached_before_the_fix_now_reached() -> None:
    # Resting at 3.0 kWh, above the hard minimum 1.0: used to be "not reached".
    view = _view((4.0, 3.0, 3.0), soc0=5.0)
    assert (
        _project(_coordinator(view, write_floor=30.0))["reserve_floor_reached_at"]
        is not None
    )
    assert (
        _project(_coordinator(view, reserve=False))["reserve_floor_reached_at"] is None
    )


def test_outage_write_floor_is_the_protection_floor() -> None:
    # AC-4: during a confirmed outage the write floor drops to the protection
    # floor, and the projection follows it down.
    view = _view((4.0, 3.0, 2.0, 1.5), soc0=5.0)
    outage = _project(_coordinator(view, write_floor=15.0))
    assert outage["reserve_floor_reached_at"] == "2027-01-06T00:30:00+00:00"
    # With the emergency reserve held (30 %) the same plan reaches it earlier.
    held = _project(_coordinator(view, write_floor=30.0))
    assert held["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"


def test_missing_reserve_uses_hard_floor_never_zero() -> None:
    view = _view((4.0, 2.0, 1.0), soc0=5.0)
    projection = _project(_coordinator(view, hard_kwh=2.0, reserve=False))
    assert projection["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"


# --- #2505: one resolved floor, three reserve states, real LP output ---------


def _plan_with(view, *, policy_pct, write_pct, hard_kwh=1.5):
    """Fake coordinator whose policy floor, hard floor and write floor all differ."""
    reserve = SimpleNamespace(
        write_floor_percent=write_pct,
        rounded_write_floor_percent=_rounded(write_pct),
        effective_min_soc_percent=policy_pct,
        configured_min_soc_percent=policy_pct,
    )
    plan = SimpleNamespace(
        state=SimpleNamespace(limits=_limits(), floor_energy_kwh=hard_kwh),
        reserve=reserve,
    )
    return SimpleNamespace(
        battery_plan=plan,
        execution_targets=(),
        lp_plan_view=lambda: view,
    )


@pytest.mark.parametrize(
    ("state", "policy_pct", "write_pct"),
    [
        ("off", 20.0, 20.0),  # manual floor applies
        ("on_not_raised", 20.0, 30.0),  # base reserve level
        ("on_raised", 20.0, 40.0),  # raised: higher floor wins
    ],
)
def test_projection_floor_is_the_write_floor_in_every_reserve_state(
    state, policy_pct, write_pct, monkeypatch
) -> None:
    import custom_components.alpha_ems_manager.coordinator as module

    seen = {}
    real = module.lp_plan_projection

    def spy(view, targets, limits, floor_energy_kwh, moment, **kw):
        seen["floor"] = floor_energy_kwh
        return real(view, targets, limits, floor_energy_kwh, moment, **kw)

    monkeypatch.setattr(module, "lp_plan_projection", spy)
    # Plan rests on the rounded cutoff the LP plans against from step 1 on.
    rest = rounded_cutoff_percent(write_pct) / 100.0 * CAPACITY
    view = _view((6.0, rest, rest), soc0=7.0)
    projection = _project(_plan_with(view, policy_pct=policy_pct, write_pct=write_pct))
    # The floor is the write floor's rounded cutoff, never the policy floor.
    assert seen["floor"] == pytest.approx(rest)
    assert projection["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"


def test_a_competing_target_floor_no_longer_raises_the_floor(monkeypatch) -> None:
    import custom_components.alpha_ems_manager.coordinator as module

    monkeypatch.setattr(
        module,
        "actionable_target",
        lambda targets, moment: SimpleNamespace(reserve_floor_kwh=4.0),
    )
    view = _view((5.0, 3.0, 3.0), soc0=6.0)
    projection = _project(_plan_with(view, policy_pct=15.0, write_pct=30.0))
    assert projection["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"


@pytest.mark.parametrize("write_pct", [30.0, 40.0])
def test_real_lp_series_touches_the_floor_where_the_projection_says(write_pct) -> None:
    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )
    from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
    from custom_components.alpha_ems_manager.ems.optimizer import (
        Problem,
        solve_plan,
    )
    from custom_components.alpha_ems_manager.ems_plan_view import (
        build_plan_view,
        lp_series_rows,
    )

    problem = Problem(
        steps=6,
        step_h=1.0,
        import_price=[0.9] * 6,
        export_price=[0.0] * 6,
        load_kwh=[1.0] * 6,
        pv_kwh=[0.0] * 6,
        battery=BatterySpec(
            capacity_kwh=CAPACITY,
            min_soc_frac=rounded_cutoff_percent(write_pct) / 100.0,
            max_soc_frac=1.0,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        ),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=6.0,
        max_export_kw=8.0,
    )
    view = build_plan_view(solve_plan(problem), problem, HEAD)
    rows = lp_series_rows(view, _limits())
    floor_kwh = rounded_cutoff_percent(write_pct) / 100.0 * CAPACITY
    first = next(i for i, r in enumerate(rows) if r["soc_kwh"] <= floor_kwh + 1e-3)
    projection = _project(_plan_with(view, policy_pct=15.0, write_pct=write_pct))
    expected = datetime.fromisoformat(rows[first]["start"]).timestamp() + 3600
    got = datetime.fromisoformat(projection["reserve_floor_reached_at"]).timestamp()
    assert got == expected


# --- #3766: the projection floor is the LP's rounded cutoff ------------------


def _spy_floor(monkeypatch) -> dict:
    import custom_components.alpha_ems_manager.coordinator as module

    seen: dict = {}
    real = module.lp_plan_projection

    def spy(view, targets, limits, floor_energy_kwh, moment, **kw):
        seen["floor"] = floor_energy_kwh
        return real(view, targets, limits, floor_energy_kwh, moment, **kw)

    monkeypatch.setattr(module, "lp_plan_projection", spy)
    return seen


@pytest.mark.parametrize(
    ("state", "policy_pct", "write_pct"),
    [
        ("off", 20.0, 25.0),
        ("on_not_raised", 20.0, 33.0),
        ("on_raised", 20.0, 40.0),
    ],
)
def test_projection_reached_when_lp_floor_is_rounded_cutoff(
    state, policy_pct, write_pct, monkeypatch
) -> None:
    seen = _spy_floor(monkeypatch)
    # The plan bottoms out at ceil(floor) + 1 percent, above floor + tolerance.
    rest = (int(-(-write_pct // 1)) + 1) / 100.0 * CAPACITY
    view = _view((6.0, rest, rest), soc0=7.0)
    projection = _project(_plan_with(view, policy_pct=policy_pct, write_pct=write_pct))
    assert seen["floor"] == pytest.approx(rest)
    assert projection["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"


def test_projection_floor_capped_at_max_soc(monkeypatch) -> None:
    seen = _spy_floor(monkeypatch)
    fake = _plan_with(_view((6.0, 5.0, 5.0), soc0=7.0), policy_pct=20.0, write_pct=49.5)
    fake.battery_plan.state.limits = _limits(max_soc=50.0)
    _project(fake)
    # Rounded cutoff would be 51 %; capped at the 50 % maximum SoC.
    assert seen["floor"] == pytest.approx(5.0)


def test_projection_floor_unrounded_at_or_below_hard_minimum(monkeypatch) -> None:
    seen = _spy_floor(monkeypatch)
    view = _view((6.0, 2.5, 2.5), soc0=7.0)
    # Write floor 25 % equals the hard minimum 2.5 kWh: no rounding.
    _project(_plan_with(view, policy_pct=20.0, write_pct=25.0, hard_kwh=2.5))
    assert seen["floor"] == pytest.approx(2.5)
    # Write floor below the hard minimum: unrounded too.
    _project(_plan_with(view, policy_pct=20.0, write_pct=22.0, hard_kwh=2.5))
    assert seen["floor"] == pytest.approx(2.2)


# --- #3990: hard minimum equal to the reserve, reserve on --------------------


def _equal_floor_coordinator(view, *, reserve_on, write_pct=25.0):
    hard_kwh = write_pct / 100.0 * CAPACITY
    fake = _plan_with(
        view, policy_pct=write_pct, write_pct=write_pct, hard_kwh=hard_kwh
    )
    fake._reserve_percent_now = lambda: write_pct if reserve_on else None
    return fake


def _real_lp_view(rest_pct: float):
    """Real ``lp_series_rows`` input: an LP that rests on the rounded floor."""
    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )
    from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
    from custom_components.alpha_ems_manager.ems.optimizer import (
        Problem,
        solve_plan,
    )
    from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view

    problem = Problem(
        steps=6,
        step_h=1.0,
        import_price=[0.9] * 6,
        export_price=[0.0] * 6,
        load_kwh=[1.0] * 6,
        pv_kwh=[0.0] * 6,
        battery=BatterySpec(
            capacity_kwh=CAPACITY,
            min_soc_frac=rest_pct / 100.0,
            max_soc_frac=1.0,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        ),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=6.0,
        max_export_kw=8.0,
    )
    return build_plan_view(solve_plan(problem), problem, HEAD)


def test_reserve_on_hard_minimum_equal_reserve_reaches_floor() -> None:
    from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows

    # Hard minimum == reserve == 25 %; the LP rests on the rounded 27 %.
    rounded_pct = rounded_cutoff_percent(25.0)
    view = _real_lp_view(rounded_pct)
    rows = lp_series_rows(view, _limits())
    assert min(r["soc_kwh"] for r in rows) == pytest.approx(
        rounded_pct / 100.0 * CAPACITY, abs=1e-3
    )
    projection = _project(_equal_floor_coordinator(view, reserve_on=True))
    assert projection["reserve_floor_reached_at"] is not None
    assert projection["minutes_until_reserve_floor"] is not None


def test_reserve_off_hard_minimum_equal_floor_stays_unrounded(monkeypatch) -> None:
    seen = _spy_floor(monkeypatch)
    view = _view((6.0, 2.5, 2.5), soc0=7.0)
    _project(_equal_floor_coordinator(view, reserve_on=False))
    assert seen["floor"] == pytest.approx(2.5)


def test_reserve_on_equal_floor_is_capped_at_max_soc(monkeypatch) -> None:
    seen = _spy_floor(monkeypatch)
    view = _view((6.0, 2.5, 2.5), soc0=7.0)
    fake = _equal_floor_coordinator(view, reserve_on=True, write_pct=49.5)
    fake.battery_plan.state.limits = _limits(max_soc=50.0)
    _project(fake)
    assert seen["floor"] == pytest.approx(5.0)
