"""The discharge floor written to the inverter is max(protection, reserve)."""

from __future__ import annotations

import random
from datetime import date
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.alphaess_device import device_cutoff_percent
from custom_components.alpha_ems_manager.battery import static_reserve
from custom_components.alpha_ems_manager.const import CONF_EMERGENCY_RESERVE_ENABLED
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    effective_discharge_floor_percent,
    physical_floor_percent,
)
from custom_components.alpha_ems_manager.plan import build_plan
from custom_components.alpha_ems_manager.policy import HoldPolicy


def _plan(protection: float, floor: float | None):
    return build_plan(
        soc_percent=80.0,
        capacity_kwh=10.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        round_trip_efficiency_percent=90.0,
        configured_min_soc_percent=protection,
        today_forecast=None,
        tomorrow_forecast=None,
        elapsed_intervals=0,
        today=date(2026, 1, 1),
        policy=HoldPolicy(),
        discharge_floor_percent=floor,
    )


def test_reserve_above_protection_wins() -> None:
    plan = _plan(20.0, effective_discharge_floor_percent(20.0, 40.0))
    assert plan.reserve.write_floor_percent == 40.0
    assert device_cutoff_percent(plan.reserve.write_floor_percent) >= 40
    # The old key is unchanged.
    assert plan.reserve.configured_min_soc_percent == 20.0


def test_no_reserve_keeps_the_protection_floor() -> None:
    assert effective_discharge_floor_percent(20.0, None) == 20.0
    plan = _plan(20.0, None)
    assert plan.reserve.write_floor_percent == 20.0
    assert plan.reserve.discharge_floor_percent is None
    assert static_reserve(20.0).write_floor_percent == 20.0


def test_reserve_below_protection_keeps_protection() -> None:
    plan = _plan(30.0, effective_discharge_floor_percent(30.0, 10.0))
    assert plan.reserve.write_floor_percent == 30.0


def test_property_floor_and_cutoff_never_below_reserve_or_protection() -> None:
    rng = random.Random(1413)
    for _ in range(300):
        protection = rng.uniform(0.0, 60.0)
        reserve = rng.choice([None, rng.uniform(0.0, 100.0)])
        plan = _plan(protection, effective_discharge_floor_percent(protection, reserve))
        floor = plan.reserve.write_floor_percent
        cutoff = device_cutoff_percent(floor)
        assert floor >= static_reserve(protection).configured_min_soc_percent
        assert cutoff >= floor - 1e-9
        if reserve is not None:
            assert floor >= min(reserve, 100.0) - 1e-9
            assert cutoff >= min(reserve, 100.0) - 1


def _coordinator(decision):
    c = object.__new__(AlphaEmsCoordinator)
    c.emergency_reserve = decision
    return c


def test_coordinator_reads_the_reserve_only_when_enabled() -> None:
    now = AlphaEmsCoordinator._reserve_percent_now
    on = SimpleNamespace(enabled=True, current_reserve_frac=0.4)
    off = SimpleNamespace(enabled=False, current_reserve_frac=0.4)
    assert now(_coordinator(on)) == 40.0
    assert now(_coordinator(off)) is None
    assert now(_coordinator(None)) is None


@pytest.mark.parametrize(
    ("state", "options", "level", "expected_lp", "expected_in_force"),
    [
        ("off", {}, None, 20.0, 20.0),
        # ON, not raised: the manual minimum is ignored (protection floor);
        # the higher level floor is the floor in force.
        ("on_not_raised", {CONF_EMERGENCY_RESERVE_ENABLED: True}, 30.0, 10.0, 30.0),
        # ON, raised: the higher level floor wins.
        ("on_raised", {CONF_EMERGENCY_RESERVE_ENABLED: True}, 80.0, 10.0, 80.0),
    ],
)
def test_one_floor_rule_over_the_three_reserve_states(
    state, options, level, expected_lp, expected_in_force
) -> None:
    lp_floor = physical_floor_percent(20.0, options)
    assert lp_floor == expected_lp
    assert effective_discharge_floor_percent(lp_floor, level) == expected_in_force
    # A confirmed outage releases to the protection floor only.
    released = effective_discharge_floor_percent(lp_floor, level, outage_confirmed=True)
    assert released == lp_floor


@pytest.mark.parametrize(
    ("state", "floor"),
    [("off", None), ("on_not_raised", 4.0), ("on_raised", 33.4)],
)
def test_usable_energy_is_zero_at_and_below_the_rounded_floor(state, floor) -> None:
    """The device stops at ceil(floor)+1, so nothing below that is usable."""
    base = _plan(20.0, floor)
    assert base.reserve.rounded_write_floor_percent == device_cutoff_percent(
        base.reserve.write_floor_percent
    )
    assert base.reserve.rounded_write_floor_percent > base.reserve.write_floor_percent
    # The hard (configured) floor of 20 % still bounds the figure from below.
    rounded = max(base.reserve.rounded_write_floor_percent, 20)
    for soc, expect_usable in (
        (rounded - 1.0, False),
        (rounded, False),
        (rounded + 1.0, True),
    ):
        plan = build_plan(
            soc_percent=soc,
            capacity_kwh=10.0,
            max_charge_kw=5.0,
            max_discharge_kw=5.0,
            round_trip_efficiency_percent=90.0,
            configured_min_soc_percent=20.0,
            today_forecast=None,
            tomorrow_forecast=None,
            elapsed_intervals=0,
            today=date(2026, 1, 1),
            policy=HoldPolicy(),
            discharge_floor_percent=floor,
        )
        assert (plan.usable_energy_kwh > 0.0) is expect_usable


def test_cutoff_cases_are_unchanged() -> None:
    assert device_cutoff_percent(20.0) == 21
    assert device_cutoff_percent(20.4) == 22
