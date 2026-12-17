"""Tests for the daily next-year tariff status check (invented data only)."""

from __future__ import annotations

import ast
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.diagnostics import (
    _tariff_status_check_block,
)
from custom_components.alpha_ems_manager.ems.tariffs import registry as reg_mod
from custom_components.alpha_ems_manager.ems.tariffs import status_check
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_bundled,
    load_registry,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import DUTCH_RULES
from custom_components.alpha_ems_manager.ems.tariffs.status_check import (
    check_next_year,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import UserTerms
from custom_components.alpha_ems_manager.ems.tariffs.timeline import ProfileTimeline

AMS = ZoneInfo("Europe/Amsterdam")
BUNDLED = load_bundled()
CATALOGUE = sorted({(p.supplier_id, p.contract_id) for p in BUNDLED.profiles})


def _comp(kind, value, confirmed=True):
    confirmed = confirmed and value is not None
    return {
        "kind": kind,
        "value": value,
        "unit": "eur_per_kwh",
        "incl_vat": True,
        "condition": None,
        "confirmed": confirmed,
        "source_url": "https://example.invalid/proof",
        "source_date": "2026-11-01",
        "note": None,
        **({"status": "missing"} if value is None else {}),
    }


def _registry(year: int, components):
    data = {
        "schema_version": 1,
        "data_version": 1,
        "generated_at": "2026-12-01T00:00:00+00:00",
        "profiles": [
            {
                "supplier_id": "s",
                "contract_id": "c",
                "valid_from": f"{year}-01-01",
                "valid_to": f"{year}-12-31",
                "version": 1,
                "source": {
                    "url": "https://example.invalid/t",
                    "retrieved_at": "2026-11-30",
                    "doc_date": None,
                },
                "resolution": "quarter",
                "battery_double_tax": "unknown",
                "components": components,
            }
        ],
    }
    return load_registry(data)


def _timeline(registry, supplier="s", contract="c"):
    return ProfileTimeline.build(registry, UserTerms(), supplier, contract, AMS)


@pytest.mark.parametrize(("supplier", "contract"), CATALOGUE)
def test_every_catalogue_supplier_lists_missing_and_unconfirmed_kinds(
    supplier, contract
):
    timeline = _timeline(BUNDLED, supplier, contract)
    result = check_next_year(timeline, DUTCH_RULES, date(2026, 12, 31))
    assert result.year == 2027
    assert result.supplier_id == supplier
    assert result.profile_status == "ready"
    prof = timeline.at_local_date(date(2027, 1, 1))
    prof = prof.pending or prof.profile
    expected_missing = {
        c.kind for c in prof.components if c.value is None or c.status == "missing"
    }
    expected_unconfirmed = {
        c.kind
        for c in prof.components
        if c.kind not in expected_missing and not c.confirmed
    }
    assert set(result.missing_kinds) == expected_missing
    assert expected_unconfirmed <= set(result.unconfirmed_kinds)
    assert not set(result.unconfirmed_kinds) & expected_missing
    assert result.missing_kinds == tuple(sorted(result.missing_kinds))


def test_missing_unconfirmed_and_ready_are_told_apart():
    full = _registry(2027, [_comp("purchase_markup", 0.01)])
    ready = check_next_year(_timeline(full), DUTCH_RULES, date(2026, 6, 1))
    assert ready.missing_kinds == () and ready.unconfirmed_kinds == ()
    gaps = _registry(
        2027,
        [
            _comp("purchase_markup", 0.01, confirmed=False),
            _comp("feed_in_fee_fixed_month", None),
        ],
    )
    result = check_next_year(_timeline(gaps), DUTCH_RULES, date(2026, 6, 1))
    assert result.missing_kinds == ("feed_in_fee_fixed_month",)
    assert result.unconfirmed_kinds == ("purchase_markup",)
    assert result.next_year_ready is False


def test_ready_needs_a_confirmed_profile_and_confirmed_statutory_fields():
    full = _registry(2027, [_comp("purchase_markup", 0.01)])
    result = check_next_year(_timeline(full), DUTCH_RULES, date(2026, 6, 1))
    statutory_ok = all(
        s in ("confirmed", "override") for _, s in result.statutory_status
    )
    assert result.next_year_ready is statutory_ok
    assert dict(result.statutory_status).keys() >= {"energy_tax_eur_kwh", "vat"}


def test_no_profile_and_no_supplier_are_not_ready():
    only_2027 = _registry(2027, [_comp("purchase_markup", 0.01)])
    # On 2027-01-01 the check evaluates 2028: no profile there.
    result = check_next_year(_timeline(only_2027), DUTCH_RULES, date(2027, 1, 1))
    assert result.profile_status == "no_profile"
    assert result.next_year_ready is False
    empty = check_next_year(ProfileTimeline.empty(AMS), DUTCH_RULES, date(2026, 6, 1))
    assert empty.profile_status == "no_supplier"
    assert empty.next_year_ready is False
    assert empty.missing_kinds == ()


def test_year_rule_across_the_new_year_boundary():
    registry = _registry(2027, [_comp("purchase_markup", 0.01)])
    timeline = _timeline(registry)
    before = datetime(2026, 12, 31, 23, 30, tzinfo=AMS).date()
    after = datetime(2027, 1, 1, 0, 30, tzinfo=AMS).date()
    assert check_next_year(timeline, DUTCH_RULES, before).year == 2027
    assert check_next_year(timeline, DUTCH_RULES, before).profile_status == "ready"
    assert check_next_year(timeline, DUTCH_RULES, after).year == 2028
    assert check_next_year(timeline, DUTCH_RULES, after).profile_status == "no_profile"


def test_result_is_frozen_and_dict_has_the_documented_keys():
    result = check_next_year(
        _timeline(_registry(2027, [_comp("purchase_markup", 0.01)])),
        DUTCH_RULES,
        date(2026, 6, 1),
    )
    with pytest.raises(AttributeError):
        result.year = 1  # type: ignore[misc]
    assert list(result.as_dict()) == [
        "checked_local_date",
        "year",
        "supplier_id",
        "contract_id",
        "profile_status",
        "missing_kinds",
        "unconfirmed_kinds",
        "statutory_status",
        "next_year_ready",
    ]
    assert result.as_dict()["checked_local_date"] == "2026-06-01"


def test_module_is_pure_and_has_no_notification_or_url():
    tree = ast.parse(Path(status_check.__file__).read_text(encoding="utf-8"))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
    assert not any(n.startswith(("homeassistant", "custom_components")) for n in names)
    text = Path(status_check.__file__).read_text(encoding="utf-8")
    assert "http" not in text
    assert "repair" not in text.lower() and "notification" not in text.lower()
    assert reg_mod  # registry import stays the only data source


# --- coordinator wiring and diagnostics ---


@pytest.fixture
def ams_default_zone():
    from homeassistant.util import dt as dt_util

    previous = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(AMS)
    yield
    dt_util.set_default_time_zone(previous)


def _fake_coordinator(now_holder):
    from custom_components.alpha_ems_manager import coordinator as mod

    coord = SimpleNamespace(
        config=SimpleNamespace(supplier_id="tibber", contract_id="dynamic"),
        tariff_status_check=None,
    )
    run = mod.AlphaEmsCoordinator._run_tariff_status_check
    return coord, lambda now: run(coord, now)


def test_runs_once_per_local_date_and_again_on_the_next(monkeypatch, ams_default_zone):
    from custom_components.alpha_ems_manager import coordinator as mod

    calls = []
    real = mod.check_next_year

    def spy(*args, **kwargs):
        calls.append(args[2])
        return real(*args, **kwargs)

    monkeypatch.setattr(mod, "check_next_year", spy)
    monkeypatch.setattr(
        mod, "resolve_timeline", lambda cfg, tz: ProfileTimeline.empty(tz)
    )
    coord, tick = _fake_coordinator(None)
    tick(datetime(2026, 12, 31, 0, 0, 30, tzinfo=AMS))
    tick(datetime(2026, 12, 31, 23, 59, tzinfo=AMS))
    assert calls == [date(2026, 12, 31)]
    assert coord.tariff_status_check.year == 2027
    tick(datetime(2027, 1, 1, 0, 0, 30, tzinfo=AMS))
    assert calls == [date(2026, 12, 31), date(2027, 1, 1)]
    assert coord.tariff_status_check.year == 2028


def test_local_date_not_utc_decides_the_day(monkeypatch, ams_default_zone):
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(
        mod, "resolve_timeline", lambda cfg, tz: ProfileTimeline.empty(tz)
    )
    coord, tick = _fake_coordinator(None)
    # 23:30 UTC on 31-12 is already 1 January in Amsterdam.
    tick(datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("UTC")))
    assert coord.tariff_status_check.checked_local_date == date(2027, 1, 1)
    assert coord.tariff_status_check.year == 2028


def test_diagnostics_block_is_none_before_the_first_run():
    assert _tariff_status_check_block(SimpleNamespace()) is None
    assert _tariff_status_check_block(SimpleNamespace(tariff_status_check=None)) is None


def test_diagnostics_block_carries_the_listed_fields():
    result = check_next_year(
        _timeline(_registry(2027, [_comp("purchase_markup", 0.01)])),
        DUTCH_RULES,
        date(2026, 6, 1),
    )
    block = _tariff_status_check_block(SimpleNamespace(tariff_status_check=result))
    assert {"checked_local_date", "missing_kinds", "unconfirmed_kinds"} <= set(block)
    assert {"statutory_status", "next_year_ready"} <= set(block)


def test_coordinator_source_registers_unload_and_makes_no_repair_or_store_write():
    src = Path(mod_path()).read_text(encoding="utf-8")
    start = src.index("def _run_tariff_status_check")
    body = src[start : src.index("def _schedule_early_floor_hold", start)]
    assert "async_create_issue" not in body and "persistent_notification" not in body
    assert "store" not in body.lower() and "async_save" not in body
    reg = src.index("self._run_tariff_status_check,")
    assert "self.entry.async_on_unload(" in src[reg - 200 : reg]
    assert "CONF_REGISTRY_REMOTE_UPDATE" not in src[reg - 400 : reg + 200]


def mod_path():
    from custom_components.alpha_ems_manager import coordinator as mod

    return mod.__file__


def test_frank_2027_is_not_ready_while_markup_and_monthly_fee_are_unpublished():
    timeline = _timeline(BUNDLED, "frank-energie", "dynamic")
    result = check_next_year(timeline, DUTCH_RULES, date(2026, 12, 31))
    prof = timeline.at_local_date(date(2027, 1, 1))
    comps = {c.kind: c for c in (prof.pending or prof.profile).components}
    primary_ok = all(
        comps[k].confirmed and comps[k].value is not None
        for k in ("purchase_markup", "fixed_monthly")
    )
    if primary_ok:
        assert "purchase_markup" not in result.missing_kinds
        return
    # Unpublished: never read as 0, listed as missing, not ready.
    for kind in ("purchase_markup", "fixed_monthly"):
        assert comps[kind].value is None and not comps[kind].confirmed
        assert kind in result.missing_kinds
    assert result.next_year_ready is False


def test_frank_2027_values_never_copy_2026_unless_confirmed_from_source():
    profiles = {
        p.valid_from.year: {c.kind: c for c in p.components}
        for p in BUNDLED.profiles
        if p.supplier_id == "frank-energie" and p.contract_id == "dynamic"
    }
    for kind in ("purchase_markup", "fixed_monthly"):
        new, old = profiles[2027][kind], profiles[2026][kind]
        if new.value is not None and new.value == old.value:
            assert new.confirmed and new.source_url and new.source_date
