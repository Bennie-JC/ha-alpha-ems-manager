"""Tests for the per-quarter profile timeline (invented data only)."""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import registry as registry_module
from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    _sum,
    markup_fraction,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_bundled,
    load_registry,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    UserTerms,
)
from custom_components.alpha_ems_manager.ems.tariffs.timeline import ProfileTimeline
from custom_components.alpha_ems_manager.ems_runtime.registry_notice import (
    missing_component_reason,
    profile_terms_excl_vat,
)

AMS = ZoneInfo("Europe/Amsterdam")


def _profile(valid_from, valid_to, margin):
    return {
        "supplier_id": "s",
        "contract_id": "c",
        "valid_from": valid_from,
        "valid_to": valid_to,
        "version": 1,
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
                "value": margin,
                "unit": "eur_per_kwh",
                "incl_vat": True,
                "condition": None,
                "confirmed": True,
                "source_url": "https://example.invalid/proof",
                "source_date": "2026-11-01",
                "note": None,
            }
        ],
    }


def _registry(*profiles):
    return load_registry(
        {
            "schema_version": 1,
            "data_version": 1,
            "generated_at": "2026-12-01T08:00:00+00:00",
            "profiles": list(profiles),
        }
    )


def _timeline(*profiles):
    registry = _registry(*profiles)
    confirmations = tuple(
        ProfileConfirmation(version=p.version, valid_from=p.valid_from)
        for p in registry.profiles
    )
    return ProfileTimeline.build(
        registry, UserTerms(confirmations=confirmations), "s", "c", AMS
    )


def _margin(res):
    return None if res.profile is None else res.profile.components[0].value


def _local(*args):
    return datetime(*args, tzinfo=AMS).astimezone(UTC)


TWO_YEARS = (
    _profile("2026-01-01", "2027-01-01", 0.01),
    _profile("2027-01-01", None, 0.02),
)


def test_year_edge_uses_local_date():
    tl = _timeline(*TWO_YEARS)
    assert _margin(tl.at(_local(2026, 12, 31, 23, 45))) == 0.01
    assert _margin(tl.at(_local(2027, 1, 1, 0, 0))) == 0.02
    # 2026-12-31 23:00 UTC is already 2027-01-01 00:00 local
    assert _margin(tl.at(datetime(2026, 12, 31, 23, 0, tzinfo=UTC))) == 0.02
    assert _margin(tl.at(datetime(2026, 12, 31, 22, 45, tzinfo=UTC))) == 0.01


def test_window_across_year_edge():
    tl = _timeline(*TWO_YEARS)
    start = _local(2026, 12, 31, 23, 0)
    starts = [start + timedelta(minutes=15 * i) for i in range(8)]
    assert [_margin(r) for r in tl.resolutions(starts)] == [0.01] * 4 + [0.02] * 4


@pytest.mark.parametrize("day", [(2027, 3, 28), (2026, 10, 25)])
def test_dst_days_resolve_every_quarter(day):
    tl = _timeline(*TWO_YEARS)
    midnight = _local(*day)
    starts = [midnight + timedelta(minutes=15 * i) for i in range(96)]
    out = tl.resolutions(starts)
    assert len(out) == 96
    assert all(r.profile is not None for r in out)
    expected = 0.01 if day[0] == 2026 else 0.02
    assert {_margin(r) for r in out} == {expected}


def test_missing_year_gives_none_not_fallback():
    tl = _timeline(_profile("2026-01-01", "2027-01-01", 0.01))
    assert tl.at(_local(2027, 1, 1, 0, 0)).profile is None
    assert tl.at(_local(2026, 12, 31, 23, 45)).profile is not None
    assert tl.at(_local(2025, 12, 31, 12, 0)).profile is None


def test_same_version_split_by_validity_not_version():
    tl = _timeline(*TWO_YEARS)
    assert _margin(tl.at(_local(2026, 6, 1, 12, 0))) != _margin(
        tl.at(_local(2027, 6, 1, 12, 0))
    )


def test_resolutions_caches_per_local_date(monkeypatch):
    from custom_components.alpha_ems_manager.ems.tariffs import timeline as mod

    calls = []
    real = mod.resolve

    def spy(*args):
        calls.append(args[-1])
        return real(*args)

    monkeypatch.setattr(mod, "resolve", spy)
    tl = _timeline(*TWO_YEARS)
    start = _local(2026, 12, 31, 0, 0)
    tl.resolutions([start + timedelta(minutes=15 * i) for i in range(192)])
    assert len(calls) == 2


def test_empty_timeline_and_no_supplier():
    start = datetime(2026, 6, 1, tzinfo=UTC)
    assert ProfileTimeline.empty(AMS).at(start).profile is None
    tl = ProfileTimeline.build(_registry(*TWO_YEARS), UserTerms(), "", "", AMS)
    assert tl.resolutions([start])[0].profile is None


def test_naive_datetime_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        _timeline(*TWO_YEARS).at(datetime(2026, 6, 1))


def test_module_is_pure():
    import custom_components.alpha_ems_manager.ems.tariffs.timeline as mod

    tree = ast.parse(Path(mod.__file__).read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    assert not any("homeassistant" in n or n == "dt_util" for n in names)
    src = Path(mod.__file__).read_text()
    assert "open(" not in src and "read_text" not in src and "now(" not in src


def _frank_timeline(registry=None):
    registry = registry or load_bundled()
    confirmations = tuple(
        ProfileConfirmation(version=p.version, valid_from=p.valid_from)
        for p in registry.profiles
    )
    return ProfileTimeline.build(
        registry,
        UserTerms(confirmations=confirmations),
        "frank-energie",
        "dynamic",
        AMS,
    )


def _frank_2027_terms(timeline, when):
    profile = timeline.at(when).profile
    assert profile is not None
    return profile, profile_terms_excl_vat(profile)


def test_frank_2027_blocks_trading_from_local_midnight_not_before():
    tl = _frank_timeline()
    # 2026-12-31 local: the 2026 profile, purchase markup present (unconfirmed)
    before, _ = _frank_2027_terms(tl, _local(2026, 12, 31, 23, 45))
    assert before.valid_from.year == 2026
    assert {c.kind: c for c in before.components}["purchase_markup"].value == 0.01815
    # 2027-01-01 local (also 2026-12-31 23:00 UTC): the 2027 profile blocks
    for when in (_local(2027, 1, 1, 0, 0), datetime(2026, 12, 31, 23, 0, tzinfo=UTC)):
        profile, terms = _frank_2027_terms(tl, when)
        assert profile.valid_from.year == 2027
        # purchase markup confirmed (0.01815 incl. VAT = 0.015 excl.): no block
        assert terms.purchase_margin == pytest.approx(0.015)
        assert terms.missing == ()
        assert missing_component_reason(terms) is None
        kinds = {c.kind: c for c in profile.components}
        assert kinds["purchase_markup"].status == "confirmed"
        assert kinds["fixed_monthly"].value == 7.25
        assert kinds["fixed_monthly"].status == "confirmed"


def test_frank_2027_fraction_floor_is_never_a_per_kwh_export_price():
    # #3569: only the 0.01815 per-kWh markup is added; the 0.5 fraction is the
    # floor and never enters the per-kWh sum.
    tl = _frank_timeline()
    profile, terms = _frank_2027_terms(tl, _local(2027, 1, 1, 12, 0))
    assert markup_fraction(profile) == 0.5
    assert _sum(profile, "feed_in_markup") == pytest.approx(0.01815)
    assert _sum(profile, "feed_in_markup", confirmed_only=False) == pytest.approx(
        0.01815
    )
    assert terms.feed_in_compensation == pytest.approx(0.01815)
    assert terms.feed_in_floor_fraction == 0.5


def test_synthetic_frank_2027_unconfirmed_purchase_number_still_blocks_trading():
    doc = json.loads(
        (Path(registry_module.__file__).parent / "data" / "registry.json").read_text()
    )
    p27 = next(
        p
        for p in doc["profiles"]
        if p["supplier_id"] == "frank-energie" and p["valid_from"] == "2027-01-01"
    )
    for comp in p27["components"]:
        if comp["kind"] != "purchase_markup":
            continue
        # synthetic: a number that is not confirmed (the bundled one is)
        comp.update(value=0.02, confirmed=False)
        comp.pop("status")
        comp.pop("source_url")
        comp.pop("source_date")
    tl = _frank_timeline(load_registry(doc))
    profile, terms = _frank_2027_terms(tl, _local(2027, 1, 1, 0, 0))
    kinds = {c.kind: c for c in profile.components}
    assert (
        kinds["purchase_markup"].value == 0.02
        and not kinds["purchase_markup"].confirmed
    )
    assert terms.purchase_margin is None  # unconfirmed number is not used
    assert terms.missing == ("purchase_markup",)
    assert "purchase_markup" in terms.unconfirmed
    assert terms.feed_in_fee_fixed_month_eur == 0.0
