"""The net-return accumulator is fed per refresh, never through the LP (#1743)."""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.normalization import PowerFlows

TZ = ZoneInfo("Europe/Amsterdam")
VIEW = SimpleNamespace(tz=TZ)
T0 = datetime(2027, 3, 10, 9, 0, tzinfo=TZ)


def _flows() -> PowerFlows:
    return PowerFlows(
        house_load_w=1000.0,
        pv_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
        grid_import_w=1000.0,
        grid_export_w=0.0,
    )


def _coordinator(rows, store=None):
    return SimpleNamespace(
        net_return_store=store,
        read_flows=_flows,
        read_soc_percent=lambda: 50.0,
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        priced_quarters=lambda: rows(),
        insight=None,
    )


def _runner():
    return ems_runner.ShadowRunner()


def test_totals_accumulate_without_any_plan_or_lp():
    runner = _runner()
    coord = _coordinator(lambda: [(T0, 0.0, 0.3, 0.1)] * 1)
    # the LP path is never entered: build_problem_inputs is not even reachable
    runner.build_problem_inputs = MagicMock(side_effect=AssertionError)
    runner.feed_net_return(coord, T0, VIEW)
    coord.priced_quarters = lambda: [(T0, 0.0, 0.3, 0.1)]
    runner.feed_net_return(coord, T0 + timedelta(minutes=10), VIEW)
    today, month = runner.net_totals
    assert today is not None and month is not None
    assert len(runner.net_return._flows) == 1


def test_unpriced_interval_is_incomplete_not_dropped():
    runner = _runner()
    coord = _coordinator(lambda: [])
    runner.feed_net_return(coord, T0, VIEW)
    runner.feed_net_return(coord, T0 + timedelta(minutes=10), VIEW)
    today, _ = runner.net_return.incomplete_minutes(T0, TZ)
    assert today == 10.0
    assert not runner.net_return._flows


def test_one_feed_per_refresh_counts_once():
    runner = _runner()
    coord = _coordinator(lambda: [(T0, 0.0, 0.3, 0.1)])
    runner.feed_net_return(coord, T0, VIEW)
    runner.feed_net_return(coord, T0 + timedelta(minutes=10), VIEW)
    once = runner.net_totals[0]
    # a plan-time insight update must only read the totals, never add again
    runner._set_insight(
        SimpleNamespace(insight=None),
        T0 + timedelta(minutes=10),
        SimpleNamespace(problem=MagicMock()),
        SimpleNamespace(plan=None),
        VIEW,
    )
    assert runner.net_totals[0] == once
    assert len(runner.net_return._flows) == 1


def test_stored_v1_document_round_trips_as_v1():
    first = _runner()
    coord = _coordinator(lambda: [(T0, 0.0, 0.3, 0.1)])
    first.feed_net_return(coord, T0, VIEW)
    first.feed_net_return(coord, T0 + timedelta(minutes=10), VIEW)
    stored = first.net_return.to_dict(T0 + timedelta(minutes=10), TZ)
    assert stored["version"] == 1
    store = SimpleNamespace(loaded=stored, schedule_save=MagicMock())
    second = _runner()
    coord2 = _coordinator(lambda: [(T0, 0.0, 0.3, 0.1)], store)
    # first refresh after the restart: totals exist before any plan
    second.feed_net_return(coord2, T0 + timedelta(minutes=15), VIEW)
    assert second.net_totals[0] is not None and second.net_totals[1] is not None
    saved = store.schedule_save.call_args[0][0]
    assert saved["version"] == 1


def test_feed_is_wired_once_into_the_refresh():
    source = inspect.getsource(coordinator_module)
    assert source.count("ems_shadow.feed_net_return(") == 1
    assert "net_return.add(" not in inspect.getsource(
        ems_runner.ShadowRunner._set_insight
    )
