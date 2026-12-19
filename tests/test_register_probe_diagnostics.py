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
    BlockResult,
    ProbeResult,
    RegisterResult,
)

HEX = re.compile(r"^0x[0-9A-F]{4}$")
KEYS = {"enabled", "last_read_at", "interval_seconds", "registers", "blocks"}
BLOCK_KEYS = {
    "name",
    "start",
    "count",
    "status",
    "reason",
    "values",
    "changed",
    "read_at",
}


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


def test_interval_seconds_follows_the_configured_interval() -> None:
    probe = _probe((), time.monotonic())
    probe.interval = 60.0
    assert register_probe_block(probe)["interval_seconds"] == 60
    assert set(register_probe_block(probe)) == KEYS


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
        "blocks": [],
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
        "blocks": [],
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


def test_blocks_shape() -> None:
    ok = BlockResult(
        "0x0100-0x0102", 0x0100, 3, STATUS_OK, None, (1, 2, 3), ((0x0101, 7, 2),), 5.0
    )
    bad = BlockResult(
        "0x0800-0x0801", 0x0800, 2, STATUS_UNAVAILABLE, REASON_TIMEOUT, None, None, 5.0
    )
    first = BlockResult("0x0740-0x0741", 0x0740, 2, STATUS_OK, None, (4, 4), None, 5.0)
    probe = SimpleNamespace(
        result=ProbeResult(
            tuple(RegisterResult(a, STATUS_OK, 1, None) for a in PROBE_REGISTERS),
            time.monotonic(),
            (ok, bad, first),
        )
    )
    rows = register_probe_block(probe)["blocks"]
    assert [set(r) for r in rows] == [BLOCK_KEYS] * 3
    assert rows[0]["start"] == "0x0100"
    assert rows[0]["values"] == [1, 2, 3]
    assert rows[0]["changed"] == [{"address": "0x0101", "previous": 7, "current": 2}]
    assert (rows[1]["status"], rows[1]["reason"], rows[1]["values"]) == (
        "unavailable",
        "timeout",
        None,
    )
    assert rows[1]["changed"] is None and rows[2]["changed"] is None
    assert isinstance(rows[0]["read_at"], str)
    json.dumps(rows)
