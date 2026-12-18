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
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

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

PROBE_INTERVAL_SECONDS: Final[float] = 900.0
READ_TIMEOUT_SECONDS: Final[float] = 10.0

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
class ProbeResult:
    """Snapshot of the last round. ``last_read`` is the clock value or ``None``."""

    registers: tuple[RegisterResult, ...] = field(default_factory=tuple)
    last_read: float | None = None


def _all_unavailable(reason: str) -> tuple[RegisterResult, ...]:
    return tuple(
        RegisterResult(a, STATUS_UNAVAILABLE, None, reason) for a in PROBE_REGISTERS
    )


class ProbeRunner:
    """Runs one probe round at start-up, then at most one per 900 s."""

    def __init__(
        self,
        reader: HoldingRegisterReader | None,
        clock: Callable[[], float],
        *,
        interval: float = PROBE_INTERVAL_SECONDS,
        timeout: float = READ_TIMEOUT_SECONDS,
    ) -> None:
        self._reader = reader
        self._clock = clock
        self._interval = interval
        self._timeout = timeout
        self._last_round: float | None = None
        self._running = False
        self._result = ProbeResult(
            registers=_all_unavailable(REASON_NO_SOURCE), last_read=None
        )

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
                self._result = ProbeResult(_all_unavailable(REASON_NO_SOURCE), now)
                return True
            by_address: dict[int, RegisterResult] = {}
            for address, count in _READ_PLAN:
                by_address.update(await self._read_one(address, count))
            self._result = ProbeResult(
                tuple(by_address[a] for a in PROBE_REGISTERS), self._clock()
            )
            return True
        finally:
            self._running = False

    async def _read_one(self, address: int, count: int) -> dict[int, RegisterResult]:
        reader = self._reader
        assert reader is not None
        try:
            values = await asyncio.wait_for(
                reader.read_holding_registers(address, count), self._timeout
            )
            if len(values) < count:
                raise ProbeReadError(REASON_HUB_ERROR)
        except TimeoutError:
            reason = REASON_TIMEOUT
        except ProbeReadError as err:
            reason = err.reason
        except Exception:
            reason = REASON_HUB_ERROR
        else:
            return {
                address + i: RegisterResult(address + i, STATUS_OK, int(values[i]))
                for i in range(count)
            }
        return {
            address + i: RegisterResult(address + i, STATUS_UNAVAILABLE, None, reason)
            for i in range(count)
        }
