"""Tests for the campaign realised-versus-measured comparison."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.alpha_ems_manager.ems.insight.ledger import LedgerSample
from custom_components.alpha_ems_manager.ems.insight.reconcile_campaign import (
    CAMPAIGN_REL_TOL,
    CampaignCheck,
    campaign_measured_kwh,
    check_campaign,
)

T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)


def _sample(i: int, measured: float | None) -> LedgerSample:
    return LedgerSample(
        source="a",
        slot_start=T0 + timedelta(minutes=15 * i),
        net_eur=0.0,
        import_kwh=0.0,
        export_kwh=0.0,
        charge_kwh=1.0,
        discharge_kwh=0.0,
        measured_charge_kwh=measured,
    )


def test_campaign_small_gap_ok():
    assert check_campaign(3.0, 3.1).ok is True


def test_campaign_large_gap_deviates():
    res = check_campaign(3.0, 3.6)
    assert res.ok is False
    assert res.deviation_pct == pytest.approx(16.667, abs=0.01)


def test_campaign_boundary_exactly_five_percent():
    assert CAMPAIGN_REL_TOL == 0.05
    assert check_campaign(21.0, 20.0).ok is True
    assert check_campaign(21.5, 20.0).ok is False


def test_campaign_zero_measured():
    assert check_campaign(0.0, 0.0) == CampaignCheck(ok=True, deviation_pct=0.0)
    res = check_campaign(2.0, 0.0)
    assert res.ok is False
    assert res.deviation_pct is None


@pytest.mark.parametrize(
    "args",
    [(-1.0, 1.0), (1.0, -1.0), (float("nan"), 1.0), (1.0, float("inf"))],
)
def test_campaign_rejects_bad_inputs(args):
    with pytest.raises(ValueError, match="finite"):
        check_campaign(*args)


def test_window_sum_whole_quarters():
    samples = [_sample(i, 0.5) for i in range(-1, 5)]
    # Quarters 0..3 only; -1 and 4 lie outside [start, end).
    end = T0 + timedelta(hours=1)
    assert campaign_measured_kwh(samples, T0, end) == pytest.approx(2.0)


def test_window_sum_uses_instants_across_offsets():
    tz = timezone(timedelta(hours=1))
    samples = [_sample(i, 0.5) for i in range(2)]
    start = T0.astimezone(tz)
    assert campaign_measured_kwh(samples, start, start + timedelta(minutes=30)) == 1.0


def test_window_with_missing_measurement_is_none():
    assert (
        campaign_measured_kwh(
            [_sample(0, 0.5), _sample(1, None)], T0, T0 + timedelta(minutes=30)
        )
        is None
    )
    # A quarter without any sample.
    assert (
        campaign_measured_kwh([_sample(0, 0.5)], T0, T0 + timedelta(minutes=30)) is None
    )


def test_window_must_be_whole_quarters():
    s = [_sample(0, 0.5)]
    end = T0 + timedelta(minutes=30)
    for bad in (
        T0 + timedelta(minutes=5),
        T0 + timedelta(seconds=1),
        T0.replace(tzinfo=None),
    ):
        with pytest.raises(ValueError, match="window_start"):
            campaign_measured_kwh(s, bad, end)
    with pytest.raises(ValueError, match="window_end"):
        campaign_measured_kwh(s, T0, T0 + timedelta(minutes=20))
    with pytest.raises(ValueError, match="after"):
        campaign_measured_kwh(s, end, T0)


def test_window_rejects_duplicate_quarter():
    with pytest.raises(ValueError, match="same quarter"):
        campaign_measured_kwh(
            [_sample(0, 0.5), _sample(0, 0.5)], T0, T0 + timedelta(minutes=15)
        )


def test_trace_samples_adapter_clamps_and_keeps_none() -> None:
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )
    from custom_components.alpha_ems_manager.ems.insight.reconcile_campaign import (
        trace_samples,
    )

    traces = [
        QuarterTrace(T0 + timedelta(minutes=15 * i), 1.0, v, 5)
        for i, v in enumerate((1.5, -0.3, None))
    ]
    samples = trace_samples(traces)
    assert [s.measured_charge_kwh for s in samples] == [1.5, 0.0, None]
    assert {s.source for s in samples} == {"plan_execution"}
    assert campaign_measured_kwh(samples, T0, T0 + timedelta(minutes=30)) == 1.5
    assert campaign_measured_kwh(samples, T0, T0 + timedelta(minutes=45)) is None
