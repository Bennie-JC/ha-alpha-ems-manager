"""Coordinator price paths price each quarter with the profile of its date (#1402).

Goes through the real ``AlphaEmsCoordinator.priced_quarters`` (own price store,
sensors) and ``AlphaEmsCoordinator._all_in_forecast`` (own forecast) with a
window that crosses the 2026/2027 local midnight. The registry is synthetic: one
profile per year with a distinct invented feed-in compensation.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.prices.types import PriceDay
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from custom_components.alpha_ems_manager.price_forecast import (
    PriceForecast,
    PriceInterval,
)

BUNDLED = (
    Path(coordinator_module.__file__).parent
    / "ems"
    / "tariffs"
    / "data"
    / "registry.json"
)
AMS = ZoneInfo("Europe/Amsterdam")
STEP = timedelta(minutes=15)
# 23:30 local on 2026-12-31: two quarters in 2026, two in 2027.
FIRST = datetime(2026, 12, 31, 22, 30, tzinfo=UTC)
STARTS = [FIRST + STEP * i for i in range(4)]
MARKET = 0.10
COMPENSATION_2026 = 0.03
COMPENSATION_2027 = 0.05


def _registry(with_2027: bool = True):
    doc = json.loads(BUNDLED.read_text(encoding="utf-8"))
    base = next(
        p
        for p in doc["profiles"]
        if p["supplier_id"] == "zonneplan" and p["valid_to"] is None
    )
    periods = [("2026-01-01", "2027-01-01", COMPENSATION_2026)]
    if with_2027:
        periods.append(("2027-01-01", None, COMPENSATION_2027))
    profiles = []
    for start, end, markup in periods:
        prof = copy.deepcopy(base)
        prof.update(version=1, valid_from=start, valid_to=end)
        prof["components"] = [
            c for c in prof["components"] if c["kind"] == "feed_in_markup"
        ]
        prof["components"][0].update(value=markup, incl_vat=False, confirmed=True)
        # The mandatory import margin; 0.0 keeps the expected prices.
        prof["components"].append(
            {
                "kind": "purchase_markup",
                "value": 0.0,
                "unit": "eur_per_kwh",
                "incl_vat": False,
                "condition": None,
                "confirmed": True,
            }
        )
        profiles.append(prof)
    doc["profiles"] = profiles
    return load_registry(doc)


def _config() -> SimpleNamespace:
    confirmations = [
        {"version": 1, "valid_from": day, "components": [], "conditions": []}
        for day in ("2026-01-01", "2027-01-01")
    ]
    return SimpleNamespace(
        tariff_rules_from="2026-01-01",
        energy_tax_eur_kwh=0.10,
        supplier_id="zonneplan",
        contract_id="dynamic",
        user_terms={"confirmations": confirmations},
    )


class FakeStore:
    """The reads of the own price store that ``priced_quarters`` uses."""

    def __init__(self) -> None:
        prices = tuple((s, MARKET) for s in STARTS)
        self._days = {
            date(2026, 12, 31): PriceDay(
                day=date(2026, 12, 31),
                source="invented",
                prices=prices[:2],
                complete=False,
            ),
            date(2027, 1, 1): PriceDay(
                day=date(2027, 1, 1),
                source="invented",
                prices=prices[2:],
                complete=False,
            ),
        }

    def days(self) -> list[date]:
        return sorted(self._days)

    def get_day(self, day: date) -> PriceDay | None:
        return self._days.get(day)


@pytest.fixture
def registry(monkeypatch):
    """Install a synthetic registry; the clock stands on 2026-12-31 (local)."""

    def _install(with_2027: bool = True) -> None:
        reg = _registry(with_2027)
        monkeypatch.setattr(registry_notice, "_registry", lambda: reg)
        monkeypatch.setattr(
            registry_notice.dt_util,
            "now",
            lambda: datetime(2026, 12, 31, 12, tzinfo=AMS),
        )

    previous = coordinator_module.dt_util.get_default_time_zone()
    coordinator_module.dt_util.set_default_time_zone(AMS)
    yield _install
    coordinator_module.dt_util.set_default_time_zone(previous)


def _state() -> SimpleNamespace:
    return SimpleNamespace(price_store=FakeStore(), config=_config())


def _forecast() -> PriceForecast:
    intervals = tuple(
        PriceInterval(
            index=i,
            start_utc=start,
            end_utc=start + STEP,
            source_resolution_minutes=15,
            source_day=start.astimezone(AMS).date(),
            market_price_eur_kwh=MARKET,
            import_price_eur_kwh=MARKET,
        )
        for i, start in enumerate(STARTS)
    )
    return PriceForecast(tz_key="Europe/Amsterdam", intervals=intervals)


def test_priced_quarters_use_each_quarters_own_profile(registry):
    registry()
    rows = AlphaEmsCoordinator.priced_quarters(_state())
    assert [r[0] for r in rows] == STARTS
    exports = [r[3] for r in rows]
    assert exports[:2] == [pytest.approx(MARKET + COMPENSATION_2026)] * 2
    assert exports[2:] == [pytest.approx(MARKET + COMPENSATION_2027)] * 2
    assert all(r[2] is not None for r in rows)


def test_priced_quarters_leave_a_quarter_without_profile_unpriced(registry):
    registry(with_2027=False)
    rows = AlphaEmsCoordinator.priced_quarters(_state())
    assert [r[0] for r in rows] == STARTS
    assert [r[3] for r in rows[:2]] == [pytest.approx(MARKET + COMPENSATION_2026)] * 2
    # No 2027 profile: never priced with the 2026 terms nor the plain options.
    assert [(r[1], r[2], r[3]) for r in rows[2:]] == [(MARKET, None, None)] * 2


def test_all_in_forecast_uses_each_quarters_own_profile(registry):
    registry()
    out = AlphaEmsCoordinator._all_in_forecast(_state(), _forecast(), AMS)
    exports = [i.export_price_eur_kwh for i in out.intervals]
    assert exports[:2] == [pytest.approx(MARKET + COMPENSATION_2026)] * 2
    assert exports[2:] == [pytest.approx(MARKET + COMPENSATION_2027)] * 2


def test_all_in_forecast_never_uses_2026_terms_for_2027(registry):
    registry(with_2027=False)
    out = AlphaEmsCoordinator._all_in_forecast(_state(), _forecast(), AMS)
    exports = [i.export_price_eur_kwh for i in out.intervals]
    assert exports[:2] == [pytest.approx(MARKET + COMPENSATION_2026)] * 2
    # The plan path prices a quarter without profile on the plain options
    # (no supplier compensation); P-735 gates trading on those dates.
    assert all(e != pytest.approx(MARKET + COMPENSATION_2026) for e in exports[2:])
