"""One AllInPriceService for sensors, LP and steering inputs (#1159).

All data is invented: one synthetic UTC day, rules from 2027-01-01 (the day sits
in 2030), energy tax 0.10, VAT 21 %, feed-in fee 0.02.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.prices.types import PriceDay
from custom_components.alpha_ems_manager.ems.tariffs import from_options
from custom_components.alpha_ems_manager.ems.tariffs.all_in import AllInPriceService
from custom_components.alpha_ems_manager.ems.tariffs.rules import DUTCH_RULES
from custom_components.alpha_ems_manager.ems_runner import (
    _tariff_options,
    _tariff_prices,
)

DAY = date(2030, 1, 10)
FIRST = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
STEP = timedelta(minutes=15)
STARTS = [FIRST + STEP * i for i in range(96)]
# A non-flat synthetic day with a negative and a zero quarter.
MARKET = [
    round(0.02 + 0.001 * (i % 24) - (0.05 if i == 40 else 0), 4) for i in range(96)
]
MARKET[41] = 0.0
TOL = 1e-9


class FakeStore:
    def __init__(self) -> None:
        self.day = PriceDay(
            day=DAY,
            source="invented",
            prices=tuple(zip(STARTS, MARKET, strict=True)),
            complete=True,
        )

    def fetched_at(self, day: date):
        return None

    def days(self) -> list[date]:
        return [DAY]

    def get_day(self, day: date) -> PriceDay | None:
        return self.day if day == DAY else None


def make_config() -> SimpleNamespace:
    return SimpleNamespace(
        tariff_rules_from="2027-01-01",
        energy_tax_eur_kwh=0.10,
        feed_in_fee_eur_kwh=0.02,
    )


def make_state() -> SimpleNamespace:
    state = SimpleNamespace(
        price_store=FakeStore(),
        price_service=object(),
        _own_prices_active=lambda: True,
        config=make_config(),
        price_own_rejected={},
        _price_index_resolver=lambda day, tz: (
            lambda at: (
                int((at - FIRST) / STEP) if FIRST <= at < FIRST + 96 * STEP else None
            )
        ),
    )
    state._all_in_forecast = lambda f, tz: AlphaEmsCoordinator._all_in_forecast(
        state, f, tz
    )
    return state


def sensor_rows(state):
    return AlphaEmsCoordinator.priced_quarters(state)


def lp_series(state):
    """The import and export lists the runner builds for the LP (re-pricing)."""
    by_start = {
        s: SimpleNamespace(market_price_eur_kwh=m)
        for s, m in zip(STARTS, MARKET, strict=True)
    }
    zero = [0.0] * 96
    imp, exp = _tariff_prices(
        state.config, SimpleNamespace(tz=UTC), FIRST, by_start, zero, zero
    )
    return list(imp), list(exp)


def own_forecast(state):
    forecast = AlphaEmsCoordinator._own_price_forecast(
        state, DAY, UTC, FIRST + timedelta(hours=1)
    )
    assert forecast is not None
    return forecast


def service_rows(state):
    return AllInPriceService.quarters(
        MARKET, STARTS, _tariff_options(state.config), UTC
    )


@pytest.fixture(autouse=True)
def utc_default(monkeypatch):
    from custom_components.alpha_ems_manager import coordinator as module

    monkeypatch.setattr(
        module, "dt_util", SimpleNamespace(get_default_time_zone=lambda: UTC)
    )


def test_sensors_lp_and_steering_equal_the_service_within_1e9():
    state = make_state()
    rows = service_rows(state)
    sensors = sensor_rows(state)
    lp_imp, lp_exp = lp_series(state)
    forecast = own_forecast(state)
    assert len(sensors) == len(lp_imp) == len(forecast.intervals) == 96
    for k, row in enumerate(rows):
        assert sensors[k][0] == row.start
        assert sensors[k][1] == pytest.approx(row.market, abs=TOL)
        assert sensors[k][2] == pytest.approx(row.import_price, abs=TOL)
        assert sensors[k][3] == pytest.approx(row.export_price, abs=TOL)
        assert lp_imp[k] == pytest.approx(row.import_price, abs=TOL)
        assert lp_exp[k] == pytest.approx(row.export_price, abs=TOL)
        interval = forecast.intervals[k]
        assert interval.import_price_eur_kwh == pytest.approx(row.import_price, abs=TOL)
        assert interval.export_price_eur_kwh == pytest.approx(row.export_price, abs=TOL)


def test_lp_does_not_apply_tariff_twice_on_the_all_in_forecast():
    state = make_state()
    forecast = own_forecast(state)
    by_start = {i.start_utc: i for i in forecast.intervals}
    imp = [by_start[s].import_price_eur_kwh for s in STARTS]
    exp = [by_start[s].export_price_eur_kwh for s in STARTS]
    # The forecast already carries all-in prices; the market price stays raw.
    assert by_start[STARTS[0]].market_price_eur_kwh == pytest.approx(MARKET[0])
    imp2, exp2 = _tariff_prices(
        state.config, SimpleNamespace(tz=UTC), FIRST, by_start, imp, exp
    )
    assert list(imp2) == pytest.approx(imp, abs=TOL)
    assert list(exp2) == pytest.approx(exp, abs=TOL)
    # Worked by hand for quarter 0 (market 0.02): (0.02 + 0.015 + 0.10) * 1.21
    # for import and 0.02 + 0.0182 - 0.02 for export, applied once, never twice.
    assert imp[0] == pytest.approx(0.16335, abs=TOL)
    assert exp[0] == pytest.approx(0.0182, abs=TOL)


def test_a_consumer_with_its_own_variant_breaks_the_contract(monkeypatch):
    """Every consumer must move when the service moves; a private copy would not."""
    state = make_state()
    before_sensor = sensor_rows(state)[0][2]
    before_lp = lp_series(state)[0][0]
    before_forecast = own_forecast(state).intervals[0].import_price_eur_kwh

    # The service and the LP adapter share one core, ``_price_segments``.
    real = from_options._price_segments

    def shifted(market, starts, options, tz, rules=DUTCH_RULES):
        buy, sell, flags = real(market, starts, options, tz, rules)
        return [b + 1.0 for b in buy], [s + 1.0 for s in sell], flags

    monkeypatch.setattr(from_options, "_price_segments", shifted)
    state2 = make_state()
    assert sensor_rows(state2)[0][2] == pytest.approx(before_sensor + 1.0, abs=TOL)
    assert lp_series(state2)[0][0] == pytest.approx(before_lp + 1.0, abs=TOL)
    forecast = own_forecast(state2)
    assert forecast.intervals[0].import_price_eur_kwh == pytest.approx(
        before_forecast + 1.0, abs=TOL
    )


def test_without_options_the_forecast_is_unchanged(monkeypatch):
    from custom_components.alpha_ems_manager import coordinator as module

    monkeypatch.setattr(module, "_runner_tariff_options", lambda cfg, *a, **k: None)
    state = make_state()
    forecast = own_forecast(state)
    assert forecast.intervals[0].import_price_eur_kwh == pytest.approx(MARKET[0])


def test_no_production_module_prices_quarters_outside_the_service():
    """Only the service (and the module defining the function) may call it."""
    import pathlib
    import re

    root = pathlib.Path(__file__).parent.parent / "custom_components"
    allowed = {"all_in.py", "from_options.py", "__init__.py"}
    call = re.compile(r"\bprices_for_quarters\(")
    offenders = [
        str(path)
        for path in root.rglob("*.py")
        if path.name not in allowed and call.search(path.read_text())
    ]
    assert offenders == []


def test_extension_prices_go_through_the_service(monkeypatch):
    """The runner's price extension reads the service, not its own variant."""
    from custom_components.alpha_ems_manager import ems_runner

    calls = []
    real = AllInPriceService.prices

    def spy(market, starts, options, tz, *rules):
        calls.append(len(market))
        return real(market, starts, options, tz, *rules)

    monkeypatch.setattr(ems_runner.AllInPriceService, "prices", staticmethod(spy))
    import tests.test_ems_price_fill as fill

    snap = fill._snap(fill._view_with_supplier(20))
    assert len(snap.import_prices) > 20
    assert calls


def test_finance_summary_quarter_prices_equal_the_service(monkeypatch):
    """The run summary hands the finance ledger the service's prices (#1160)."""
    from custom_components.alpha_ems_manager import ems_runner

    state = make_state()
    imp, exp = lp_series(state)
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.net_return = ems_runner.NetReturnAccumulator()
    seen: dict = {}

    def spy(
        now,
        flows,
        soc,
        price,
        tz,
        wear,
        quarter_prices=None,
        baseline=None,
        round_trip_efficiency_percent=None,
        terminal_slope_eur_kwh=None,
        *_later,
    ):
        seen["quarter_prices"] = quarter_prices
        seen["price"] = price
        return None, None

    monkeypatch.setattr(runner.net_return, "add", spy)
    rows = [
        (r.start, r.market, r.import_price, r.export_price) for r in service_rows(state)
    ]
    coordinator = SimpleNamespace(
        read_flows=lambda: None, priced_quarters=lambda: rows, config=None
    )
    runner.feed_net_return(coordinator, FIRST, SimpleNamespace(tz=UTC))
    finance = seen["quarter_prices"]
    sensors = sensor_rows(state)
    assert len(finance) == 96
    for k, row in enumerate(service_rows(state)):
        f_imp, f_exp = finance[row.start]
        assert f_imp == pytest.approx(row.import_price, abs=TOL)
        assert f_exp == pytest.approx(row.export_price, abs=TOL)
        assert f_imp == pytest.approx(sensors[k][2], abs=TOL)
        assert f_exp == pytest.approx(sensors[k][3], abs=TOL)
    assert seen["price"] == pytest.approx((imp[0], exp[0]), abs=TOL)


def test_cost_ledger_capture_equals_the_sensors():
    from custom_components.alpha_ems_manager.ems_insight_inputs import (
        capture_day_prices,
    )

    state = make_state()
    store: dict = {}
    capture_day_prices(store, {DAY: own_forecast(state)}, UTC)
    captured = store[DAY]
    assert len(captured) == 96
    for start, _market, sensor_imp, sensor_exp in sensor_rows(state):
        imp, exp = captured[start]
        assert imp == pytest.approx(sensor_imp, abs=TOL)
        assert exp == pytest.approx(sensor_exp, abs=TOL)


def test_export_basis_is_unchanged_by_the_service_path(monkeypatch):
    from custom_components.alpha_ems_manager import coordinator as module

    state = make_state()
    priced = [i.export_basis for i in own_forecast(state).intervals]
    monkeypatch.setattr(module, "_runner_tariff_options", lambda cfg, *a, **k: None)
    unpriced = [i.export_basis for i in own_forecast(make_state()).intervals]
    assert priced == unpriced
    assert len(priced) == 96
    assert all(priced)
