"""The pv_site_shadow diagnostics block: shape, failure handling, no plan effect."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np

from custom_components.alpha_ems_manager import diagnostics as diag
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.pv_forecast import PvSite
from custom_components.alpha_ems_manager.solcast_source import (
    SolcastFacts,
    SolcastQuery,
)
from tests.test_investment_plan_unchanged import _night_problem

TZ = ZoneInfo("Europe/Amsterdam")
DAY = date(2026, 6, 1)


def _rows(kwh_per_quarter: float) -> tuple[dict, ...]:
    start = datetime(2026, 6, 1, tzinfo=TZ)
    return tuple(
        {
            "period_start": (start + timedelta(minutes=30 * i)),
            "pv_estimate": kwh_per_quarter * 4,
            "pv_estimate10": kwh_per_quarter * 4,
            "pv_estimate90": kwh_per_quarter * 4,
        }
        for i in range(48)
    )


def _facts(*azimuths) -> SolcastFacts:
    return SolcastFacts(
        sites=tuple(
            PvSite(resource_id=f"s{i}", azimuth=a, tilt=30.0, capacity_kw=3.0)
            for i, a in enumerate(azimuths)
        )
    )


def _run(facts, monkeypatch, fail=False):
    async def fake(hass, *, start, end, site_id=None):
        if fail:
            raise RuntimeError("boom")
        return SolcastQuery(
            site_id=site_id, rows=_rows(0.1 if site_id == "s0" else 0.3)
        )

    monkeypatch.setattr(diag, "read_forecast", fake)
    return asyncio.run(diag._pv_site_shadow(object(), facts, DAY, TZ))


def test_block_keys_and_split_yes(monkeypatch) -> None:
    block = _run(_facts(90.0, 270.0), monkeypatch)
    assert set(block) == {"site_split_per_roof", "sites", "status", "note"}
    assert block["status"] == "ok"
    assert block["site_split_per_roof"] == "yes"
    assert len(block["sites"]) == 2
    for part in ("morning", "midday", "afternoon"):
        shares = sum(s["day_parts"][part]["share"] for s in block["sites"])
        assert abs(shares - 1.0) < 1e-3
    total_s0 = sum(p["kwh"] for p in block["sites"][0]["day_parts"].values())
    assert abs(total_s0 - 9.6) < 0.01


def test_verdict_no_and_unknown(monkeypatch) -> None:
    assert _run(_facts(180.0, 200.0), monkeypatch)["site_split_per_roof"] == "no"
    assert _run(_facts(180.0), monkeypatch)["site_split_per_roof"] == "unknown"
    assert _run(_facts(None, 90.0), monkeypatch)["site_split_per_roof"] == "unknown"


def test_failing_read_is_unavailable_and_does_not_raise(monkeypatch) -> None:
    block = _run(_facts(90.0, 270.0), monkeypatch, fail=True)
    assert block["status"] == "unavailable"
    assert block["reason"]
    assert block["sites"] == []


def test_failed_query_flag_is_unavailable(monkeypatch) -> None:
    async def fake(hass, *, start, end, site_id=None):
        return SolcastQuery(site_id=site_id or "", failed=True)

    monkeypatch.setattr(diag, "read_forecast", fake)
    block = asyncio.run(diag._pv_site_shadow(object(), _facts(90.0, 270.0), DAY, TZ))
    assert block["status"] == "unavailable"


def test_no_facts_is_unavailable() -> None:
    block = asyncio.run(diag._pv_site_shadow(object(), None, DAY, TZ))
    assert block["status"] == "unavailable"


def test_live_series_untouched(monkeypatch) -> None:
    """The block takes no coordinator, so it cannot reach the live series."""
    import inspect

    assert list(inspect.signature(diag._pv_site_shadow).parameters) == [
        "hass",
        "facts",
        "today",
        "tz",
    ]
    facts = _facts(90.0, 270.0)
    before = repr(facts)
    _run(facts, monkeypatch)
    assert repr(facts) == before


def test_night_plan_equal_with_pv_site_shadow(monkeypatch) -> None:
    before = build_and_solve(_night_problem(0.05))
    _run(_facts(90.0, 270.0), monkeypatch)
    after = build_and_solve(_night_problem(0.05))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
