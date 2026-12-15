"""The runner assesses every quarter of the plan window against its profile."""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    UserTerms,
)
from custom_components.alpha_ems_manager.ems.tariffs.timeline import ProfileTimeline
from custom_components.alpha_ems_manager.ems_runtime import registry_notice

from . import test_ems_shadow_runner as shadow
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
    assert "no_profile_for_date" in snap.tariff_reasons


def test_unconfirmed_new_version_blocks_trading(monkeypatch):
    tl = _timeline(
        _profile(1, "2026-01-01", "2027-01-01"), _profile(2, "2027-01-01", None)
    )
    snap = _snap(monkeypatch, tl)
    assert snap.tariffs_confirmed is False
    assert "profile_needs_confirmation" in snap.tariff_reasons


def test_confirmed_profile_for_the_window_keeps_trading_on(monkeypatch):
    tl = _timeline(_profile(2, "2027-01-01", None), confirmed=((2, "2027-01-01"),))
    snap = _snap(monkeypatch, tl)
    new = ("profile_needs_confirmation", "no_profile_for_date")
    assert not [r for r in snap.tariff_reasons if r.startswith(new)]


def _unconfirmed_next_year_profile():
    """A 2027 profile that lacks ``purchase_markup`` and ``fixed_monthly``."""
    profile = _profile(2, "2027-01-01", None)
    profile["components"] = []
    return profile


def _boundary_snap(monkeypatch):
    """A 192-step window from 2026-12-31 10:00 local that reaches 2027."""
    tl = _timeline(
        _profile(1, "2026-01-01", "2027-01-01"), _unconfirmed_next_year_profile()
    )
    monkeypatch.setattr(registry_notice, "resolve_timeline", lambda cfg, tz: tl)
    monkeypatch.setattr(shadow, "TODAY", date(2026, 12, 31))
    monkeypatch.setattr(shadow, "TOMORROW", date(2027, 1, 1))
    now = datetime(2026, 12, 31, 10, 7, tzinfo=AMS)
    cfg = SimpleNamespace(
        **{**CONFIG_FIELDS, **TARIFF, "supplier_id": "s", "contract_id": "c"}
    )
    view = shadow._view()
    # A third supplier day, so the prices cover all 192 steps.
    monkeypatch.setattr(shadow, "TODAY", date(2027, 1, 1))
    monkeypatch.setattr(shadow, "TOMORROW", date(2027, 1, 2))
    later = shadow._view().price_forecasts
    first = now.replace(minute=0, second=0, microsecond=0).astimezone(UTC)
    end = first + timedelta(minutes=15 * 192)
    kept = {}
    for day, forecast in {**later, **view.price_forecasts}.items():
        ivs = tuple(i for i in forecast.intervals if first <= i.start_utc < end)
        kept[day] = dataclasses.replace(forecast, intervals=ivs)
    view = dataclasses.replace(view, price_forecasts=kept)
    snap = ems_runner.snapshot_from_refresh(SimpleNamespace(config=cfg), now, view)
    starts = [first + timedelta(minutes=15 * i) for i in range(192)]
    return snap, [s.astimezone(AMS).date() for s in starts]


def test_window_crossing_into_an_unconfirmed_year_blocks_only_that_year(monkeypatch):
    """Current-year steps are assessed confirmed; only next-year steps block.

    ``test_window_in_a_year_without_profile_blocks_trading`` stays valid: its
    whole window lies in a year without a profile, so every step is blocked and
    trading is off. Here the window starts in a confirmed year (2026) and only
    reaches 2027, whose profile lacks ``purchase_markup`` and ``fixed_monthly``.
    The per-step mask must hold exactly the 2027 steps.
    """
    snap, days = _boundary_snap(monkeypatch)
    blocked = snap.tariff_blocked_steps
    assert len(blocked) == len(days) == 192
    assert {d for d, b in zip(days, blocked, strict=True) if b} == {
        d for d in days if d.year == 2027
    }
    assert not any(b for d, b in zip(days, blocked, strict=True) if d.year == 2026)
    assert any(blocked) and not all(blocked)


@pytest.mark.xfail(strict=True, reason="fixed by P-1056")
def test_current_year_steps_stay_steerable_across_the_year_boundary(monkeypatch):
    """Today the aggregate gate at ``ems_runner.py:1493-1496`` blocks it all.

    ``tariffs_confirmed`` is ``assessment.confirmed and by_step.confirmed`` and
    ``tariff_global_block`` is ``not assessment.confirmed``: the window-wide
    assessment sees the unconfirmed 2027 profile, so the global block is set
    and the bridge (``ems_bridge.py:787``) ignores the per-step mask. P-1056
    must keep the 2026 steps steerable, with only the 2027 steps masked.
    """
    snap, _days = _boundary_snap(monkeypatch)
    assert snap.tariffs_confirmed is False  # no step is steerable as a whole
    assert snap.tariff_global_block is False
