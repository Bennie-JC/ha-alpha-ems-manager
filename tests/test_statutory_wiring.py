"""Registry statutory rates reach the runner, coordinator, flow and diagnostics.

Rates are invented examples. Each test goes through the call site and compares
with the constants-only result.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import config_flow, ems_runner
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.diagnostics import _tariff_rules_block
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    energy_tax_unset,
    options_from_mapping,
    priced_intervals,
    tariff_rules_missing,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_bundled,
    load_registry,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    DUTCH_RULES,
    MISSING,
    RuleSet,
    RuleValue,
    YearRules,
    energy_tax_at,
    rules_from_registry,
)
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from custom_components.alpha_ems_manager.price_forecast import (
    PriceForecast,
    PriceInterval,
)

from .test_ems_price_fill import _snap, _view_with_supplier
from .test_ems_shadow_runner import _view
from .test_price_sensors import make_store

EXAMPLE = Path(__file__).parent / "ems" / "data" / "registry_example.json"
INVENTED_TAX = 0.05
TZ = ZoneInfo("Europe/Amsterdam")
DAY = date(2027, 6, 1)


def _registry(status: str = "confirmed"):
    doc = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    entry = {
        "year": 2027,
        "valid_from": "2027-01-01",
        "energy_tax_eur_kwh": INVENTED_TAX,
        "tax_reduction_eur_year": 400.0,
        "status": status,
    }
    if status == "confirmed":
        entry["source_url"] = "https://example.invalid/law"
        entry["source_date"] = "2027-01-01"
        entry["source_quote"] = "Synthetic quote: energy tax 0.05 EUR per kWh."
    doc["statutory_rules"] = [entry]
    return load_registry(doc)


@pytest.fixture
def with_block(monkeypatch):
    monkeypatch.setattr(registry_notice, "_BUNDLED", _registry())


@pytest.fixture
def without_block(monkeypatch):
    monkeypatch.setattr(registry_notice, "_BUNDLED", None)


def _prices():
    cfg = SimpleNamespace(tariff_rules_from="")
    first = datetime(2027, 6, 1, 10, 0, tzinfo=UTC)
    starts = [first + timedelta(minutes=15 * i) for i in range(4)]
    by_start = {s: SimpleNamespace(market_price_eur_kwh=0.10) for s in starts}
    view = SimpleNamespace(tz=TZ)
    fallback = [0.0] * 4
    return ems_runner._tariff_prices(
        cfg, view, first, by_start, list(fallback), list(fallback)
    )


def test_runner_prices_follow_the_registry_rate(with_block, monkeypatch):
    imports_block, _ = _prices()
    monkeypatch.setattr(registry_notice, "_BUNDLED", None)
    imports_const, _ = _prices()
    assert imports_block[0] != imports_const[0]
    assert imports_const[0] - imports_block[0] == pytest.approx(
        (0.08802 - INVENTED_TAX) * 1.21
    )


def test_runner_without_block_equals_constants(without_block):
    options = options_from_mapping({})
    first = datetime(2027, 6, 1, 10, 0, tzinfo=UTC)
    expected = priced_intervals([0.10], [first], options, TZ, [0.0], [0.0])
    assert _prices()[0][0] == expected[0][0]


def test_coordinator_rules_missing_follows_the_registry(monkeypatch):
    seen: list[bool] = []
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.coordinator.sync_tariff_rules_issue",
        lambda hass, missing: seen.append(missing),
    )
    state = MagicMock()
    state.config.tariff_rules_from = ""
    monkeypatch.setattr(registry_notice, "_BUNDLED", None)
    AlphaEmsCoordinator._sync_tariff_rules_issue(state, DAY)
    assert state.tariff_rules_missing is False  # constants: confirmed (#3390)
    monkeypatch.setattr(registry_notice, "_BUNDLED", _announced_registry())
    AlphaEmsCoordinator._sync_tariff_rules_issue(state, DAY)
    assert state.tariff_rules_missing is True  # the registry says announced
    monkeypatch.setattr(registry_notice, "_BUNDLED", _registry())
    AlphaEmsCoordinator._sync_tariff_rules_issue(state, DAY)
    assert state.tariff_rules_missing is False  # the registry confirms it
    assert seen == [False, True, False]


def test_options_flow_and_diagnostics_show_registry_status(monkeypatch):
    cfg = SimpleNamespace(tariff_rules_from="")
    monkeypatch.setattr(registry_notice, "_BUNDLED", _announced_registry())
    flow = config_flow._tariff_rules_placeholders({}, DAY, "en")
    diag = _tariff_rules_block(cfg, DAY)
    assert "energy_tax_eur_kwh" in flow["rules_unconfirmed"]
    tax = next(f for f in diag["fields"] if f["name"] == "energy_tax_eur_kwh")
    assert tax["status"] == "announced"
    monkeypatch.setattr(registry_notice, "_BUNDLED", _registry())
    flow = config_flow._tariff_rules_placeholders({}, DAY, "en")
    diag = _tariff_rules_block(cfg, DAY)
    assert "energy_tax_eur_kwh" not in flow["rules_unconfirmed"]
    tax = next(f for f in diag["fields"] if f["name"] == "energy_tax_eur_kwh")
    assert (tax["status"], tax["value"]) == ("confirmed", INVENTED_TAX)


def test_effective_rules_is_the_constant_set_without_a_block(without_block):
    assert registry_notice.effective_rules() is DUTCH_RULES
    bundled_rules = rules_from_registry(load_bundled())
    assert energy_tax_at(DAY, bundled_rules)[0] == 0.08802


# Missing statutory year: None (never 0), the safety block applies.
_GAP = RuleSet(
    years=(
        YearRules(
            year=2026,
            energy_tax_eur_kwh=RuleValue(None, MISSING, "no value published"),
            tax_reduction_eur_year=RuleValue(None, MISSING, "no value published"),
        ),
    ),
    vat=DUTCH_RULES.vat,
    netting_ends=DUTCH_RULES.netting_ends,
)


def test_missing_statutory_value_is_none_and_blocks_pricing():
    day = date(2026, 6, 1)
    assert energy_tax_at(day, _GAP) == (None, MISSING)
    options = options_from_mapping({"tariff_rules_from": ""})
    assert energy_tax_unset(options, day, _GAP) is True
    assert tariff_rules_missing("", day, _GAP) is True
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    imports, exports = priced_intervals(
        [0.10], [start], options, TZ, [0.77], [0.33], _GAP
    )
    # No tax known: the interval keeps its fallback, it is never priced at 0 tax.
    assert (imports, exports) == ([0.77], [0.33])


def test_year_absent_from_constants_and_block_is_missing():
    # No period covers 2035: the table is not valid there, so the rules are missing.
    assert tariff_rules_missing("", date(2035, 1, 1), DUTCH_RULES) is True
    reg = _registry()
    assert tariff_rules_missing("", date(2035, 1, 1), rules_from_registry(reg)) is True


# --- Every remaining call site of the statutory rules (lesson 21e670f2) -------

_AUTO_CFG = SimpleNamespace(tariff_rules_from="", feed_in_fee_eur_kwh=0.02)


def _announced_registry():
    # The bundled 2027 values are confirmed since #3390, so the constants no
    # longer show an announced tax: an announced registry block stands in.
    return _registry("announced")


def _both(monkeypatch, run, first=None):
    """``run()`` with ``first`` (default: constants only), then the registry block."""
    monkeypatch.setattr(registry_notice, "_BUNDLED", first)
    without = run()
    monkeypatch.setattr(registry_notice, "_BUNDLED", _registry())
    return without, run()


def test_runner_snapshot_prices_and_extension_follow_the_registry(monkeypatch):
    view = _view_with_supplier(20)
    const, block = _both(
        monkeypatch, lambda: _snap(view, energy_tax_eur_kwh=None).import_prices
    )
    assert len(const) == len(block) > 20
    # Supplier quarters (_tariff_prices) and forecast quarters (_extend_prices).
    for k in (0, 19, 20, len(const) - 1):
        assert const[k] - block[k] == pytest.approx((0.08802 - INVENTED_TAX) * 1.21)


def test_runner_assessment_follows_the_registry_status(monkeypatch):
    const, block = _both(
        monkeypatch,
        lambda: _snap(_view(), energy_tax_eur_kwh=None).tariff_reasons,
        _announced_registry(),
    )
    assert any("energy_tax" in r for r in const)  # registry: announced
    assert not any("energy_tax" in r for r in block)  # registry confirms it


def test_runner_tariff_field_warning_follows_the_registry(monkeypatch, caplog):
    caplog.set_level("WARNING")

    def warn():
        caplog.clear()
        monkeypatch.setattr(ems_runner, "_tariff_fields_warned_on", None)
        ems_runner._warn_tariff_fields(
            _AUTO_CFG, datetime(2027, 6, 1, 10, 0, tzinfo=UTC), TZ
        )
        return caplog.text

    const, block = _both(monkeypatch, warn, _announced_registry())
    assert "energy_tax_eur_kwh (announced)" in const
    assert "energy_tax_eur_kwh" not in block


def test_coordinator_priced_quarters_follow_the_registry(monkeypatch):
    def run():
        state = MagicMock()
        state.price_store = make_store()  # an invented day in 2030
        state.config = _AUTO_CFG
        state.priced_quarters_error = None
        state._priced_quarters_cache = None
        return AlphaEmsCoordinator.priced_quarters(state)

    const, block = _both(monkeypatch, run)
    assert const and len(const) == len(block)
    assert const[0][2] - block[0][2] == pytest.approx((0.08802 - INVENTED_TAX) * 1.21)


def test_coordinator_priced_quarters_cache_keys_on_the_rules(monkeypatch):
    state = MagicMock()
    state.price_store = make_store()
    state.config = _AUTO_CFG
    state.priced_quarters_error = None
    state._priced_quarters_cache = None
    monkeypatch.setattr(registry_notice, "_BUNDLED", None)
    first = AlphaEmsCoordinator.priced_quarters(state)
    monkeypatch.setattr(registry_notice, "_BUNDLED", _registry())
    assert AlphaEmsCoordinator.priced_quarters(state) != first


def _forecast():
    start = datetime(2027, 6, 1, 10, 0, tzinfo=UTC)
    return PriceForecast(
        tz_key="Europe/Amsterdam",
        intervals=(
            PriceInterval(
                index=0,
                start_utc=start,
                end_utc=start + timedelta(minutes=15),
                source_resolution_minutes=15,
                source_day=DAY,
                market_price_eur_kwh=0.10,
            ),
        ),
    )


def test_coordinator_all_in_forecast_follows_the_registry(monkeypatch):
    def run():
        state = MagicMock()
        state.config = _AUTO_CFG
        out = AlphaEmsCoordinator._all_in_forecast(state, _forecast(), TZ)
        return out.intervals[0].import_price_eur_kwh

    const, block = _both(monkeypatch, run)
    assert const - block == pytest.approx((0.08802 - INVENTED_TAX) * 1.21)


def test_coordinator_day_prices_follow_the_registry(monkeypatch):
    def run():
        state = MagicMock()
        state.config = _AUTO_CFG
        state.price_forecasts = {DAY: _forecast()}
        buy, _sell, _basis = AlphaEmsCoordinator._prices_for_day(state, DAY, 96)
        return buy[0]

    const, block = _both(monkeypatch, run)
    assert const - block == pytest.approx((0.08802 - INVENTED_TAX) * 1.21)


def test_registry_health_uncertain_follows_the_registry(monkeypatch):
    const, block = _both(
        monkeypatch,
        lambda: registry_notice.registry_health(_AUTO_CFG, DAY)["uncertain"],
        _announced_registry(),
    )
    assert "energy_tax_eur_kwh" in const
    assert "energy_tax_eur_kwh" not in block


def test_contract_comparison_uses_the_registry_rules(monkeypatch):
    from custom_components.alpha_ems_manager import contract_comparison as cc

    reg = _registry()
    plain = dataclasses.replace(reg, statutory_rules=())
    profile = reg.profiles[-1]  # the open-ended invented 2027 profile
    n = 2 * 96
    inputs = {
        "market": [0.1] * n,
        "years": [2027] * n,
        "dates": [DAY] * n,
        "imports": [50.0] * n,
        "exports": [20.0] * n,
        "days": 2,
    }
    monkeypatch.setattr(cc, "comparison_inputs", lambda coordinator: inputs)
    terms = {
        "confirmations": [
            {"version": profile.version, "valid_from": profile.valid_from.isoformat()}
        ]
    }
    coord = SimpleNamespace(
        config=SimpleNamespace(
            supplier_id=profile.supplier_id,
            contract_id=profile.contract_id,
            user_terms=terms,
        )
    )

    def energy_tax(report):
        own = report["contracts"][0]
        return next(c for c in own["components"] if c["name"] == "energy_tax")

    with_block = cc.build_comparison(coord, reg, DAY)
    constants = cc.build_comparison(coord, plain, DAY)
    announced = cc.build_comparison(
        coord,
        dataclasses.replace(reg, statutory_rules=_announced_registry().statutory_rules),
        DAY,
    )
    assert energy_tax(announced)["status"] == "unconfirmed"  # registry: announced
    assert energy_tax(constants)["status"] == "confirmed"  # constants (#3390)
    assert energy_tax(with_block)["status"] == "confirmed"
    assert (
        with_block["contracts"][0]["annual_cost_eur"]
        != constants["contracts"][0]["annual_cost_eur"]
    )
