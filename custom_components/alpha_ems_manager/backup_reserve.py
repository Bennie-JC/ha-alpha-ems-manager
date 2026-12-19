"""Managed backup reserve writer: a state machine behind a hard guard.

The writer keeps the inverter's own backup reserve level in line with the EMS
emergency-reserve component of the floor (D-0380). The one write is the Home
Assistant core service ``modbus.write_register`` on the single register in
``BACKUP_RESERVE_WRITE_REGISTER``, called only from
:func:`async_write_backup_reserve` after ``backup_reserve_write_refusal`` passes.
The option is off by default; unarmed, the writer computes only the intended
action and makes no call. The two registers in ``NEVER_WRITE_REGISTERS`` are
refused, and the EMS never writes the time-period enable to work around an
ignored write: that case ends in ``mismatch`` with no retry.

Rules, each tested against a recording fake hub:

* one source: the target is the level the emergency-reserve system already
  resolved (season, weather warnings, announced outages, agenda, override, user
  targets, hysteresis), rounded to an integer and clamped to 10..100 and to the
  read protection value. The writer has no level logic of its own, and never
  reads ``effective_min_soc_percent``;
* a write is intended only on a level change, never during an outage or while
  the outage source is unknown, at most ``MAX_WRITES_PER_DAY`` per day and at
  least ``MIN_WRITE_INTERVAL_S`` apart;
* an increase always has priority over a decrease: the last daily slot is kept
  for increases, so a decrease is never the sixth write of a day. A held-back
  change stays pending and is written at the first allowed moment;
* a write needs a fresh read-back that differs from the target, so a restart
  alone never causes a write;
* one read-back after a write; a mismatch, failure or stale read-back sets
  ``mismatch`` (reason ``readback_mismatch``) and blocks further writes until
  the next level change. The reserve dispatch hold is not touched here.
"""

from __future__ import annotations

import asyncio
import math
import time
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
REASON_READBACK_MISMATCH: Final = "readback_mismatch"
REASON_PENDING_OUTAGE: Final = "pending_outage"
REASON_PENDING_INTERVAL: Final = "pending_interval"
REASON_PENDING_DAILY_CAP: Final = "pending_daily_cap"
REASON_PENDING_BUDGET: Final = "pending_budget_for_increase"
REASON_READBACK_MISMATCH_FLAG_OFF: Final = "readback_mismatch_flag_off"

#: Which guard holds the reserve: the inverter (its register) or the EMS hold.
GUARD_INVERTER: Final = "inverter"
GUARD_EMS_FALLBACK: Final = "ems_fallback"
GUARD_REASON_INVERTER: Final = "readback_matches_target"
GUARD_REASON_KILL_SWITCH_OFF: Final = "release_option_off"
GUARD_REASON_NOT_ARMED: Final = "writer_not_armed"
GUARD_REASON_NO_TARGET: Final = "no_target"
GUARD_REASON_NO_READBACK: Final = "no_fresh_readback"
GUARD_REASON_READBACK_DIFFERS: Final = "readback_differs_from_target"
GUARD_REASON_MISMATCH: Final = "readback_mismatch"
GUARD_REASON_PENDING: Final = "write_pending"
#: Pause between a write and its read-back, so the inverter can apply it.
READBACK_SETTLE_S: Final = 2.0

ReadFn = Callable[[int, int], Awaitable[list[int]]]
#: ``(register, level_percent)``; the scale is applied at the write site.
WriteFn = Callable[[int, int], Awaitable[None]]


class BackupReserveWriteDisabled(RuntimeError):
    """Raised by the stub write: no inverter write exists in this release."""


async def write_backup_reserve_register_disabled(register: int, level: int) -> None:
    """Default write of a writer with no write bound: it always raises."""
    raise BackupReserveWriteDisabled("no backup reserve write is bound")


async def async_write_backup_reserve(
    hass: Any, hub: str, slave: int, register: int, level: int
) -> None:
    """Write one backup reserve level through ``modbus.write_register``.

    The only inverter write of this module. Refused (``BackupReserveWriteDisabled``)
    unless ``backup_reserve_write_refusal`` passes: the register must be the
    confirmed one and not forbidden, the level an integer in 10..100. The raw
    value is ``level * BACKUP_RESERVE_SCALE``.
    """
    refusal = device.backup_reserve_write_refusal(register, level)
    scale = device.BACKUP_RESERVE_SCALE
    if refusal is not None or not scale or not hub:
        raise BackupReserveWriteDisabled(refusal or "write refused")
    await hass.services.async_call(
        "modbus",
        "write_register",
        # A one-element list makes the hub use function code 16; some inverters
        # do not answer function code 6.
        {"hub": hub, "slave": slave, "address": register, "value": [level * scale]},
        blocking=True,
    )


def reserve_target_source(decision: Any, override_percent: float | None) -> str | None:
    """Where the resolved reserve target comes from, for diagnostics only.

    One of ``override``, ``season``, ``weather``, ``outage``, ``agenda`` or
    ``normal``; ``None`` without an enabled reserve decision. It never changes
    the level: the level is the decision's own.
    """
    if decision is None or not getattr(decision, "enabled", False):
        return None
    risk = decision.risk
    level = int(risk.level)
    code = str(getattr(risk, "reason_code", "") or "")
    if level == 0:
        return "override" if override_percent is not None else "normal"
    if level == 1:
        return "season"
    if code.startswith("warning_") or level in (2, 3):
        return "weather"
    if "calendar" in code:
        return "agenda"
    return "outage"


def target_level(reserve_pct: float | None, cutoff_pct: float | None) -> int | None:
    """The level to write for a resolved reserve percent, or ``None``.

    The resolved reserve rounded to an integer, never below the read protection
    value (ceiling), clamped to 10..100. ``None`` without a finite reserve (the
    feature is off or there is no decision).
    """
    if reserve_pct is None or isinstance(reserve_pct, bool):
        return None
    if not math.isfinite(reserve_pct):
        return None
    wanted = float(reserve_pct)
    low = float(device.BACKUP_RESERVE_MIN)
    if cutoff_pct is not None and math.isfinite(cutoff_pct):
        low = max(low, math.ceil(float(cutoff_pct)))
    level = round(max(wanted, low))
    return min(device.BACKUP_RESERVE_MAX, max(device.BACKUP_RESERVE_MIN, level))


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
        settle_s: float = READBACK_SETTLE_S,
    ) -> None:
        self._read = read
        self._write = write
        self._settle_s = settle_s
        #: Raw time-period flag register, read only; ``None`` when unread.
        self.time_period_flag: int | None = None
        # Real writes (persisted) and the simulated intents of an unarmed writer
        # (memory only), so an unarmed writer still shows one intent per change.
        self._real = _Ledger()
        self._sim = _Ledger()
        self.target_pct: int | None = None
        #: The resolved reserve percent before rounding, and where it came from.
        self.resolved_level: float | None = None
        self.target_source: str | None = None
        #: The target when a change is held back by a rule (written when allowed).
        self.pending_pct: int | None = None
        self.intended_write_pct: int | None = None
        self.readback_pct: float | None = None
        self._readback_at: float | None = None
        self.mismatch = False
        self._mismatch_level: int | None = None
        self.armed = False
        self.reason: str = REASON_OPTION_OFF
        self._now: float | None = None
        #: Kill switch of the automatic hold release (set each step).
        self.release_enabled = True
        #: Configured probe interval; the read-back is fresh for two of them.
        self.probe_interval_s: float = PROBE_INTERVAL_SECONDS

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

    def bind(self, read: ReadFn, write: WriteFn) -> None:
        """Bind the read and write functions (once, when a hub is configured)."""
        self._read = read
        self._write = write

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
        target_source: str | None = None,
        release_enabled: bool = True,
    ) -> None:
        """Run one cycle. Unarmed: compute only. Armed: may write and read back."""
        self._now = now
        self.release_enabled = release_enabled
        self.armed, self.reason = self._arming(option_on, hub_set)
        self.target_pct = target_level(reserve_pct, cutoff_pct)
        self.resolved_level = (
            round(float(reserve_pct), 1)
            if isinstance(reserve_pct, int | float) and math.isfinite(reserve_pct)
            else None
        )
        self.target_source = target_source
        self.intended_write_pct = None
        self.pending_pct = None
        if not option_on:
            return
        ledger = self._real if self.armed else self._sim
        ledger.roll(day)
        if self.mismatch and self.target_pct != self._mismatch_level:
            self.mismatch = False
            self._mismatch_level = None
        if self.armed:
            await self._refresh_readback(now)
        if self.mismatch:
            self.reason = self._mismatch_reason()
        target = self.target_pct
        if target is None or self.mismatch:
            return
        reference = self._reference_level(ledger)
        if self.armed and reference is None:
            return  # no fresh read-back: read first, never write blind
        if target == reference:
            return
        held = self._held_back(ledger, now, outage_suspected, target, reference)
        if held is not None:
            self.pending_pct = target
            if self.armed:
                self.reason = held
            return
        self.intended_write_pct = target
        if not self.armed:
            ledger.record(now, now_iso, target)
            return
        await self._write_and_verify(ledger, now, now_iso, target)

    @staticmethod
    def _held_back(
        ledger: _Ledger,
        now: float,
        outage_suspected: bool | None,
        target: int,
        reference: int | None,
    ) -> str | None:
        """Why the change waits, or ``None`` when it may be written now.

        An increase may use every daily slot; a decrease never takes the last
        one, so a held-back increase always has a slot left.
        """
        if outage_suspected is not False:
            return REASON_PENDING_OUTAGE
        if ledger.today >= MAX_WRITES_PER_DAY:
            return REASON_PENDING_DAILY_CAP
        increase = reference is None or target > reference
        if not increase and ledger.today >= MAX_WRITES_PER_DAY - 1:
            return REASON_PENDING_BUDGET
        if not ledger.allows(now):
            return REASON_PENDING_INTERVAL
        return None

    def _reference_level(self, ledger: _Ledger) -> int | None:
        """The fresh read-back if armed; else the last intended level."""
        if self.readback_pct is not None and self._readback_fresh():
            return round(self.readback_pct)
        return None if self.armed else ledger.last_level

    def _readback_fresh(self, now: float | None = None) -> bool:
        ref = self._now if now is None else now
        return (
            self._readback_at is not None
            and ref is not None
            and 0 <= ref - self._readback_at <= 2 * self.probe_interval_s
        )

    def guard(self, now: float | None = None) -> tuple[str, str]:
        """Which guard holds the reserve now, and why: ``(guard, reason)``.

        ``inverter`` only while every condition holds: the release option is
        on, the writer is armed, the last read-back equals the resolved target,
        it is fresh (two probe intervals), there is no mismatch and no write is
        pending. Anything else, or a restart before the first read-back, is
        ``ems_fallback``: the EMS hold stays as it was.
        """
        ref = time.monotonic() if now is None else now
        if not self.release_enabled:
            reason = GUARD_REASON_KILL_SWITCH_OFF
        elif not self.armed:
            reason = GUARD_REASON_NOT_ARMED
        elif self.target_pct is None:
            reason = GUARD_REASON_NO_TARGET
        elif self.mismatch:
            reason = GUARD_REASON_MISMATCH
        elif self.pending_pct is not None:
            reason = GUARD_REASON_PENDING
        elif self.readback_pct is None or not self._readback_fresh(ref):
            reason = GUARD_REASON_NO_READBACK
        elif round(self.readback_pct) != self.target_pct:
            reason = GUARD_REASON_READBACK_DIFFERS
        else:
            return GUARD_INVERTER, GUARD_REASON_INVERTER
        return GUARD_EMS_FALLBACK, reason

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
            self.probe_interval_s
        ):
            await self._read_register(now)
            await self._read_flag()

    async def _read_flag(self) -> None:
        """Read the time-period flag (read only); it is never written."""
        if self._read is None:
            return
        try:
            values = await self._read(device.BACKUP_RESERVE_FLAG_READ_REGISTER, 1)
            self.time_period_flag = int(values[0])
        except Exception:
            self.time_period_flag = None

    def _mismatch_reason(self) -> str:
        flag = self.time_period_flag
        if flag is not None and not flag & device.BACKUP_RESERVE_FLAG_BIT:
            return REASON_READBACK_MISMATCH_FLAG_OFF
        return REASON_READBACK_MISMATCH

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
        await self._read_flag()  # before the write; read only
        ledger.record(now, now_iso, level)
        try:
            await self._write(register, level)
        except Exception:
            self._set_mismatch(level)
            return
        if self._settle_s > 0:
            await asyncio.sleep(self._settle_s)
        ok = await self._read_register(now)
        await self._read_flag()
        if not ok or self.readback_pct is None or round(self.readback_pct) != level:
            self._set_mismatch(level)

    def _set_mismatch(self, level: int) -> None:
        self.mismatch = True
        self._mismatch_level = level
        self.reason = self._mismatch_reason()

    # -- diagnostics ----------------------------------------------------------

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        """The ``backup_reserve`` diagnostics block (no entity ids, no secrets)."""
        ref = now if now is not None else self._now
        age = (
            round(ref - self._readback_at, 1)
            if ref is not None and self._readback_at is not None
            else None
        )
        guard, guard_reason = self.guard(now)
        return {
            "reserve_guard": guard,
            "reserve_guard_reason": guard_reason,
            "resolved_level": self.resolved_level,
            "target_pct": self.target_pct,
            "target_source": self.target_source,
            "last_written_pct": self._real.last_level,
            "pending_pct": self.pending_pct,
            "intended_write_pct": self.intended_write_pct,
            "readback_pct": self.readback_pct,
            "readback_age_s": age,
            "last_write_at": self._real.last_iso,
            "writes_today": self._real.today,
            "writes_total": self._real.total,
            "mismatch": self.mismatch,
            "armed": self.armed,
            "reason": self.reason,
            "time_period_flag": self.time_period_flag,
        }
