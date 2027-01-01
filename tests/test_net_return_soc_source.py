"""The net-return accumulator gets the measured SoC from the real coordinator API."""

from __future__ import annotations

import ast
import logging
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.normalization import PowerFlows
from custom_components.alpha_ems_manager.sensor_provider import (
    UNAVAILABLE_REASONS,
    unavailable_reason,
)

TZ = ZoneInfo("Europe/Amsterdam")
VIEW = SimpleNamespace(tz=TZ)
PKG = Path(ems_runner.__file__).parent


class Coordinator:
    """Only attributes the real coordinator defines."""

    def __init__(self, percent, capacity=10.0):
        self.percent = percent
        self.config = SimpleNamespace(battery_capacity_kwh=capacity)
        self.ems_shadow = ems_runner.ShadowRunner()
        self.insight = SimpleNamespace(net_today=None)
        self.prices = (0.2, 0.1)
        # An empty window gives the 14-day prior, so the cycles-per-year
        # estimate is known and a finished day is sealed at once (#3373).
        self.wear_exposure = SimpleNamespace(days={})

    def priced_quarters(self):
        return [(ems_runner._quarter_floor(self.now), 0.0, *self.prices)]

    def read_soc_percent(self):
        return self.percent

    def read_flows(self):
        return PowerFlows(
            house_load_w=1000.0,
            pv_w=0.0,
            battery_charge_w=0.0,
            battery_discharge_w=0.0,
            grid_import_w=1000.0,
            grid_export_w=0.0,
        )


def _refresh(coord, at):
    coord.now = at
    coord.ems_shadow.feed_net_return(coord, at, VIEW)
    return coord.ems_shadow.net_totals


def _code(coord, key="ng_net_return_today"):
    return unavailable_reason(coord, key)["code"]


def test_measured_soc_is_percent_times_capacity():
    assert ems_runner._measured_soc_kwh(Coordinator(50.0, 8.0)) == pytest.approx(4.0)


@pytest.mark.parametrize(
    ("percent", "capacity"),
    [(None, 10.0), (50.0, None), (50.0, 0.0), (50.0, -1.0), (float("nan"), 10.0)],
)
def test_measured_soc_missing_inputs(percent, capacity):
    assert ems_runner._measured_soc_kwh(Coordinator(percent, capacity)) is None


def test_two_refreshes_give_totals():
    coord = Coordinator(50.0)
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    _refresh(coord, t)
    today, month = _refresh(coord, t + timedelta(minutes=15))
    assert today is not None and month is not None


def test_day_is_sealed_at_the_day_change():
    coord = Coordinator(50.0)
    t = datetime(2027, 1, 5, 23, 30, tzinfo=TZ)
    for i in range(4):
        _refresh(coord, t + timedelta(minutes=15 * i))
    assert coord.ems_shadow.net_return.sealed_days()


def test_no_soc_source_reason_and_single_warning(caplog):
    coord = Coordinator(None)
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    with caplog.at_level(logging.WARNING, logger=ems_runner._LOGGER.name):
        _refresh(coord, t)
        _refresh(coord, t + timedelta(minutes=15))
    assert _code(coord) == "no_soc_source"
    assert _code(coord, "ng_net_return_month") == "no_soc_source"
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1
    assert "no_soc_source" in UNAVAILABLE_REASONS


def test_with_soc_and_a_started_day_the_first_day_is_in_progress():
    coord = Coordinator(50.0)
    _refresh(coord, datetime(2027, 1, 5, 10, 0, tzinfo=TZ))
    assert _code(coord) == "first_day_in_progress"
    coord.percent = None
    _refresh(coord, datetime(2027, 1, 5, 10, 15, tzinfo=TZ))
    assert _code(coord) == "first_day_in_progress"  # a SoC start exists already


def test_with_soc_but_no_started_day_stays_no_day_data():
    coord = Coordinator(50.0)
    assert coord.ems_shadow.net_return.first_day_in_progress is False
    assert _code(coord) == "no_day_data"


def test_flag_resets_when_the_soc_returns():
    coord = Coordinator(None)
    _refresh(coord, datetime(2027, 1, 5, 10, 0, tzinfo=TZ))
    assert coord.ems_shadow.net_return.no_soc_source
    coord.percent = 50.0
    _refresh(coord, datetime(2027, 1, 5, 10, 15, tzinfo=TZ))
    assert not coord.ems_shadow.net_return.no_soc_source


#: Reads that are not defined in the coordinator class body: inherited from
#: DataUpdateCoordinator (data, hass), attached by __init__.py (net_return_store,
#: shadow_log_store) or optional with nothing setting them yet (outage_shadow,
#: boiler_ambient_c: read with getattr and a default, so an unset one is fine).
_ALLOWED_MISSING = frozenset(
    {
        "data",
        "hass",
        "net_return_store",
        "shadow_log_store",
        "outage_shadow",
        "boiler_ambient_c",
    }
)


def _defined_names(path: Path, class_name: str) -> set[str]:
    tree = ast.parse(path.read_text())
    names: set[str] = set()
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef) and cls.name == class_name:
            for node in ast.walk(cls):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.add(node.name)
                if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
                    names.add(node.attr)
                if isinstance(node, ast.AnnAssign) and isinstance(
                    node.target, ast.Name
                ):
                    names.add(node.target.id)
    return names


def _runner_coordinator_reads() -> set[str]:
    tree = ast.parse((PKG / "ems_runner.py").read_text())
    reads = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id == "coordinator"
            and isinstance(node.args[1], ast.Constant)
        ):
            reads.add(node.args[1].value)
    return reads


def test_runner_reads_only_attributes_the_coordinator_defines():
    defined = _defined_names(PKG / "coordinator.py", "AlphaEmsCoordinator")
    assert defined, "coordinator class not found"
    missing = _runner_coordinator_reads() - defined - _ALLOWED_MISSING
    assert not missing, f"ems_runner reads undefined coordinator attributes: {missing}"


def test_day_skipped_at_the_first_refresh_after_midnight_is_sealed_later():
    coord = Coordinator(50.0)
    t = datetime(2027, 1, 5, 23, 30, tzinfo=TZ)
    for i in range(2):
        _refresh(coord, t + timedelta(minutes=15 * i))
    acc = coord.ems_shadow.net_return
    soc = acc._soc_start
    assert soc is not None and not acc.sealed_days()
    acc._soc_start = None  # the start is missing at the first post-midnight refresh
    coord.percent = None
    _refresh(coord, datetime(2027, 1, 6, 0, 5, tzinfo=TZ))
    assert not acc.sealed_days()
    assert acc.last_seal()["outcome"] == "skipped"
    acc._soc_start = soc  # available again at a later refresh of the same day
    _refresh(coord, datetime(2027, 1, 6, 0, 20, tzinfo=TZ))
    assert [d.date for d in acc.sealed_days()] == ["2027-01-05"]
    assert acc.last_seal()["outcome"] == "sealed"


@pytest.mark.parametrize(("slope", "expected"), [(None, 2.85), (0.20, 2.00)])
def test_accumulator_values_a_soc_gain_at_the_capped_figure(slope, expected):
    from custom_components.alpha_ems_manager.net_return import NetReturnAccumulator

    acc = NetReturnAccumulator()
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    flows = PowerFlows(
        house_load_w=0.0,
        pv_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
        grid_import_w=0.0,
        grid_export_w=0.0,
    )
    acc.add(t, flows, 5.0, (0.3, 0.3), TZ, 0.0, None, None, 90.25, slope)
    acc.add(
        t + timedelta(minutes=15),
        flows,
        15.0,
        (0.3, 0.3),
        TZ,
        0.0,
        None,
        None,
        90.25,
        slope,
    )
    fields = acc.snapshot_fields()
    assert fields["soc_revaluation_today_eur"] == pytest.approx(expected)
    assert fields["soc_revaluation_month_eur"] == pytest.approx(expected)


def _revaluation(coord):
    return coord.ems_shadow.net_return.snapshot_fields()["soc_revaluation_today_eur"]


def _gain_through_runner(coord):
    """+5 kWh (50 % -> 100 % of 10 kWh) at export price 0.30 via the runner."""
    coord.prices = (0.2, 0.3)
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    _refresh(coord, t)
    coord.percent = 100.0
    _refresh(coord, t + timedelta(minutes=15))
    return _revaluation(coord)


def test_runner_feeds_the_configured_efficiency_to_the_ledger():
    coord = Coordinator(50.0)
    coord.config.battery_round_trip_efficiency_percent = 64.0
    # one-way 0.8: 5 kWh x 0.30 x 0.8
    assert _gain_through_runner(coord) == pytest.approx(1.2)


def test_runner_feeds_the_plan_terminal_slope_to_the_ledger():
    coord = Coordinator(50.0)
    coord.config.battery_round_trip_efficiency_percent = 100.0
    coord.insight.plan_terminal_slope_eur_kwh = 0.10
    assert _gain_through_runner(coord) == pytest.approx(0.5)


def test_runner_without_a_terminal_slope_applies_only_the_efficiency():
    coord = Coordinator(50.0)
    coord.config.battery_round_trip_efficiency_percent = 100.0
    assert _gain_through_runner(coord) == pytest.approx(1.5)


def _sealing_acc(slope):
    from custom_components.alpha_ems_manager.net_return import NetReturnAccumulator

    acc = NetReturnAccumulator()
    flows = PowerFlows(
        house_load_w=0.0,
        pv_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
        grid_import_w=0.0,
        grid_export_w=0.0,
    )
    t = datetime(2027, 1, 5, 23, 30, tzinfo=TZ)
    # SoC 5 -> 15 kWh on day one, back to 5 on day two, then a third day opens.
    socs = [5.0, 15.0, 15.0, 5.0, 5.0, 5.0]
    times = [t + timedelta(minutes=15 * i) for i in range(4)]
    times += [
        datetime(2027, 1, 7, 0, 0, tzinfo=TZ),
        datetime(2027, 1, 7, 0, 15, tzinfo=TZ),
    ]
    for at, soc in zip(times, socs, strict=True):
        acc.add(at, flows, soc, (0.3, 0.3), TZ, 0.0, None, None, 90.25, slope)
    return acc


@pytest.mark.parametrize(("slope", "value"), [(None, 0.285), (0.20, 0.20)])
def test_sealed_days_use_the_capped_figure_and_telescope(slope, value):
    days = _sealing_acc(slope).sealed_days()
    assert [d.date for d in days] == ["2027-01-05", "2027-01-06"]
    assert days[0].soc_adjust_eur == pytest.approx(10 * value)
    assert days[1].soc_adjust_eur == pytest.approx(-10 * value)
    assert sum(d.soc_adjust_eur for d in days) == pytest.approx(0.0)
