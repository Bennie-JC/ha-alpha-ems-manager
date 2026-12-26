"""Shadow runner: plans next to the legacy plan, never sends."""

from __future__ import annotations

import ast
import asyncio
import dataclasses
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.coordinator import (
    AlphaEmsCoordinator,
    SourceConfig,
)
from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
    CHARGE_POWER_MARGIN_FRACTION,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerLoop
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from custom_components.alpha_ems_manager.forecast import DayForecast
from custom_components.alpha_ems_manager.price_forecast import (
    PriceForecast,
    PriceInterval,
)
from custom_components.alpha_ems_manager.pv_forecast import PvForecast
from custom_components.alpha_ems_manager.storage import interval_start_utc
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401
from tests.test_price_sensors import make_coordinator as make_price_coordinator

pytestmark = pytest.mark.usefixtures("confirmed_tariffs", "no_registry_cache")

TZ = ZoneInfo("Europe/Amsterdam")
TODAY = date(2027, 1, 5)
TOMORROW = TODAY + timedelta(days=1)
NOW = datetime(2027, 1, 5, 10, 7, tzinfo=TZ)
RUNNER = Path(ems_runner.__file__)
FORBIDDEN_MODULES = {"dispatch", "alphaess_adapter", "control"}
FORBIDDEN_NAMES = {"_async_dispatch", "_async_send_locked"}
CONFIG_FIELDS = {
    "allow_grid_charging": True,
    "battery_capacity_kwh": 10.0,
    "battery_min_soc_percent": 10.0,
    "battery_max_charge_kw": 5.0,
    "battery_max_discharge_kw": 5.0,
    "battery_round_trip_efficiency_percent": 90.0,
    "tariff_rules_from": "",
    "energy_tax_eur_kwh": None,
    "export_tax_refund_eur_kwh": None,
}


def _stub_plan(count: int) -> SimpleNamespace:
    """A plan with ``count`` idle steps, shaped like the real plan's ``steps``."""
    step = SimpleNamespace(import_kwh=0.0, export_kwh=0.0)
    return SimpleNamespace(steps=(step,) * count)


def _view(prices_days: int = 2, pv_available: bool = True) -> ems_runner.RefreshView:
    count = 96
    load = [0.2] * count
    day_load = DayForecast(
        day=TODAY,
        day_type="weekday",
        interval_count=count,
        intervals=list(load),
        source_days=10,
    )
    tomorrow_load = DayForecast(
        day=TOMORROW,
        day_type="weekday",
        interval_count=count,
        intervals=list(load),
        source_days=10,
    )

    def pv(day: date) -> PvForecast:
        return PvForecast(
            target_day=day,
            tz_key="Europe/Amsterdam",
            interval_count=count,
            intervals=(0.1,) * count,
            available=pv_available,
        )

    forecasts = {}
    for day in (TODAY, TOMORROW)[:prices_days]:
        ivs = []
        for i in range(count):
            start = interval_start_utc(day, i, TZ)
            ivs.append(
                PriceInterval(
                    index=i,
                    start_utc=start,
                    end_utc=start + timedelta(minutes=15),
                    source_resolution_minutes=15,
                    source_day=day,
                    market_price_eur_kwh=0.1,
                    import_price_eur_kwh=0.3 + 0.001 * (i % 10),
                    export_price_eur_kwh=0.05,
                )
            )
        forecasts[day] = PriceForecast(
            tz_key="Europe/Amsterdam",
            intervals=tuple(ivs),
            target_day=day,
            expected_intervals=count,
            today_available=True,
        )
    plan = SimpleNamespace(state=SimpleNamespace(energy_kwh=5.0))
    return ems_runner.RefreshView(
        plan=plan,
        today=TODAY,
        tomorrow=TOMORROW,
        tz=TZ,
        today_interval_count=count,
        baseline_today=day_load,
        forecast_tomorrow=tomorrow_load,
        pv_forecasts={TODAY: pv(TODAY), TOMORROW: pv(TOMORROW)},
        price_forecasts=forecasts,
    )


class _EmptyRegistryCache:
    """Stands in for ``RegistryCache``: no stored update, no ``.storage`` access."""

    def __init__(self, hass, entry_id: str) -> None:
        self.entry_id = entry_id

    async def async_load(self) -> dict:
        return {}


@pytest.fixture
def no_registry_cache(monkeypatch):
    """Rigs built with ``_coordinator`` have no storage: the registry priming that
    ``ShadowRunner.async_run`` does sees an empty cache for ``test-entry``."""
    monkeypatch.setattr(registry_notice, "RegistryCache", _EmptyRegistryCache)


def _coordinator(solver=None, writes: MagicMock | None = None):
    """A real ``AlphaEmsCoordinator`` instance without running its __init__."""

    async def run_job(fn, *args):
        return fn(*args)

    coord = AlphaEmsCoordinator.__new__(AlphaEmsCoordinator)
    coord.hass = SimpleNamespace(
        loop=MagicMock(),  # ``async_call_later`` schedules the #2660 retry on it
        async_add_executor_job=run_job,
        config=SimpleNamespace(
            path=lambda *parts: "/nonexistent/" + "/".join(parts),
        ),
    )
    coord.entry = SimpleNamespace(entry_id="test-entry", data={}, options={})
    coord.config = SimpleNamespace(**CONFIG_FIELDS)
    coord.writes = writes
    solve = solver or (lambda p, s: _stub_plan(p.steps))
    coord.ems_shadow = ems_runner.ShadowRunner(
        loop=PlannerLoop(solve, 10.0, lambda: 0.0, lambda: True)
    )
    return coord


def test_config_names_the_runner_reads_exist_on_the_real_config():
    fields = {f.name for f in dataclasses.fields(SourceConfig)}
    assert set(CONFIG_FIELDS) <= fields


def _snapshot(view, **opts):
    cfg = SimpleNamespace(**{**CONFIG_FIELDS, **opts})
    return ems_runner.snapshot_from_refresh(SimpleNamespace(config=cfg), NOW, view)


def test_tariff_options_unset_leave_prices_untouched():
    view = _view()
    base = _snapshot(view)
    legacy = ems_runner.snapshot_from_refresh(
        SimpleNamespace(
            config=SimpleNamespace(
                **{k: v for k, v in CONFIG_FIELDS.items() if k.startswith("battery")}
            )
        ),
        NOW,
        view,
    )
    assert legacy.import_prices == base.import_prices
    assert legacy.export_prices == base.export_prices


def test_tariff_options_set_rebuild_prices_from_the_market_price():
    from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
        options_from_mapping,
        prices_for_quarters,
    )

    view = _view()
    base = _snapshot(view)
    snap = _snapshot(
        view,
        tariff_rules_from="2027-01-01",
        energy_tax_eur_kwh=0.1,
        export_tax_refund_eur_kwh=0.02,
    )
    n = len(base.import_prices)
    starts = [snap.prices_start + timedelta(minutes=15 * i) for i in range(n)]
    opts = options_from_mapping(
        {
            "tariff_rules_from": "2027-01-01",
            "energy_tax_eur_kwh": 0.1,
            "export_tax_refund_eur_kwh": 0.02,
        }
    )
    imp, exp = prices_for_quarters([0.1] * n, starts, opts, TZ)
    assert list(snap.import_prices) == imp
    assert list(snap.export_prices) == exp
    assert snap.import_prices != base.import_prices


def test_tariff_options_passes_the_table():
    table = '[["2027-01-01", 0.2]]'
    opts = ems_runner._tariff_options(
        SimpleNamespace(
            **{**CONFIG_FIELDS, "tariff_rules_from": "2026-01-01"},
            energy_tax_table=table,
        )
    )
    assert opts is not None
    assert [v for _, v in opts.energy_tax_table] == [0.2]


def test_tariff_options_without_table_attribute():
    opts = ems_runner._tariff_options(
        SimpleNamespace(**{**CONFIG_FIELDS, "tariff_rules_from": "2026-01-01"})
    )
    assert opts is not None
    assert opts.energy_tax_table == ()


def test_tariff_options_keep_finished_price_without_market_price():
    view = _view()
    day = view.price_forecasts[TODAY]
    now_utc = NOW.astimezone(ems_runner.UTC)
    first = now_utc - timedelta(minutes=now_utc.minute % 15)
    ivs = tuple(
        dataclasses.replace(iv, market_price_eur_kwh=None)
        if iv.start_utc == first
        else iv
        for iv in day.intervals
    )
    view.price_forecasts[TODAY] = dataclasses.replace(day, intervals=ivs)
    base = _snapshot(view)
    snap = _snapshot(
        view,
        tariff_rules_from="2027-01-01",
        energy_tax_eur_kwh=0.1,
        export_tax_refund_eur_kwh=0.02,
    )
    assert snap.import_prices[0] == base.import_prices[0]
    assert snap.export_prices[0] == base.export_prices[0]
    assert snap.import_prices[1] != base.import_prices[1]


def test_real_refresh_view_builds_inputs_and_calls_the_solver():
    seen = []

    def solver(problem, limit):
        seen.append(problem)
        return SimpleNamespace(steps=problem.steps)

    coord = _coordinator(solver)
    out = asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    assert out is not None and out.status == "ok"
    assert len(seen) == 1
    problem = seen[0]
    assert problem.steps >= 96
    assert problem.soc0_kwh == 5.0
    # An empty rules date means automatic rules: all-in prices, never the bare
    # supplier or market prices of the refresh.
    assert problem.import_price[0] != 0.3 + 0.001 * (40 % 10)
    assert problem.import_price[0] != problem.export_price[0]
    assert coord.ems_shadow.timings.summary()["count"] == 1


def test_twenty_refreshes_never_write_and_expose_outcome():
    writes = MagicMock()
    coord = _coordinator(writes=writes)
    view = _view()
    for i in range(20):
        asyncio.run(coord._async_run_shadow(NOW + timedelta(minutes=15 * i), view))
    assert writes.mock_calls == []
    shadow = coord.ems_shadow
    assert shadow.last_outcome is not None
    assert shadow.last_outcome.status in {"ok", "idle"}
    assert shadow.timings.summary()["count"] >= 1


def test_raising_solver_is_swallowed_and_state_untouched():
    def boom(p, s):
        raise RuntimeError("solver exploded")

    coord = _coordinator(boom)
    coord.data = {"legacy": 1}
    before = dict(coord.data)
    asyncio.run(coord._async_run_shadow(NOW, _view()))
    assert coord.data == before
    assert coord.ems_shadow.last_outcome.status == "error"
    assert coord.ems_shadow.timings.summary()["errors"] == 1


def test_runner_exception_never_propagates_to_refresh():
    coord = _coordinator()

    async def broken(c, n, v):
        raise RuntimeError("bridge broke")

    coord.ems_shadow = SimpleNamespace(async_run=broken)
    asyncio.run(coord._async_run_shadow(NOW, _view()))


def test_missing_inputs_mean_no_solve():
    coord = _coordinator()
    no_prices = _view()
    no_prices = dataclasses.replace(no_prices, price_forecasts={})
    assert asyncio.run(coord.ems_shadow.async_run(coord, NOW, no_prices)) is None
    assert coord.ems_shadow.last_reason == "no_prices"
    no_pv = _view(pv_available=False)
    assert asyncio.run(coord.ems_shadow.async_run(coord, NOW, no_pv)) is None
    assert coord.ems_shadow.last_outcome is None


def _no_prices_view():
    return dataclasses.replace(_view(), price_forecasts={})


def test_skip_only_rounds_record_a_failure_and_expose_a_block():
    coord = _coordinator()
    shadow = coord.ems_shadow
    assert shadow.last_failure is None
    assert shadow.diagnostics() is None
    asyncio.run(shadow.async_run(coord, NOW, _no_prices_view()))
    assert shadow.last_failure == {
        "at": NOW.isoformat(),
        "status": "skipped",
        "reason": "no_prices",
        "input_reason": "no_prices",
        "price_state": "none",
    }
    block = shadow.diagnostics()
    assert block == {
        "last_status": None,
        "last_input_reason": "no_prices",
        "last_failure": shadow.last_failure,
    }


def test_no_prices_skip_names_price_state_and_writes_nothing(monkeypatch):
    from tests.test_price_sensors import attrs_of

    coord = _coordinator()
    shadow = coord.ems_shadow
    calls = []
    for name in (
        "async_write_boiler_setpoint",
        "async_write_ev",
        "async_write_ev_limit",
        "async_write_airco_setpoint",
    ):

        async def spy(*a, _n=name, **k):
            calls.append(_n)

        monkeypatch.setattr(ems_runner, name, spy)
    for name in ("_write_boiler", "_write_ev"):

        async def spy_m(*a, _n=name, **k):
            calls.append(_n)

        monkeypatch.setattr(shadow, name, spy_m)
    asyncio.run(shadow.async_run(coord, NOW, _no_prices_view()))
    assert shadow.last_failure["reason"] == "no_prices"
    assert shadow.last_failure["price_state"] == "none"
    assert shadow.diagnostics()["last_failure"]["price_state"] == "none"
    assert calls == []
    price_coord = make_price_coordinator()
    price_coord.ems_shadow = shadow
    assert attrs_of("import_price", price_coord)["price_source"] == "none"


def test_other_skip_reasons_keep_the_failure_shape(monkeypatch):
    coord = _coordinator()
    shadow = coord.ems_shadow
    delays = []
    monkeypatch.setattr(
        ems_runner,
        "async_call_later",
        lambda hass, delay, action: delays.append(delay) or (lambda: None),
    )
    asyncio.run(shadow.async_run(coord, NOW, _view(pv_available=False)))
    assert shadow.last_failure == {
        "at": NOW.isoformat(),
        "status": "skipped",
        "reason": "no_forecast",
        "input_reason": "no_forecast",
    }
    assert shadow._skip_streak == 1
    assert delays == [ems_runner.SKIP_RETRY_SECONDS] == [30]


def test_no_prices_skip_keeps_the_retry_and_streak(monkeypatch):
    coord = _coordinator()
    shadow = coord.ems_shadow
    delays = []
    monkeypatch.setattr(
        ems_runner,
        "async_call_later",
        lambda hass, delay, action: delays.append(delay) or (lambda: None),
    )
    asyncio.run(shadow.async_run(coord, NOW, _no_prices_view()))
    assert shadow._skip_streak == 1
    assert delays == [30]


def test_skipped_round_after_a_plan_round_clears_the_ev_plan():
    coord = _coordinator()
    shadow = coord.ems_shadow
    shadow._ev_plan = (NOW, (1.0,) * 4)  # a plan held from an earlier round
    shadow.ev_view = object()
    asyncio.run(shadow.async_run(coord, NOW, _no_prices_view()))
    assert shadow.last_failure["status"] == "skipped"
    assert shadow._ev_plan is None
    assert shadow.ev_view is None


def test_successful_rounds_leave_last_failure_null():
    coord = _coordinator()
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    block = coord.ems_shadow.diagnostics()
    assert block["last_status"] == "ok"
    assert block["last_failure"] is None


@pytest.mark.parametrize("status", ["timeout", "infeasible", "error", "no_solver"])
def test_failed_solver_round_is_kept_after_a_success(status, monkeypatch):
    coord = _coordinator()
    shadow = coord.ems_shadow
    real_step = shadow.loop.step
    forced = {"on": True}

    def step(now, inputs, *rest):
        if forced["on"]:
            return ems_runner.PlannerOutcome(None, status, 1.0, "quarter")
        return real_step(now, inputs, *rest)

    monkeypatch.setattr(shadow.loop, "step", step)
    asyncio.run(shadow.async_run(coord, NOW, _view()))
    expected = {
        "at": NOW.isoformat(),
        "status": status,
        "reason": "quarter",
        "input_reason": "ok",
    }
    assert shadow.last_failure == expected
    forced["on"] = False
    asyncio.run(shadow.async_run(coord, NOW + timedelta(minutes=15), _view()))
    block = shadow.diagnostics()
    assert block["last_status"] == "ok"
    assert block["last_failure"] == expected


def test_idle_round_never_records_a_failure(monkeypatch):
    coord = _coordinator()
    shadow = coord.ems_shadow
    monkeypatch.setattr(
        shadow.loop,
        "step",
        lambda now, inputs, *rest: ems_runner.PlannerOutcome(None, "idle", 0.0, "idle"),
    )
    asyncio.run(shadow.async_run(coord, NOW, _view()))
    assert shadow.last_failure is None


def test_suspend_edge_reset_keeps_last_failure(monkeypatch):
    coord = _coordinator()
    shadow = coord.ems_shadow
    asyncio.run(shadow.async_run(coord, NOW, _no_prices_view()))
    asyncio.run(shadow.async_run(coord, NOW, _view()))
    failure = dict(shadow.last_failure)
    shadow.suspended = True
    monkeypatch.setattr(ems_runner, "lp_suspended_now", lambda c: False)
    shadow.sync_suspension(coord)
    assert shadow.last_outcome is None
    assert shadow.last_failure == failure


@pytest.mark.parametrize("suspended", [True, False])
def test_boiler_write_runs_in_the_cycle_fallback_only_while_suspended(
    monkeypatch, suspended
):
    coord = _coordinator()
    shadow = coord.ems_shadow
    calls = []

    async def spy(coordinator, now, inputs, outcome, fallback_only=False):
        calls.append(fallback_only)

    monkeypatch.setattr(shadow, "_write_boiler", spy)
    monkeypatch.setattr(ems_runner, "lp_suspended_now", lambda c: suspended)
    asyncio.run(shadow.async_run(coord, NOW, _view()))
    assert calls == [suspended]


def test_refresh_hook_is_wired_after_dispatch():
    src = Path(ems_runner.__file__).with_name("coordinator.py").read_text()
    assert "self.ems_shadow = ShadowRunner()" in src
    assert src.index("await self._async_dispatch(control, now)") < src.index(
        "await self._async_run_shadow("
    )


def _forbidden_hits(source: str) -> list[str]:
    hits = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            parts = (node.module or "").split(".")
            names = [a.name for a in node.names]
            if (set(parts) | set(names)) & FORBIDDEN_MODULES:
                hits.append(ast.unparse(node))
        elif isinstance(node, ast.Import):
            for a in node.names:
                if set(a.name.split(".")) & FORBIDDEN_MODULES:
                    hits.append(ast.unparse(node))
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            hits.append(node.id)
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_NAMES:
            hits.append(node.attr)
    return hits


def test_runner_imports_no_send_module():
    assert _forbidden_hits(RUNNER.read_text()) == []


def test_architecture_check_detects_send_imports():
    assert _forbidden_hits("from .dispatch import x")
    assert _forbidden_hits("from . import alphaess_adapter")
    assert _forbidden_hits("import custom_components.x.control")
    assert _forbidden_hits("c._async_send_locked()")


def test_default_runner_solves_the_refresh_view_with_the_real_lp():
    coord = _coordinator()
    coord.ems_shadow = ems_runner.ShadowRunner()
    out = asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    assert out is not None and out.status == "ok"
    assert out.plan is not None


def test_tariff_prices_uses_the_adapter():
    from custom_components.alpha_ems_manager.ems.tariffs import (
        options_from_config,
        priced_intervals,
    )

    cfg = SimpleNamespace(
        **{
            **CONFIG_FIELDS,
            "tariff_rules_from": "2027-01-01",
            "energy_tax_eur_kwh": 0.088,
        }
    )
    first = datetime(2027, 1, 1, tzinfo=TZ).astimezone(ems_runner.UTC)
    starts = [first + timedelta(minutes=15 * i) for i in range(3)]
    market = [0.05, None, 0.05]
    by_start = {
        at: SimpleNamespace(market_price_eur_kwh=m)
        for at, m in zip(starts, market, strict=True)
    }
    finished_imp, finished_exp = [0.3, 0.4, 0.5], [0.1, 0.2, 0.3]
    imp, exp = ems_runner._tariff_prices(
        cfg,
        SimpleNamespace(tz=TZ),
        first,
        by_start,
        finished_imp,
        finished_exp,
    )
    assert imp[0] == pytest.approx(0.18513, abs=1e-9)
    assert exp[0] == pytest.approx(0.0682, abs=1e-9)
    assert (imp[1], exp[1]) == (0.4, 0.2)
    assert (imp, exp) == priced_intervals(
        market, starts, options_from_config(cfg), TZ, finished_imp, finished_exp
    )


def test_tariff_options_passes_floor_and_fee():
    opts = ems_runner._tariff_options(
        SimpleNamespace(
            **{**CONFIG_FIELDS, "tariff_rules_from": "2026-01-01"},
            export_floor_eur_kwh=0.03,
            feed_in_fee_eur_kwh=0.01,
        )
    )
    assert opts is not None
    assert opts.export_floor_eur_kwh == 0.03
    assert opts.feed_in_fee_eur_kwh == 0.01


def _tax_cfg(rules_from: str, tax=None):
    return SimpleNamespace(
        **{**CONFIG_FIELDS, "tariff_rules_from": rules_from, "energy_tax_eur_kwh": tax}
    )


def _tax_warnings(caplog) -> int:
    return sum("tariff fields not yet confirmed" in r.message for r in caplog.records)


def _statutory_tax_missing(monkeypatch):
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems.tariffs import from_options
    from custom_components.alpha_ems_manager.ems.tariffs.rules import (
        DUTCH_RULES,
        MISSING,
        RuleValue,
    )

    gap = RuleValue(None, MISSING, "not published")
    rules = replace(
        DUTCH_RULES,
        years=tuple(replace(y, energy_tax_eur_kwh=gap) for y in DUTCH_RULES.years),
    )
    real = from_options.config_rule_statuses
    monkeypatch.setattr(
        ems_runner, "config_rule_statuses", lambda c, d, _r=None: real(c, d, rules)
    )


def test_tariff_fields_warning_silent_when_all_confirmed(caplog, monkeypatch):
    from custom_components.alpha_ems_manager.ems.tariffs.rule_status import FieldStatus

    monkeypatch.setattr(ems_runner, "_tariff_fields_warned_on", None)
    ok = (FieldStatus("vat", "confirmed", 0.21, "x"),)
    monkeypatch.setattr(ems_runner, "config_rule_statuses", lambda c, d, _r=None: ok)
    with caplog.at_level("WARNING", logger=ems_runner.__name__):
        ems_runner._warn_tariff_fields(_tax_cfg(""), NOW, TZ)
    assert _tax_warnings(caplog) == 0


def test_tariff_fields_warning_once_per_local_day_names_fields(caplog, monkeypatch):
    monkeypatch.setattr(ems_runner, "_tariff_fields_warned_on", None)
    _statutory_tax_missing(monkeypatch)
    cfg = _tax_cfg("")
    with caplog.at_level("WARNING", logger=ems_runner.__name__):
        ems_runner._warn_tariff_fields(cfg, NOW, TZ)
        assert _tax_warnings(caplog) == 1
        assert "energy_tax_eur_kwh (missing)" in caplog.text
        ems_runner._warn_tariff_fields(cfg, NOW + timedelta(hours=1), TZ)
        assert _tax_warnings(caplog) == 1
        ems_runner._warn_tariff_fields(cfg, NOW + timedelta(days=1), TZ)
        assert _tax_warnings(caplog) == 2


def test_tariff_fields_warning_skips_overridden_energy_tax(caplog, monkeypatch):
    monkeypatch.setattr(ems_runner, "_tariff_fields_warned_on", None)
    _statutory_tax_missing(monkeypatch)
    with caplog.at_level("WARNING", logger=ems_runner.__name__):
        ems_runner._warn_tariff_fields(_tax_cfg("", 0.0916), NOW, TZ)
    assert "energy_tax_eur_kwh" not in caplog.text


def _limits_after_a_shadow_run():
    coord = _coordinator()
    selector = ems_runner.LiveSelector()
    coord.ems_shadow.non_steerable_source = selector
    assert selector.plan_limits is None
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    return selector


def test_shadow_run_hands_plan_limits_to_the_live_selector():
    limits = _limits_after_a_shadow_run().plan_limits
    assert limits is not None
    # #2393: the problem's charge bound carries the planner headroom margin; the
    # selector checks plans against the same bound the planner used.
    assert limits.max_charge_kw == pytest.approx(
        5.0 * (1.0 - CHARGE_POWER_MARGIN_FRACTION)
    )
    assert limits.max_discharge_kw == 5.0
    assert limits.soc_max_kwh > limits.soc_min_kwh > 0


def test_live_select_counts_a_check_plan_violation_after_a_shadow_run():
    from custom_components.alpha_ems_manager.ems.optimizer.result import (
        ObjectiveBreakdown,
        PlanResult,
        StepPlan,
    )
    from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome

    selector = _limits_after_a_shadow_run()
    # 2 kWh in a quarter is 8 kW, above the 5 kW charge limit.
    step = StepPlan(0, 2.0, 0.0, 2.0, 0.0, 0.0, 0.0, 0.0, 5.0, 0.0)
    plan = PlanResult(
        "optimal", 0.0, ObjectiveBreakdown(0, 0, 0, 0, 0, 0), (step,), 5.0, 0.0, 0.0
    )
    outcome = PlannerOutcome(plan=plan, status="ok", solve_ms=1.0, trigger="x")
    selector.select("ems_lp", outcome, NOW)
    assert selector.non_steerable.violations_by_code == {"battery_charge_limit": 1}
    assert selector.non_steerable.steerable_quarters == 0


def test_coordinator_wires_the_selector_as_the_non_steerable_source():
    source = Path(ems_runner.__file__).with_name("coordinator.py").read_text()
    assert "self.ems_shadow.non_steerable_source = self.ems_live" in source
