"""Fail-safe of a financially raised reserve: bounded, persisted, enforced, released."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.alpha_ems_manager.backup_reserve import (
    FINANCIAL_MAX_RAISE_S,
    MAX_WRITES_PER_DAY,
    BackupReserveWriter,
)
from tests.test_backup_reserve_writer import FakeHub

T0 = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
DAY = "2026-12-19"
# Whole seconds: a fractional base makes (m + 43200.0) - m round off the cap boundary.
_MONO0 = float(int(time.monotonic()))

# The three emergency-reserve states [7f243f0f]: off, on-not-raised, on-raised.
EMERGENCY_STATES = [
    pytest.param(None, 30, id="off"),  # no level known: the season fallback
    pytest.param(20.0, 20, id="on-not-raised"),
    pytest.param(60.0, 60, id="on-raised"),
]


def _writer(hub: FakeHub) -> BackupReserveWriter:
    return BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)


async def _step(
    writer: BackupReserveWriter,
    at: datetime,
    reserve: float | None,
    target: float | None = None,
    until_s: float | None = None,
    soc: float = 90.0,
    benefit: float | None = None,
) -> None:
    mono = _MONO0 + (at - T0).total_seconds()  # same scale as time.monotonic()
    await writer.async_step(
        now=mono,
        day=DAY,
        now_iso=at.isoformat(),
        option_on=True,
        hub_set=True,
        reserve_pct=reserve,
        cutoff_pct=10.0,
        outage_suspected=False,
        financial_target=target,
        financial_until=None if until_s is None else mono + until_s,
        soc_pct=soc,
        financial_benefit_eur=benefit,
    )


def _restore(writer: BackupReserveWriter, raw: object, at: datetime) -> None:
    writer.restore(raw, day=DAY, now=_MONO0, age_s=None, now_utc=at.timestamp())


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
@pytest.mark.parametrize("until_s", [None, FINANCIAL_MAX_RAISE_S + 1, -5.0])
async def test_a_raise_without_a_valid_end_is_refused(
    reserve, emergency, until_s
) -> None:
    hub = FakeHub()
    hub.value = emergency
    writer = _writer(hub)
    await _step(writer, T0, reserve, target=80.0, until_s=until_s)
    assert writer.target_pct == (None if reserve is None else emergency)
    assert hub.writes == []
    assert writer.to_dict()["financial_target"] is None


async def test_a_raise_at_the_cap_is_accepted_and_persisted_in_utc() -> None:
    hub = FakeHub()
    writer = _writer(hub)
    await _step(writer, T0, 20.0, target=80.0, until_s=FINANCIAL_MAX_RAISE_S)
    assert hub.writes[-1][1] == 80
    saved = writer.to_dict()
    assert saved["financial_target"] == 80.0
    assert datetime.fromisoformat(saved["financial_until"]) == T0 + timedelta(
        seconds=FINANCIAL_MAX_RAISE_S
    )


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_startup_with_an_expired_raise_writes_emergency_with_spent_budget(
    reserve, emergency
) -> None:
    hub = FakeHub()
    hub.value = 80  # the inverter still holds the raise
    writer = _writer(hub)
    stored = {
        "day": DAY,
        "today": MAX_WRITES_PER_DAY,
        "total": 9,
        "financial_target": 80.0,
        "financial_until": (T0 - timedelta(minutes=1)).isoformat(),
    }
    _restore(writer, stored, T0)
    await _step(writer, T0, reserve)
    assert hub.writes == [(hub.writes[0][0], emergency)]
    assert writer.target_pct == emergency


def _expired(**extra: object) -> dict[str, object]:
    return {
        "day": DAY,
        "financial_target": 80.0,
        "financial_until": (T0 - timedelta(minutes=1)).isoformat(),
        **extra,
    }


async def _outage_step(writer: BackupReserveWriter, at: datetime, reserve, outage):
    mono = _MONO0 + (at - T0).total_seconds()
    await writer.async_step(
        now=mono,
        day=DAY,
        now_iso=at.isoformat(),
        option_on=True,
        hub_set=True,
        reserve_pct=reserve,
        cutoff_pct=10.0,
        outage_suspected=outage,
    )


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_expired_start_waits_for_the_readback_then_writes_once(
    reserve, emergency
) -> None:
    hub = FakeHub()
    hub.value = 80
    hub.fail_read = True  # no fresh read-back yet
    writer = _writer(hub)
    _restore(writer, _expired(), T0)
    assert writer.snapshot()["last_start_path"] == "expired_at_start"
    await _step(writer, T0, reserve)
    assert hub.writes == []  # never write blind
    hub.fail_read = False
    await _step(writer, T0 + timedelta(seconds=30), reserve)
    assert hub.writes == [(hub.writes[0][0], emergency)]
    await _step(writer, T0 + timedelta(minutes=30), reserve)
    assert len(hub.writes) == 1
    assert writer._start_return_pending is False
    assert writer.snapshot()["last_start_path"] == "expired_at_start"


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_expired_start_with_the_register_at_base_writes_nothing(
    reserve, emergency
) -> None:
    hub = FakeHub()
    hub.value = emergency
    writer = _writer(hub)
    _restore(writer, _expired(), T0)
    await _step(writer, T0, reserve)
    assert hub.writes == []
    assert writer._start_return_pending is False


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_expired_start_waits_for_the_interval_then_writes(
    reserve, emergency
) -> None:
    hub = FakeHub()
    hub.value = 80
    writer = _writer(hub)
    _restore(writer, _expired(), T0)
    writer._real.last_at = _MONO0 - 300  # the last write was 5 minutes ago
    await _step(writer, T0, reserve)
    assert hub.writes == []
    assert writer.last_decision_reason == "held_back:pending_interval"
    await _step(writer, T0 + timedelta(minutes=11), reserve)
    assert [lvl for _, lvl in hub.writes] == [emergency]


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_expired_start_ignores_the_daily_budget(reserve, emergency) -> None:
    hub = FakeHub()
    hub.value = 80
    writer = _writer(hub)
    _restore(
        writer,
        _expired(
            today=MAX_WRITES_PER_DAY,
            financial_today=99,
            last_at=(T0 - timedelta(hours=1)).isoformat(),
        ),
        T0,
    )
    await _step(writer, T0, reserve)
    assert [lvl for _, lvl in hub.writes] == [emergency]
    assert writer.to_dict()["financial_end_today"] == 1


@pytest.mark.parametrize("outage", [True, None])
@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_expired_start_is_not_written_during_an_outage(
    reserve, emergency, outage
) -> None:
    hub = FakeHub()
    hub.value = 80
    writer = _writer(hub)
    _restore(writer, _expired(), T0)
    await _outage_step(writer, T0, reserve, outage)
    assert hub.writes == []
    assert writer._start_return_pending is True


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_expired_start_failed_write_is_retried_on_later_steps(
    reserve, emergency
) -> None:
    hub = FakeHub()
    hub.value = 80
    hub.drop_write = True  # the write is ignored: read-back mismatch
    writer = _writer(hub)
    _restore(writer, _expired(), T0)
    await _step(writer, T0, reserve)
    assert len(hub.writes) == 1  # no retry loop inside one step
    assert writer.mismatch
    assert writer._fin_raised and writer._start_return_pending
    # inside the interval: held back, not written
    await _step(writer, T0 + timedelta(minutes=5), reserve)
    assert len(hub.writes) == 1
    # next step after the interval: retried, once per step, still unended
    await _step(writer, T0 + timedelta(minutes=20), reserve)
    assert len(hub.writes) == 2
    assert writer._fin_raised and writer._start_return_pending
    # the inverter now honours the write: the return completes, no more writes
    hub.drop_write = False
    await _step(writer, T0 + timedelta(minutes=40), reserve)
    assert len(hub.writes) == 3
    assert [lvl for _, lvl in hub.writes] == [emergency] * 3
    assert not writer.mismatch
    assert not writer._fin_raised and not writer._start_return_pending
    await _step(writer, T0 + timedelta(minutes=60), reserve)
    assert len(hub.writes) == 3


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_in_run_end_of_a_raise_still_bypasses_the_interval(
    reserve, emergency
) -> None:
    hub = FakeHub()
    hub.value = 80
    writer = _writer(hub)
    until = T0 + timedelta(hours=2)
    _restore(
        writer,
        {
            "day": DAY,
            "financial_target": 80.0,
            "financial_until": until.isoformat(),
            "last_at": (until - timedelta(minutes=1)).isoformat(),
        },
        T0,
    )
    assert writer.snapshot()["last_start_path"] == "kept_at_start"
    await _step(writer, T0, reserve)
    assert hub.writes == []
    # the stored end passes with a write 1 min old: financial_end ignores the interval
    writer._start_return_pending = False
    writer._real.last_at = _MONO0 + (until - T0).total_seconds() - 5
    await _step(writer, until + timedelta(seconds=1), reserve)
    assert [lvl for _, lvl in hub.writes] == [emergency]


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_kept_start_with_no_readback_writes_nothing(reserve, emergency) -> None:
    hub = FakeHub()
    hub.fail_read = True
    writer = _writer(hub)
    _restore(
        writer,
        {
            "day": DAY,
            "financial_target": 80.0,
            "financial_until": (T0 + timedelta(hours=2)).isoformat(),
        },
        T0,
    )
    await _step(writer, T0, reserve)
    assert hub.writes == []
    assert writer.snapshot()["last_start_path"] == "kept_at_start"


def test_no_stored_raise_sets_no_start_path() -> None:
    writer = _writer(FakeHub())
    _restore(writer, {"day": DAY}, T0)
    assert writer.snapshot()["last_start_path"] is None


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_a_valid_stored_raise_is_kept_until_its_end(reserve, emergency) -> None:
    hub = FakeHub()
    hub.value = 80
    writer = _writer(hub)
    until = T0 + timedelta(hours=2)
    _restore(
        writer,
        {"day": DAY, "financial_target": 80.0, "financial_until": until.isoformat()},
        T0,
    )
    await _step(writer, T0, reserve)
    assert hub.writes == []  # kept
    assert writer.target_pct == 80
    # a fake clock past the end: the next step writes the emergency level
    hub.reads.clear()
    later = until + timedelta(minutes=1)
    hub._real_value = None
    await _step(writer, later, reserve)
    assert hub.writes[-1][1] == emergency
    assert max(level for _, level in hub.writes) >= emergency


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
@pytest.mark.parametrize(
    "bad",
    [
        {"financial_target": "x", "financial_until": "2026-12-19T20:00:00+00:00"},
        {"financial_target": 80.0, "financial_until": "garbage"},
        {"financial_target": 80.0},  # partial: no end time
        {"financial_target": 80.0, "financial_until": "2026-12-19T20:00:00"},
        {"financial_target": float("nan"), "financial_until": "2026-12-19T20:00:00Z"},
        {"financial_target": 80.0, "financial_until": 12345},
        {
            "financial_target": 80.0,
            "financial_until": (T0 + timedelta(days=3)).isoformat(),
        },
    ],
)
async def test_a_corrupt_or_partial_stored_raise_is_dropped(
    reserve, emergency, bad
) -> None:
    hub = FakeHub()
    hub.value = 80
    writer = _writer(hub)
    _restore(writer, {"day": DAY, "today": MAX_WRITES_PER_DAY, **bad}, T0)
    await _step(writer, T0, reserve)
    assert hub.writes[-1][1] == emergency
    assert writer.to_dict()["financial_target"] is None


async def test_restore_without_a_stored_raise_writes_nothing() -> None:
    hub = FakeHub()
    hub.value = 20
    writer = _writer(hub)
    _restore(writer, {"day": DAY, "today": MAX_WRITES_PER_DAY}, T0)
    await _step(writer, T0, 20.0)
    assert hub.writes == []
    assert not writer.financial_active


async def test_drop_financial_returns_to_emergency_bypassing_the_budget() -> None:
    hub = FakeHub()
    writer = _writer(hub)
    await _step(writer, T0, 20.0, target=80.0, until_s=3600.0)
    assert writer.financial_active
    writer._real.today = MAX_WRITES_PER_DAY
    writer.drop_financial()
    await _step(writer, T0 + timedelta(seconds=1), 20.0)
    assert hub.writes[-1][1] == 20
    assert not writer.financial_active


# -- coordinator wiring: unload ------------------------------------------------


def _coordinator(writer):
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    coord = SimpleNamespace(
        backup_reserve=writer,
        config=SimpleNamespace(
            probe_hub="hub",
            probe_unit=1,
            probe_interval=900.0,
            managed_backup_reserve=True,
            inverter_guards_reserve=True,
            emergency_reserve_override_percent=None,
            battery_max_discharge_kw=None,
            grid_power_sign=1,
        ),
        hass=SimpleNamespace(),
        runtime_store=SimpleNamespace(set_section=AsyncMock()),
        emergency_reserve=None,
        _reserve_percent_now=lambda: 20.0,
        _season_reserve_percent=lambda now: 40.0,
        _outage_gate_open=lambda: False,
        _canonical_battery_power_w=lambda: None,
        # #5361: the step reads the live SoC at dispatch; none known here.
        _read_soc_percent=lambda: None,
        # The step reads the grid export (#4599) and flags a failed release.
        _read_power=lambda entity: None,
        resolved_entity=lambda key: None,
    )
    coord.runtime_store.set_section = lambda *a, **k: coord.saved.append(a)
    # The step compares the stored section (incl. the 12 h anchor) with the
    # live state, so the fake store must answer reads like the real one.
    coord.runtime_store.get = lambda key, default=None: dict(coord.saved).get(
        key, default
    )
    coord.saved = []
    for name in (
        "_bind_backup_reserve_writer",
        "_async_run_backup_reserve_step",
        "async_release_financial_reserve",
        "async_keep_financial_reserve",
        "_persist_backup_reserve_section",
        "_mark_release_failed",
    ):
        setattr(coord, name, getattr(AlphaEmsCoordinator, name).__get__(coord))
    return coord


async def test_unload_with_a_raise_writes_emergency_and_without_writes_nothing(
    monkeypatch,
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "read_discharge_cutoff_percent", lambda hass: 10.0)
    hub = FakeHub()
    writer = _writer(hub)
    coord = _coordinator(writer)

    await coord.async_release_financial_reserve()  # nothing raised
    assert hub.writes == []

    await _step(writer, T0, 20.0, target=80.0, until_s=3600.0)
    assert hub.writes[-1][1] == 80
    writer._real.today = MAX_WRITES_PER_DAY
    await coord.async_release_financial_reserve()
    assert hub.writes[-1][1] == 20
    assert coord.saved[-1][1]["last_unload_path"] == "released_on_disable"
    assert coord.saved[-1][0] == "backup_reserve"
    assert coord.saved[-1][1]["financial_target"] is None
    n = len(hub.writes)
    await coord.async_release_financial_reserve()  # raise is gone: no write
    assert len(hub.writes) == n


async def test_unload_release_stores_its_time_and_a_late_raise_is_financial(
    monkeypatch,
) -> None:
    from freezegun import freeze_time

    from custom_components.alpha_ems_manager import coordinator as mod
    from custom_components.alpha_ems_manager.backup_reserve import (
        REASSERT_MAX_GAP_S,
    )

    monkeypatch.setattr(mod, "read_discharge_cutoff_percent", lambda hass: 10.0)
    hub = FakeHub()
    writer = _writer(hub)
    coord = _coordinator(writer)
    await _step(writer, T0, 20.0, target=80.0, until_s=6 * 3600.0)
    released = T0 + timedelta(minutes=10)
    with freeze_time(released):
        await coord.async_release_financial_reserve()
    stored = coord.saved[-1][1]
    assert stored["released_level"] == 80
    assert stored["released_at"] == released.isoformat()
    # restart: the memory is restored; a raise long after the release is new
    late = released + timedelta(seconds=REASSERT_MAX_GAP_S + 60)
    fresh = _writer(hub)
    fresh.restore(stored, day=DAY, now=0.0, age_s=None, now_utc=late.timestamp())
    assert fresh._released_level == 80  # still inside the planned end
    await _step(fresh, late, 20.0, target=80.0, until_s=3600.0, benefit=0.42)
    entry = fresh._real.write_log[-1]
    assert (entry["kind"], entry["benefit_eur"]) == ("financial", 0.42)
    assert fresh._real.financial_reassert_today == 0
    # a quick restart after the release is still a continuation
    quick = _writer(FakeHub())
    soon = released + timedelta(seconds=REASSERT_MAX_GAP_S - 60)
    quick.restore(stored, day=DAY, now=0.0, age_s=None, now_utc=soon.timestamp())
    await _step(quick, soon, 20.0, target=80.0, until_s=3600.0)
    assert quick._real.write_log[-1]["kind"] == "financial_reassert"


# -- wiring: async_unload_entry --------------------------------------------------


async def test_a_kept_raise_writes_nothing_and_is_stored(monkeypatch) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "read_discharge_cutoff_percent", lambda hass: 10.0)
    hub = FakeHub()
    writer = _writer(hub)
    coord = _coordinator(writer)

    await coord.async_keep_financial_reserve()  # nothing raised: no claim
    assert (hub.writes, coord.saved, writer.last_unload_path) == ([], [], None)

    await _step(writer, T0, 20.0, target=80.0, until_s=3600.0)
    n = len(hub.writes)
    coord.saved.clear()
    await coord.async_keep_financial_reserve()
    assert len(hub.writes) == n
    section = coord.saved[-1][1]
    assert section["last_unload_path"] == "kept_on_unload"
    assert section["financial_target"] == 80.0
    assert section["financial_until"] is not None


async def test_unload_entry_keeps_the_raise_before_the_shutdown(
    hass, setup_integration
) -> None:
    """Normal unload: keep (stores) before the shutdown, flush after it."""
    from unittest.mock import patch

    from custom_components.alpha_ems_manager import async_unload_entry

    coordinator = setup_integration.runtime_data
    order: list[str] = []

    async def shutdown() -> None:
        order.append("shutdown")

    async def flush() -> None:
        order.append("flush")

    def set_section(key, value) -> None:
        order.append(f"set_section:{key}")

    release = AsyncMock()
    writer = coordinator._bind_backup_reserve_writer()
    with (
        patch.object(coordinator, "async_release_financial_reserve", release),
        patch.object(coordinator, "async_shutdown", shutdown),
        patch.object(type(writer), "financial_active", True),
        patch.object(coordinator.runtime_store, "set_section", set_section),
        patch.object(coordinator.runtime_store, "async_flush", flush),
    ):
        assert await async_unload_entry(hass, setup_integration)
    assert order.index("set_section:backup_reserve") < order.index("shutdown")
    assert order.index("shutdown") < order.index("flush")
    release.assert_not_awaited()


async def test_unload_entry_releases_a_disabled_entry_before_the_shutdown(
    hass, setup_integration
) -> None:
    """A disabled entry releases the raise first, then the shutdown."""
    from unittest.mock import patch

    from homeassistant.config_entries import ConfigEntryDisabler

    coordinator = setup_integration.runtime_data
    order: list[str] = []

    async def release() -> None:
        order.append("release")

    async def shutdown() -> None:
        order.append("shutdown")

    keep = AsyncMock()
    with (
        patch.object(coordinator, "async_release_financial_reserve", release),
        patch.object(coordinator, "async_keep_financial_reserve", keep),
        patch.object(coordinator, "async_shutdown", shutdown),
    ):
        # The real core call sets ``disabled_by`` before it unloads the entry.
        await hass.config_entries.async_set_disabled_by(
            setup_integration.entry_id, ConfigEntryDisabler.USER
        )
    assert order == ["release", "shutdown"]
    keep.assert_not_awaited()


async def test_a_failed_platform_unload_releases_nothing(
    hass, setup_integration
) -> None:
    from unittest.mock import patch

    from custom_components.alpha_ems_manager import async_unload_entry

    coordinator = setup_integration.runtime_data
    release = AsyncMock()
    with (
        patch.object(coordinator, "async_release_financial_reserve", release),
        patch.object(
            hass.config_entries,
            "async_unload_platforms",
            AsyncMock(return_value=False),
        ),
    ):
        assert not await async_unload_entry(hass, setup_integration)
    release.assert_not_awaited()
