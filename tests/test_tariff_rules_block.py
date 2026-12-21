"""Diagnostics tariff_rules block: per-field status, synthetic config only."""

from datetime import date
from types import SimpleNamespace

from custom_components.alpha_ems_manager.diagnostics import _tariff_rules_block


def _by_name(block):
    return {f["name"]: f for f in block["fields"]}


def test_block_keys_and_auto_source():
    block = _tariff_rules_block(
        SimpleNamespace(tariff_rules_from=""), date(2026, 12, 1)
    )
    assert set(block) == {
        "rules_from",
        "rules_from_source",
        "fields",
        "fields_at_rules_from",
        "confirmed",
    }
    assert block["rules_from_source"] == "auto"
    assert block["rules_from"] == "2027-01-01"


def test_override_flags_only_their_own_field():
    cfg = SimpleNamespace(
        tariff_rules_from="2027-01-01",
        energy_tax_eur_kwh=0.09,
        tax_reduction_eur_year="",
    )
    block = _tariff_rules_block(cfg, date(2026, 12, 1))
    fields = _by_name(block)
    assert block["rules_from_source"] == "override"
    assert fields["energy_tax_eur_kwh"]["status"] == "override"
    assert fields["tax_reduction_eur_year"]["status"] != "override"
    cfg.tax_reduction_eur_year = "100"
    fields = _by_name(_tariff_rules_block(cfg, date(2026, 12, 1)))
    assert fields["tax_reduction_eur_year"]["status"] == "override"


def test_confirmed_2027_value_is_reported_as_confirmed():
    # #3390: the 2027 values are confirmed by the Ministry of Finance document.
    block = _tariff_rules_block(SimpleNamespace(tariff_rules_from=""), date(2027, 3, 1))
    assert _by_name(block)["energy_tax_eur_kwh"]["status"] == "confirmed"
    assert block["confirmed"] is True


def test_missing_value_is_missing_and_not_confirmed(monkeypatch):
    from dataclasses import replace

    from custom_components.alpha_ems_manager import diagnostics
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
        diagnostics, "config_rule_statuses", lambda c, d, _r=None: real(c, d, rules)
    )
    block = _tariff_rules_block(
        SimpleNamespace(tariff_rules_from=""), date(2026, 12, 1)
    )
    field = _by_name(block)["energy_tax_eur_kwh"]
    assert (field["status"], field["value"]) == ("missing", None)
    assert block["confirmed"] is False


def test_future_rules_from_adds_values_at_that_date():
    cfg = SimpleNamespace(tariff_rules_from="2027-01-01")
    block = _tariff_rules_block(cfg, date(2026, 12, 1))
    today = _by_name(block)["energy_tax_eur_kwh"]
    future = {f["name"]: f for f in block["fields_at_rules_from"]}
    at_2027 = future["energy_tax_eur_kwh"]
    assert at_2027["status"] == "confirmed"
    assert at_2027["value"] != today["value"]
    expected = _by_name(_tariff_rules_block(cfg, date(2027, 1, 1)))
    assert expected["energy_tax_eur_kwh"]["value"] == at_2027["value"]


def test_past_or_current_rules_from_has_no_future_fields():
    cfg = SimpleNamespace(tariff_rules_from="2027-01-01")
    assert _tariff_rules_block(cfg, date(2027, 1, 1))["fields_at_rules_from"] is None
    assert _tariff_rules_block(cfg, date(2027, 3, 1))["fields_at_rules_from"] is None
