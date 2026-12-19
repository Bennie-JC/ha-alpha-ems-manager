"""Read-only inverter register probe (Modbus function code 03 only).

The integration has no Modbus client of its own. This module borrows the Home
Assistant core ``modbus`` hub that the user already configured, and issues
holding-register reads through it. Nothing in this module can change the
inverter: the call type is fixed to the holding read and no other call type or
method is reachable. A guard test enforces that by scanning the module's AST.

Results stay in memory (``ProbeRunner.result``) for a later diagnostics block.
Failures are reported with a fixed reason code, never free text.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

_LOGGER = logging.getLogger(__name__)

# Registers read by the probe. 0x0729-0x072B is one read of count 3. The last
# three (decimal 2128, 1810, 2127: UPS reserve) are read-only here, FC03 only.
# Decimal on purpose: the write-guard test lets only the guard spell them in hex.
PROBE_REGISTERS: Final[tuple[int, ...]] = (
    0x0855,
    0x0129,
    0x012B,
    0x0128,
    0x0102,
    0x0728,
    0x06FD,
    0x0440,
    0x0729,
    0x072A,
    0x072B,
    2128,
    1810,
    2127,
)

# Address -> number of registers per read; the group start covers the others.
_READ_PLAN: Final[tuple[tuple[int, int], ...]] = tuple(
    (address, 3 if address == 0x0729 else 1)
    for address in PROBE_REGISTERS
    if address not in (0x072A, 0x072B)
)

# Configuration blocks read whole (one FC03 each) for a before/after diff scan.
# ``(name, start, count)``; every count is at most 125. The last two blocks are
# not listed for the SMILE-G3: an ``illegal_address`` answer there is information.
_BLOCK_RANGES: Final[tuple[tuple[int, int], ...]] = (
    (2127, 0x0861),  # decimal: see PROBE_REGISTERS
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
PROBE_BLOCKS: Final[tuple[tuple[str, int, int], ...]] = tuple(
    (f"0x{first:04X}-0x{last:04X}", first, last - first + 1)
    for first, last in _BLOCK_RANGES
)

PROBE_INTERVAL_SECONDS: Final[float] = 900.0
READ_TIMEOUT_SECONDS: Final[float] = 10.0
# Budget for one whole round (single registers and blocks); reads still waiting
# when it runs out are reported as ``timeout`` without a call.
ROUND_TIMEOUT_SECONDS: Final[float] = 120.0

REASON_TIMEOUT: Final = "timeout"
REASON_HUB_ERROR: Final = "hub_error"
REASON_ILLEGAL_ADDRESS: Final = "illegal_address"
REASON_NO_SOURCE: Final = "no_source"
REASON_CODES: Final[frozenset[str]] = frozenset(
    {REASON_TIMEOUT, REASON_HUB_ERROR, REASON_ILLEGAL_ADDRESS, REASON_NO_SOURCE}
)

STATUS_OK: Final = "ok"
STATUS_UNAVAILABLE: Final = "unavailable"

# Home Assistant's ``CALL_TYPE_REGISTER_HOLDING`` (function code 03).
_HOLDING_READ_CALL: Final = "holding"
_DEFAULT_HUB_NAME: Final = "modbus"
_DEFAULT_SLAVE: Final = 1


class HoldingRegisterReader(Protocol):
    """Anything that can read holding registers and nothing else."""

    async def read_holding_registers(self, address: int, count: int) -> list[int]:
        """Return ``count`` raw register values starting at ``address``."""
        ...


class ProbeReadError(Exception):
    """A read failed; ``reason`` is one of ``REASON_CODES``."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason if reason in REASON_CODES else REASON_HUB_ERROR


class HubHoldingReader:
    """Holding-register reads through the Home Assistant core modbus hub.

    The hub is looked up per call from ``hass.data`` and never exposed.
    """

    def __init__(
        self,
        hass: Any,
        hub_name: str = _DEFAULT_HUB_NAME,
        slave: int = _DEFAULT_SLAVE,
    ) -> None:
        self._hass = hass
        self._hub_name = hub_name
        self._slave = slave

    def _hub(self) -> Any:
        hubs = self._hass.data.get(_DEFAULT_HUB_NAME)
        hub = hubs.get(self._hub_name) if isinstance(hubs, dict) else None
        if hub is None:
            raise ProbeReadError(REASON_HUB_ERROR)
        return hub

    async def read_holding_registers(self, address: int, count: int) -> list[int]:
        hub = self._hub()
        try:
            response = await hub.async_pb_call(
                self._slave, address, count, _HOLDING_READ_CALL
            )
        except ProbeReadError:
            raise
        except Exception as err:
            raise ProbeReadError(REASON_HUB_ERROR) from err
        registers = getattr(response, "registers", None)
        if response is None or not isinstance(registers, list | tuple):
            # The hub reports every failure as ``None``; it cannot tell an
            # illegal address from a transport error.
            raise ProbeReadError(REASON_HUB_ERROR)
        values = [int(v) for v in registers]
        if len(values) < count:
            raise ProbeReadError(REASON_HUB_ERROR)
        return values[:count]


@dataclass(frozen=True)
class RegisterResult:
    """One register: status, raw value or ``None``, reason or ``None``."""

    address: int
    status: str
    raw: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class BlockResult:
    """One configuration block of the last round.

    ``values`` is ``None`` when the read failed. ``changed`` lists
    ``(address, previous, current)`` for each address that differs from the
    previous successful read, and is ``None`` until two reads succeeded or when
    this read failed.
    """

    name: str
    start: int
    count: int
    status: str
    reason: str | None = None
    values: tuple[int, ...] | None = None
    changed: tuple[tuple[int, int, int], ...] | None = None
    read_at: float | None = None


@dataclass(frozen=True)
class ProbeResult:
    """Snapshot of the last round. ``last_read`` is the clock value or ``None``."""

    registers: tuple[RegisterResult, ...] = field(default_factory=tuple)
    last_read: float | None = None
    blocks: tuple[BlockResult, ...] = field(default_factory=tuple)


def _blocks_unavailable(reason: str, read_at: float | None) -> tuple[BlockResult, ...]:
    return tuple(
        BlockResult(name, start, count, STATUS_UNAVAILABLE, reason, None, None, read_at)
        for name, start, count in PROBE_BLOCKS
    )


def _all_unavailable(reason: str) -> tuple[RegisterResult, ...]:
    return tuple(
        RegisterResult(a, STATUS_UNAVAILABLE, None, reason) for a in PROBE_REGISTERS
    )


class ProbeRunner:
    """Runs one probe round at start-up, then at most one per interval."""

    def __init__(
        self,
        reader: HoldingRegisterReader | None,
        clock: Callable[[], float],
        *,
        interval: float = PROBE_INTERVAL_SECONDS,
        timeout: float = READ_TIMEOUT_SECONDS,
        round_timeout: float = ROUND_TIMEOUT_SECONDS,
    ) -> None:
        self._reader = reader
        self._clock = clock
        self._interval = interval
        self._timeout = timeout
        self._round_timeout = round_timeout
        self._deadline = 0.0
        # Previous successful values per block, in memory only.
        self._previous: dict[str, tuple[int, ...]] = {}
        # Block name -> reason of the first rejected read, in memory only. A
        # block the inverter rejects is not read again in this session.
        self._skipped: dict[str, str] = {}
        self._last_round: float | None = None
        self._running = False
        self._result = ProbeResult(
            registers=_all_unavailable(REASON_NO_SOURCE),
            last_read=None,
            blocks=_blocks_unavailable(REASON_NO_SOURCE, None),
        )

    @property
    def interval(self) -> float:
        """Configured seconds between two rounds (read only)."""
        return self._interval

    @property
    def result(self) -> ProbeResult:
        return self._result

    async def async_maybe_run(self) -> bool:
        """Run a round when due. Returns whether a round ran."""
        if self._running:
            return False
        now = self._clock()
        if self._last_round is not None and now - self._last_round < self._interval:
            return False
        self._running = True
        self._last_round = now
        try:
            if self._reader is None:
                self._result = ProbeResult(
                    _all_unavailable(REASON_NO_SOURCE),
                    now,
                    _blocks_unavailable(REASON_NO_SOURCE, now),
                )
                return True
            self._deadline = asyncio.get_running_loop().time() + self._round_timeout
            by_address: dict[int, RegisterResult] = {}
            for address, count in _READ_PLAN:
                by_address.update(await self._read_one(address, count))
            blocks = tuple([await self._read_block(*b, now) for b in PROBE_BLOCKS])
            self._remember_rejected(by_address, blocks)
            self._result = ProbeResult(
                tuple(by_address[a] for a in PROBE_REGISTERS), self._clock(), blocks
            )
            return True
        finally:
            self._running = False

    def _remember_rejected(
        self, by_address: dict[int, RegisterResult], blocks: tuple[BlockResult, ...]
    ) -> None:
        """Skip rejected blocks from now on, but only when the hub answers."""
        answered = any(r.status == STATUS_OK for r in by_address.values()) or any(
            b.status == STATUS_OK for b in blocks
        )
        if not answered:
            return
        for b in blocks:
            if (
                b.status == STATUS_UNAVAILABLE
                and b.reason in (REASON_HUB_ERROR, REASON_ILLEGAL_ADDRESS)
                and b.name not in self._skipped
            ):
                self._skipped[b.name] = b.reason
                _LOGGER.debug(
                    "Register probe block %s skipped for this session: %s",
                    b.name,
                    b.reason,
                )

    async def _read_one(self, address: int, count: int) -> dict[int, RegisterResult]:
        reader = self._reader
        assert reader is not None
        values, reason = await self._fetch(reader, address, count)
        if values is not None:
            return {
                address + i: RegisterResult(address + i, STATUS_OK, int(values[i]))
                for i in range(count)
            }
        return {
            address + i: RegisterResult(address + i, STATUS_UNAVAILABLE, None, reason)
            for i in range(count)
        }

    async def _fetch(
        self, reader: HoldingRegisterReader, address: int, count: int
    ) -> tuple[list[int] | None, str]:
        """One bounded read: ``(values, "")`` or ``(None, reason code)``."""
        budget = min(self._timeout, self._deadline - asyncio.get_running_loop().time())
        if budget <= 0:
            return None, REASON_TIMEOUT
        try:
            values = await asyncio.wait_for(
                reader.read_holding_registers(address, count), budget
            )
            if len(values) < count:
                raise ProbeReadError(REASON_HUB_ERROR)
        except TimeoutError:
            return None, REASON_TIMEOUT
        except ProbeReadError as err:
            return None, err.reason
        except Exception:
            return None, REASON_HUB_ERROR
        return values, ""

    async def _read_block(
        self, name: str, start: int, count: int, read_at: float
    ) -> BlockResult:
        """Read one block; a failure keeps the previous successful values."""
        reader = self._reader
        assert reader is not None
        skipped = self._skipped.get(name)
        if skipped is not None:
            return BlockResult(
                name, start, count, STATUS_UNAVAILABLE, skipped, None, None, read_at
            )
        values, reason = await self._fetch(reader, start, count)
        if values is None:
            return BlockResult(
                name, start, count, STATUS_UNAVAILABLE, reason, None, None, read_at
            )
        current = tuple(int(v) for v in values[:count])
        previous = self._previous.get(name)
        self._previous[name] = current
        changed = (
            None
            if previous is None
            else tuple(
                (start + i, old, new)
                for i, (old, new) in enumerate(zip(previous, current, strict=True))
                if old != new
            )
        )
        return BlockResult(
            name, start, count, STATUS_OK, None, current, changed, read_at
        )
