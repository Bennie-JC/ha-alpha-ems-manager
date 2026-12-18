"""Register probe block in the diagnostics (synthetic data, no writes)."""

from __future__ import annotations

import json
import re
import time
from types import SimpleNamespace

from custom_components.alpha_ems_manager.diagnostics import register_probe_block
from custom_components.alpha_ems_manager.register_probe import (
    PROBE_REGISTERS,
    REASON_NO_SOURCE,
    REASON_TIMEOUT,
    STATUS_OK,
    STATUS_UNAVAILABLE,
    ProbeResult,
    RegisterResult,
)

HEX = re.compile(r"^0x[0-9A-F]{4}$")
KEYS = {"enabled", "last_read_at", "interval_seconds", "registers"}


def _probe(results: tuple[RegisterResult, ...], last_read=None):
    return SimpleNamespace(result=ProbeResult(results, last_read))


def test_ok_and_unavailable_registers() -> None:
    rows = tuple(
        RegisterResult(a, STATUS_OK, 7, None)
        if i % 2
        else RegisterResult(a, STATUS_UNAVAILABLE, None, REASON_TIMEOUT)
        for i, a in enumerate(PROBE_REGISTERS)
    )
    block = register_probe_block(_probe(rows, time.monotonic()))
    assert set(block) == KEYS
    assert block["enabled"] is True
    assert block["interval_seconds"] == 900
    assert isinstance(block["last_read_at"], str)
    assert len(block["registers"]) == len(PROBE_REGISTERS)
    assert all(HEX.match(k) for k in block["registers"])
    assert block["registers"]["0x0855"] == {
        "status": "unavailable",
        "raw": None,
        "reason": "timeout",
    }
    assert block["registers"]["0x0129"] == {"status": "ok", "raw": 7, "reason": None}
    json.dumps(block)


def test_disabled_probe_not_run_and_missing() -> None:
    off = tuple(
        RegisterResult(a, STATUS_UNAVAILABLE, None, REASON_NO_SOURCE)
        for a in PROBE_REGISTERS
    )
    empty = {
        "enabled": False,
        "last_read_at": None,
        "interval_seconds": 900,
        "registers": {},
    }
    assert register_probe_block(_probe(off, 1.0)) == empty
    assert register_probe_block(_probe(off, None)) == empty
    assert register_probe_block(None) == empty


async def test_loaded_and_not_loaded_paths(hass, setup_integration) -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert set(payload["register_probe"]) == KEYS
    assert all(HEX.match(k) for k in payload["register_probe"]["registers"])
    json.dumps(payload["register_probe"], default=str)

    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    entry = setup_integration
    out = await async_get_config_entry_diagnostics(hass, entry)
    assert out["register_probe"] == {
        "enabled": False,
        "last_read_at": None,
        "interval_seconds": 900,
        "registers": {},
    }


def test_ups_reserve_registers_in_block() -> None:  # AC-4
    rows = tuple(
        RegisterResult(a, STATUS_OK, 5, None)
        if a != 0x0712
        else RegisterResult(a, STATUS_UNAVAILABLE, None, REASON_TIMEOUT)
        for a in PROBE_REGISTERS
    )
    regs = register_probe_block(_probe(rows, time.monotonic()))["registers"]
    assert regs["0x0850"] == {"status": "ok", "raw": 5, "reason": None}
    assert regs["0x084F"] == {"status": "ok", "raw": 5, "reason": None}
    assert regs["0x0712"]["reason"] == "timeout"
