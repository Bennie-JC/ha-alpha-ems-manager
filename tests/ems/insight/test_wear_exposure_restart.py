"""Wear value and usage ratio after a restart and on idle days (issue #2643, G-4).

Synthetic windows only. Expected values come from the resolver and its own
helpers, never from literal default wear numbers: the options pass the
investment, cycles and residual explicitly.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_INVESTMENT_EUR,
    CONF_BATTERY_RESIDUAL_VALUE_PERCENT,
    CONF_BATTERY_SUBSIDY_EUR,
    CONF_BATTERY_WARRANTY_CYCLES,
)
from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
    TIME_BOUND_MIN_DAYS,
    TIME_BOUND_MIN_STEP_QUARTERS,
    WINDOW_DAYS,
    WearExposureState,
    _new_day,
    usage_ratio,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    WEAR_SOURCE_DERIVED,
    derive_wear_eur_per_dc_kwh,
    marginal_wear_factor,
    resolve_wear_dc,
)
from custom_components.alpha_ems_manager.ems_bridge import usage_ratio_for

CAPACITY_KWH = 10.0
INVESTMENT_EUR, RESIDUAL_PERCENT, WARRANTY_CYCLES = 5000.0, 10.0, 4000.0
OPTIONS = {
    CONF_BATTERY_INVESTMENT_EUR: INVESTMENT_EUR,
    CONF_BATTERY_SUBSIDY_EUR: 0.0,  # explicit: the unset default is 1,250 EUR
    CONF_BATTERY_RESIDUAL_VALUE_PERCENT: RESIDUAL_PERCENT,
    CONF_BATTERY_WARRANTY_CYCLES: WARRANTY_CYCLES,
}
FULL_DAY = 96  # quarters of a day with a measured SoC step on every quarter


def _days(n, *, step_quarters=FULL_DAY, kwh=6.0, start=0):
    return {
        f"2027-01-{1 + start + i:03d}": {
            "step_quarters": step_quarters,
            "throughput_kwh": kwh,
        }
        for i in range(n)
    }


def _stored_days(n, *, kwh=6.0):
    """Full day buckets, as the counter writes them (serialisable)."""
    return {
        key: {**_new_day(), **day, "quarters": FULL_DAY}
        for key, day in _days(n, kwh=kwh).items()
    }


def _plain_average() -> float:
    return derive_wear_eur_per_dc_kwh(
        INVESTMENT_EUR, 0.0, RESIDUAL_PERCENT, WARRANTY_CYCLES, CAPACITY_KWH
    )


def _stub(state: WearExposureState) -> SimpleNamespace:
    """The coordinator attributes ``usage_ratio_for`` reads."""
    return SimpleNamespace(
        wear_exposure=state,
        config=SimpleNamespace(battery_capacity_kwh=CAPACITY_KWH),
        learned_battery=None,
    )


def _resolve(state: WearExposureState):
    ratio = usage_ratio_for(_stub(state), OPTIONS)
    resolution = resolve_wear_dc(OPTIONS, CAPACITY_KWH, "system", 1.0, 1.0, None, ratio)
    return ratio, resolution


def _state(days) -> WearExposureState:
    state = WearExposureState()
    state.days.update(days)
    return state


def _assert_plain_average(ratio, resolution) -> None:
    assert ratio is None
    assert resolution.source == WEAR_SOURCE_DERIVED
    assert resolution.inputs["usage_ratio"] is None
    assert resolution.inputs["marginal_factor"] == 1.0
    assert resolution.eur_per_dc_kwh == pytest.approx(_plain_average())
    assert resolution.inputs["average_eur_per_dc_kwh"] == pytest.approx(
        _plain_average()
    )


@pytest.mark.parametrize("raw", [None, {}, {"days": {}}, "garbage", {"days": 5}])
def test_empty_or_just_restored_window_gives_the_plain_average(raw) -> None:
    """AC-4: nothing measured yet gives the plain average, source derived."""
    state = WearExposureState.from_dict(raw)
    assert state.days == {}
    _assert_plain_average(*_resolve(state))


@pytest.mark.parametrize(
    ("days", "label"),
    [
        (_days(60, step_quarters=0), "no_step_quarters"),
        (_days(60, step_quarters=TIME_BOUND_MIN_STEP_QUARTERS - 1), "just_below"),
        (_days(60, step_quarters=10, kwh=0.0), "idle_and_sparse"),
    ],
    ids=lambda v: v if isinstance(v, str) else "",
)
def test_days_below_the_72_quarter_filter_give_no_ratio_and_the_plain_average(
    days, label
) -> None:
    """AC-5: uncounted days leave the ratio None, no error."""
    state = _state(days)
    assert len(state.days) >= TIME_BOUND_MIN_DAYS  # enough days, none counted
    _assert_plain_average(*_resolve(state))


def test_the_72_quarter_filter_boundary_is_inclusive() -> None:
    """AC-5: 72 quarters count, 71 do not (30 days is the minimum)."""
    at = _days(TIME_BOUND_MIN_DAYS, step_quarters=TIME_BOUND_MIN_STEP_QUARTERS)
    below = _days(TIME_BOUND_MIN_DAYS, step_quarters=TIME_BOUND_MIN_STEP_QUARTERS - 1)
    assert _resolve(_state(at))[0] is not None
    assert _resolve(_state(below))[0] is None
    # One uncounted day among 29 counted ones leaves the count below the minimum.
    short = {**_days(TIME_BOUND_MIN_DAYS - 1), **_days(1, step_quarters=0, start=50)}
    assert _resolve(_state(short))[0] is None


def test_idle_days_above_the_filter_keep_the_ratio_defined() -> None:
    """AC-5: a measured idle day (no throughput) counts and gives ratio 0.0."""
    state = _state(_days(TIME_BOUND_MIN_DAYS + 10, kwh=0.0))
    ratio, resolution = _resolve(state)
    assert ratio == 0.0  # defined, not None
    assert resolution.source == WEAR_SOURCE_DERIVED
    assert resolution.inputs["usage_ratio"] == 0.0
    assert resolution.inputs["marginal_factor"] == marginal_wear_factor(0.0)
    assert resolution.eur_per_dc_kwh == pytest.approx(
        _plain_average() * marginal_wear_factor(0.0)
    )


def test_idle_days_mixed_with_uncounted_days_follow_the_counting_rule() -> None:
    """AC-5: only the days above the filter are averaged; sparse days add nothing."""
    counted = _days(TIME_BOUND_MIN_DAYS, kwh=6.0)
    sparse = _days(
        20, step_quarters=TIME_BOUND_MIN_STEP_QUARTERS - 1, kwh=60.0, start=40
    )
    with_sparse = _state({**counted, **sparse})
    without = _state(counted)
    assert usage_ratio(with_sparse.days, CAPACITY_KWH, WARRANTY_CYCLES) == (
        pytest.approx(usage_ratio(without.days, CAPACITY_KWH, WARRANTY_CYCLES))
    )
    assert _resolve(with_sparse)[0] is not None


def test_a_restored_window_gives_the_same_days_and_the_same_value() -> None:
    """AC-6 (pure part): to_dict, JSON, from_dict keep days and the resolver value."""
    state = _state(_stored_days(WINDOW_DAYS))
    state.last_soc_percent = 55.0
    before = _resolve(state)
    restored = WearExposureState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert restored.days.keys() == state.days.keys()
    assert len(restored.days) == WINDOW_DAYS
    after = _resolve(restored)
    assert after[0] == pytest.approx(before[0])
    assert after[1].eur_per_dc_kwh == pytest.approx(before[1].eur_per_dc_kwh)
    assert after[1].source == before[1].source == WEAR_SOURCE_DERIVED


async def test_the_coordinator_load_path_restores_the_runtime_store_window(
    hass, hass_storage, setup_integration
) -> None:
    """AC-6: written through ``runtime_store``, restored by ``async_prepare``."""
    coord = setup_integration.runtime_data
    state = _state(_stored_days(TIME_BOUND_MIN_DAYS + 10, kwh=4.0))
    state.last_soc_percent = 40.0
    before = _resolve(state)
    assert before[0] is not None

    assert coord.runtime_store.set_section("wear_exposure", state.to_dict())
    await coord.runtime_store.async_flush()
    coord.wear_exposure = WearExposureState()  # the restart: memory is gone
    assert coord.wear_exposure.days == {}

    await coord.async_prepare()

    assert coord.wear_exposure.days == state.days
    assert coord.wear_exposure.last_soc_percent == state.last_soc_percent
    after = _resolve(coord.wear_exposure)
    assert after[0] == pytest.approx(before[0])
    assert after[1].eur_per_dc_kwh == pytest.approx(before[1].eur_per_dc_kwh)
    assert after[1].source == before[1].source


async def test_the_coordinator_load_path_without_a_section_gives_the_plain_average(
    hass, hass_storage, setup_integration
) -> None:
    """AC-4 through the coordinator: no stored section, no error."""
    coord = setup_integration.runtime_data
    assert coord.runtime_store.get("wear_exposure") is None
    coord.wear_exposure = _state(_days(3))
    await coord.async_prepare()
    assert coord.wear_exposure.days == {}
    _assert_plain_average(*_resolve(coord.wear_exposure))


async def test_wear_exposure_and_capacity_trend_survive_upgrade_with_old_option_keys(
    hass, hass_storage, setup_integration
) -> None:
    """An old-format store (legacy option only) loads unchanged; nothing migrates."""
    coord = setup_integration.runtime_data
    state = _state(_stored_days(TIME_BOUND_MIN_DAYS + 5, kwh=4.0))
    legacy = {**OPTIONS}
    assert "battery_expected_life_cycles" not in legacy
    ratio_before = usage_ratio_for(_stub(state), legacy)
    assert ratio_before is not None
    assert coord.runtime_store.set_section("wear_exposure", state.to_dict())
    await coord.runtime_store.async_flush()
    coord.wear_exposure = WearExposureState()
    await coord.async_prepare()
    assert coord.wear_exposure.days == state.days
    assert usage_ratio_for(_stub(coord.wear_exposure), legacy) == pytest.approx(
        ratio_before
    )
    # The same life through the new key gives the identical ratio.
    renamed = {k: v for k, v in legacy.items() if k != CONF_BATTERY_WARRANTY_CYCLES}
    renamed["battery_expected_life_cycles"] = WARRANTY_CYCLES
    assert usage_ratio_for(_stub(coord.wear_exposure), renamed) == pytest.approx(
        ratio_before
    )
    # No entry migration: the stored options keep their keys.
    assert "battery_expected_life_cycles" not in setup_integration.options


def _full_day() -> dict:
    return {**_new_day(), "throughput_kwh": 6.0, "quarters": FULL_DAY}


def test_lifetime_counter_survives_upgrade_from_section_without_counter() -> None:
    from datetime import date, timedelta

    days = {
        (date(2026, 1, 1) + timedelta(days=i)).isoformat(): _full_day()
        for i in range(80)
    }
    raw = {"days": json.loads(json.dumps(days)), "last_soc_percent": 50.0}
    state = WearExposureState.from_dict(raw)
    assert state.lifetime_throughput_kwh == 0.0
    assert state.lifetime_last_folded_date == "2025-12-31"
    before = state.lifetime()
    assert before["lifetime_days_observed"] == 80
    for i in range(80, 100):
        day = (date(2026, 1, 1) + timedelta(days=i)).isoformat()
        state.days[day] = _full_day()
        state._prune()
    after = state.lifetime()
    assert after["lifetime_days_observed"] == 100
    assert after["lifetime_throughput_kwh"] == pytest.approx(
        before["lifetime_throughput_kwh"] * 100 / 80
    )
