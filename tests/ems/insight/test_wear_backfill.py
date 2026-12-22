"""Wear exposure backfill: pure function and clamps (synthetic series only)."""

from __future__ import annotations

import json
from datetime import date, timedelta

from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
    TIME_BOUND_MIN_STEP_QUARTERS,
    WINDOW_DAYS,
    WearExposureState,
    backfill_days,
    cycles_per_year_estimate,
    evidence_breakdown,
)

CAP = 10.0
D0 = date(2027, 1, 1)


def _series(n: int, kwh: float = 8.0, hours: int = 24) -> dict[str, tuple[float, int]]:
    return {(D0 + timedelta(days=i)).isoformat(): (kwh, hours) for i in range(n)}


def _dump(state: WearExposureState) -> str:
    return json.dumps(state.to_dict(), sort_keys=True)


def test_idempotent_with_marker_cleared() -> None:  # AC-1
    state = WearExposureState()
    backfill_days(state, _series(128), CAP)
    first = _dump(state)
    state.backfill_marker = None
    backfill_days(state, _series(128), CAP)
    assert _dump(state) == first


def test_marker_survives_round_trip() -> None:  # AC-2 (restart half)
    state = WearExposureState()
    backfill_days(state, _series(5), CAP)
    assert state.backfill_marker == (D0 + timedelta(days=4)).isoformat()
    again = WearExposureState.from_dict(json.loads(_dump(state)))
    assert again.backfill_marker == state.backfill_marker
    assert again.days == state.days


def test_learned_days_never_overwritten() -> None:  # AC-3
    state = WearExposureState()
    learned = state.days.setdefault("2027-01-03", {})
    learned.update(
        quarters=96,
        missing=0,
        step_quarters=96,
        throughput_kwh=3.0,
        high_soc_h=1.0,
        low_soc_h=0.0,
        c_rates=[0.1],
        temp_sum=0.0,
        temp_n=0,
        energy_kwh=9.0,
        soc_step_pct=40.0,
    )
    before = json.dumps(state.days["2027-01-03"], sort_keys=True)
    backfill_days(state, _series(10), CAP)
    assert json.dumps(state.days["2027-01-03"], sort_keys=True) == before
    assert "source" not in state.days["2027-01-03"]
    assert len(state.days) == 10


def test_backfilled_days_shape_and_counting() -> None:  # AC-4
    state = WearExposureState()
    backfill_days(state, _series(20), CAP)
    day = state.days[D0.isoformat()]
    assert day["source"] == "backfill"
    assert day["energy_kwh"] == 0.0 and day["soc_step_pct"] == 0.0
    assert day["step_quarters"] == 96 and day["throughput_kwh"] == 8.0
    assert evidence_breakdown(state.days)["backfilled_days"] == 20
    assert evidence_breakdown(state.days)["counted_days"] == 20
    cpy, n_days = cycles_per_year_estimate(state.days, CAP)
    assert n_days == 20
    assert cpy == 365 * (20 * 8.0 / (2 * CAP)) / 20  # 146.0, observed only
    # the source key survives a restart
    again = WearExposureState.from_dict(json.loads(_dump(state)))
    assert again.days[D0.isoformat()]["source"] == "backfill"


def test_clamp_hour_gap_is_uncounted() -> None:  # AC-5
    state = WearExposureState()
    backfill_days(state, {"2027-01-01": (4.0, 17)}, CAP)
    day = state.days["2027-01-01"]
    assert day["step_quarters"] == 68 < TIME_BOUND_MIN_STEP_QUARTERS
    assert evidence_breakdown(state.days)["counted_days"] == 0


def test_clamp_day_above_four_cycles_skipped() -> None:  # AC-5
    state = WearExposureState()
    backfill_days(state, {"2027-01-01": (80.1, 24), "2027-01-02": (80.0, 24)}, CAP)
    assert list(state.days) == ["2027-01-02"]


def test_window_and_fold_once() -> None:  # AC-6
    state = WearExposureState()
    backfill_days(state, _series(128), CAP)
    assert len(state.days) == WINDOW_DAYS
    assert state.lifetime_days_observed == 38
    assert state.lifetime_throughput_kwh == 38 * 8.0
    state.backfill_marker = None
    backfill_days(state, _series(128), CAP)
    assert len(state.days) == WINDOW_DAYS
    assert state.lifetime_days_observed == 38
    assert state.lifetime_throughput_kwh == 38 * 8.0


def test_old_document_loads() -> None:  # AC-8
    raw = {
        "days": {
            "2027-01-01": {
                "quarters": 96,
                "missing": 0,
                "step_quarters": 96,
                "throughput_kwh": 5.0,
                "high_soc_h": 0.0,
                "low_soc_h": 0.0,
                "c_rates": [0.2],
                "temp_sum": 0.0,
                "temp_n": 0,
            }
        },
        "last_soc_percent": 50.0,
    }
    state = WearExposureState.from_dict(raw)
    assert state.backfill_marker is None
    assert "source" not in state.days["2027-01-01"]
    assert state.dropped_on_restore == 0


def test_summary_with_only_backfilled_days_does_not_crash() -> None:
    state = WearExposureState()
    backfill_days(state, _series(3), CAP)
    assert state.summary(CAP)["c_rate_mean"] is None
