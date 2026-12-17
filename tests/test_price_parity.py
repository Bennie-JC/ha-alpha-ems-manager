"""Optimizer, sensors and ledger price the same quarters identically (#1409).

All data is invented. One window crosses 2026-12-31 -> 2027-01-01 and one
synthetic supplier changes its terms at the turn of the year: margin, feed-in
compensation (markup plus a conditional bonus, already folded in by the
profile resolver), a per-kWh fee and a fixed monthly fee. The import and export
price of every quarter must be equal on the three paths:

* optimizer: ``ems_runner._tariff_options`` + ``priced_intervals``;
* sensors: ``AlphaEmsCoordinator.priced_quarters``;
* ledger: ``AlphaEmsCoordinator._prices_for_day``.

The net-metering cap is applied on top of these prices and is outside parity.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.prices.types import PriceDay
from custom_components.alpha_ems_manager.ems.tariffs import priced_intervals
from custom_components.alpha_ems_manager.ems_runner import _tariff_options
from custom_components.alpha_ems_manager.ems_runtime import registry_notice

TZ = ZoneInfo("Europe/Amsterdam")
STEP = timedelta(minutes=15)
# Eight quarters from 23:00 local: the first four on 2026-12-31, the last four
# on 2027-01-01.
FIRST = datetime(2026, 12, 31, 22, 0, tzinfo=UTC)  # 23:00 local
COUNT = 8  # 23:00-24:00 local on 2026-12-31 and 00:00-01:00 on 2027-01-01
MARKET = (0.10, 0.08, 0.05, 0.02, 0.06, 0.09, 0.12, 0.20)
SENTINEL = 9.99  # the forecast's own final price; priced options must not use it

P_OLD = SimpleNamespace(valid_from=date(2026, 1, 1))
P_NEW = SimpleNamespace(valid_from=date(2027, 1, 1))


def _terms(margin: float, compensation: float, fee: float) -> SimpleNamespace:
    # compensation = markup 0.004 + a confirmed conditional bonus
    return SimpleNamespace(
        purchase_margin=margin,
        feed_in_compensation=compensation,
        feed_in_fee_per_kwh=fee,
        feed_in_fee_fixed_month_eur=1.5,
        feed_in_floor_fraction=0.0,
        missing=(),
    )


TERMS = {
    P_OLD.valid_from: _terms(0.011, 0.004 + 0.006, 0.003),
    P_NEW.valid_from: _terms(0.020, 0.004 + 0.012, 0.005),
}


@pytest.fixture
def supplier(monkeypatch):
    def timeline(cfg, tz):
        def resolutions(starts):
            return [
                SimpleNamespace(
                    profile=P_NEW
                    if s.astimezone(tz).date() >= P_NEW.valid_from
                    else P_OLD
                )
                for s in starts
            ]

        return SimpleNamespace(
            resolutions=resolutions, local_date=lambda s: s.astimezone(tz).date()
        )

    monkeypatch.setattr(registry_notice, "resolve_timeline", timeline)
    monkeypatch.setattr(
        registry_notice, "profile_terms_excl_vat", lambda p: TERMS[p.valid_from]
    )
    monkeypatch.setattr(
        coordinator_module, "price_unavailable_reason", lambda c, **_: None
    )
    previous = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(TZ)
    yield
    dt_util.set_default_time_zone(previous)


def _config() -> SimpleNamespace:
    return SimpleNamespace(
        tariff_rules_from="2027-01-01",
        energy_tax_eur_kwh=0.10,
        feed_in_fee_eur_kwh=0.0,
        supplier_id="acme",
        contract_id="flex",
    )


class _Store:
    def __init__(self, days: dict[date, PriceDay]) -> None:
        self._days = days

    def days(self) -> list[date]:
        return sorted(self._days)

    def get_day(self, day: date) -> PriceDay | None:
        return self._days.get(day)


def _starts() -> list[datetime]:
    return [FIRST + STEP * i for i in range(COUNT)]


def _state() -> SimpleNamespace:
    """A coordinator stand-in: forecasts, store and config; real methods."""
    starts = _starts()
    by_day: dict[date, list[tuple[int, datetime, float]]] = {}
    for start, market in zip(starts, MARKET, strict=True):
        local = start.astimezone(TZ)
        index = local.hour * 4 + local.minute // 15
        by_day.setdefault(local.date(), []).append((index, start, market))
    forecasts = {
        day: SimpleNamespace(
            intervals=[
                SimpleNamespace(
                    index=index,
                    start_utc=start,
                    market_price_eur_kwh=market,
                    import_price_eur_kwh=SENTINEL,
                    export_price_eur_kwh=SENTINEL,
                )
                for index, start, market in rows
            ]
        )
        for day, rows in by_day.items()
    }
    days = {
        day: PriceDay(
            day=day,
            source="invented",
            prices=tuple((start, market) for _, start, market in rows),
            complete=False,
        )
        for day, rows in by_day.items()
    }
    state = SimpleNamespace(
        config=_config(),
        price_forecasts=forecasts,
        price_store=_Store(days),
        price_service=object(),
        priced_quarters_error=None,
        _priced_quarters_cache=None,
    )
    state._own_prices_active = lambda: AlphaEmsCoordinator._own_prices_active(state)
    # Holes are filled from the store; that is outside price parity.
    state._fill_price_holes_from_store = lambda day, buy, sell: None
    return state


def _optimizer_path(state) -> dict[datetime, tuple[float, float]]:
    options = _tariff_options(state.config, TZ, _starts())
    buy, sell = priced_intervals(
        list(MARKET), _starts(), options, TZ, [SENTINEL] * COUNT, [SENTINEL] * COUNT
    )
    return {s: (b, e) for s, b, e in zip(_starts(), buy, sell, strict=True)}


def _sensor_path(state) -> dict[datetime, tuple[float, float]]:
    rows = AlphaEmsCoordinator.priced_quarters(state)
    return {start: (imp, exp) for start, _m, imp, exp in rows}


def _ledger_path(state) -> dict[datetime, tuple[float, float]]:
    out: dict[datetime, tuple[float, float]] = {}
    for day, forecast in state.price_forecasts.items():
        buy, sell, _basis = AlphaEmsCoordinator._prices_for_day(state, day, 96)
        for interval in forecast.intervals:
            out[interval.start_utc] = (buy[interval.index], sell[interval.index])
    return out


def test_window_crosses_the_year_and_the_supplier_terms_change(supplier) -> None:
    state = _state()
    assert sorted(state.price_forecasts) == [date(2026, 12, 31), date(2027, 1, 1)]
    opts = _tariff_options(state.config, TZ, _starts())
    assert [row[0] for row in opts.profile_terms] == [
        P_OLD.valid_from,
        P_NEW.valid_from,
    ]


def test_three_paths_price_every_quarter_identically(supplier) -> None:
    state = _state()
    optimizer = _optimizer_path(state)
    sensor = _sensor_path(state)
    ledger = _ledger_path(state)

    assert set(optimizer) == set(sensor) == set(ledger) == set(_starts())
    for start in _starts():
        assert sensor[start] == pytest.approx(optimizer[start]), start
        assert ledger[start] == pytest.approx(optimizer[start]), start
        assert SENTINEL not in ledger[start]


def test_supplier_terms_reach_the_prices_on_both_sides_of_the_turn(supplier) -> None:
    """The two profiles give different prices; neither equals the plain path."""
    state = _state()
    ledger = _ledger_path(state)
    plain_state = _state()
    plain_state.config = SimpleNamespace(
        tariff_rules_from="2027-01-01",
        energy_tax_eur_kwh=0.10,
        feed_in_fee_eur_kwh=0.0,
    )
    plain = _ledger_path(plain_state)
    for start in _starts():
        assert ledger[start] != pytest.approx(plain[start]), start
    # From 2027-01-01 the 2027 rules apply: the export of the first quarter of
    # the new profile is market + compensation - per-kWh fee (the fixed monthly
    # fee is never part of a per-kWh price).
    assert ledger[_starts()[4]][1] == pytest.approx(MARKET[4] + 0.016 - 0.005, abs=1e-9)
