"""#5361: a financial reserve level is clamped to the live SoC at dispatch.

Synthetic values only. The decision functions already cap by the SoC they get;
the gap is a level decided from an earlier SoC read (the handover read, a
pending or restored level) and written after the SoC fell. The writer step gets
the SoC read at dispatch and lowers the level to floor(SoC).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from freezegun import freeze_time

from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.alphaess_device import (
    BACKUP_RESERVE_WRITE_REGISTER,
)
from custom_components.alpha_ems_manager.backup_reserve import (
    BackupReserveWriter,
    clamp_financial_level_to_soc,
)
from custom_components.alpha_ems_manager.const import (
    DEFAULT_FINANCIAL_CAP_RESERVE_AT_SOC,
)
from custom_components.alpha_ems_manager.ems.execution.financial_reserve_target import (
    planned_charge_target,
)
from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_backup_reserve_startup_path import setup  # noqa: F401
from .test_backup_reserve_writer import (  # noqa: F401
    Driver,
    FakeHub,
    _fin,
    _writer,
    armed_constants,
    hub,
)
from .test_financial_reserve_handover import _real_step_setup
from .test_financial_reserve_replay import _ANCHOR, _clean_writer, _replay_view

# -- the pure helper ----------------------------------------------------------


@pytest.mark.parametrize(
    ("level", "soc", "planned", "emergency", "expected"),
    [
        (73, 72.4, None, None, 72),  # AC-1: lowered to floor(SoC)
        (73, 72.99, None, None, 72),
        (73, 73.0, None, None, 73),  # not above the SoC: untouched
        (73, 90.0, None, None, 73),
        (73, 72.4, 73, None, 73),  # AC-3: a planned charge targets the level
        (73, 72.4, 80, None, 73),
        (73, 72.4, 72, None, 72),  # the plan targets less: still lowered
        (73, 60.0, None, 65, 65),  # AC-5: never below the emergency level
        (73, 5.0, None, None, 10),  # AC-5: never below the 10 % floor
        (73, None, None, None, 73),  # unknown SoC: nothing to clamp against
        (73, float("nan"), None, None, 73),
        (73, True, None, None, 73),
    ],
)
def test_clamp_helper(level, soc, planned, emergency, expected) -> None:
    assert clamp_financial_level_to_soc(level, soc, planned, emergency) == expected


def test_option_defaults_on() -> None:
    assert DEFAULT_FINANCIAL_CAP_RESERVE_AT_SOC is True


# -- the writer dispatch step -------------------------------------------------


async def test_writer_lowers_a_level_decided_at_a_higher_soc(
    hub,  # noqa: F811
    armed_constants,  # noqa: F811
) -> None:
    """AC-1/AC-2: decided at SoC 74.1, dispatched at SoC 72.4."""
    driver = Driver(_writer(hub))
    await _fin(driver, 40.0, 73.0, soc=74.1, dispatch_soc_pct=72.4)
    assert hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 72)]


async def test_writer_without_dispatch_soc_writes_the_old_level(
    hub,  # noqa: F811
    armed_constants,  # noqa: F811
) -> None:
    """Option off (no dispatch SoC): the level decided earlier, as before."""
    driver = Driver(_writer(hub))
    await _fin(driver, 40.0, 73.0, soc=74.1)
    assert hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 73)]


async def test_writer_keeps_a_level_a_planned_charge_targets(
    hub,  # noqa: F811
    armed_constants,  # noqa: F811
) -> None:
    """AC-3."""
    driver = Driver(_writer(hub))
    await _fin(
        driver, 40.0, 73.0, soc=74.1, dispatch_soc_pct=72.4, planned_charge_target=75
    )
    assert hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 73)]


async def test_writer_never_clamps_below_the_emergency_level(
    hub,  # noqa: F811
    armed_constants,  # noqa: F811
) -> None:
    """AC-5: the clamp stops at the emergency level."""
    driver = Driver(_writer(hub))
    await _fin(driver, 50.0, 73.0, soc=74.1, dispatch_soc_pct=45.0)
    assert hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 50)]


async def test_writer_relowers_a_held_raise_inside_the_band(
    hub,  # noqa: F811
    armed_constants,  # noqa: F811
) -> None:
    """A raise at 73 is kept by the hysteresis; the dispatch SoC still lowers it."""
    driver = Driver(_writer(hub))
    await _fin(driver, 40.0, 73.0, soc=74.1, dispatch_soc_pct=74.1)
    assert hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, 73)
    driver.t += 4 * 3600.0  # past the write spacing
    await _fin(driver, 40.0, 73.0, soc=74.1, dispatch_soc_pct=72.4)
    assert hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, 72)
    assert max(level for _, level in hub.writes[1:]) == 72


async def test_writer_clamps_a_restored_level(
    hub,  # noqa: F811
    armed_constants,  # noqa: F811
) -> None:
    """AC-2 (restored): a restored target is lowered to the dispatch SoC."""
    writer = _writer(hub)
    now_utc = datetime(2026, 12, 31, 3, 30, tzinfo=UTC)
    writer._fin_raised = True
    writer._restored_target = 73.0
    writer._restored_until_utc = (now_utc + timedelta(hours=3)).timestamp()
    hub.value = 40
    writer.readback_pct = 40.0
    await writer.async_step(
        now=1000.0,
        day="d0",
        now_iso=now_utc.isoformat(),
        option_on=True,
        hub_set=True,
        reserve_pct=40.0,
        cutoff_pct=10.0,
        outage_suspected=False,
        soc_pct=74.1,
        dispatch_soc_pct=72.4,
    )
    assert hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 72)]


# -- planned_charge_target ----------------------------------------------------


def test_planned_charge_target_reads_the_charge_rows_ahead() -> None:
    view = _replay_view()
    rows = lp_series_rows(view, None, True)
    now = _ANCHOR
    # 3.0 kWh + three charges of 0.8 kWh on a 10 kWh battery = 54 %
    assert planned_charge_target(rows, now, 10.0) == 54
    assert planned_charge_target(rows, now, None) is None  # unknown capacity
    assert planned_charge_target(rows, now.replace(tzinfo=None), 10.0) is None


# -- the real coordinator call site -------------------------------------------


class _Cap:
    """The real config with the cap option set (or absent)."""

    def __init__(self, inner, flag) -> None:
        self._inner = inner
        self.financial_cap_reserve_at_soc = flag

    def __getattr__(self, name):
        return getattr(self._inner, name)


async def _dispatch(s, monkeypatch, flag, *, handover_soc=74.1, dispatch_soc=72.4):
    """One real reserve step: the handover reads one SoC, the dispatch another."""
    monkeypatch.setattr(mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    soc = [handover_soc]
    view = _replay_view()
    _real_step_setup(s, view, soc, None)
    _clean_writer(s, None)
    if flag is not None:
        s.coord.config = _Cap(s.coord.config, flag)
    original = s.coord._financial_reserve_handover

    def _handover(now):
        out = original(now)
        soc[0] = dispatch_soc  # the SoC fell before the register write
        return out

    s.coord._financial_reserve_handover = _handover
    with freeze_time(_ANCHOR):
        await s.coord._async_backup_reserve_step(_ANCHOR)
    return [level for _, level in s.hub.writes]


async def test_coordinator_clamps_at_dispatch_by_default(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-1/AC-2/AC-4: the default (option absent) is ON: 74 is lowered to 72."""
    assert await _dispatch(setup, monkeypatch, None) == [72]
    assert {a for a, _ in setup.hub.writes} == {BACKUP_RESERVE_WRITE_REGISTER}


async def test_coordinator_option_off_writes_the_old_level(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-4/AC-9: non-default OFF keeps the level of the handover read."""
    assert await _dispatch(setup, monkeypatch, False) == [74]


async def test_coordinator_passes_the_planned_charge_target(
    setup,  # noqa: F811
    monkeypatch,
) -> None:
    """AC-3/AC-9: the plan's charge target reaches the writer (mutation: drop it)."""
    seen: dict = {}
    original = BackupReserveWriter.async_step

    async def _spy(self, **kwargs):
        seen.update(kwargs)
        return await original(self, **kwargs)

    monkeypatch.setattr(BackupReserveWriter, "async_step", _spy)
    await _dispatch(setup, monkeypatch, True)
    assert seen["dispatch_soc_pct"] == 72.4
    assert seen["planned_charge_target"] == 54
    seen.clear()
    setup.hub.writes.clear()
    await _dispatch(setup, monkeypatch, False)
    assert "dispatch_soc_pct" not in seen
    assert "planned_charge_target" not in seen
