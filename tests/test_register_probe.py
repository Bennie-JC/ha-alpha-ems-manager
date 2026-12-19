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
    assert len(hub.calls) == 23
    covered = set()
    for _slave, address, count, _t in hub.calls[:12]:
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
    assert len(hub.calls) == 23
    clock.now += 1
    assert await runner.async_maybe_run()
    assert len(hub.calls) == 46


async def test_error_marks_only_that_register_no_retry():  # AC-5
    hub = RecordingHub(fail={0x0102})
    runner, _ = _runner(hub)
    await runner.async_maybe_run()
    bad = [r for r in runner.result.registers if r.status == "unavailable"]
    assert [(r.address, r.raw, r.reason) for r in bad] == [(0x0102, None, "hub_error")]
    assert sum(1 for c in hub.calls if c[1] == 0x0102) == 1
    assert len(hub.calls) == 23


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
    seen = [c for c in hub.calls[:12] if c[1] in reserve]
    assert {c[1] for c in seen} == reserve
    assert all(c[2] == 1 and c[3] == "holding" for c in seen)
    assert {c[3] for c in hub.calls} == {"holding"}


# --- configuration blocks (before/after diff scan) -------------------------

_EXPECTED_BLOCKS = (
    (0x084F, 0x0861),
    (0x0800, 0x0811),
    (0x0100, 0x0148),
    (0x0740, 0x074E),
    (0x08D0, 0x08D5),
    (0x0880, 0x088A),
    (0x0400, 0x0452),
    (0x08B0, 0x08C1),
    (0x1900, 0x1909),
    (0x0700, 0x0730),
    (0x2200, 0x2230),
)


def _block_calls(hub):
    starts = {b[1] for b in rp.PROBE_BLOCKS}
    return [c for c in hub.calls if c[1] in starts and c[2] > 3]


def test_probe_blocks_exact():  # AC-1
    assert tuple((s, s + n - 1) for _name, s, n in rp.PROBE_BLOCKS) == _EXPECTED_BLOCKS
    assert all(0 < n <= 125 for _name, _s, n in rp.PROBE_BLOCKS)
    assert rp.PROBE_BLOCKS[0][0] == "0x084F-0x0861"


async def test_blocks_read_with_one_holding_read_each():  # AC-2
    hub = RecordingHub()
    runner, _ = _runner(hub)
    await runner.async_maybe_run()
    assert {c[3] for c in hub.calls} == {"holding"}
    assert [(c[1], c[2]) for c in hub.calls[12:]] == [
        (s, n) for _name, s, n in rp.PROBE_BLOCKS
    ]
    blocks = runner.result.blocks
    assert [b.status for b in blocks] == ["ok"] * 11
    assert all(b.values == tuple(range(b.start, b.start + b.count)) for b in blocks)
    assert all(b.changed is None for b in blocks)
    assert all(b.read_at == 1000.0 for b in blocks)


async def test_block_error_marks_only_that_block_no_retry():  # AC-3
    first = rp.PROBE_BLOCKS[2][1]
    hub = RecordingHub(fail={first}, hang={rp.PROBE_BLOCKS[5][1]})
    runner, _ = _runner(hub, timeout=0.01)
    await runner.async_maybe_run()
    bad = {
        b.name: (b.reason, b.values, b.changed)
        for b in runner.result.blocks
        if b.status == "unavailable"
    }
    assert bad == {
        rp.PROBE_BLOCKS[2][0]: ("hub_error", None, None),
        rp.PROBE_BLOCKS[5][0]: ("timeout", None, None),
    }
    assert sum(1 for c in hub.calls if c[1] == first and c[2] > 3) == 1
    assert len(_block_calls(hub)) == 11


async def test_illegal_address_reason_is_kept_for_a_block():  # AC-3
    class Illegal:
        async def read_holding_registers(self, address, count):
            if address == 0x2200:
                raise rp.ProbeReadError(rp.REASON_ILLEGAL_ADDRESS)
            return [0] * count

    runner = ProbeRunner(Illegal(), Clock())
    await runner.async_maybe_run()
    reasons = {b.name: b.reason for b in runner.result.blocks if b.reason}
    assert reasons == {"0x2200-0x2230": "illegal_address"}


async def test_changed_after_two_reads_and_failure_keeps_previous():  # AC-4
    class Scripted:
        def __init__(self):
            self.round = 0
            self.calls = []

        async def read_holding_registers(self, address, count):
            self.calls.append((address, count))
            if count <= 3:
                return [1] * count
            if self.round == 2 and address == 0x0800:
                raise TimeoutError  # transient: a rejected block is not retried
            base = [5] * count
            if address == 0x0100 and self.round >= 2:
                base[3] = 9  # one address differs from round one onwards
            if address == 0x0100 and self.round == 3:
                base[3] = 9
                base[4] = 8
            return base

    reader = Scripted()
    clock = Clock()
    runner = ProbeRunner(reader, clock)
    by_name = lambda: {b.name: b for b in runner.result.blocks}  # noqa: E731
    for n in (1, 2, 3):
        reader.round = n
        assert await runner.async_maybe_run()
        clock.now += 900
        if n == 1:
            assert all(b.changed is None for b in runner.result.blocks)
        if n == 2:
            blocks = by_name()
            assert blocks["0x0100-0x0148"].changed == ((0x0103, 5, 9),)
            assert blocks["0x0800-0x0811"].status == "unavailable"
            assert blocks["0x0800-0x0811"].changed is None
            assert blocks["0x0800-0x0811"].values is None
            assert blocks["0x0880-0x088A"].changed == ()
    # Round 3: the failed block compares against the round-1 values.
    blocks = by_name()
    assert blocks["0x0100-0x0148"].changed == ((0x0104, 5, 8),)
    assert blocks["0x0800-0x0811"].status == "ok"
    assert blocks["0x0800-0x0811"].changed == ()


async def test_round_stays_within_budget_when_hub_never_answers():  # AC-6
    class Silent:
        calls = 0

        async def read_holding_registers(self, address, count):
            Silent.calls += 1
            await asyncio.sleep(3600)

    clock = Clock()
    runner = ProbeRunner(Silent(), clock, timeout=0.05, round_timeout=0.12)
    loop = asyncio.get_running_loop()
    started = loop.time()
    ran = asyncio.create_task(runner.async_maybe_run())
    # A concurrent coordinator-style update is not held up by the probe.
    other = asyncio.create_task(asyncio.sleep(0))
    await other
    assert not ran.done()
    assert await ran
    assert loop.time() - started < 2
    assert {b.reason for b in runner.result.blocks} == {"timeout"}
    assert {r.reason for r in runner.result.registers} == {"timeout"}
    assert Silent.calls < 23  # later reads were skipped once the budget ran out
    clock.now += 899
    assert not await runner.async_maybe_run()


_REJECTED = (0x0700, 0x2200)


def _block_reads(hub, start):
    return sum(1 for c in hub.calls if c[1] == start and c[2] > 3)


async def _rounds(runner, clock, n):
    for _ in range(n):
        assert await runner.async_maybe_run()
        clock.now += 900


async def test_rejected_blocks_are_read_once_and_stay_unavailable():  # AC-1, AC-2
    hub = RecordingHub(fail=set(_REJECTED))
    runner, clock = _runner(hub)
    for _ in range(3):
        await _rounds(runner, clock, 1)
        by = {b.name: b for b in runner.result.blocks}
        for start in _REJECTED:
            b = next(x for x in runner.result.blocks if x.start == start)
            assert (b.status, b.reason, b.values) == ("unavailable", "hub_error", None)
        assert sum(b.status == "ok" for b in by.values()) == 9
    for start in _REJECTED:
        assert _block_reads(hub, start) == 1
    others = [s for _n, s, _c in rp.PROBE_BLOCKS if s not in _REJECTED]
    assert all(_block_reads(hub, s) == 3 for s in others)


class _Scripted:
    def __init__(self, errors):
        self.errors = errors  # address -> exception
        self.calls = []
        self.down = False

    async def read_holding_registers(self, address, count):
        self.calls.append((address, count))
        if self.down:
            raise rp.ProbeReadError(rp.REASON_HUB_ERROR)
        if address in self.errors:
            raise self.errors[address]
        return [0] * count


async def test_illegal_address_is_skipped_but_timeout_is_not():  # AC-3
    reader = _Scripted(
        {
            0x2200: rp.ProbeReadError(rp.REASON_ILLEGAL_ADDRESS),
            0x0700: TimeoutError(),
        }
    )
    clock = Clock()
    runner = ProbeRunner(reader, clock)
    await _rounds(runner, clock, 3)
    count = lambda a: sum(1 for c in reader.calls if c[0] == a and c[1] > 3)  # noqa: E731
    assert count(0x2200) == 1
    assert count(0x0700) == 3
    reasons = {b.start: b.reason for b in runner.result.blocks if b.reason}
    assert reasons == {0x2200: "illegal_address", 0x0700: "timeout"}


async def test_nothing_is_cached_when_every_read_fails():  # AC-4
    reader = _Scripted({})
    reader.down = True
    clock = Clock()
    runner = ProbeRunner(reader, clock)
    await _rounds(runner, clock, 1)
    assert runner._skipped == {}
    first = len(reader.calls)
    reader.down = False
    await _rounds(runner, clock, 1)
    assert len(reader.calls) == 2 * first
    assert all(b.status == "ok" for b in runner.result.blocks)


async def test_skip_logs_one_debug_record_and_nothing_louder(caplog):  # AC-5
    import logging

    hub = RecordingHub(fail=set(_REJECTED))
    runner, clock = _runner(hub)
    with caplog.at_level(logging.DEBUG, logger=rp.__name__):
        await _rounds(runner, clock, 3)
    records = [r for r in caplog.records if r.name == rp.__name__]
    assert len(records) == 2
    assert {r.levelno for r in records} == {logging.DEBUG}


async def test_new_runner_probes_rejected_blocks_again():  # AC-6
    hub = RecordingHub(fail=set(_REJECTED))
    for _ in range(2):
        runner, clock = _runner(hub)
        await _rounds(runner, clock, 2)
    for start in _REJECTED:
        assert _block_reads(hub, start) == 2
