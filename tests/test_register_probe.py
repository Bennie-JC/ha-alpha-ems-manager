"""Read-only register probe: FC03 only, interval gating, per-register errors."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace

from custom_components.alpha_ems_manager import register_probe as rp
from custom_components.alpha_ems_manager.register_probe import (
    PROBE_REGISTERS,
    HubHoldingReader,
    ProbeRunner,
)

MODULE = Path(rp.__file__)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class RecordingHub:
    def __init__(self, fail: set[int] | None = None, hang: set[int] | None = None):
        self.calls: list[tuple] = []
        self.fail = fail or set()
        self.hang = hang or set()

    async def async_pb_call(self, slave, address, value, use_call):
        self.calls.append((slave, address, value, use_call))
        if address in self.hang:
            await asyncio.sleep(3600)
        if address in self.fail:
            return None
        return SimpleNamespace(registers=[address + i for i in range(value)])


def _hass(hub):
    return SimpleNamespace(data={"modbus": {"modbus": hub}})


def _runner(hub, clock=None, **kw):
    clock = clock or Clock()
    return ProbeRunner(HubHoldingReader(_hass(hub)), clock, **kw), clock


def test_probe_registers_exact():  # AC-1
    assert set(PROBE_REGISTERS) == {
        0x0855, 0x0129, 0x012B, 0x0128, 0x0102, 0x0728, 0x06FD, 0x0440,
        0x0729, 0x072A, 0x072B, 0x0850, 0x0712, 0x084F,
    }  # fmt: skip
    assert len(PROBE_REGISTERS) == 14
    assert {0x0850, 0x0712, 0x084F} <= set(PROBE_REGISTERS)


def test_no_write_identifier_in_module():  # AC-2
    names = set()
    for node in ast.walk(ast.parse(MODULE.read_text())):
        for attr in ("id", "attr", "name", "arg"):
            v = getattr(node, attr, None)
            if isinstance(v, str):
                names.add(v)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            names.add(node.value)
    assert not [n for n in names if "write" in n.lower()]


def test_call_type_is_ha_holding_read():
    # Importing the modbus package needs pymodbus (not a dependency here), so
    # the constant is read from the const module's source instead.
    import importlib.util
    import re

    root = Path(importlib.util.find_spec("homeassistant").origin).parent
    text = (root / "components" / "modbus" / "const.py").read_text()
    match = re.search(r'^CALL_TYPE_REGISTER_HOLDING = "(\w+)"', text, re.M)
    assert match
    assert match.group(1) == rp._HOLDING_READ_CALL


async def test_only_holding_reads_on_listed_addresses():  # AC-3
    hub = RecordingHub()
    runner, _ = _runner(hub)
    assert await runner.async_maybe_run()
    assert {c[3] for c in hub.calls} == {"holding"}
    assert len(hub.calls) == 12
    covered = set()
    for _slave, address, count, _t in hub.calls:
        covered.update(range(address, address + count))
    assert covered == set(PROBE_REGISTERS)
    assert (0x0729, 3) in {(c[1], c[2]) for c in hub.calls}
    assert all(r.status == "ok" and r.raw == r.address for r in runner.result.registers)
    assert runner.result.last_read == 1000.0


async def test_interval_gating():  # AC-4
    hub = RecordingHub()
    runner, clock = _runner(hub)
    assert await runner.async_maybe_run()
    clock.now += 899
    assert not await runner.async_maybe_run()
    assert len(hub.calls) == 12
    clock.now += 1
    assert await runner.async_maybe_run()
    assert len(hub.calls) == 24


async def test_error_marks_only_that_register_no_retry():  # AC-5
    hub = RecordingHub(fail={0x0102})
    runner, _ = _runner(hub)
    await runner.async_maybe_run()
    bad = [r for r in runner.result.registers if r.status == "unavailable"]
    assert [(r.address, r.raw, r.reason) for r in bad] == [(0x0102, None, "hub_error")]
    assert sum(1 for c in hub.calls if c[1] == 0x0102) == 1
    assert len(hub.calls) == 12


async def test_group_error_marks_group_and_timeout_code():
    hub = RecordingHub(fail={0x0729}, hang={0x0440})
    runner, _ = _runner(hub, timeout=0.01)
    await runner.async_maybe_run()
    got = {r.address: (r.status, r.reason) for r in runner.result.registers}
    assert got[0x0440] == ("unavailable", "timeout")
    for a in (0x0729, 0x072A, 0x072B):
        assert got[a] == ("unavailable", "hub_error")
    assert got[0x0855][0] == "ok"
    assert {r.reason for r in runner.result.registers} <= rp.REASON_CODES | {None}


async def test_no_reader_reports_no_source_without_calls():  # AC-6
    clock = Clock()
    runner = ProbeRunner(None, clock)
    assert runner.result.last_read is None
    await runner.async_maybe_run()
    assert [r.address for r in runner.result.registers] == list(PROBE_REGISTERS)
    assert all(
        (r.status, r.raw, r.reason) == ("unavailable", None, "no_source")
        for r in runner.result.registers
    )


async def test_missing_hub_is_hub_error():
    runner = ProbeRunner(HubHoldingReader(SimpleNamespace(data={})), Clock())
    await runner.async_maybe_run()
    assert all(r.reason == "hub_error" for r in runner.result.registers)


def test_reader_does_not_expose_hub():
    public = [n for n in dir(HubHoldingReader) if not n.startswith("_")]
    assert public == ["read_holding_registers"]


async def test_ups_reserve_registers_only_read_via_holding():  # AC-2
    hub = RecordingHub()
    runner, _ = _runner(hub)
    await runner.async_maybe_run()
    reserve = {0x0850, 0x0712, 0x084F}
    seen = [c for c in hub.calls if c[1] in reserve]
    assert {c[1] for c in seen} == reserve
    assert all(c[2] == 1 and c[3] == "holding" for c in seen)
    assert {c[3] for c in hub.calls} == {"holding"}
