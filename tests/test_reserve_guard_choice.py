"""One guard of the reserve: the inverter's register or the EMS hold, never both.

Synthetic values only. The EMS reserve hold is released only while the managed
backup reserve writer shows an armed writer, a fresh read-back equal to the
resolved target, no mismatch and no pending write, with the kill switch on.
Every other state keeps the hold exactly as before.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.backup_reserve import (
    GUARD_EMS_FALLBACK,
    GUARD_INVERTER,
    READBACK_MAX_AGE_S,
    READBACK_REFRESH_S,
    BackupReserveWriter,
)
from custom_components.alpha_ems_manager.battery import BatteryReserve
from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block

from .test_floor_enforcement_own_mode import _coordinator, _fake, _reserve

READBACK = 10.0
CLOCK = 5000.0
TARGET = 40


def _writer(
    *,
    release: bool = True,
    armed: bool = True,
    target: int | None = TARGET,
    readback: float | None = float(TARGET),
    age: float = 10.0,
    mismatch: bool = False,
    pending: int | None = None,
) -> BackupReserveWriter:
    w = BackupReserveWriter()
    w.release_enabled = release
    w.armed = armed
    w.target_pct = target
    w.readback_pct = readback
    w._readback_at = None if readback is None else CLOCK - age
    w._now = CLOCK
    w.mismatch = mismatch
    w.pending_pct = pending
    return w


def _with_writer(hass: HomeAssistant, writer, *, floor: int = 11):
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, float(floor - 1)))
    coord.backup_reserve = writer
    return fake, coord


@pytest.fixture(autouse=True)
def _clock_and_cutoff():
    with (
        patch.object(coord_mod.time, "monotonic", lambda: CLOCK),
        patch(
            "custom_components.alpha_ems_manager.backup_reserve.time.monotonic",
            lambda: CLOCK,
        ),
        patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: READBACK),
    ):
        yield


# -- the guard choice itself --


def test_a_fresh_matching_readback_makes_the_inverter_the_guard() -> None:
    assert _writer().guard(CLOCK) == (GUARD_INVERTER, "readback_matches_target")


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"release": False}, "release_option_off"),
        ({"armed": False}, "writer_not_armed"),
        ({"target": None}, "no_target"),
        ({"readback": None}, "no_fresh_readback"),
        ({"age": READBACK_MAX_AGE_S + 1}, "no_fresh_readback"),
        ({"readback": 35.0}, "readback_differs_from_target"),
        ({"mismatch": True}, "readback_mismatch"),
        ({"pending": 60}, "write_pending"),
    ],
)
def test_every_other_state_keeps_the_ems_guard(kwargs, reason) -> None:
    assert _writer(**kwargs).guard(CLOCK) == (GUARD_EMS_FALLBACK, reason)


def test_a_readback_exactly_two_probe_intervals_old_is_still_fresh() -> None:
    assert _writer(age=READBACK_MAX_AGE_S).guard(CLOCK)[0] == GUARD_INVERTER


def test_a_writer_after_restart_without_a_readback_keeps_the_ems_guard() -> None:
    fresh = BackupReserveWriter()
    assert fresh.guard(CLOCK)[0] == GUARD_EMS_FALLBACK


async def test_the_kill_switch_reaches_the_writer_through_the_step() -> None:
    reads = AsyncMock(return_value=[TARGET])
    writer = BackupReserveWriter(read=reads, write=AsyncMock(), settle_s=0)
    for release, expected in ((True, GUARD_INVERTER), (False, GUARD_EMS_FALLBACK)):
        await writer.async_step(
            now=CLOCK,
            day="d",
            now_iso="t",
            option_on=True,
            hub_set=True,
            reserve_pct=float(TARGET),
            cutoff_pct=10.0,
            outage_suspected=False,
            release_enabled=release,
        )
        assert writer.guard(CLOCK)[0] == expected


def test_the_config_field_defaults_on() -> None:
    assert const.DEFAULT_INVERTER_GUARDS_RESERVE is True
    assert const.CONF_INVERTER_GUARDS_RESERVE == "inverter_guards_reserve"
    field = coord_mod.SourceConfig.__dataclass_fields__["inverter_guards_reserve"]
    assert field.default is True


# -- diagnostics --


def test_diagnostics_name_the_active_guard_and_why() -> None:
    block = backup_reserve_block(_writer())
    assert block["reserve_guard"] == "inverter"
    assert block["reserve_guard_reason"] == "readback_matches_target"
    block = backup_reserve_block(_writer(mismatch=True))
    assert block["reserve_guard"] == "ems_fallback"
    assert block["reserve_guard_reason"] == "readback_mismatch"
    block = backup_reserve_block(None)
    assert block["reserve_guard"] == "ems_fallback"
    assert "reserve_guard_reason" in block


# -- place 1: the physical tick (enforce + renew) --


_FALLBACKS = [
    pytest.param({"mismatch": True}, id="mismatch"),
    pytest.param({"age": READBACK_MAX_AGE_S + 1}, id="stale-readback"),
    pytest.param({"pending": 60}, id="pending-increase"),
    pytest.param({"release": False}, id="kill-switch-off"),
    pytest.param({"armed": False}, id="option-off-or-no-register-or-hub"),
    pytest.param({"readback": None}, id="restart-no-readback-yet"),
    pytest.param({"readback": 35.0}, id="readback-differs"),
]


# -- place 4: a mismatch falls back to the EMS guard at once --


# -- place 2: restart, restore and the early tick --


# -- place 3: the SoC listener --


def _soc_listener_coord(hass: HomeAssistant, writer):
    _, coord = _with_writer(hass, writer)
    coord._execution_lock = asyncio.Lock()
    coord._read_soc_percent = lambda: 12.0
    coord._async_soc_evaluation = AsyncMock()
    coord.hass = MagicMock()
    created = []
    coord.hass.async_create_task = lambda coro: (created.append(1), coro.close())
    return coord, created


def _soc_event():
    return SimpleNamespace(data={"new_state": SimpleNamespace(state="12")})


# -- place 5: outage and a blind source --


def test_the_writer_and_the_hold_share_one_outage_evaluation() -> None:
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord._outage_active = False
    coord.outage_status = {
        "grid": {"source": "phase_voltage", "status": "unknown", "unknown": True}
    }
    assert coord._outage_source_blind() is True
    assert coord._outage_gate_open() is True
    coord.outage_status = {
        "grid": {"source": "phase_voltage", "status": "good", "unknown": False}
    }
    assert coord._outage_gate_open() is False
    coord._outage_active = True
    assert coord._outage_gate_open() is True


def test_readback_age_limit_follows_the_configured_probe_interval() -> None:
    writer = _writer(age=2 * 60 + 1)
    writer.probe_interval_s = 60.0
    assert writer.guard(CLOCK)[0] == GUARD_EMS_FALLBACK
    writer = _writer(age=2 * 60)
    writer.probe_interval_s = 60.0
    assert writer.guard(CLOCK)[0] == GUARD_INVERTER
    # The default interval keeps the module constant.
    assert BackupReserveWriter().probe_interval_s * 2 == READBACK_MAX_AGE_S


# -- the guard result does not depend on the reserve state or the refresh --


def _state(configured: float, effective: float, floor: float | None):
    return BatteryReserve(
        configured_min_soc_percent=configured,
        effective_min_soc_percent=effective,
        source=const.RESERVE_CONFIGURED,
        discharge_floor_percent=floor,
    )


# Emergency reserve off, on-not-raised and on-raised, each with a policy floor
# (the configured minimum) and a ``write_floor_percent`` that differ.
_RESERVE_STATES = [
    pytest.param(_state(12.0, 12.0, 18.0), id="off"),
    pytest.param(_state(12.0, 15.0, 22.0), id="on-not-raised"),
    pytest.param(_state(12.0, 35.0, 41.0), id="on-raised"),
]


@pytest.mark.parametrize("reserve", _RESERVE_STATES)
@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (0.0, GUARD_INVERTER),
        (READBACK_REFRESH_S - 1, GUARD_INVERTER),
        # Between the new refresh interval and the unchanged freshness window.
        (READBACK_REFRESH_S + 1, GUARD_INVERTER),
        (READBACK_MAX_AGE_S, GUARD_INVERTER),
        (READBACK_MAX_AGE_S + 1, GUARD_EMS_FALLBACK),
    ],
)
def test_the_guard_result_is_the_same_in_every_reserve_state(
    hass: HomeAssistant, reserve, age, expected
) -> None:
    assert reserve.write_floor_percent != reserve.configured_min_soc_percent
    assert reserve.write_floor_percent != reserve.effective_min_soc_percent
    coord = _coordinator(hass, reserve)
    coord.backup_reserve = _writer(age=age)
    assert coord.backup_reserve.guard(CLOCK)[0] == expected
    assert coord._inverter_guards_reserve() is (expected == GUARD_INVERTER)
    assert READBACK_MAX_AGE_S == 2 * BackupReserveWriter().probe_interval_s


async def test_a_refresh_does_not_change_the_guard_choice(
    hass: HomeAssistant,
) -> None:
    """A refresh read changes only the age: same guard, same reason."""
    reads = AsyncMock(return_value=[TARGET])
    writer = BackupReserveWriter(read=reads, write=AsyncMock(), settle_s=0)
    await writer.async_step(
        now=CLOCK - 400,
        day="d",
        now_iso="t",
        option_on=True,
        hub_set=True,
        reserve_pct=float(TARGET),
        cutoff_pct=10.0,
        outage_suspected=False,
    )
    before = writer.guard(CLOCK - 400)
    await writer.async_refresh_readback_only(CLOCK - 400 + READBACK_REFRESH_S)
    assert writer.guard(CLOCK - 400 + READBACK_REFRESH_S) == before
    assert before == (GUARD_INVERTER, "readback_matches_target")
