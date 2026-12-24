"""After a financial raise the writer returns to the resolved emergency level.

The inverter read-back of the backup reserve is the value the integration wrote
itself: it must never become the floor of the emergency level. Every test goes
through the real coordinator step. Synthetic data only.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import alphaess_device as device
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.backup_reserve import FINANCIAL_MAX_RAISE_S
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_TARGET_NORMAL,
    CONF_EMERGENCY_TARGET_WINTER,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block
from tests.test_managed_reserve_floor_loop import (
    MANAGED,
    _coordinator,
    _Hub,
    _no_sources,  # noqa: F401  (fixture)
    _round,
)

REG = device.BACKUP_RESERVE_WRITE_REGISTER


def _raise(level: float, seconds: float = 3600.0):
    """A financial handover as the coordinator would hand it over."""
    return lambda now: {
        "financial_target": level,
        "financial_until": time.monotonic() + seconds,
        "soc_pct": level,
    }


@pytest.mark.usefixtures("_no_sources")
async def test_repro_self_written_81_is_not_the_floor_of_the_emergency_level():
    hub, store = _Hub(81), {}
    coord = _coordinator(hub, MANAGED, store)
    await _round(coord, MANAGED)
    block = backup_reserve_block(coord.backup_reserve)
    assert hub.writes == [(REG, 40)]
    assert block["target_pct"] == 40
    assert block["target_source"] != "financial"


@pytest.mark.usefixtures("_no_sources")
async def test_a_active_raise_keeps_the_level_at_the_raise():
    hub, store = _Hub(81), {}
    coord = _coordinator(hub, MANAGED, store)
    coord._financial_reserve_handover = _raise(81.0)
    await _round(coord, MANAGED)
    block = backup_reserve_block(coord.backup_reserve)
    assert hub.writes == []
    assert (block["target_pct"], block["target_source"]) == (81, "financial")
    assert block["emergency_level"] == 40  # (f) the resolved level, not 81


@pytest.mark.usefixtures("_no_sources")
async def test_b_f_the_first_step_after_the_raise_returns_to_the_resolved_level():
    hub, store = _Hub(81), {}
    coord = _coordinator(hub, MANAGED, store)
    coord._financial_reserve_handover = _raise(81.0)
    await _round(coord, MANAGED)
    coord._financial_reserve_handover = lambda now: {}  # the raise has ended
    await _round(coord, MANAGED)
    block = backup_reserve_block(coord.backup_reserve)
    assert hub.writes == [(REG, 40)]
    assert block["emergency_level"] == 40
    assert block["target_pct"] == 40
    assert block["resolved_level"] == 40.0


@pytest.mark.usefixtures("_no_sources")
async def test_c_a_resolved_level_above_the_read_back_is_written():
    higher = {
        **MANAGED,
        CONF_EMERGENCY_TARGET_NORMAL: 0.5,
        CONF_EMERGENCY_TARGET_WINTER: 0.6,
    }
    hub, store = _Hub(30), {}
    coord = _coordinator(hub, higher, store)
    await _round(coord, higher)
    assert hub.writes == [(REG, 50)]
    assert backup_reserve_block(coord.backup_reserve)["emergency_level"] == 50


@pytest.mark.usefixtures("_no_sources")
async def test_d_a_grid_outage_lowers_nothing():
    hub, store = _Hub(81), {}
    coord = _coordinator(hub, MANAGED, store)
    coord._outage_active = True
    for _ in range(3):
        await _round(coord, MANAGED)
    assert hub.writes == []
    assert hub.value == 81


@pytest.mark.usefixtures("_no_sources")
async def test_e_the_written_level_is_never_below_10():
    low = {
        **MANAGED,
        CONF_EMERGENCY_TARGET_NORMAL: 0.02,
        CONF_EMERGENCY_TARGET_WINTER: 0.02,
    }
    hub, store = _Hub(81), {}
    coord = _coordinator(hub, low, store)
    await _round(coord, low)
    assert hub.writes
    assert all(level >= 10 for _, level in hub.writes)


# -- (g) the raise end follows the plan's release quarter ---------------------

NOW = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)


def _rows(release_after_min: int | None, hold_quarters: int = 80) -> list[dict]:
    rows = []
    for k in range(hold_quarters):
        start = NOW + timedelta(minutes=15 * k)
        release = release_after_min is not None and k * 15 >= release_after_min
        rows.append(
            {
                "start": start.isoformat(),
                "action": "discharge" if release else "hold",
                "battery_kw": -3.0 if release else 0.0,
            }
        )
    return rows


def _handover(monkeypatch, rows: list[dict]):
    monkeypatch.setattr(coord_mod, "lp_series_rows", lambda *a, **k: rows)
    coord = SimpleNamespace(
        control_mode=coord_mod.CONTROL_MODE_ACTIVE,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        _outage_gate_open=lambda: False,
        lp_plan_view=lambda: object(),
        _read_soc_percent=lambda: 60.5,
        _reserve_percent_now=lambda: 40.0,
    )
    method = AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)

    def end_at(now: datetime) -> datetime | None:
        out = method(now)
        if not out:
            return None
        return now + timedelta(seconds=out["financial_until"] - time.monotonic())

    return end_at


def test_g_the_end_stays_at_the_release_quarter_across_rounds(monkeypatch):
    end_at = _handover(monkeypatch, _rows(release_after_min=180))
    ends = [end_at(NOW + timedelta(minutes=15 * k)) for k in range(6)]
    for end in ends:
        assert abs((end - (NOW + timedelta(hours=3))).total_seconds()) < 2


def test_g_a_release_beyond_the_cap_does_not_roll_the_end_forward(monkeypatch):
    end_at = _handover(monkeypatch, _rows(release_after_min=24 * 60, hold_quarters=120))
    first = end_at(NOW)
    assert (
        abs((first - (NOW + timedelta(seconds=FINANCIAL_MAX_RAISE_S))).total_seconds())
        < 2
    )
    for k in (4, 8, 16, 32):
        later = end_at(NOW + timedelta(minutes=15 * k))
        assert abs((later - first).total_seconds()) < 2  # fixed, not now + 12 h


def test_g_a_spent_cap_ends_the_raise_until_the_plan_stops_holding(monkeypatch):
    rows = _rows(release_after_min=None, hold_quarters=200)
    end_at = _handover(monkeypatch, rows)
    assert end_at(NOW) is not None
    spent = NOW + timedelta(seconds=FINANCIAL_MAX_RAISE_S, minutes=15)
    assert end_at(spent) is None  # no fresh 12 h while the same hold continues
    assert end_at(spent + timedelta(minutes=15)) is None
