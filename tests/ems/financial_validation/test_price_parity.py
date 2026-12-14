"""Runner, sensors and ledger agree on the all-in price per quarter (#1491).

All data is invented. One market series crosses 2026-12-31 -> 2027-01-01 and
one config (energy tax, per-kWh feed-in fee, supplier terms that change at the
turn of the year) is priced by the three consumers:

* runner: ``ems_runner._tariff_options`` + ``priced_intervals``;
* sensors: the pure ``AllInPriceService.quarters``;
* ledger: ``capture_day_prices`` pairs fed to ``baseline_step`` and
  ``net_return``. ``AlphaEmsCoordinator._prices_for_day`` is pinned against the
  runner in ``tests/test_price_parity.py`` (it needs the coordinator rig).

On top of the per-quarter agreement, VAT is applied exactly once:
``import = (market + margin + energy tax) * (1 + vat)`` and the feed-in price
carries no VAT. The net-metering cap is outside parity.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.ems.insight.accounting import (
    StepFlow,
    baseline_step,
    net_return,
)
from custom_components.alpha_ems_manager.ems.tariffs import priced_intervals
from custom_components.alpha_ems_manager.ems.tariffs.all_in import AllInPriceService
from custom_components.alpha_ems_manager.ems.tariffs.rules import DUTCH_RULES
from custom_components.alpha_ems_manager.ems_insight_inputs import capture_day_prices
from custom_components.alpha_ems_manager.ems_runner import _tariff_options
from custom_components.alpha_ems_manager.ems_runtime import registry_notice

TZ = ZoneInfo("Europe/Amsterdam")
STEP = timedelta(minutes=15)
FIRST = datetime(2026, 12, 31, 22, 0, tzinfo=UTC)  # 23:00 local
MARKET = (0.10, 0.08, 0.05, 0.02, 0.06, 0.09, 0.12, 0.20)
COUNT = len(MARKET)
SENTINEL = 9.99  # the forecast's own final price: priced options must not use it
VAT = DUTCH_RULES.vat.value
ENERGY_TAX = 0.10
USER_FEE = 0.0

P_OLD = SimpleNamespace(valid_from=date(2026, 1, 1))
P_NEW = SimpleNamespace(valid_from=date(2027, 1, 1))
# (margin, feed-in compensation, per-kWh fee), all excl. VAT
TERMS = {
    P_OLD.valid_from: (0.011, 0.010, 0.003),
    P_NEW.valid_from: (0.020, 0.016, 0.005),
}


def _starts() -> list[datetime]:
    return [FIRST + STEP * i for i in range(COUNT)]


def _terms_of(profile) -> SimpleNamespace:
    margin, comp, fee = TERMS[profile.valid_from]
    return SimpleNamespace(
        purchase_margin=margin,
        feed_in_compensation=comp,
        feed_in_fee_per_kwh=fee,
        feed_in_fee_fixed_month_eur=1.5,
        feed_in_floor_fraction=0.0,
        missing=(),
    )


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
    monkeypatch.setattr(registry_notice, "profile_terms_excl_vat", _terms_of)
    previous = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(TZ)
    yield
    dt_util.set_default_time_zone(previous)


def _config() -> SimpleNamespace:
    return SimpleNamespace(
        tariff_rules_from="2027-01-01",
        energy_tax_eur_kwh=ENERGY_TAX,
        feed_in_fee_eur_kwh=USER_FEE,
        supplier_id="acme",
        contract_id="flex",
    )


def _runner_path(cfg) -> dict[datetime, tuple[float, float]]:
    options = _tariff_options(cfg, TZ, _starts())
    buy, sell = priced_intervals(
        list(MARKET), _starts(), options, TZ, [SENTINEL] * COUNT, [SENTINEL] * COUNT
    )
    return {s: (b, e) for s, b, e in zip(_starts(), buy, sell, strict=True)}


def _sensor_path(cfg) -> dict[datetime, tuple[float, float]]:
    options = _tariff_options(cfg, TZ, _starts())
    rows = AllInPriceService.quarters(list(MARKET), _starts(), options, TZ)
    return {q.start: (q.import_price, q.export_price) for q in rows}


def _ledger_path(cfg) -> dict[datetime, tuple[float, float]]:
    """Pairs as the ledger stores them: ``capture_day_prices`` of final prices."""
    sensor = _sensor_path(cfg)
    by_day: dict[date, list] = {}
    for start, (imp, exp) in sensor.items():
        by_day.setdefault(start.astimezone(TZ).date(), []).append(
            SimpleNamespace(
                start_utc=start,
                import_price_eur_kwh=imp,
                export_price_eur_kwh=exp,
            )
        )
    forecasts = {d: SimpleNamespace(intervals=iv) for d, iv in by_day.items()}
    store: dict[date, dict[datetime, tuple[float, float]]] = {}
    capture_day_prices(store, forecasts, TZ)
    return {start: pair for day in store.values() for start, pair in day.items()}


def _flows() -> list[StepFlow]:
    """Synthetic flows: the battery discharges on even steps, charges on odd."""
    rows = []
    for i, start in enumerate(_starts()):
        load, pv = (0.4, 0.0) if i % 2 == 0 else (0.1, 0.5)
        rows.append(
            StepFlow(
                start=start,
                dt_h=0.25,
                load_kwh=load,
                pv_kwh=pv,
                grid_import_kwh=0.1 if i % 2 == 0 else 0.0,
                grid_export_kwh=0.0 if i % 2 == 0 else 0.1,
                throughput_dc_kwh=0.1,
                soc_end_kwh=2.0 + 0.1 * i,
                discharge_dc_kwh=0.05,
            )
        )
    return rows


def _net(pairs: dict[datetime, tuple[float, float]]):
    prices = [pairs[s] for s in _starts()]
    return net_return(_flows(), prices, 0.01, 2.0, 0.15)


def test_runner_sensor_and_ledger_agree_per_quarter(supplier) -> None:
    cfg = _config()
    runner, sensor, ledger = _runner_path(cfg), _sensor_path(cfg), _ledger_path(cfg)
    assert set(runner) == set(sensor) == set(ledger) == set(_starts())
    for start in _starts():
        for other in (sensor, ledger):
            assert other[start][0] == pytest.approx(runner[start][0], abs=1e-9)
            assert other[start][1] == pytest.approx(runner[start][1], abs=1e-9)
        assert SENTINEL not in runner[start]


def test_vat_is_applied_exactly_once(supplier) -> None:
    cfg = _config()
    for path in (_runner_path, _sensor_path, _ledger_path):
        prices = path(cfg)
        for i, start in enumerate(_starts()):
            margin, comp, fee = TERMS[
                (
                    P_NEW if start.astimezone(TZ).date() >= P_NEW.valid_from else P_OLD
                ).valid_from
            ]
            imp, exp = prices[start]
            assert imp == pytest.approx(
                (MARKET[i] + margin + ENERGY_TAX) * (1 + VAT), abs=1e-9
            ), (path.__name__, start)
            if start.astimezone(TZ).date() >= P_NEW.valid_from:
                # Feed-in carries no VAT.
                assert exp == pytest.approx(MARKET[i] + comp - fee, abs=1e-9), (
                    path.__name__,
                    start,
                )


def test_ledger_net_return_equals_sensor_net_return(supplier) -> None:
    cfg = _config()
    sensor, ledger = _sensor_path(cfg), _ledger_path(cfg)
    a, b = _net(sensor), _net(ledger)
    for field in ("import_saving_eur", "export_gain_eur", "wear_eur", "total_eur"):
        assert getattr(b, field) == pytest.approx(getattr(a, field), abs=1e-9)
    # The amounts are not trivially zero, and match a hand computation.
    expected_import = 0.0
    expected_export = 0.0
    for flow in _flows():
        base_imp, base_exp = baseline_step(flow, sensor[flow.start])
        imp_price, exp_price = sensor[flow.start]
        expected_import += (base_imp - flow.grid_import_kwh) * imp_price
        expected_export += (flow.grid_export_kwh - base_exp) * exp_price
    assert a.import_saving_eur == pytest.approx(expected_import, abs=1e-9)
    assert a.export_gain_eur == pytest.approx(expected_export, abs=1e-9)
    assert a.import_saving_eur != 0.0 or a.export_gain_eur != 0.0


def test_a_vat_free_import_would_change_the_ledger_amount(supplier) -> None:
    """Control: the euro amount depends on the VAT-inclusive import price."""
    cfg = _config()
    ledger = _ledger_path(cfg)
    no_vat = {s: (imp / (1 + VAT), exp) for s, (imp, exp) in ledger.items()}
    assert _net(no_vat).total_eur != pytest.approx(_net(ledger).total_eur)
