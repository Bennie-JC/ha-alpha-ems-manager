"""Managed backup reserve writer: a state machine behind a hard guard.

The writer keeps the inverter's own backup reserve level in line with the EMS
emergency-reserve component of the floor. In this release it can never write:
the target register is unconfirmed (``BACKUP_RESERVE_WRITE_REGISTER is None``),
so the writer never arms, computes only the intended action, and makes no call
of any kind. The write function is a stub that raises; a later, reviewed change
replaces it once the register and its scaling are confirmed.

Rules, each tested against a recording fake hub:

* the target is the reserve component, never ``effective_min_soc_percent``,
  rounded up to the next allowed level and never below the read cutoff;
* a write is intended only on a level change, never during an outage or while
  the outage source is unknown, at most ``MAX_WRITES_PER_DAY`` per day and at
  least ``MIN_WRITE_INTERVAL_S`` apart;
* one read-back after a write; a mismatch, failure or stale read-back sets
  ``mismatch`` and blocks further writes until the next level change.
"""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final

from . import alphaess_device as device
from .register_probe import PROBE_INTERVAL_SECONDS

MAX_WRITES_PER_DAY: Final = 6
MIN_WRITE_INTERVAL_S: Final = 15 * 60.0
#: A read-back older than two probe rounds is stale.
READBACK_MAX_AGE_S: Final = 2 * PROBE_INTERVAL_SECONDS

REASON_OPTION_OFF: Final = "option_off"
REASON_REGISTER_UNCONFIRMED: Final = "register_unconfirmed"
REASON_SCALE_UNCONFIRMED: Final = "scale_unconfirmed"
REASON_REGISTER_FORBIDDEN: Final = "register_forbidden"
REASON_NO_HUB: Final = "no_hub"
REASON_ARMED: Final = "armed"

ReadFn = Callable[[int, int], Awaitable[list[int]]]
WriteFn = Callable[[int, int], Awaitable[None]]


class BackupReserveWriteDisabled(RuntimeError):
    """Raised by the stub write: no inverter write exists in this release."""


async def write_backup_reserve_register_disabled(register: int, raw: int) -> None:
    """Stub of the one write. It always raises and never reaches a hub."""
    raise BackupReserveWriteDisabled("backup reserve write is not enabled")


def target_level(reserve_pct: float | None, cutoff_pct: float | None) -> int | None:
    """Round the reserve component up to the next allowed level, or ``None``.

    ``None`` without a finite reserve. A readable cutoff above the reserve lifts
    the target to it; the cutoff is never hardcoded.
    """
    if reserve_pct is None or isinstance(reserve_pct, bool):
        return None
    if not math.isfinite(reserve_pct):
        return None
    wanted = float(reserve_pct)
    if cutoff_pct is not None and math.isfinite(cutoff_pct):
        wanted = max(wanted, float(cutoff_pct))
    for level in device.BACKUP_RESERVE_ALLOWED:
        if level >= wanted:
            return level
    return device.BACKUP_RESERVE_ALLOWED[-1]


@dataclass
class _Ledger:
    """Write counters: a day key, writes today, writes in total, last write."""

    day: str = ""
    today: int = 0
    total: int = 0
    last_at: float | None = None
    last_iso: str | None = None
    last_level: int | None = None

    def roll(self, day: str) -> None:
        if self.day != day:
            self.day = day
            self.today = 0

    def allows(self, now: float) -> bool:
        if self.today >= MAX_WRITES_PER_DAY:
            return False
        return self.last_at is None or now - self.last_at >= MIN_WRITE_INTERVAL_S

    def record(self, now: float, iso: str, level: int) -> None:
        self.today += 1
        self.total += 1
        self.last_at = now
        self.last_iso = iso
        self.last_level = level


class BackupReserveWriter:
    """Decides, and when armed performs, the managed backup reserve write."""

    def __init__(
        self,
        *,
        read: ReadFn | None = None,
        write: WriteFn = write_backup_reserve_register_disabled,
    ) -> None:
        self._read = read
        self._write = write
        # Real writes (persisted) and the simulated intents of an unarmed writer
        # (memory only), so an unarmed writer still shows one intent per change.
        self._real = _Ledger()
        self._sim = _Ledger()
        self.target_pct: int | None = None
        self.intended_write_pct: int | None = None
        self.readback_pct: float | None = None
        self._readback_at: float | None = None
        self.mismatch = False
        self._mismatch_level: int | None = None
        self.armed = False
        self.reason: str = REASON_OPTION_OFF
        self._now: float | None = None

    # -- persistence ----------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """The state worth surviving a restart: the real write counters."""
        r = self._real
        return {
            "day": r.day,
            "today": r.today,
            "total": r.total,
            "last_at": r.last_iso,
            "last_level": r.last_level,
            "mismatch": self.mismatch,
            "mismatch_level": self._mismatch_level,
        }

    def restore(self, raw: Any, *, day: str, now: float, age_s: float | None) -> None:
        """Restore counters from storage; malformed input leaves a clean state.

        ``age_s`` is the age of the stored last write (``None`` if unknown), so
        the minimum interval also holds across a restart.
        """
        if not isinstance(raw, dict):
            return
        try:
            stored_day = str(raw.get("day") or "")
            today = int(raw.get("today") or 0)
            total = int(raw.get("total") or 0)
        except (TypeError, ValueError):
            return
        if today < 0 or total < 0:
            return
        self._real.day = stored_day
        self._real.today = today if stored_day == day else 0
        self._real.total = total
        last = raw.get("last_at")
        self._real.last_iso = last if isinstance(last, str) else None
        if self._real.last_iso is not None and age_s is not None and age_s >= 0:
            self._real.last_at = now - age_s
        level = raw.get("last_level")
        self._real.last_level = level if isinstance(level, int) else None
        self.mismatch = bool(raw.get("mismatch"))
        mismatch_level = raw.get("mismatch_level")
        self._mismatch_level = (
            mismatch_level if isinstance(mismatch_level, int) else None
        )
        if self._mismatch_level is None:
            self.mismatch = False

    # -- arming ---------------------------------------------------------------

    def _arming(self, option_on: bool, hub_set: bool) -> tuple[bool, str]:
        register = device.BACKUP_RESERVE_WRITE_REGISTER
        if not option_on:
            return False, REASON_OPTION_OFF
        if register is None:
            return False, REASON_REGISTER_UNCONFIRMED
        if register in device.NEVER_WRITE_REGISTERS:
            return False, REASON_REGISTER_FORBIDDEN
        if device.BACKUP_RESERVE_SCALE is None:
            return False, REASON_SCALE_UNCONFIRMED
        if not hub_set or self._read is None:
            return False, REASON_NO_HUB
        return True, REASON_ARMED

    # -- one cycle ------------------------------------------------------------

    async def async_step(
        self,
        *,
        now: float,
        day: str,
        now_iso: str,
        option_on: bool,
        hub_set: bool,
        reserve_pct: float | None,
        cutoff_pct: float | None,
        outage_suspected: bool | None,
    ) -> None:
        """Run one cycle. Unarmed: compute only. Armed: may write and read back."""
        self._now = now
        self.armed, self.reason = self._arming(option_on, hub_set)
        self.target_pct = target_level(reserve_pct, cutoff_pct)
        self.intended_write_pct = None
        if not option_on:
            return
        ledger = self._real if self.armed else self._sim
        ledger.roll(day)
        if self.mismatch and self.target_pct != self._mismatch_level:
            self.mismatch = False
            self._mismatch_level = None
        if self.armed:
            await self._refresh_readback(now)
        target = self.target_pct
        if target is None or self.mismatch or outage_suspected is not False:
            return
        reference = self._reference_level(ledger)
        if target == reference:
            return
        if not ledger.allows(now):
            return
        self.intended_write_pct = target
        if not self.armed:
            ledger.record(now, now_iso, target)
            return
        await self._write_and_verify(ledger, now, now_iso, target)

    def _reference_level(self, ledger: _Ledger) -> int | None:
        """Last fresh read-back when there is one, else the last level written."""
        if self.readback_pct is not None and self._readback_fresh():
            return round(self.readback_pct)
        return ledger.last_level

    def _readback_fresh(self) -> bool:
        return (
            self._readback_at is not None
            and self._now is not None
            and 0 <= self._now - self._readback_at <= READBACK_MAX_AGE_S
        )

    async def _read_register(self, now: float) -> bool:
        """One read of the target register; return whether it was understood."""
        register = device.BACKUP_RESERVE_WRITE_REGISTER
        scale = device.BACKUP_RESERVE_SCALE
        if self._read is None or register is None or not scale:
            return False
        try:
            values = await self._read(register, 1)
            raw = int(values[0])
        except Exception:
            self.readback_pct = None
            return False
        self.readback_pct = raw / scale
        self._readback_at = now
        return True

    async def _refresh_readback(self, now: float) -> None:
        if self._readback_at is None or now - self._readback_at >= (
            PROBE_INTERVAL_SECONDS
        ):
            await self._read_register(now)

    async def _write_and_verify(
        self, ledger: _Ledger, now: float, now_iso: str, level: int
    ) -> None:
        register = device.BACKUP_RESERVE_WRITE_REGISTER
        scale = device.BACKUP_RESERVE_SCALE
        refusal = device.backup_reserve_write_refusal(register, level)
        if refusal is not None or register is None or not scale:
            self.intended_write_pct = None
            self.reason = refusal or REASON_REGISTER_UNCONFIRMED
            self.armed = False
            return
        ledger.record(now, now_iso, level)
        try:
            await self._write(register, level * scale)
        except Exception:
            self._set_mismatch(level)
            return
        ok = await self._read_register(now)
        if not ok or self.readback_pct is None or round(self.readback_pct) != level:
            self._set_mismatch(level)

    def _set_mismatch(self, level: int) -> None:
        self.mismatch = True
        self._mismatch_level = level

    # -- diagnostics ----------------------------------------------------------

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        """The ``backup_reserve`` diagnostics block (no entity ids, no secrets)."""
        ref = now if now is not None else self._now
        age = (
            round(ref - self._readback_at, 1)
            if ref is not None and self._readback_at is not None
            else None
        )
        return {
            "target_pct": self.target_pct,
            "intended_write_pct": self.intended_write_pct,
            "readback_pct": self.readback_pct,
            "readback_age_s": age,
            "last_write_at": self._real.last_iso,
            "writes_today": self._real.today,
            "writes_total": self._real.total,
            "mismatch": self.mismatch,
            "armed": self.armed,
            "reason": self.reason,
        }
