"""Finance history across 31-12-2026 to 1-1-2027 with restarts (synthetic).

The clock runs over 23:00Z (local midnight, UTC+1). 31-12 is sealed through the
real ``_seal_finance_row`` -> ``_rebuild_finance_periods`` path; the month and
year records, the six-figure attributes, the ISO week 2026-W53 split and two
restarts are asserted. The clock is a fixed, injected local time; every value
is an invented round number.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.insight import day_history
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.sensor_provider import six_figures_attributes
from tests.test_ems_finance_day_store import (
    _fake_coordinator,
    _restart,
    _row,
)
from tests.test_investment_plan_unchanged import _night_problem, _wear

AMS = ZoneInfo("Europe/Amsterdam")
LAST_DAY = date(2026, 12, 31)
SEALED_AT = datetime(2026, 12, 31, 23, 0, tzinfo=UTC)  # 00:00 local on 1-1
RESTART_UTC = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)
RESTART_LOCAL = datetime(2027, 1, 1, 0, 10, tzinfo=AMS)


def _clock(monkeypatch: pytest.MonkeyPatch, at: datetime) -> None:
    local = at.astimezone(AMS)
    monkeypatch.setattr(dt_util, "now", lambda tzinfo=None: local)


def _plan() -> Any:
    return build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))


async def _sealed_store(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, Any]:
    """Rows 1-12 to 30-12, then 31-12 sealed after the clock passed 23:00Z."""
    store = await _restart(hass)
    _clock(monkeypatch, SEALED_AT - timedelta(hours=2))
    for d in range(1, 31):
        assert store.put_row(f"2026-12-{d:02d}", _row(f"2026-12-{d:02d}", d))
    assert not store.has_month_record("2026-12")
    _clock(monkeypatch, SEALED_AT)
    coord = _fake_coordinator(LAST_DAY, store)
    AlphaEmsCoordinator._seal_finance_row(coord, LAST_DAY, None, None)
    return store, coord


def _six(store: Any) -> dict[str, Any]:
    from types import SimpleNamespace

    return six_figures_attributes(SimpleNamespace(finance_day_store=store))


async def test_seal_across_23z_builds_month_and_year_records(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, _ = await _sealed_store(hass, monkeypatch)
    assert len(store.days()) == 31
    records = store.period_records()
    assert records["months"]["2026-12"]["status"] == "closed"
    assert records["years"]["2026"]["status"] == "closed"
    assert records["months"]["2026-12"]["days"] == 31
    # The new year has no row and no record yet.
    assert "2027-01" not in records["months"] and "2027" not in records["years"]

    count = len(store.days())
    stored = store.get_row("2026-12-31")
    assert stored is not None
    assert store.put_row("2026-12-31", _row("2026-12-31", 99.0)) is False
    assert len(store.days()) == count
    assert store.get_row("2026-12-31") == stored


@pytest.mark.parametrize("restart_at", [RESTART_UTC, RESTART_LOCAL])
async def test_restart_keeps_all_records(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, restart_at: datetime
) -> None:
    store, _ = await _sealed_store(hass, monkeypatch)
    before_rows = store.rows()
    before = store.period_records()
    await store.async_flush()

    _clock(monkeypatch, restart_at)
    restored = await _restart(hass)
    assert restored.rows() == before_rows
    assert restored.period_records() == before
    assert restored.has_month_record("2026-12")
    assert restored.put_row("2026-12-31", _row("2026-12-31", 99.0)) is False
    assert len(restored.days()) == 31


async def test_one_january_six_figures_and_week_split(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, _ = await _sealed_store(hass, monkeypatch)
    _clock(monkeypatch, RESTART_LOCAL)
    attrs = _six(store)

    assert attrs["six_figures_regime"] == "netting_2026"
    # 31-12 is yesterday, with the figure that was sealed (1.5 EUR cash saving).
    assert attrs["yesterday_bill_saving_eur"] == 1.5
    assert attrs["yesterday_regimes"] == ["netting_2026"]
    # 1-1 has no sealed day: day, month and year are empty with a reason.
    for scope in ("day", "month", "year"):
        assert attrs[f"{scope}_bill_saving_eur"] is None
        assert attrs[f"{scope}_bill_saving_eur_reason"]
        assert attrs[f"{scope}_regimes"] == []
    # last_year reads 2026 through its per-regime keys.
    assert attrs["last_year_regimes"] == ["netting_2026"]
    assert attrs["last_year_netting_2026_bill_saving_eur"] == 1.5
    assert attrs["last_year_bill_saving_eur"] == 1.5

    rows = [
        day_history.decode_row(r)
        for r in (store.get_row(f"2026-12-{d}") for d in (28, 29, 30, 31))
    ]
    rows.append(
        day_history.build_day_row(
            "2027-01-01", "1.0.0", None, None, "", 2.0, 0.1, 0.5, None
        )
    )
    weeks = day_history.aggregate([r for r in rows if r is not None], "week")
    assert sorted(weeks) == [
        "2026-W53:netting_2026",
        "2026-W53:post_netting_2027",
    ]
    assert weeks["2026-W53:netting_2026"]["days"] == 4
    assert weeks["2026-W53:post_netting_2027"]["days"] == 1


async def test_year_boundary_plan_unchanged(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _plan()
    store, _ = await _sealed_store(hass, monkeypatch)
    store.period_records()
    _six(store)
    await store.async_flush()
    await _restart(hass)
    after = _plan()
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
