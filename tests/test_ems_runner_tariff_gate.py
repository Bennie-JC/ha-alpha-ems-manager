"""The runner assesses every quarter of the plan window against its profile."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    UserTerms,
)
from custom_components.alpha_ems_manager.ems.tariffs.timeline import ProfileTimeline
from custom_components.alpha_ems_manager.ems_runtime import registry_notice

from .test_ems_price_fill import TARIFF, _view_with_supplier
from .test_ems_shadow_runner import CONFIG_FIELDS, NOW

AMS = ZoneInfo("Europe/Amsterdam")


def _profile(version, valid_from, valid_to):
    return {
        "supplier_id": "s",
        "contract_id": "c",
        "valid_from": valid_from,
        "valid_to": valid_to,
        "version": version,
        "source": {
            "url": "https://example.invalid/t",
            "retrieved_at": "2026-11-30",
            "doc_date": None,
        },
        "resolution": "quarter",
        "battery_double_tax": "unknown",
        "components": [
            {
                "kind": "purchase_markup",
                "value": 0.01,
                "unit": "eur_per_kwh",
                "incl_vat": True,
                "condition": None,
                "confirmed": True,
                "note": None,
            }
        ],
    }


def _timeline(*profiles, confirmed=((1, "2026-01-01"),)):
    registry = load_registry(
        {
            "schema_version": 1,
            "data_version": 1,
            "generated_at": "2026-12-01T08:00:00+00:00",
            "profiles": list(profiles),
        }
    )
    terms = UserTerms(
        confirmations=tuple(
            ProfileConfirmation(v, date.fromisoformat(f), frozenset(), frozenset())
            for v, f in confirmed
        )
    )
    return ProfileTimeline.build(registry, terms, "s", "c", AMS)


def _snap(monkeypatch, timeline):
    monkeypatch.setattr(registry_notice, "resolve_timeline", lambda cfg, tz: timeline)
    cfg = SimpleNamespace(
        **{
            **CONFIG_FIELDS,
            **TARIFF,
            "supplier_id": "s",
            "contract_id": "c",
        }
    )
    view = _view_with_supplier(96)
    return ems_runner.snapshot_from_refresh(SimpleNamespace(config=cfg), NOW, view)


def test_window_in_a_year_without_profile_blocks_trading(monkeypatch):
    snap = _snap(monkeypatch, _timeline(_profile(1, "2026-01-01", "2027-01-01")))
    assert snap.tariffs_confirmed is False
    assert "no_profile_for_quarter:2027-01-05" in snap.tariff_reasons


def test_unconfirmed_new_version_blocks_trading(monkeypatch):
    tl = _timeline(
        _profile(1, "2026-01-01", "2027-01-01"), _profile(2, "2027-01-01", None)
    )
    snap = _snap(monkeypatch, tl)
    assert snap.tariffs_confirmed is False
    assert "profile_needs_confirmation:2027-01-05" in snap.tariff_reasons


def test_confirmed_profile_for_the_window_keeps_trading_on(monkeypatch):
    tl = _timeline(_profile(2, "2027-01-01", None), confirmed=((2, "2027-01-01"),))
    snap = _snap(monkeypatch, tl)
    new = ("profile_needs_confirmation", "no_profile_for_quarter")
    assert not [r for r in snap.tariff_reasons if r.startswith(new)]
