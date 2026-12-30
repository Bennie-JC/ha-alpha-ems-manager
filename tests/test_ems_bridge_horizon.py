"""The 96 h planning horizon: flag off is unchanged, flag on adds a fallback."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.const import (
    CONF_HORIZON_EXTENDED_ENABLED,
    DEFAULT_HORIZON_EXTENDED_ENABLED,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries

from .test_config_flow import open_options

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _fc(n: int, v: float) -> ForecastSeries:
    p = (v,) * n
    return ForecastSeries(T0, T0, 15, p, p, p)


def _snap(n: int = 384, **kw: Any) -> b.BridgeSnapshot:
    base = {
        "now": T0,
        "soc_kwh": 5.0,
        "battery_capacity_kwh": 10.0,
        "battery_min_soc_percent": 10.0,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 90.0,
        "prices_start": T0,
        "import_prices": (0.3,) * n,
        "export_prices": (0.1,) * n,
        "load_forecast": _fc(n, 0.2),
        "pv_forecast": _fc(n, 0.1),
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def test_flag_off_is_byte_identical() -> None:
    snap = _snap()
    assert snap.horizon_steps == b.MAX_STEPS == 192
    result = b.build_problem_inputs(snap)
    inputs = result.inputs
    assert result.reason == b.OK and inputs is not None
    assert inputs.fallback_problem is None
    assert inputs.problem.steps == 192
    # The same problem as a horizon capped at 192 by the supply of data.
    short = b.build_problem_inputs(_snap(192)).inputs
    assert short is not None
    assert inputs.problem == short.problem
    assert repr(inputs.problem) == repr(short.problem)
    assert inputs.price_set_id == short.price_set_id


def test_flag_on_builds_384_with_a_192_fallback() -> None:
    snap = _snap(horizon_steps=b.MAX_STEPS_EXTENDED)
    inputs = b.build_problem_inputs(snap).inputs
    assert inputs is not None
    assert inputs.problem.steps == 384
    assert inputs.fallback_problem is not None
    assert inputs.fallback_problem.steps == 192
    plain = b.build_problem_inputs(_snap()).inputs
    assert plain is not None
    # The fallback is the problem the flag-off build would have made.
    assert dataclasses.replace(
        inputs.fallback_problem, terminal=None
    ) == dataclasses.replace(plain.problem, terminal=None)
    assert inputs.fallback_problem.terminal is not None
    assert len(inputs.fallback_problem.import_price) == 192


@pytest.mark.parametrize("short", ["prices", "pv", "load"])
def test_shorter_inputs_shorten_the_horizon(short: str) -> None:
    kw: dict[str, Any] = {"horizon_steps": 384}
    if short == "prices":
        kw |= {"import_prices": (0.3,) * 250, "export_prices": (0.1,) * 250}
    elif short == "pv":
        kw["pv_forecast"] = _fc(250, 0.1)
    else:
        kw["load_forecast"] = _fc(250, 0.2)
    result = b.build_problem_inputs(_snap(**kw))
    assert result.reason == b.OK and result.inputs is not None
    assert result.inputs.problem.steps == 250
    assert result.inputs.fallback_problem is not None
    assert result.inputs.fallback_problem.steps == 192


def test_horizon_up_to_192_has_no_fallback() -> None:
    result = b.build_problem_inputs(_snap(150, horizon_steps=384))
    assert result.inputs is not None
    assert result.inputs.problem.steps == 150
    assert result.inputs.fallback_problem is None


def test_too_short_is_still_an_error() -> None:
    assert (
        b.build_problem_inputs(
            _snap(
                horizon_steps=384,
                import_prices=(0.3,) * 7,
                export_prices=(0.1,) * 7,
            )
        ).reason
        == b.NO_PRICES
    )
    assert (
        b.build_problem_inputs(_snap(horizon_steps=384, pv_forecast=_fc(7, 0.1))).reason
        == b.NO_FORECAST
    )


def test_option_default_is_off() -> None:
    assert DEFAULT_HORIZON_EXTENDED_ENABLED is False
    assert CONF_HORIZON_EXTENDED_ENABLED == "horizon_extended_enabled"


async def test_option_default_and_form(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "control")
    markers = {str(m): m for m in result["data_schema"].schema}
    marker = markers[CONF_HORIZON_EXTENDED_ENABLED]
    assert marker.default is not vol.UNDEFINED and marker.default() is False
    before = dict(setup_integration.options)
    defaults = {
        k: m.default() for k, m in markers.items() if m.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, CONF_HORIZON_EXTENDED_ENABLED: True}
    )
    await hass.async_block_till_done()
    assert setup_integration.options[CONF_HORIZON_EXTENDED_ENABLED] is True
    # The flow records a changed value as user-set in ``value_origin``; that
    # bookkeeping key is the only other change.
    assert setup_integration.options["value_origin"] == {
        **before.get("value_origin", {}),
        CONF_HORIZON_EXTENDED_ENABLED: "user",
    }
    for key, old in before.items():
        if key not in (CONF_HORIZON_EXTENDED_ENABLED, "value_origin"):
            assert setup_integration.options[key] == old


def test_extended_load_copy_fallback_is_flagged() -> None:
    from custom_components.alpha_ems_manager import ems_runner as r

    values = tuple(float(i) for i in range(192))
    series = ForecastSeries(T0, T0, 15, values, values, values)
    out, how = r._extended_load(series, 192, T0)
    assert how == r.LOAD_EXTENSION_COPY
    assert out is not None and len(out.p50) == 384
    assert out.p50[192:288] == values[96:] == out.p50[288:]
    # No model data (empty history) falls back the same way.
    assert r._extended_load(series, 192, T0, None, {})[1] == r.LOAD_EXTENSION_COPY
    # A series that does not cover today and tomorrow is left alone.
    assert r._extended_load(series, 200, T0) == (series, None)
    assert r._extended_load(None, 192, T0) == (None, None)


def test_extended_load_uses_the_day_type_model() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner as r

    tz = ZoneInfo("Europe/Brussels")
    today = datetime(2026, 6, 4, tzinfo=tz).date()
    start = datetime(2026, 6, 4, tzinfo=tz).astimezone(UTC)
    vals = (0.5,) * 192
    series = ForecastSeries(T0, start, 15, vals, vals, vals)
    hist = {today - timedelta(days=n): [1.0] * 96 for n in range(1, 10)}
    view = SimpleNamespace(tz=tz, today=today)
    out, how = r._extended_load(series, 192, T0, view, hist)
    assert how == r.LOAD_EXTENSION_DAY_TYPE
    assert out is not None and out.p50[:192] == vals
    assert set(out.p50[192:]) == {1.0}


def test_extended_load_follows_the_holiday_profile() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner as r
    from custom_components.alpha_ems_manager.ems.forecast.holidays import (
        is_dutch_public_holiday,
    )

    tz = ZoneInfo("Europe/Brussels")
    # Day +2 is King's Day (Tuesday 27 April 2027), day +3 a plain workday.
    today = datetime(2027, 4, 25, tzinfo=tz).date()
    assert is_dutch_public_holiday(today + timedelta(days=2))
    assert not is_dutch_public_holiday(today + timedelta(days=3))
    start = datetime(2027, 4, 25, tzinfo=tz).astimezone(UTC)
    vals = (0.7,) * 192
    series = ForecastSeries(T0, start, 15, vals, vals, vals)
    hist = {}
    for n in range(1, 15):
        d = today - timedelta(days=n)
        off = d.weekday() >= 5 or is_dutch_public_holiday(d)
        hist[d] = [0.5 if off else 1.0] * 96
    snapshot = {d: list(v) for d, v in hist.items()}
    view = SimpleNamespace(tz=tz, today=today)
    out, how = r._extended_load(series, 192, T0, view, hist)
    assert how == r.LOAD_EXTENSION_DAY_TYPE
    assert out is not None and out.p50[:192] == vals
    assert set(out.p50[192:288]) == {0.5}
    assert set(out.p50[288:]) == {1.0}
    assert hist == snapshot
    # Too little off-day history: the copy fallback applies.
    thin = {d: v for d, v in hist.items() if d.weekday() < 5}
    assert r._extended_load(series, 192, T0, view, thin)[1] == (r.LOAD_EXTENSION_COPY)


def _learned_record(day, spike_slots, *, ev_reading=True):
    """Synthetic learned day: 1.0 kWh base, plus a 6.0 kWh EV session in the slots."""
    from types import SimpleNamespace

    measured = [7.0 if i in spike_slots else 1.0 for i in range(96)]
    ev = [6.0 if i in spike_slots else 0.0 for i in range(96)]
    if not ev_reading:
        ev = [None if i in spike_slots else 0.0 for i in range(96)]
    return SimpleNamespace(
        day=day,
        interval_count=96,
        measured=measured,
        ev=ev,
        ev_expected=[True] * 96,
        role_kwh={},
    )


def test_extended_load_excludes_an_ev_session_from_the_history() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner as r

    tz = ZoneInfo("Europe/Brussels")
    today = datetime(2026, 6, 4, tzinfo=tz).date()
    start = datetime(2026, 6, 4, tzinfo=tz).astimezone(UTC)
    spike = set(range(40, 44))
    records = [_learned_record(today - timedelta(days=n), spike) for n in range(1, 15)]
    coordinator = SimpleNamespace(
        store=SimpleNamespace(learned_days=lambda before=None: records)
    )
    view = SimpleNamespace(tz=tz, today=today)
    history = r._base_history(coordinator, view, frozenset())
    assert len(history) == 14
    assert all(h[40] == 1.0 for h in history.values())  # EV removed from base
    # Tomorrow's series carries the EV session in the same slots (the old input).
    day = [7.0 if i in spike else 1.0 for i in range(96)]
    vals = tuple([1.0] * 96 + day)
    series = ForecastSeries(T0, start, 15, vals, vals, vals)
    out, how = r._extended_load(series, 192, T0, view, history)
    assert how == r.LOAD_EXTENSION_DAY_TYPE and out is not None
    assert out.p50[192:] == (1.0,) * 192  # no spike on day +2 or +3
    # The old copy would have repeated the EV session on both days.
    copied, how = r._extended_load(series, 192, T0)
    assert how == r.LOAD_EXTENSION_COPY and copied is not None
    assert copied.p50[192 + 40 : 192 + 44] == (7.0,) * 4
    assert copied.p50[288 + 40 : 288 + 44] == (7.0,) * 4


def test_extended_load_ev_gap_in_history_falls_back_flagged() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner as r

    tz = ZoneInfo("Europe/Brussels")
    today = datetime(2026, 6, 4, tzinfo=tz).date()
    start = datetime(2026, 6, 4, tzinfo=tz).astimezone(UTC)
    records = [
        _learned_record(today - timedelta(days=n), {40}, ev_reading=False)
        for n in range(1, 15)
    ]
    coordinator = SimpleNamespace(
        store=SimpleNamespace(learned_days=lambda before=None: records)
    )
    view = SimpleNamespace(tz=tz, today=today)
    history = r._base_history(coordinator, view, frozenset())
    assert all(h[40] is None for h in history.values())  # a gap, never zero-filled
    vals = (0.5,) * 192
    series = ForecastSeries(T0, start, 15, vals, vals, vals)
    _out, how = r._extended_load(series, 192, T0, view, history)
    assert how == r.LOAD_EXTENSION_COPY


# --- #620: no no_prices across midnight when only the remaining day exists ---

AMS = ZoneInfo("Europe/Amsterdam")


def _local_snap(now: datetime, n_prices: int, **kw: Any) -> b.BridgeSnapshot:
    """Prices and forecasts that all start at the quarter of ``now``."""
    p = (0.2,) * 400
    fc = ForecastSeries(now, now, 15, p, p, p)
    base = {
        "now": now,
        "soc_kwh": 5.0,
        "battery_capacity_kwh": 10.0,
        "battery_min_soc_percent": 10.0,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 90.0,
        "prices_start": now,
        "import_prices": tuple(0.2 + 0.01 * (i % 7) for i in range(n_prices)),
        "export_prices": (0.05,) * n_prices,
        "load_forecast": fc,
        "pv_forecast": fc,
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def _quarters_of_local_day(day: datetime) -> int:
    end = day.replace(tzinfo=None) + timedelta(days=1)
    start_utc = day.astimezone(UTC)
    end_utc = end.replace(tzinfo=AMS).astimezone(UTC)
    return (end_utc - start_utc) // timedelta(minutes=15)


@pytest.mark.parametrize("n", [95, 48, 8])
def test_remaining_day_prices_still_plan(n: int) -> None:
    now = datetime(2027, 1, 5, 0, 15, tzinfo=UTC)
    result = b.build_problem_inputs(_local_snap(now, n))
    assert result.reason == b.OK and result.inputs is not None
    assert result.inputs.problem.steps == n
    assert result.inputs.problem.terminal is not None
    assert result.inputs.problem.terminal_basis == "horizon_tail_filled"


def test_floor_boundary_is_eight_quarters() -> None:
    now = datetime(2027, 1, 5, 0, 15, tzinfo=UTC)
    assert b.MIN_STEPS == 8
    assert b.build_problem_inputs(_local_snap(now, 7)).reason == b.NO_PRICES
    assert b.build_problem_inputs(_local_snap(now, 8)).reason == b.OK


def test_forecast_shortens_the_horizon_down_to_the_floor() -> None:
    now = datetime(2027, 1, 5, 0, 15, tzinfo=UTC)
    p = (0.2,) * 20
    short = ForecastSeries(now, now, 15, p, p, p)
    result = b.build_problem_inputs(_local_snap(now, 95, pv_forecast=short))
    assert result.reason == b.OK and result.inputs is not None
    assert result.inputs.problem.steps == 20
    p = (0.2,) * 7
    tiny = ForecastSeries(now, now, 15, p, p, p)
    assert (
        b.build_problem_inputs(_local_snap(now, 95, load_forecast=tiny)).reason
        == b.NO_FORECAST
    )
    p = (0.2,) * 8
    edge = ForecastSeries(now, now, 15, p, p, p)
    edge_result = b.build_problem_inputs(_local_snap(now, 95, load_forecast=edge))
    assert edge_result.inputs is not None and edge_result.inputs.problem.steps == 8


@pytest.mark.parametrize(
    ("day", "quarters"),
    [
        (datetime(2027, 1, 5, tzinfo=AMS), 96),
        (datetime(2027, 3, 28, tzinfo=AMS), 92),
        (datetime(2027, 10, 31, tzinfo=AMS), 100),
    ],
)
@pytest.mark.parametrize("zone", ["utc", "ams"])
def test_midnight_series_plans_on_dst_days(
    day: datetime, quarters: int, zone: str
) -> None:
    assert _quarters_of_local_day(day) == quarters
    midnight = day.astimezone(UTC)
    for elapsed in (0, 1, 2, quarters // 2):
        now = midnight + timedelta(minutes=15 * elapsed)
        if zone == "ams":
            now = now.astimezone(AMS)
        remaining = quarters - elapsed
        result = b.build_problem_inputs(_local_snap(now, remaining))
        assert result.reason == b.OK, (zone, elapsed)
        assert result.inputs is not None
        assert result.inputs.problem.steps == remaining


def _padded_snap(padded_from: int | None, **kw: Any) -> b.BridgeSnapshot:
    from custom_components.alpha_ems_manager.ems.tariffs.year_totals import (
        YearTotals,
    )

    n_sup, n_pad = 8, 4
    n = n_sup + n_pad
    base = {
        "import_prices": (0.31,) * n,
        "export_prices": (0.19,) * n_sup + (0.08,) * n_pad,
        "netting_quarters": (True,) * n_sup,
        "feed_in_prices": (0.19,) * n_sup,
        "year_totals": YearTotals(1000.0, 0.0, "statistics", False),
        "padded_from_index": padded_from,
        "inverter_max_ac_kw": 4.0,
        "load_forecast": _fc(n, 0.2),
        "pv_forecast": _fc(n, 0.1),
    }
    base.update(kw)
    return _snap(n, **base)


def test_padded_quarters_keep_the_extension_export_price() -> None:
    res = b.build_problem_inputs(_padded_snap(8))
    assert res.reason == "ok"
    exp = res.inputs.problem.export_price
    assert len(exp) == 12
    for k in range(8, 12):
        assert exp[k] == pytest.approx(0.08)
        assert exp[k] < 0.31 - 0.0001


def test_without_padded_from_index_the_import_copy_remains() -> None:
    # AC-5 (updated by #4932): without padded_from_index a quarter without a
    # feed-in price is no longer valued at the import price (minus haircut); it
    # keeps its own export price when that is below the import price.
    res = b.build_problem_inputs(_padded_snap(None))
    exp = res.inputs.problem.export_price
    for k in range(8, 12):
        assert exp[k] == pytest.approx(0.08)


def test_padded_quarters_do_not_change_published_quarter_prices() -> None:
    padded = b.build_problem_inputs(_padded_snap(8)).inputs.problem.export_price
    plain = b.build_problem_inputs(_padded_snap(None)).inputs.problem.export_price
    assert padded[:8] == plain[:8]


def test_padded_expensive_later_plans_no_export_or_arbitrage() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    imports = (0.10,) * 4 + (0.31,) * 8
    res = b.build_problem_inputs(_padded_snap(8, import_prices=imports, soc_kwh=9.0))
    plan = solve_plan(res.inputs.problem)
    assert plan.status == "Optimal"
    assert all(s.export_kwh < 1e-6 for s in plan.steps[8:])
