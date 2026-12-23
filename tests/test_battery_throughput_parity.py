"""Throughput, cycles and wear equal the integral of measured battery power.

Synthetic battery power goes through the real feeding entry points:
``BatteryFlowMeter.add_sample`` (what the coordinator's ``_sample`` calls) and
``ShadowRunner.feed_net_return``. The expected values are computed here, from
the power series alone, as the per-quarter integral (power times 0.25 h).
All numbers are invented.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.insight.accounting import (
    equivalent_cycles,
)
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    BatteryFlowMeter,
)
from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
    WearExposureState,
    cycles_per_year_estimate,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    CALENDAR_MIN_EVIDENCE_DAYS,
)
from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc
from custom_components.alpha_ems_manager.normalization import PowerFlows

TZ = ZoneInfo("Europe/Amsterdam")
VIEW = SimpleNamespace(tz=TZ)
CAPACITY_KWH = 10.0
Q = timedelta(minutes=15)
TOL = 1e-6


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2027, 1, day, hour, minute, tzinfo=TZ)


def _flows(power_w: float) -> PowerFlows:
    """Canonical flows for a battery power (positive charges)."""
    return PowerFlows(
        house_load_w=1000.0,
        pv_w=0.0,
        battery_charge_w=max(0.0, power_w),
        battery_discharge_w=max(0.0, -power_w),
        grid_import_w=1000.0,
        grid_export_w=0.0,
    )


class _Rig:
    """Real runner, meter and wear state behind a coordinator stub."""

    def __init__(self, series: dict[datetime, float], soc: float | None = 50.0):
        self.series = series  # quarter start -> constant battery power in W
        self.runner = ems_runner.ShadowRunner()
        self.meter = BatteryFlowMeter(TZ)
        self.wear = WearExposureState()
        self.power = 0.0
        self.coord = SimpleNamespace(
            net_return_store=None,
            read_flows=lambda: _flows(self.power),
            read_soc_percent=lambda: soc,
            config=SimpleNamespace(
                battery_capacity_kwh=CAPACITY_KWH,
                battery_throughput_cost_eur_per_kwh=0.05,
            ),
            priced_quarters=self._priced,
            insight=None,
            battery_flow_meter=self.meter,
            wear_exposure=self.wear,
        )

    def _priced(self):
        return [(s, 0.1, 0.3, 0.1) for s in self.series]

    def power_at(self, moment: datetime) -> float:
        start = moment.replace(minute=moment.minute // 15 * 15, second=0)
        return self.series.get(start, 0.0)

    def feed(self, moment: datetime, refresh: bool = True) -> None:
        self.power = self.power_at(moment)
        self.meter.add_sample(moment, self.power)
        if refresh:
            self.runner.feed_net_return(self.coord, moment, VIEW)

    def run(self, refreshes: list[datetime], samples_every_min: int = 1) -> None:
        """Sample every ``samples_every_min`` minutes, refresh at ``refreshes``."""
        refresh_set = set(refreshes)
        moment = min(refresh_set)
        end = max(refresh_set)
        while moment <= end:
            self.feed(moment, refresh=moment in refresh_set)
            moment += timedelta(minutes=samples_every_min)

    @property
    def net_today(self):
        return self.runner.net_return.snapshot_fields()["net_today"]

    @property
    def wear_rate(self) -> float:
        return ems_runner._configured_wear_dc(self.coord)


def _integral(series: dict[datetime, float], keep: Callable[[datetime], bool]):
    """``(throughput, discharge)`` kWh of the quarters passing ``keep``."""
    throughput = discharge = 0.0
    for start, power in series.items():
        if keep(start):
            throughput += abs(power) * 0.25 / 1000.0
            discharge += max(0.0, -power) * 0.25 / 1000.0
    return throughput, discharge


def _quarters(start: datetime, powers: list[float]) -> dict[datetime, float]:
    return {start + i * Q: p for i, p in enumerate(powers)}


# night charge, self-consumption discharge, sell-campaign discharge
REGULAR = _quarters(
    _at(15, 2, 0),
    [2400.0, 2400.0, 2000.0, 2000.0, 0.0, 0.0, -800.0, -1200.0, -3000.0, -3000.0],
)


def _regular_refreshes(series, step_min: int) -> list[datetime]:
    first = min(series)
    last = max(series) + 2 * Q
    out, moment = [], first
    while moment <= last:
        out.append(moment)
        moment += timedelta(minutes=step_min)
    return out


def test_regular_refreshes_throughput_equals_integral():
    rig = _Rig(REGULAR)
    rig.run(_regular_refreshes(REGULAR, 5))
    expected, _ = _integral(REGULAR, lambda s: True)
    assert expected > 0
    assert rig.net_today.throughput_dc_kwh == pytest.approx(expected, abs=TOL)
    assert rig.net_today.estimated_quarters is None


def test_irregular_refresh_moments_give_the_same_throughput():
    rig = _Rig(REGULAR)
    first = min(REGULAR)
    offsets = [0, 3, 4, 11, 14, 17, 29, 30, 31, 44, 52, 53, 61, 75, 76, 90, 91, 99,
               104, 117, 123, 135, 141, 149, 156, 160]  # fmt: skip
    rig.run([first + timedelta(minutes=m) for m in offsets])
    expected, _ = _integral(REGULAR, lambda s: s + Q <= first + timedelta(minutes=156))
    # a last refresh inside the final partial quarter closes nothing more
    assert rig.net_today.throughput_dc_kwh == pytest.approx(expected, abs=TOL)


def test_cycles_and_wear_follow_throughput_and_discharge():
    rig = _Rig(REGULAR)
    rig.run(_regular_refreshes(REGULAR, 5))
    throughput, discharge = _integral(REGULAR, lambda s: True)
    net = rig.net_today
    assert discharge > 0
    assert equivalent_cycles(net.throughput_dc_kwh, CAPACITY_KWH) == pytest.approx(
        equivalent_cycles(throughput, CAPACITY_KWH), abs=TOL
    )
    rate = rig.wear_rate
    # The resolver reads the stored option from the entry options, which this
    # coordinator stub does not carry, so the option defaults apply; the 0.05 on
    # ``config`` is not a floor input. The base (average) rate is the derived
    # default (9750 EUR net, 10000 cycles), per DC kWh discharged (twice the
    # per-throughput rate). The applied rate is that base times the calendar
    # marginal factor of the rig's cycles-per-year estimate (default calendar
    # life and marginal wear floor), so it lies below the base here.
    # The usable window is planned against the rounded write floor (#3627).
    base = 9750.0 / (10000 * CAPACITY_KWH * 0.89)  # usable window
    resolution = resolved_wear_dc(rig.coord)
    assert resolution.inputs["average_eur_per_dc_kwh"] == pytest.approx(base)
    # The rig holds fewer counted days than the prior length, so the estimate is
    # the blend with the prior; it is applied as is (no evidence gate).
    cpy, n_days = cycles_per_year_estimate(rig.wear.days, CAPACITY_KWH)
    assert n_days < CALENDAR_MIN_EVIDENCE_DAYS
    assert resolution.inputs["cpy_est_applied"] == cpy
    assert resolution.inputs["marginal_factor"] <= 1.0
    assert rate == pytest.approx(base * resolution.inputs["marginal_factor"])
    assert rate > 0
    assert abs(net.wear_eur) == pytest.approx(rate * discharge, abs=TOL)


def test_restart_gap_with_measurement_counts_measured_quarters():
    # refreshes stop for 60 minutes (four whole quarters), the meter keeps sampling
    rig = _Rig(REGULAR)
    first = min(REGULAR)
    gap = (first + timedelta(minutes=45), first + timedelta(minutes=105))
    refreshes = [
        first + timedelta(minutes=m)
        for m in range(0, 170, 5)
        if not gap[0] < first + timedelta(minutes=m) < gap[1]
    ]
    rig.run(refreshes)
    expected, _ = _integral(REGULAR, lambda s: s + Q <= first + timedelta(minutes=165))
    assert rig.net_today.throughput_dc_kwh == pytest.approx(expected, abs=TOL)
    assert rig.net_today.estimated_quarters is None


def test_restart_gap_without_measurement_is_flagged_as_estimated():
    # restart: neither refresh nor sample for 60 minutes, SoC moved meanwhile
    series = _quarters(_at(15, 2, 0), [2400.0] * 8)
    soc = {"v": 50.0}
    rig = _Rig(series)
    rig.coord.read_soc_percent = lambda: soc["v"]
    first = min(series)
    for m in range(0, 31, 5):
        rig.feed(first + timedelta(minutes=m))
    soc["v"] = 60.0  # 1 kWh charged while the integration was down
    for m in range(90, 131, 5):
        rig.feed(first + timedelta(minutes=m))
    net = rig.net_today
    assert net.estimated_quarters and net.estimated_quarters >= 1
    measured_before, _ = _integral(series, lambda s: s + Q <= first + Q * 2)
    # the lost interval is counted at least by its net SoC change (lower bound)
    assert net.throughput_dc_kwh >= measured_before + 1.0 - TOL
    # and never above what the series could have carried
    full, _ = _integral(series, lambda s: s + Q <= first + timedelta(minutes=130))
    assert net.throughput_dc_kwh <= full + TOL


def test_quarter_without_plan_is_counted_and_enters_the_wear_bucket():
    # no plan is ever stored: every quarter is unplanned
    rig = _Rig(REGULAR)
    rig.run(_regular_refreshes(REGULAR, 5))
    assert not rig.runner.plan_execution._planned
    expected, _ = _integral(REGULAR, lambda s: True)
    assert rig.net_today.throughput_dc_kwh == pytest.approx(expected, abs=TOL)
    bucket = rig.wear.days["2027-01-15"]
    # the first quarter has no previous SoC, so it is not in the bucket
    bucket_expected, _ = _integral(REGULAR, lambda s: s > min(REGULAR))
    assert bucket["throughput_kwh"] == pytest.approx(bucket_expected, abs=TOL)


def test_midnight_seal_splits_the_quarters_between_day_and_today():
    d_quarters = _quarters(_at(15, 23, 0), [-1000.0, 1600.0, -2200.0, -2800.0])
    # 23:00, 23:15 (earlier on D), 23:30 and 23:45 on D, then 00:00, 00:15 on D+1
    series = {
        **d_quarters,
        **_quarters(_at(16, 0, 0), [3200.0, -1400.0]),
    }
    rig = _Rig(series)
    first = _at(15, 23, 0)
    rig.run([first + timedelta(minutes=m) for m in range(0, 91, 5)])
    on_day_d = lambda s: s.astimezone(TZ).date().day == 15  # noqa: E731
    sealed_expected, _ = _integral(series, on_day_d)
    today_expected, _ = _integral(series, lambda s: not on_day_d(s))
    full, _ = _integral(series, lambda s: True)

    sealed = rig.runner.net_return.sealed_days()
    assert [d.date for d in sealed] == ["2027-01-15"]
    # sealed day D holds 23:00, 23:15, 23:30 and 23:45; today holds 00:00, 00:15
    assert sealed[0].throughput_dc_kwh == pytest.approx(sealed_expected, abs=TOL)
    assert rig.net_today.throughput_dc_kwh == pytest.approx(today_expected, abs=TOL)
    assert sealed[0].throughput_dc_kwh + rig.net_today.throughput_dc_kwh == (
        pytest.approx(full, abs=TOL)
    )
    assert today_expected == pytest.approx((3200.0 + 1400.0) * 0.25 / 1000.0)

    # wear exposure buckets: quarters following a known SoC (all but the first)
    first_q = min(series)
    bucket_d = rig.wear.days["2027-01-15"]["throughput_kwh"]
    bucket_d1 = rig.wear.days["2027-01-16"]["throughput_kwh"]
    exp_d, _ = _integral(series, lambda s: on_day_d(s) and s > first_q)
    exp_d1, _ = _integral(series, lambda s: not on_day_d(s))
    assert bucket_d == pytest.approx(exp_d, abs=TOL)
    assert bucket_d == pytest.approx(
        sealed[0].throughput_dc_kwh - _integral(series, lambda s: s == first_q)[0],
        abs=TOL,
    )
    assert bucket_d1 == pytest.approx(exp_d1, abs=TOL)
