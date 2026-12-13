"""Registry statutory rates reach the runner, coordinator, flow and diagnostics.

Rates are invented examples. Each test goes through the call site and compares
with the constants-only result.
"""

from __future__ import annotations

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
        (0.0880 - INVENTED_TAX) * 1.21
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
    assert state.tariff_rules_missing is True  # 2027 is only announced
    monkeypatch.setattr(registry_notice, "_BUNDLED", _registry())
    AlphaEmsCoordinator._sync_tariff_rules_issue(state, DAY)
    assert state.tariff_rules_missing is False  # the registry confirms it
    assert seen == [True, False]


def test_options_flow_and_diagnostics_show_registry_status(monkeypatch):
    cfg = SimpleNamespace(tariff_rules_from="")
    monkeypatch.setattr(registry_notice, "_BUNDLED", None)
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
    assert energy_tax_at(DAY, bundled_rules)[0] == 0.0880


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
