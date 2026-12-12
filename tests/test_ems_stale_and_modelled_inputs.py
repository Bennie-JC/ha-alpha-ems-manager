"""``ems_lp`` does not steer on modelled prices or on stale price/PV inputs."""

from __future__ import annotations

import json
from datetime import UTC, timedelta
from pathlib import Path
from types import SimpleNamespace

from custom_components.alpha_ems_manager import const, ems_runner
from custom_components.alpha_ems_manager.const import (
    EMS_MAX_PRICE_AGE_MINUTES,
    EMS_MAX_PV_FORECAST_AGE_MINUTES,
    NG_FALLBACK_REASON_OPTIONS,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems_bridge import (
    BridgeSnapshot,
    snapshot_from_coordinator,
)
from tests.test_ems_live_steering import CHARGING, LEGACY, NOW, _outcome, _step

FIRST = ems_runner._quarter_floor(NOW.astimezone(UTC))
NEW_REASONS = ("stale_prices", "stale_pv_forecast", "modelled_prices_only")


def _guard(modelled_steps=(), prices_age=None, pv_age=None):
    return ems_runner.InputGuard(
        None if prices_age is None else NOW - timedelta(minutes=prices_age),
        None if pv_age is None else NOW - timedelta(minutes=pv_age),
        frozenset(FIRST + i * timedelta(minutes=15) for i in modelled_steps),
    )


def _select(guard, outcome=CHARGING, steering=STEERING_EMS_LP):
    selector = ems_runner.LiveSelector()
    out = selector.select(steering, outcome, LEGACY, NOW, guard=guard)
    return selector, out


def _charged(target):
    return [
        r["battery_kwh"]
        for r in target["quarter_schedule"]
        if r["not_executable"] is None and r["battery_kwh"] > 0
    ]


def test_modelled_charge_rows_are_not_steered_and_are_counted():
    # CHARGING charges in steps 0, 1 and 3; step 3 is a modelled-price quarter.
    selector, out = _select(_guard(modelled_steps=(3,)))
    assert selector.source == "lp" and len(out) == 1
    assert [round(x, 3) for x in _charged(out[0])] == [0.5, 0.5]
    assert selector.skipped_modelled_quarters == 1
    # The plan itself (the shadow plan) still holds the charge in that quarter.
    assert CHARGING.plan.steps[3].charge_ac_kwh == 0.4


def test_published_quarters_are_steered_as_before():
    selector, out = _select(_guard(modelled_steps=()))
    assert [round(x, 3) for x in _charged(out[0])] == [0.5, 0.5, 0.4]
    assert selector.skipped_modelled_quarters == 0
    selector, out = _select(None)
    assert selector.source == "lp" and len(out[0]["quarter_schedule"]) == 4


def test_only_modelled_charge_rows_means_no_lp_target():
    selector, out = _select(_guard(modelled_steps=(0, 1, 3)))
    assert out == () and selector.source == "alphaess_own"
    assert selector.own_mode_active
    assert selector.reason == "modelled_prices_only"
    assert selector.skipped_modelled_quarters == 3


def test_stale_prices_skip_lp_steering():
    limit = EMS_MAX_PRICE_AGE_MINUTES
    selector, out = _select(_guard(prices_age=limit + 1))
    assert out == () and selector.source == "alphaess_own"
    assert selector.own_mode_active
    assert selector.reason == "stale_prices"
    selector, out = _select(_guard(prices_age=limit - 1))
    assert selector.source == "lp"


def test_stale_pv_forecast_skips_lp_steering():
    limit = EMS_MAX_PV_FORECAST_AGE_MINUTES
    selector, out = _select(_guard(pv_age=limit + 1))
    assert out == () and selector.source == "alphaess_own"
    assert selector.own_mode_active
    assert selector.reason == "stale_pv_forecast"
    selector, out = _select(_guard(pv_age=limit - 1))
    assert selector.source == "lp"


def test_unknown_ages_are_not_refused():
    assert ems_runner.stale_input_reason(_guard(), NOW) is None
    assert ems_runner.stale_input_reason(None, NOW) is None


def test_own_steering_ignores_the_guard():
    guard = _guard(modelled_steps=(0, 1, 3), prices_age=10**6, pv_age=10**6)
    selector, out = _select(guard, steering="alphaess_own")
    assert out == () and selector.reason == "steering_own"
    assert selector.skipped_modelled_quarters == 0


def test_a_modelled_discharge_row_is_not_counted():
    selector, _ = _select(
        _guard(modelled_steps=(1,)),
        _outcome([_step(0, 0.5), _step(1, discharge=0.5)]),
    )
    assert selector.source == "lp" and selector.skipped_modelled_quarters == 0


def test_input_guard_marks_the_low_confidence_quarters():
    snap = BridgeSnapshot(
        now=NOW,
        soc_kwh=1.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        prices_start=FIRST,
        price_low_confidence=(False, False, True, True),
        prices_updated_at=NOW,
    )
    guard = ems_runner.input_guard(snap)
    assert guard.modelled_starts == {FIRST + i * timedelta(minutes=15) for i in (2, 3)}
    assert guard.prices_updated_at == NOW


def test_snapshot_from_coordinator_reads_the_timestamps():
    issued = NOW - timedelta(hours=1)
    coord = SimpleNamespace(
        pv_forecast=ForecastSeries(issued, FIRST, 15, (0.0,), (0.0,), (0.0,)),
        prices_updated_at=NOW - timedelta(minutes=5),
    )
    snap = snapshot_from_coordinator(coord, NOW)
    assert ems_runner.input_guard(snap).pv_updated_at == issued
    assert snap.prices_updated_at == (NOW - timedelta(minutes=5)).astimezone(UTC)
    assert snapshot_from_coordinator(SimpleNamespace(), NOW).prices_updated_at is None


def test_source_updated_at_takes_the_oldest_known_stamp():
    def fc(t):
        return SimpleNamespace(provenance=SimpleNamespace(source_updated_at=t))

    old, new = NOW - timedelta(hours=5), NOW
    assert ems_runner._source_updated_at([fc(new), fc(old), fc(None)]) == old
    assert ems_runner._source_updated_at([fc(None), SimpleNamespace()]) is None


def test_the_new_reasons_are_options_with_en_and_nl_translations():
    assert all(r in NG_FALLBACK_REASON_OPTIONS for r in NEW_REASONS)
    root = Path(const.__file__).parent / "translations"
    for lang in ("en", "nl"):
        data = json.loads((root / f"{lang}.json").read_text(encoding="utf-8"))
        states = data["entity"]["sensor"]["ng_fallback_reason"]["state"]
        assert set(NG_FALLBACK_REASON_OPTIONS) <= set(states)
        assert all(states[r] for r in NEW_REASONS)
