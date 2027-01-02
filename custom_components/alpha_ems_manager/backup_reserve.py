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
import functools
import logging
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from . import alphaess_device as device
from .register_probe import PROBE_INTERVAL_SECONDS

POST_WRITE_WINDOW_S: Final = 60.0

_LOGGER = logging.getLogger(__name__)

#: Lifetime counter fields when no counter is wired.
LIFETIME_FIELDS_EMPTY: Final = {
    "lifetime_writes_total": 0,
    "writes_per_day_30d": 0.0,
    "lifetime_warning": False,
    "lifetime_counting_since": None,
}

MAX_WRITES_PER_DAY: Final = 6
MIN_WRITE_INTERVAL_S: Final = 15 * 60.0
#: Financial raises/lowers have their own daily budget; they never consume the
#: emergency one, and the return to the emergency level bypasses both caps.
FINANCIAL_MAX_WRITES_PER_DAY: Final = 16
#: A financial target moves only past this band (percent points) ...
FINANCIAL_HYSTERESIS_PCT: Final = 2
#: While a raise is valid, a target lowering smaller than this (percent points)
#: is ignored: it does not spend a write slot. Raises and larger drops act.
FINANCIAL_SMALL_DROP_PCT: Final = 5
#: Daily writes of the combined raise cap kept for restoring a released hold
#: (``KIND_FINANCIAL_REASSERT``): plan updates may use only the rest.
FINANCIAL_RESTORE_RESERVED_WRITES: Final = 1
#: Of the plan-raise slots, how many an intraday hold raise leaves for a raise
#: that protects a planned grid charge (internal constant, not an option).
FINANCIAL_CHARGE_PROTECT_WRITES: Final = 1
#: A charge row starting within this horizon counts as a planned charge.
FINANCIAL_CHARGE_PROTECT_HORIZON_S: Final = 24 * 3600.0
#: ... and not sooner than this after the previous financial move.
FINANCIAL_MIN_HOLD_S: Final = 30 * 60.0
#: A financial raise always ends: at most this long, and never without an end.
FINANCIAL_MAX_RAISE_S: Final = 12 * 3600.0
#: A raise counts as a continuation (reassert) only when it resumes within this
#: time after the release; a later raise is a new financial decision.
REASSERT_MAX_GAP_S: Final = 3600.0
#: Minimum estimated decision benefit (EUR) a charge needs before it may
#: release a financial hold. A known benefit below it keeps the raise.
FINANCIAL_RELEASE_MIN_BENEFIT_EUR: Final = 0.02
#: Minimum estimated decision benefit (EUR) a hold needs before it may spend a
#: raise write: same hurdle as a release. A known benefit below it is skipped.
FINANCIAL_HOLD_MIN_BENEFIT_EUR: Final = 0.02
#: A hold window shorter than this many quarters (a single quarter between two
#: non-hold rows) is not worth a raise write.
FINANCIAL_HOLD_MIN_QUARTERS: Final = 2
# The last daily plan slot is kept for a hold that is worth it and long enough
# (or one that protects a planned charge); an unknown benefit does not qualify.
FINANCIAL_LAST_SLOT_MIN_BENEFIT_EUR: Final = 0.10
# Exit threshold of the last-slot hold hysteresis (option financial_hold_hysteresis).
FINANCIAL_LAST_SLOT_EXIT_BENEFIT_EUR: Final = 0.05
FINANCIAL_LAST_SLOT_MIN_QUARTERS: Final = 4
#: A planned charge cannot start with less SoC headroom than the smaller of its
#: row energy and this figure; the raise is then kept (#3222).
CHARGE_START_MIN_HEADROOM_KWH: Final = 1.0
KIND_EMERGENCY: Final = "emergency"
KIND_FINANCIAL: Final = "financial"
KIND_FINANCIAL_END: Final = "financial_end"
#: A raise to the level of the raise just released, inside that raise's end
#: (a restart or install cycle). Own counter, limited only by the combined
#: raise cap, inside the D-0380 bound.
KIND_FINANCIAL_REASSERT: Final = "financial_reassert"
#: Additive ``source`` of a write-log entry (#3257), by write kind. A raise that
#: was handed over from storage after a restart is ``restore`` instead.
SOURCE_RESTORE: Final = "restore"
WRITE_SOURCE_BY_KIND: Final = {
    KIND_EMERGENCY: "emergency",
    KIND_FINANCIAL: "financial_plan",
    KIND_FINANCIAL_END: "financial_end",
    KIND_FINANCIAL_REASSERT: "financial_reassert",
}
#: Raise writes (financial + re-assert) per day: the D-0380 figure.
RAISE_MAX_WRITES_PER_DAY: Final = 16
#: Detail entries of lost holds kept per day in the diagnostics summary.
UNPROTECTED_HOLDS_MAX: Final = 10
#: Diagnostics only (D-0314): a hold worth at least this much that was refused
#: for lack of a write slot is reported as ``unprotected_valuable_hold``.
UNPROTECTED_VALUABLE_HOLD_MIN_EUR: Final = 0.10
#: Skip reasons that mean "no write slot left". ``pending_interval`` is a short
#: wait of a write that will happen, and the by-value skips are the EMS's own
#: choice: neither counts.
UNPROTECTED_VALUABLE_HOLD_REASONS: Final = (
    "hold_budget_spent",
    "hold_last_slot_reserved",
    "pending_daily_cap",  # REASON_PENDING_DAILY_CAP, defined further down
)


def _parse_iso_utc(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _readback_covers_hold(
    readback_pct: float | None,
    soc_pct: float | None,
) -> bool:
    """Whether a fresh read-back already holds the battery (display only).

    Only the read-back against ``floor(SoC)`` counts, never the writer's
    ``target_pct``: with a refused hold that is the plain emergency level, so
    a read-back at it would hide the very alarm this block exists for.
    """
    if (
        isinstance(readback_pct, bool)
        or not isinstance(readback_pct, (int, float))
        or not math.isfinite(readback_pct)
    ):
        return False
    if (
        isinstance(soc_pct, (int, float))
        and not isinstance(soc_pct, bool)
        and math.isfinite(soc_pct)
    ):
        from .ems.execution.decision import readback_holds_soc

        return readback_holds_soc(readback_pct, soc_pct)
    return False


def derive_unprotected_valuable_hold(
    entries: list[dict[str, Any]],
    now_iso: str | None,
    prior_since: str | None,
    readback_pct: float | None = None,
    soc_pct: float | None = None,
) -> tuple[dict[str, Any], str | None]:
    """The ``unprotected_valuable_hold`` block and the ``since`` to keep.

    Active when a current entry (``window_until`` after ``now_iso``) has a
    reason in ``UNPROTECTED_VALUABLE_HOLD_REASONS`` and a loss of at least
    ``UNPROTECTED_VALUABLE_HOLD_MIN_EUR`` once scaled by the remaining share of
    its window (``noted_at`` to ``window_until``; an entry without ``noted_at``
    keeps its full loss). The largest remaining value supplies value and
    reason; values are never summed and ``valuable_windows`` counts the
    distinct window ends. Pure: no clock of its own, display only.

    A fresh register read-back (``readback_pct``, None when stale or absent)
    that already holds the battery (at or above ``floor(soc_pct)``) means the
    hold is physically protected: the block is then inactive with reason
    ``readback_covers_hold``. When nothing is active but a current entry has an
    unknown window value (``estimated_loss_reason`` ``benefit_unknown``), the
    block is inactive with reason ``window_value_unknown``, also when the
    read-back covers the hold; no stored amount is ever shown for it.
    """
    now = _parse_iso_utc(now_iso)
    best: dict[str, Any] | None = None
    best_value = 0.0
    windows: set[datetime] = set()
    unknown_window = False
    if now is not None:
        for entry in entries:
            loss = entry.get("estimated_loss_eur")
            until = _parse_iso_utc(entry.get("window_until"))
            if (
                entry.get("reason") in UNPROTECTED_VALUABLE_HOLD_REASONS
                and entry.get("estimated_loss_reason") == "benefit_unknown"
                and until is not None
                and until > now
            ):
                unknown_window = True
            if (
                entry.get("reason") not in UNPROTECTED_VALUABLE_HOLD_REASONS
                or not isinstance(loss, (int, float))
                or isinstance(loss, bool)
                or not math.isfinite(loss)
                or until is None
                or until <= now
            ):
                continue
            value = float(loss)
            noted = _parse_iso_utc(entry.get("noted_at"))
            if noted is not None and noted < until:
                share = (until - now) / (until - noted)
                value = round(value * min(max(share, 0.0), 1.0), 4)
            else:
                value = round(value, 4)
            if value < UNPROTECTED_VALUABLE_HOLD_MIN_EUR:
                continue
            windows.add(until)
            if best is None or value > best_value:
                best = entry
                best_value = value
    if best is None:
        return (
            {
                "active": False,
                "hold_value_eur": None,
                "reason": "window_value_unknown" if unknown_window else None,
                "since": None,
                "valuable_windows": 0,
            },
            None,
        )
    if _readback_covers_hold(readback_pct, soc_pct):
        return (
            {
                "active": False,
                "hold_value_eur": None,
                "reason": "readback_covers_hold",
                "since": None,
                "valuable_windows": 0,
            },
            None,
        )
    return (
        {
            "active": True,
            "hold_value_eur": best_value,
            "reason": best["reason"],
            "since": prior_since,
            "valuable_windows": len(windows),
        },
        prior_since,
    )


#: Longest per-day write log published in diagnostics (oldest dropped first).
WRITE_LOG_MAX: Final = 12
#: Multi-day write history (diagnostics and accounting only): days and entries kept.
WRITE_HISTORY_DAYS: Final = 7
WRITE_HISTORY_MAX: Final = 200
#: A read-back older than two probe rounds is stale.
READBACK_MAX_AGE_S: Final = 2 * PROBE_INTERVAL_SECONDS
#: While armed, the read-back is refreshed at least this often (read only).
READBACK_REFRESH_S: Final = 300.0

DECISION_NONE: Final = "none"
DECISION_UNCHANGED: Final = "unchanged"
DECISION_WRITTEN: Final = "written"
DECISION_HELD_BACK: Final = "held_back"
DECISION_CAPPED_BY_SOC: Final = "capped_by_soc"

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


def _financial_plan_slots(charge_ahead: bool, protects_charge: bool) -> int:
    """Daily slots a KIND_FINANCIAL raise may use (shared by every reader).

    An intraday hold raise leaves ``FINANCIAL_CHARGE_PROTECT_WRITES`` back while
    a charge lies ahead; the raise that protects that charge may use them.
    """
    slots = FINANCIAL_MAX_WRITES_PER_DAY - FINANCIAL_RESTORE_RESERVED_WRITES
    if charge_ahead and not protects_charge:
        slots -= FINANCIAL_CHARGE_PROTECT_WRITES
    return slots


def financial_write_level(
    raised: int | None, target: float, soc: float
) -> tuple[int, int] | None:
    """``(new level, SoC cap)`` the financial raise would choose, else ``None``.

    ``None`` when the level cannot be derived (unknown SoC or target). The cap
    falls back to the raised level when the SoC gives none. Pure.
    """
    wanted = effective_reserve(None, target, soc)
    if wanted is None:
        return None
    cap = effective_reserve(None, soc, soc) or raised
    if cap is None:
        return None
    return min(wanted, cap), cap


def clamp_financial_level_to_soc(
    level: int,
    soc_now: float | None,
    planned_charge_target: float | None,
    emergency: int | None,
) -> int:
    """Lower a financial reserve ``level`` to floor(live SoC) at dispatch (pure).

    A reserve above the SoC makes the inverter grid-charge. The level stays
    when it is not above floor(``soc_now``), when a planned charge row targets
    at least that level (that raise protects the charge), or when ``soc_now``
    is unknown. A lowered level never goes below ``emergency`` or the 10 %
    inverter floor.
    """
    if (
        not isinstance(soc_now, int | float)
        or isinstance(soc_now, bool)
        or not math.isfinite(soc_now)
    ):
        return level
    cap = math.floor(soc_now)
    if level <= cap:
        return level
    if (
        isinstance(planned_charge_target, int | float)
        and not isinstance(planned_charge_target, bool)
        and math.isfinite(planned_charge_target)
        and level <= planned_charge_target
    ):
        return level
    floor_level = max(cap, device.BACKUP_RESERVE_MIN, emergency or 0)
    return min(level, floor_level)


def financial_level_needs_write(raised: int | None, target: float, soc: float) -> bool:
    """Whether ``target`` at ``soc`` needs a new or changed raise write (pure).

    Mirrors the level choice of ``_financial_level``. False only while a raise
    is active (``raised``) and the level for this target stays inside the
    hysteresis band of the raised level (nothing to write). Unknown input needs
    a write.
    """
    choice = financial_write_level(raised, target, soc)
    if raised is None or choice is None:
        return True
    new, cap = choice
    if raised <= cap and 0 < raised - new < FINANCIAL_SMALL_DROP_PCT:
        return False  # a small plan lowering still within the SoC cap is ignored
    if cap < raised:
        return True  # the SoC cap lowers the level: a write
    return abs(new - raised) >= FINANCIAL_HYSTERESIS_PCT


@dataclass(frozen=True)
class WriteGateRules:
    """Read-only copy of the hold gate constants (for shadow replays)."""

    raise_cap_per_day: int
    min_interval_s: float
    min_benefit_eur: float
    min_quarters: int
    last_slot_min_benefit_eur: float
    last_slot_min_quarters: int
    charge_protect_horizon_s: float


def write_gate_rules() -> WriteGateRules:
    """The live gate constants, read at call time (never copied elsewhere)."""
    return WriteGateRules(
        raise_cap_per_day=RAISE_MAX_WRITES_PER_DAY,
        min_interval_s=MIN_WRITE_INTERVAL_S,
        min_benefit_eur=FINANCIAL_HOLD_MIN_BENEFIT_EUR,
        min_quarters=FINANCIAL_HOLD_MIN_QUARTERS,
        last_slot_min_benefit_eur=FINANCIAL_LAST_SLOT_MIN_BENEFIT_EUR,
        last_slot_min_quarters=FINANCIAL_LAST_SLOT_MIN_QUARTERS,
        charge_protect_horizon_s=FINANCIAL_CHARGE_PROTECT_HORIZON_S,
    )


def financial_plan_slots(charge_ahead: bool, protects_charge: bool) -> int:
    """Public read-only alias of the daily plan-slot rule."""
    return _financial_plan_slots(charge_ahead, protects_charge)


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


#: Last resort for releasing a raise without any known emergency level (the
#: lower, normal-season default); the coordinator hands over the season value.
FALLBACK_EMERGENCY_PCT = 30.0
#: State of a restored financial hold (``restored_hold_state``).
RESTORED_NONE = "none"
RESTORED_WAITING = "waiting"
RESTORED_KEPT = "kept"
RESTORED_ENDED = "ended"
DECISION_RESTORED_WAITING = "restored_hold_waiting"

#: How a stored raise was treated at start (``last_start_path``).
START_EXPIRED: Final = "expired_at_start"
START_KEPT: Final = "kept_at_start"

#: The two ways an unload can treat an active raise (``last_unload_path``).
UNLOAD_KEPT = "kept_on_unload"
UNLOAD_RELEASED = "released_on_disable"
UNLOAD_PATHS = (UNLOAD_KEPT, UNLOAD_RELEASED)


def effective_reserve(
    emergency: int | None, financial_target: float | None, soc: float | None
) -> int | None:
    """``max(emergency, min(financial_target, soc))`` clamped to 10..100.

    A missing target gives the emergency level. A target without a known SoC is
    ignored: it could start grid charging. ``None`` only without any input.
    """

    def _ok(v: Any) -> bool:
        return (
            isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)
        )

    level: float | None = None
    if _ok(financial_target) and _ok(soc):
        # Round down: a reserve above the SoC makes the inverter grid-charge.
        level = float(
            math.floor(min(float(financial_target), float(soc)))  # type: ignore[arg-type]
        )
    if level is None:
        if emergency is None:
            return None
        level = float(emergency)
    elif emergency is not None:
        level = max(level, float(emergency))
    return min(device.BACKUP_RESERVE_MAX, max(device.BACKUP_RESERVE_MIN, round(level)))


def _prune_write_history(items: list[dict[str, Any]], day: str) -> list[dict[str, Any]]:
    """Keep the last ``WRITE_HISTORY_DAYS`` days and at most ``WRITE_HISTORY_MAX``."""
    try:
        first = (
            date.fromisoformat(day) - timedelta(days=WRITE_HISTORY_DAYS - 1)
        ).isoformat()
    except ValueError:
        first = ""
    kept = [e for e in items if not first or str(e.get("day") or "") >= first]
    return kept[-WRITE_HISTORY_MAX:]


@dataclass
class _Ledger:
    """Write counters: a day key, writes today, writes in total, last write."""

    day: str = ""
    today: int = 0
    financial_today: int = 0
    financial_end_today: int = 0
    financial_reassert_today: int = 0
    total: int = 0
    last_at: float | None = None
    last_iso: str | None = None
    last_level: int | None = None
    #: Today's writes (bounded, stored with the counters): time, value, kind, reason.
    write_log: list[dict[str, Any]] = field(default_factory=list)
    #: Writes of the last days; not reset by ``roll``. Diagnostics only.
    write_history: list[dict[str, Any]] = field(default_factory=list)
    #: Financial writes today whose known benefit was below the hold minimum.
    low_benefit_writes_today: int = 0
    #: Skipped hold raises today by reason.
    hold_skips_today: dict[str, int] = field(default_factory=dict)

    def roll(self, day: str) -> None:
        if self.day != day:
            self.day = day
            self.write_log = []
            self.low_benefit_writes_today = 0
            self.hold_skips_today = {}
            self.today = 0
            self.financial_today = 0
            self.financial_end_today = 0
            self.financial_reassert_today = 0

    def allows(self, now: float) -> bool:
        if self.today >= MAX_WRITES_PER_DAY:
            return False
        return self.last_at is None or now - self.last_at >= MIN_WRITE_INTERVAL_S

    def allows_interval(self, now: float) -> bool:
        return self.last_at is None or now - self.last_at >= MIN_WRITE_INTERVAL_S

    def record(
        self,
        now: float,
        iso: str,
        level: int,
        kind: str = KIND_EMERGENCY,
        reason: str | None = None,
        source: str | None = None,
        benefit_eur: float | None = None,
        benefit_at: str | None = None,
    ) -> None:
        benefit = (
            float(benefit_eur)
            if isinstance(benefit_eur, float) and math.isfinite(benefit_eur)
            else None
        )
        self.write_log.append(
            {
                "at": iso,
                "level": level,
                "kind": kind,
                "reason": reason,
                "source": source or WRITE_SOURCE_BY_KIND.get(kind, kind),
                "benefit_eur": benefit,
                **({"benefit_at": benefit_at} if benefit_at is not None else {}),
            }
        )
        del self.write_log[:-WRITE_LOG_MAX]
        slot_index = (
            self.today + 1
            if kind == KIND_EMERGENCY
            else self.financial_end_today + 1
            if kind == KIND_FINANCIAL_END
            else self.financial_reassert_today + 1
            if kind == KIND_FINANCIAL_REASSERT
            else self.financial_today + 1
        )
        self.write_history.append(
            {
                "day": self.day,
                "at": iso,
                "kind": kind,
                "level": level,
                "benefit_eur": benefit,
                **({"benefit_at": benefit_at} if benefit_at is not None else {}),
                "source": source or WRITE_SOURCE_BY_KIND.get(kind, kind),
                "reason": reason,
                "slot_index": slot_index,
            }
        )
        self.write_history = _prune_write_history(self.write_history, self.day)
        if (
            kind in (KIND_FINANCIAL, KIND_FINANCIAL_REASSERT)
            and benefit is not None
            and benefit < FINANCIAL_HOLD_MIN_BENEFIT_EUR
        ):
            self.low_benefit_writes_today += 1
        if kind == KIND_EMERGENCY:
            self.today += 1
        elif kind == KIND_FINANCIAL_END:
            # The release after a hold has its own counter so a restart does
            # not spend the daily financial budget. It still sets last_at
            # below, so the minimum interval between any two writes (flash
            # wear) also delays the next re-raise.
            self.financial_end_today += 1
        elif kind == KIND_FINANCIAL_REASSERT:
            self.financial_reassert_today += 1
        else:
            self.financial_today += 1
        self.total += 1
        self.last_at = now
        self.last_iso = iso
        self.last_level = level


def _marks_busy(func: Any) -> Any:
    """Mark the writer busy while a step runs (a refresh timer then skips)."""

    @functools.wraps(func)
    async def wrapper(self: Any, *args: Any, **kwargs: Any) -> None:
        self._busy = True
        try:
            await func(self, *args, **kwargs)
        finally:
            self._busy = False
            # The step may have changed the target: keep the tracker in step.
            self._track_readback_difference(self._now)

    return wrapper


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
        #: Lifetime backup-reserve write counter (storage only); ``None`` until wired.
        self.lifetime_store: Any = None
        #: Raw time-period flag register, read only; ``None`` when unread.
        self.time_period_flag: int | None = None
        # Real writes (persisted) and the simulated intents of an unarmed writer
        # (memory only), so an unarmed writer still shows one intent per change.
        self._real = _Ledger()
        # Observe-only post-write peak window (diagnostics; never persisted).
        self._ceiling_kw: float | None = None
        self._ppw_start: float | None = None
        self._ppw_start_at: str | None = None
        self._ppw_level: int | None = None
        self._ppw_ceiling: float | None = None
        self._ppw_peak: float | None = None
        self._ppw_closed = False
        self._ppw_kind: str | None = None
        self._ppw_peak_export: float | None = None
        self._ppw_above_n = 0
        self._ppw_above_s = 0.0
        self._ppw_last: float | None = None
        self._ppw_previous: int | None = None
        self._ppw_direction: str | None = None
        self._ppw_first_above_s: float | None = None
        #: Benefit handed over this cycle (log and counter only, never a decision).
        self._write_benefit_eur: float | None = None
        # Time of the round that produced ``_write_benefit_eur`` (log only).
        self._write_benefit_at: str | None = None
        #: Windows whose skip was already counted: ``(reason, window)``.
        self._counted_skips: set[tuple[str, str]] = set()
        self._counted_day: str = ""
        #: Today's lost holds (memory only): reason, window end, estimated loss.
        self._unprotected_holds: list[dict[str, Any]] = []
        self._valuable_hold_since: str | None = None
        #: A skip was counted and not stored yet (the runner persists and clears).
        self.skips_unsaved: bool = False
        #: Last known hold benefit: ``{target, benefit_eur, at}`` (persisted).
        self.last_hold_benefit: dict[str, Any] | None = None
        #: ``last_hold_benefit`` changed and is not stored yet (the runner clears).
        self.hold_benefit_unsaved: bool = False
        self._sim = _Ledger()
        self.target_pct: int | None = None
        #: The resolved reserve percent before rounding, and where it came from.
        self.resolved_level: float | None = None
        self.target_source: str | None = None
        #: Financial target state: held level, when it moved, raise written.
        self._fin_level: int | None = None
        self._fin_at: float | None = None
        self._fin_raised = False
        #: A stored raise was dropped at start: the return to the base level
        #: is pending and waits for the interval (never the daily budget).
        self._start_return_pending = False
        #: ``expired_at_start`` or ``kept_at_start``; runtime only, re-derived
        #: at every start.
        self.last_start_path: str | None = None
        #: State of a restored hold: none / waiting / kept / ended.
        self.restored_hold_state: str = RESTORED_NONE
        #: The raise as handed over (target percent, end as UTC epoch seconds);
        #: persisted, so a restart can enforce its end.
        self._fin_target: float | None = None
        self._fin_until_utc: float | None = None
        #: The SoC of the last ``async_update`` (runtime only, never persisted;
        #: ``None`` after a restart and when the update had no SoC).
        self._last_soc: float | None = None
        #: The raise released last (level as written, end as UTC epoch); a
        #: persisted, single-use memory so the re-raise after a restart is
        #: recognised as a re-assert.
        self._released_level: int | None = None
        self._released_until_utc: float | None = None
        #: When the raise was released; None for state stored before it existed.
        self._released_at_utc: float | None = None
        #: The SoC cap lowered the financial level in the last cycle.
        self._fin_capped = False
        #: The emergency level of the last cycle (before any financial raise).
        self._emergency_level: int | None = None
        #: The last emergency level that was actually resolved (persisted): the
        #: level a raise is released to when none is resolved at that moment.
        self._last_emergency: int | None = None
        #: Why the last cycle did or did not write; and when the reserve last
        #: returned to the emergency level (a ``financial_end`` write).
        self.last_decision_reason: str | None = None
        self.last_return_to_emergency_at: str | None = None
        #: ISO UTC time of a failed or timed-out release on unload (persisted,
        #: cleared by the first successful step after the next start).
        self.release_failed_at: str | None = None
        #: How the last unload treated an active raise: ``kept_on_unload`` or
        #: ``released_on_disable`` (persisted; None when nothing was claimed).
        self.last_unload_path: str | None = None
        #: A release the coordinator withheld for a low-benefit charge:
        #: ``{reason, benefit_eur, at}``; None when nothing is withheld.
        self.release_withheld: dict[str, Any] | None = None
        self.charge_ahead = False
        self.protects_charge = False
        self.last_slot_worthy = True
        #: ``release_last_slot_without_night_charge`` changed the last-slot
        #: verdict this evaluation (set by the coordinator every cycle).
        self.last_slot_released_no_night_charge: bool = False
        #: #5364: set by the coordinator every cycle. ``slot_protection`` mirrors
        #: ``financial_hold_slot_protection``; ``day_hold_planned`` is True when
        #: a day-long hold (value and window) is planned. Both True: the last
        #: plan slot is kept for that hold.
        self.slot_protection = False
        self.day_hold_planned = False
        #: Shadow of the worthy rule with the hold value counted. An observation
        #: only: nothing reads it back into a decision or a write.
        self.would_be_worthy_observation: dict[str, Any] | None = None
        #: A raise restored from storage and still valid; held until its end
        #: unless the caller hands over a new target.
        self._restored_target: float | None = None
        #: The raise being handled came from storage (source ``restore``).
        self._write_from_restore = False
        self._restored_until_utc: float | None = None
        #: The restored raise has not yet met a valid plan round (#3805).
        self._restoration_open = False
        #: Plan-less renewals of the restored hold (0 or 1, persisted); reset when
        #: the hold ends, is released or is refreshed by a plan (#3798).
        self._fin_renewals = 0
        #: The target when a change is held back by a rule (written when allowed).
        self.pending_pct: int | None = None
        self.intended_write_pct: int | None = None
        self.readback_pct: float | None = None
        self._readback_at: float | None = None
        self._differs_since: float | None = None
        self.mismatch = False
        self._mismatch_level: int | None = None
        self.armed = False
        self._busy = False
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
        failed = (
            {"release_failed_at": self.release_failed_at}
            if self.release_failed_at is not None
            else {}
        )
        unload = (
            {"last_unload_path": self.last_unload_path}
            if self.last_unload_path is not None
            else {}
        )
        return {
            **failed,
            **unload,
            "day": r.day,
            "today": r.today,
            "financial_today": r.financial_today,
            "financial_end_today": r.financial_end_today,
            "financial_reassert_today": r.financial_reassert_today,
            "released_level": self._released_level,
            "released_until": self._released_until_iso(),
            "released_at": self._released_at_iso(),
            "total": r.total,
            "write_log": [dict(e) for e in r.write_log],
            "write_history": [dict(e) for e in r.write_history],
            "low_benefit_writes_today": r.low_benefit_writes_today,
            "hold_skips_today": dict(r.hold_skips_today),
            "last_at": r.last_iso,
            "last_level": r.last_level,
            "mismatch": self.mismatch,
            "mismatch_level": self._mismatch_level,
            "financial_target": self._fin_target,
            "financial_until": self._financial_until_iso(),
            "financial_renewals": self._fin_renewals,
            "last_emergency": self._last_emergency,
            **(
                {"last_hold_benefit": dict(self.last_hold_benefit)}
                if self.last_hold_benefit is not None
                else {}
            ),
        }

    def _financial_until_iso(self) -> str | None:
        if self._fin_target is None or self._fin_until_utc is None:
            return None
        return datetime.fromtimestamp(self._fin_until_utc, UTC).isoformat()

    def _released_until_iso(self) -> str | None:
        if self._released_level is None or self._released_until_utc is None:
            return None
        return datetime.fromtimestamp(self._released_until_utc, UTC).isoformat()

    def _released_at_iso(self) -> str | None:
        if self._released_level is None or self._released_at_utc is None:
            return None
        return datetime.fromtimestamp(self._released_at_utc, UTC).isoformat()

    def _released_valid(self, now_utc: float | None) -> bool:
        """Whether the released-raise memory still allows a reassert at now."""
        if (
            self._released_level is None
            or self._released_until_utc is None
            or now_utc is None
            or not now_utc < self._released_until_utc
        ):
            return False
        at = self._released_at_utc
        return at is None or now_utc - at <= REASSERT_MAX_GAP_S

    def _remember_released(self, now_utc: float | None = None) -> None:
        """Keep the level and end of the raise in force before they are cleared."""
        if (
            self._fin_raised
            and self._fin_level is not None
            and self._fin_until_utc is not None
        ):
            self._released_level = self._fin_level
            self._released_until_utc = self._fin_until_utc
            self._released_at_utc = now_utc

    def _clear_released(self) -> None:
        self._released_level = None
        self._released_until_utc = None
        self._released_at_utc = None

    def _restore_released(self, raw: dict[str, Any], now_utc: float | None) -> None:
        """Restore the released-raise memory; anything invalid restores as None."""
        self._clear_released()
        level = raw.get("released_level")
        until = raw.get("released_until")
        if (
            not isinstance(level, int)
            or isinstance(level, bool)
            or not isinstance(until, str)
            or now_utc is None
        ):
            return
        try:
            parsed = datetime.fromisoformat(until)
        except ValueError:
            return
        if parsed.tzinfo is None:
            return
        until_utc = parsed.timestamp()
        if not now_utc < until_utc <= now_utc + FINANCIAL_MAX_RAISE_S:
            return
        self._released_level = level
        self._released_until_utc = until_utc
        stored_at = raw.get("released_at")
        if isinstance(stored_at, str):
            try:
                at = datetime.fromisoformat(stored_at)
            except ValueError:
                at = None
            if at is not None and at.tzinfo is not None and at.timestamp() <= now_utc:
                self._released_at_utc = at.timestamp()

    @property
    def financial_active(self) -> bool:
        """Whether a financial raise may be in force (held, written or restored)."""
        return (
            self._fin_raised
            or self._fin_level is not None
            or self._restored_target is not None
        )

    @property
    def has_restored_hold(self) -> bool:
        """Whether a restored hold is stored and not yet ended."""
        return (
            self._fin_raised
            and self._restored_target is not None
            and self._restored_until_utc is not None
        )

    def drop_financial(self, now_utc: float | None = None) -> None:
        """Forget the financial raise; the next step returns to the emergency level."""
        self._remember_released(now_utc)
        self._fin_level = None
        self._fin_at = None
        self._fin_target = None
        self._fin_until_utc = None
        self._restored_target = None
        self._restored_until_utc = None
        self._fin_renewals = 0

    def _restore_financial(self, raw: dict[str, Any], now_utc: float | None) -> None:
        """Keep a stored raise only while it is valid; else intend the emergency level.

        Past, unknown (no clock, no end time) or corrupt drops the raise. Because
        the inverter may still hold the raised level, the writer then marks the
        raise as written, so the return to the emergency level is a
        ``financial_end`` write that bypasses the daily budget but waits for
        the 15-minute interval (``_start_return_pending``).
        """
        target = raw.get("financial_target")
        until = raw.get("financial_until")
        if target is None and until is None:
            return
        self._fin_raised = True
        self._start_return_pending = True
        self.last_start_path = START_EXPIRED
        _LOGGER.info(
            "Stored financial reserve raise dropped at start (last_start_path=%s)",
            START_EXPIRED,
        )
        if (
            not isinstance(target, int | float)
            or isinstance(target, bool)
            or not math.isfinite(target)
            or not isinstance(until, str)
            or now_utc is None
        ):
            return
        try:
            parsed = datetime.fromisoformat(until)
        except ValueError:
            return
        if parsed.tzinfo is None:
            return
        until_utc = parsed.timestamp()
        if not now_utc < until_utc <= now_utc + FINANCIAL_MAX_RAISE_S:
            return
        self._start_return_pending = False
        self.last_start_path = START_KEPT
        _LOGGER.info(
            "Stored financial reserve raise kept at start (last_start_path=%s)",
            START_KEPT,
        )
        self._restored_target = float(target)
        self._restored_until_utc = until_utc
        self._restoration_open = True
        renewals = raw.get("financial_renewals")
        self._fin_renewals = (
            1
            if isinstance(renewals, int)
            and not isinstance(renewals, bool)
            and renewals >= 1
            else 0
        )
        self._fin_target = float(target)
        self._fin_until_utc = until_utc
        # Seed the held level so the first kept step neither writes a spurious
        # raise/change nor loses the released-raise memory (#3769).
        ceiling = math.floor(target)
        stored_level = raw.get("last_level")
        if (
            isinstance(stored_level, int)
            and not isinstance(stored_level, bool)
            and 10 <= stored_level <= 100
            and stored_level <= ceiling
        ):
            self._fin_level = stored_level
        else:
            self._fin_level = min(100, max(10, ceiling))

    def restored_hold(self, now_utc: float) -> tuple[float, float] | None:
        """The restored raise as ``(target, until_utc)`` while valid, else None.

        Read only. Valid only while ``0 < until - now <= FINANCIAL_MAX_RAISE_S``.
        """
        if self._restored_target is None or self._restored_until_utc is None:
            return None
        left = self._restored_until_utc - now_utc
        if not 0 < left <= FINANCIAL_MAX_RAISE_S:
            return None
        return self._restored_target, self._restored_until_utc

    def financial_is_restoration(self, now_utc: float) -> bool:
        """Whether the raise in hand is a restoration after a restart (#3805).

        Read only. True while ``restored_hold(now_utc)`` is valid and no plan
        round has been evaluated since the restore. The status is short-lived:
        the coordinator ends it (``end_restoration``) once the first valid plan
        round has been judged, and it ends when the stored end passes.
        """
        return self._restoration_open and self.restored_hold(now_utc) is not None

    def end_restoration(self) -> None:
        """End the restoration status after the first evaluated plan round."""
        self._restoration_open = False

    def renew_restored_hold(
        self, now_utc: float, anchor_utc: float | None = None
    ) -> bool:
        """Renew a restored hold once, when its stored end is reached (#3798).

        Plan-less rounds only; reads stored fields, never a plan. A hold has at
        most two windows without a plan: the original one (at most 12 h after
        its anchor) and ONE renewal that runs 12 h from the stored end, so never
        more than 24 h after the original anchor. Needs the restored target,
        a held level equal to the level last written, and an end that is
        reached but not older than one window. Writes nothing.
        """
        if (
            self._restored_target is None
            or self._restored_until_utc is None
            or self._fin_renewals >= 1
            or self._fin_level is None
            or self._fin_level != self._real.last_level
            or now_utc < self._restored_until_utc
        ):
            return False
        new_until = self._restored_until_utc + FINANCIAL_MAX_RAISE_S
        if anchor_utc is not None:
            new_until = min(new_until, anchor_utc + 2 * FINANCIAL_MAX_RAISE_S)
        if not 0 < new_until - now_utc <= FINANCIAL_MAX_RAISE_S:
            return False
        self._restored_until_utc = new_until
        self._fin_until_utc = new_until
        self._fin_renewals = 1
        return True

    @staticmethod
    def _restore_write_log(raw: Any) -> list[dict[str, Any]]:
        """Valid stored log items only, last ``WRITE_LOG_MAX``; junk gives ``[]``."""
        if not isinstance(raw, list):
            return []
        out: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            at, level = item.get("at"), item.get("level")
            kind, reason = item.get("kind"), item.get("reason")
            if (
                isinstance(at, str)
                and isinstance(level, int)
                and not isinstance(level, bool)
                and isinstance(kind, str)
                and "reason" in item
                and (reason is None or isinstance(reason, str))
            ):
                source = item.get("source")
                benefit = item.get("benefit_eur")
                out.append(
                    {
                        "at": at,
                        "level": level,
                        "kind": kind,
                        "reason": reason,
                        "source": source
                        if isinstance(source, str)
                        else WRITE_SOURCE_BY_KIND.get(kind, kind),
                        "benefit_eur": benefit
                        if isinstance(benefit, float) and math.isfinite(benefit)
                        else None,
                    }
                )
        return out[-WRITE_LOG_MAX:]

    @staticmethod
    def _restore_write_history(raw: Any, day: str) -> list[dict[str, Any]]:
        """Valid stored history items only, pruned; junk gives ``[]``."""
        if not isinstance(raw, list):
            return []
        out: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            e_day, at, kind = item.get("day"), item.get("at"), item.get("kind")
            level, idx = item.get("level"), item.get("slot_index")
            reason, source = item.get("reason"), item.get("source")
            benefit = item.get("benefit_eur")
            if not (
                isinstance(e_day, str)
                and isinstance(at, str)
                and isinstance(kind, str)
                and isinstance(level, int)
                and not isinstance(level, bool)
                and isinstance(idx, int)
                and not isinstance(idx, bool)
                and (reason is None or isinstance(reason, str))
            ):
                continue
            out.append(
                {
                    "day": e_day,
                    "at": at,
                    "kind": kind,
                    "level": level,
                    "benefit_eur": benefit
                    if isinstance(benefit, float) and math.isfinite(benefit)
                    else None,
                    "source": source
                    if isinstance(source, str)
                    else WRITE_SOURCE_BY_KIND.get(kind, kind),
                    "reason": reason,
                    "slot_index": idx,
                }
            )
        return _prune_write_history(out, day)

    def restore(
        self,
        raw: Any,
        *,
        day: str,
        now: float,
        age_s: float | None,
        now_utc: float | None = None,
    ) -> None:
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
        try:
            fin = int(raw.get("financial_today") or 0)
        except (TypeError, ValueError):
            fin = 0
        self._real.financial_today = fin if stored_day == day and fin > 0 else 0
        try:
            fin_end = int(raw.get("financial_end_today") or 0)
        except (TypeError, ValueError):
            fin_end = 0
        self._real.financial_end_today = (
            fin_end if stored_day == day and fin_end > 0 else 0
        )
        try:
            reassert = int(raw.get("financial_reassert_today") or 0)
        except (TypeError, ValueError):
            reassert = 0
        self._real.financial_reassert_today = (
            reassert if stored_day == day and reassert > 0 else 0
        )
        self._real.total = total
        self._real.write_log = (
            self._restore_write_log(raw.get("write_log")) if stored_day == day else []
        )
        self._real.write_history = self._restore_write_history(
            raw.get("write_history"), day
        )
        try:
            low = int(raw.get("low_benefit_writes_today") or 0)
        except (TypeError, ValueError):
            low = 0
        self._real.low_benefit_writes_today = (
            low if stored_day == day and low > 0 else 0
        )
        skips: dict[str, int] = {}
        stored_skips = raw.get("hold_skips_today")
        if stored_day == day and isinstance(stored_skips, dict):
            for key, val in stored_skips.items():
                if (
                    isinstance(key, str)
                    and isinstance(val, int)
                    and not isinstance(val, bool)
                    and val > 0
                ):
                    skips[key] = val
        self._real.hold_skips_today = skips
        self.last_hold_benefit = self._parse_hold_benefit(raw.get("last_hold_benefit"))
        self.hold_benefit_unsaved = False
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
        last_emergency = raw.get("last_emergency")
        if (
            isinstance(last_emergency, int)
            and not isinstance(last_emergency, bool)
            and device.BACKUP_RESERVE_MIN < last_emergency <= device.BACKUP_RESERVE_MAX
        ):
            self._last_emergency = last_emergency
        unload_path = raw.get("last_unload_path")
        self.last_unload_path = unload_path if unload_path in UNLOAD_PATHS else None
        self._restore_financial(raw, now_utc)
        self._restore_released(raw, now_utc)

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

    async def async_refresh_readback_only(self, now: float) -> None:
        """Re-read the register and flag when stale. Never writes.

        Does nothing while unarmed or while a step or another refresh runs, so a
        read never interleaves with a write. Mismatch and ledger stay untouched.
        """
        if not self.armed or self._busy:
            return
        self._busy = True
        try:
            await self._refresh_readback(now)
        finally:
            self._busy = False

    @_marks_busy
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
        financial_target: float | None = None,
        financial_until: float | None = None,
        soc_pct: float | None = None,
        season_reserve_pct: float | None = None,
        financial_benefit_eur: float | None = None,
        financial_benefit_at: str | None = None,
        charge_ahead: bool | None = None,
        protects_charge: bool | None = None,
        battery_power_kw: float | None = None,
        grid_export_kw: float | None = None,
        ceiling_kw: float | None = None,
        dispatch_soc_pct: float | None = None,
        planned_charge_target: float | None = None,
    ) -> None:
        """Run one cycle. Unarmed: compute only. Armed: may write and read back.

        ``financial_benefit_at`` is the time of the round that computed it (log only).
        ``financial_benefit_eur`` is only recorded in the write log and the
        low-benefit counter; no write decision reads it. ``battery_power_kw``
        (positive = discharging) and ``ceiling_kw`` only feed the observe-only
        ``post_write_peak`` diagnostics field, as does ``grid_export_kw``
        (unsigned, >= 0). The sample cadence is the coordinator cadence, so a
        transient shorter than one cycle may be missed or under-counted.

        ``dispatch_soc_pct`` (#5361) is the SoC read right before the dispatch;
        when given, a financial level above it is lowered to floor(SoC) before
        it is judged or written, unless ``planned_charge_target`` (the plan's
        charge target) covers the level. ``None`` keeps the level as decided.
        """
        self._ceiling_kw = ceiling_kw
        self._fold_post_write_sample(now, battery_power_kw, grid_export_kw)
        self._write_benefit_eur = financial_benefit_eur
        # Reset every round; only the timestamp handed over with this round's
        # benefit counts (never the stored hold benefit's older timestamp).
        self._write_benefit_at = (
            financial_benefit_at if financial_benefit_eur is not None else None
        )
        if charge_ahead is not None:
            self.charge_ahead = charge_ahead
        if protects_charge is not None:
            self.protects_charge = protects_charge
        self._now = now
        self._last_soc = soc_pct
        self.release_enabled = release_enabled
        self.armed, self.reason = self._arming(option_on, hub_set)
        self.last_decision_reason = DECISION_NONE
        # A restored hold waits while the SoC is unknown: nothing is decided,
        # written or booked, and the restored fields stay untouched.
        restored_pending = (
            self._fin_raised
            and financial_target is None
            and self._restored_target is not None
            and self._restored_until_utc is not None
        )
        if restored_pending and not (
            isinstance(soc_pct, int | float)
            and not isinstance(soc_pct, bool)
            and math.isfinite(soc_pct)
        ):
            self.restored_hold_state = RESTORED_WAITING
            self.last_decision_reason = DECISION_RESTORED_WAITING
            self.intended_write_pct = None
            self.pending_pct = None
            return
        emergency = target_level(reserve_pct, cutoff_pct)
        if emergency is None and self._fin_raised:
            # No emergency level resolved, but a raise is in force: it ends at
            # the last resolved emergency level, else the season default. Never
            # at the 10 % protection floor, which is not an emergency level.
            emergency = self._last_emergency
            if emergency is None:
                emergency = target_level(
                    season_reserve_pct
                    if season_reserve_pct is not None
                    else FALLBACK_EMERGENCY_PCT,
                    cutoff_pct,
                )
        elif emergency is not None:
            self._last_emergency = emergency
        try:
            now_utc: float | None = datetime.fromisoformat(now_iso).timestamp()
        except ValueError:
            now_utc = None
        fin = self._financial_level(
            now, emergency, financial_target, financial_until, soc_pct, now_iso
        )
        if restored_pending or self.restored_hold_state in (
            RESTORED_WAITING,
            RESTORED_KEPT,
        ):
            self.restored_hold_state = (
                RESTORED_KEPT if fin is not None else RESTORED_ENDED
            )
        self._emergency_level = emergency
        self.target_pct = (
            emergency if fin is None else effective_reserve(emergency, fin, fin)
        )
        fin_wins = fin is not None and (emergency is None or fin > emergency)
        if fin_wins:
            target_source = "financial"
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
        if self.mismatch and (
            self.target_pct != self._mismatch_level
            # The pending start-up return is retried on every step (one write
            # per step, still held by the interval) until the read-back shows
            # the base level; it never stays blocked by a past mismatch.
            or (self._start_return_pending and self._fin_raised)
        ):
            self.mismatch = False
            self._mismatch_level = None
        if self.armed:
            await self._refresh_readback(now)
        if self.mismatch:
            self.reason = self._mismatch_reason()
        target = self.target_pct
        if target is None or self.mismatch:
            return
        if fin_wins and dispatch_soc_pct is not None:
            clamped = clamp_financial_level_to_soc(
                target, dispatch_soc_pct, planned_charge_target, emergency
            )
            if clamped != target:
                target = self.target_pct = clamped
                self._fin_capped = True
        reference = self._reference_level(ledger)
        if self.armed and reference is None:
            return  # no fresh read-back: read first, never write blind
        if target == reference:
            self.last_decision_reason = (
                DECISION_CAPPED_BY_SOC if self._fin_capped else DECISION_UNCHANGED
            )
            self._fin_raised = fin_wins
            self._start_return_pending = False
            return
        if fin_wins:
            kind = KIND_FINANCIAL
            if self._released_valid(now_utc):
                kind = KIND_FINANCIAL_REASSERT
        elif self._fin_raised:
            kind = KIND_FINANCIAL_END
        else:
            kind = KIND_EMERGENCY
        held = self._held_back(
            ledger,
            now,
            outage_suspected,
            target,
            reference,
            kind,
            interval_applies=self._start_return_pending,
            plan_slots=_financial_plan_slots(self.charge_ahead, self.protects_charge),
            reserve_last_slot=not self.last_slot_worthy,
        )
        if held is not None:
            if held in (REASON_PENDING_DAILY_CAP, REASON_PENDING_INTERVAL) and kind in (
                KIND_FINANCIAL,
                KIND_FINANCIAL_REASSERT,
            ):
                self.note_hold_skip(
                    held,
                    self._financial_until_iso(),
                    day,
                    self._write_benefit_eur,
                    now_iso=now_iso,
                    benefit_at=self._write_benefit_at,
                )
            self.last_decision_reason = f"{DECISION_HELD_BACK}:{held}"
            self.pending_pct = target
            if self.armed:
                self.reason = held
            return
        self.intended_write_pct = target
        if kind in (KIND_FINANCIAL, KIND_FINANCIAL_REASSERT):
            self._clear_released()  # a new raise ends the memory (single use)
        self.last_decision_reason = (
            DECISION_CAPPED_BY_SOC if self._fin_capped else DECISION_WRITTEN
        )
        if kind == KIND_FINANCIAL_END:
            self.last_return_to_emergency_at = now_iso
        if not self.armed:
            ledger.record(
                now,
                now_iso,
                target,
                kind,
                self.last_decision_reason,
                self._write_source(kind),
            )
            self._fin_raised = fin_wins
            self._start_return_pending = False
            return
        await self._write_and_verify(ledger, now, now_iso, target, kind)
        if self._start_return_pending and self.mismatch:
            return  # the start-up return failed: the raise stays unended
        self._fin_raised = fin_wins
        self._start_return_pending = False

    def _financial_level(
        self,
        now: float,
        emergency: int | None,
        target: float | None,
        until: float | None,
        soc: float | None,
        now_iso: str = "",
    ) -> int | None:
        """The financial level held now (hysteresis, hold, SoC cap), or None.

        Ending the target (missing, expired, no SoC) clears at once. The SoC
        cap always applies, also inside the band and the hold. A raise needs an
        end time within ``FINANCIAL_MAX_RAISE_S``: without one, or beyond the
        cap, the target is refused.
        """
        try:
            now_utc: float | None = datetime.fromisoformat(now_iso).timestamp()
        except ValueError:
            now_utc = None

        def _num(v: Any) -> bool:
            return (
                isinstance(v, int | float)
                and not isinstance(v, bool)
                and math.isfinite(v)
            )

        self._write_from_restore = False
        if target is not None:
            self._restored_target = None
            self._restored_until_utc = None
            self._fin_renewals = 0
        elif self._restored_target is not None and now_utc is not None:
            left = (self._restored_until_utc or 0.0) - now_utc
            if 0 < left <= FINANCIAL_MAX_RAISE_S:
                target, until = self._restored_target, now + left
                self._write_from_restore = True
            else:
                self._restored_target = None
                self._restored_until_utc = None
        active = (
            _num(target)
            and _num(soc)
            and _num(until)
            and now < until  # type: ignore[operator]
            and until - now <= FINANCIAL_MAX_RAISE_S  # type: ignore[operator]
        )
        self._fin_capped = False
        if not active:
            self._fin_renewals = 0
            self._remember_released(now_utc)
            self._fin_level = None
            self._fin_at = None
            self._fin_target = None
            self._fin_until_utc = None
            return None
        if now_utc is not None:
            self._fin_target = float(target)  # type: ignore[arg-type]
            self._fin_until_utc = now_utc + (until - now)  # type: ignore[operator]
        wanted = effective_reserve(None, target, soc)
        assert wanted is not None
        held = prior = self._fin_level
        if held is None or (
            abs(wanted - held) >= FINANCIAL_HYSTERESIS_PCT
            and not 0 < held - wanted < FINANCIAL_SMALL_DROP_PCT
            and (self._fin_at is None or now - self._fin_at >= FINANCIAL_MIN_HOLD_S)
        ):
            if held != wanted:
                self._fin_at = now
            held = wanted
        cap = effective_reserve(None, soc, soc) or held
        self._fin_capped = float(target) > float(soc) or cap < held  # type: ignore[arg-type]
        held = min(held, cap)
        if (
            prior is not None
            and prior <= cap  # the SoC cap always wins over the small-drop rule
            and 0 < prior - held < FINANCIAL_SMALL_DROP_PCT
        ):
            held = (
                prior  # a small plan lowering still within the SoC cap is not written
            )
        self._fin_level = held
        return held

    @staticmethod
    def _held_back(
        ledger: _Ledger,
        now: float,
        outage_suspected: bool | None,
        target: int,
        reference: int | None,
        kind: str = KIND_EMERGENCY,
        interval_applies: bool = False,
        plan_slots: int | None = None,
        reserve_last_slot: bool = False,
    ) -> str | None:
        """Why the change waits, or ``None`` when it may be written now.

        ``interval_applies`` makes the start-up return of an expired raise
        wait for the 15-minute interval; it never applies the daily budget.

        An increase may use every daily slot; a decrease never takes the last
        one, so a held-back increase always has a slot left.

        ``reserve_last_slot`` (KIND_FINANCIAL only) withholds the last plan
        slot from a hold that is not worth it or too short.
        """
        if outage_suspected is not False:
            return REASON_PENDING_OUTAGE
        if kind == KIND_FINANCIAL_END:
            if interval_applies and not ledger.allows_interval(now):
                return REASON_PENDING_INTERVAL
            return None
        if kind in (KIND_FINANCIAL, KIND_FINANCIAL_REASSERT):
            if plan_slots is None:
                plan_slots = _financial_plan_slots(False, False)
            if (
                ledger.financial_today + ledger.financial_reassert_today
                >= RAISE_MAX_WRITES_PER_DAY
            ):
                return REASON_PENDING_DAILY_CAP
            if kind == KIND_FINANCIAL and ledger.financial_today >= (
                plan_slots - 1 if reserve_last_slot else plan_slots
            ):
                return REASON_PENDING_DAILY_CAP
            return None if ledger.allows_interval(now) else REASON_PENDING_INTERVAL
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

    def fresh_readback_pct(self) -> float | None:
        """The register read-back in percent, only while it is fresh."""
        if self.readback_pct is not None and self._readback_fresh():
            return self.readback_pct
        return None

    def _readback_fresh(self, now: float | None = None) -> bool:
        ref = self._now if now is None else now
        return (
            self._readback_at is not None
            and ref is not None
            and 0 <= ref - self._readback_at <= 2 * self.probe_interval_s
        )

    def _readback_differs(self, now: float | None) -> bool:
        """Fresh read-back present, target known and the two differ."""
        return (
            self.readback_pct is not None
            and self.target_pct is not None
            and self._readback_fresh(now)
            and round(self.readback_pct) != self.target_pct
        )

    def _track_readback_difference(self, now: float | None) -> None:
        """Remember since when the fresh read-back differs from the target."""
        if self._readback_differs(now):
            if self._differs_since is None:
                self._differs_since = now
        else:
            self._differs_since = None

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
            self._track_readback_difference(now)
            return False
        self.readback_pct = raw / scale
        self._readback_at = now
        self._track_readback_difference(now)
        return True

    async def _refresh_readback(self, now: float) -> None:
        if self._readback_at is None or now - self._readback_at >= (
            min(self.probe_interval_s, READBACK_REFRESH_S)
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

    def _write_source(self, kind: str) -> str:
        """Source label of a write-log entry; a raise from storage is ``restore``."""
        if kind == KIND_FINANCIAL and self._write_from_restore:
            return SOURCE_RESTORE
        return WRITE_SOURCE_BY_KIND.get(kind, kind)

    def _mismatch_reason(self) -> str:
        flag = self.time_period_flag
        if flag is not None and not flag & device.BACKUP_RESERVE_FLAG_BIT:
            return REASON_READBACK_MISMATCH_FLAG_OFF
        return REASON_READBACK_MISMATCH

    async def _write_and_verify(
        self,
        ledger: _Ledger,
        now: float,
        now_iso: str,
        level: int,
        kind: str = KIND_EMERGENCY,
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
        # Observe-only: the writer's own previous level, taken before the
        # ledger overwrites it (never the readback).
        previous_level = ledger.last_level
        ledger.record(
            now,
            now_iso,
            level,
            kind,
            self.last_decision_reason,
            self._write_source(kind),
            self._write_benefit_eur,
            self._write_benefit_at,
        )
        self._open_post_write_window(now, level, kind, previous_level)
        try:
            await self._write(register, level)
        except Exception:
            self._set_mismatch(level)
            return
        self._count_lifetime_write(now_iso)
        if self._settle_s > 0:
            await asyncio.sleep(self._settle_s)
        ok = await self._read_register(now)
        await self._read_flag()
        if not ok or self.readback_pct is None or round(self.readback_pct) != level:
            self._set_mismatch(level)

    def _count_lifetime_write(self, now_iso: str) -> None:
        """Count one successful write; best effort, never raises."""
        store = self.lifetime_store
        if store is None:
            return
        try:
            store.record_write(self._lifetime_day(now_iso))
        except Exception:
            _LOGGER.debug("Lifetime write counter failed", exc_info=True)

    @staticmethod
    def _lifetime_day(now_iso: str | None) -> str:
        try:
            return date.fromisoformat(str(now_iso)[:10]).isoformat()
        except ValueError:
            return datetime.now(UTC).date().isoformat()

    @property
    def ledger_total(self) -> int:
        """Writes counted by the ledger (``writes_total``), restored at startup."""
        return int(self._real.total)

    def lifetime_fields(self, now_iso: str | None = None) -> dict[str, Any]:
        """Diagnostics fields of the lifetime counter (read only)."""
        store = self.lifetime_store
        if store is None:
            return dict(LIFETIME_FIELDS_EMPTY)
        try:
            today = self._lifetime_day(now_iso)
            return {
                "lifetime_writes_total": store.total,
                "writes_per_day_30d": round(store.average_30d(today), 2),
                "lifetime_warning": bool(store.warning(today)),
                "lifetime_counting_since": getattr(store, "since", None),
            }
        except Exception:
            return dict(LIFETIME_FIELDS_EMPTY)

    def _set_mismatch(self, level: int) -> None:
        self.mismatch = True
        self._mismatch_level = level
        self.reason = self._mismatch_reason()

    @staticmethod
    def _parse_hold_benefit(raw: Any) -> dict[str, Any] | None:
        """A valid stored hold benefit, or None for anything corrupt."""
        if not isinstance(raw, dict):
            return None
        target = raw.get("target")
        benefit = raw.get("benefit_eur")
        at = raw.get("at")
        if (
            isinstance(target, bool)
            or not isinstance(target, (int, float))
            or not math.isfinite(target)
            or isinstance(benefit, bool)
            or not isinstance(benefit, (int, float))
            or not math.isfinite(benefit)
        ):
            return None
        return {
            "target": int(target),
            "benefit_eur": round(float(benefit), 2),
            "at": at if isinstance(at, str) else None,
        }

    def note_hold_benefit(
        self, target: Any, benefit_eur: Any, at: str | None = None
    ) -> None:
        """Remember the benefit of the hold handed over (invalid values ignored).

        Sets ``hold_benefit_unsaved`` only when the rounded benefit or the
        target changed; the runner stores it and clears the flag.
        """
        new = self._parse_hold_benefit(
            {
                "target": target,
                "benefit_eur": benefit_eur,
                "at": at or datetime.now(UTC).isoformat(),
            }
        )
        if new is None:
            return
        old = self.last_hold_benefit
        changed = (
            old is None
            or old["target"] != new["target"]
            or old["benefit_eur"] != new["benefit_eur"]
        )
        if changed:
            self.last_hold_benefit = new
            self.hold_benefit_unsaved = True

    def note_hold_skip(
        self,
        reason: str,
        window: str | None,
        day: str,
        benefit_eur: float | None = None,
        now_iso: str | None = None,
        benefit_at: str | None = None,
    ) -> None:
        """Count a skipped hold raise once per ``(reason, window)`` today.

        The same first sighting adds a detail entry (the last
        ``UNPROTECTED_HOLDS_MAX`` of the day) with the estimated loss.
        """
        self._real.roll(day)
        if self._counted_day != day:
            self._counted_day = day
            self._counted_skips.clear()
            self._unprotected_holds = []
            self._valuable_hold_since = None
        key = (reason, window)
        if key in self._counted_skips:
            return
        self._counted_skips.add(key)
        loss: float | None = None
        loss_reason: str | None = "benefit_unknown"
        if (
            isinstance(benefit_eur, (int, float))
            and not isinstance(benefit_eur, bool)
            and math.isfinite(benefit_eur)
        ):
            if benefit_eur > 0:
                # Four decimals: a small loss must not round to a false 0.
                loss = round(float(benefit_eur), 4)
                loss_reason = None
            else:
                loss_reason = "benefit_not_positive"
        self._unprotected_holds.append(
            {
                "reason": reason,
                "window_until": window,
                "estimated_loss_eur": loss,
                "estimated_loss_reason": loss_reason,
                **({"noted_at": now_iso} if now_iso is not None else {}),
                **({"benefit_at": benefit_at} if benefit_at is not None else {}),
            }
        )
        del self._unprotected_holds[:-UNPROTECTED_HOLDS_MAX]
        if now_iso is not None:
            # Display only: the start of the current unprotected valuable hold.
            _, kept = derive_unprotected_valuable_hold(
                self._unprotected_holds[:-1], now_iso, self._valuable_hold_since
            )
            self._valuable_hold_since = kept
            _, current = derive_unprotected_valuable_hold(
                self._unprotected_holds, now_iso, now_iso
            )
            if self._valuable_hold_since is None:
                self._valuable_hold_since = current
        self.skips_unsaved = True
        skips = self._real.hold_skips_today
        skips[reason] = skips.get(reason, 0) + 1

    def write_counters(self, day: str) -> tuple[int, int, float | None]:
        """Today's financial raise writes, reasserts and seconds since the last write.

        Read only (no day roll): a ledger of another day counts as empty.
        """
        ledger = self._real
        if ledger.day != day:
            return 0, 0, None
        age = None if ledger.last_at is None else time.monotonic() - ledger.last_at
        return ledger.financial_today, ledger.financial_reassert_today, age

    @property
    def financial_hold_available(self) -> bool:
        """Whether a financial raise would pass the daily caps (read only).

        Mirrors the KIND_FINANCIAL cap conditions of ``_held_back``; the
        outage and interval checks are not part of the budget.
        """
        ledger = self._real
        return (
            ledger.financial_today + ledger.financial_reassert_today
            < RAISE_MAX_WRITES_PER_DAY
            and ledger.financial_today
            < _financial_plan_slots(self.charge_ahead, self.protects_charge)
        )

    def financial_raise_allowed(
        self, worthy: bool, now_ts: float, meets_day_hold_rule: bool = True
    ) -> bool:
        """Whether a financial raise passes the caps, last slot included.

        Like ``financial_hold_available``, but a hold that is not ``worthy``
        may not take the last plan slot. ``now_ts`` is unused for the budget
        (the interval is not part of it) and kept for call symmetry.

        #5364: with ``slot_protection`` and a planned day-long hold
        (``day_hold_planned``), a raise that is not itself a day-long hold
        (``meets_day_hold_rule`` False) counts as not worthy for the last slot,
        even when it protects a charge. Without a planned day-long hold the
        result is unchanged.
        """
        if not self.financial_hold_available:
            return False
        if self.slot_protection and self.day_hold_planned and not meets_day_hold_rule:
            worthy = False
        if worthy:
            return True
        slots = _financial_plan_slots(self.charge_ahead, self.protects_charge)
        return self._real.financial_today < slots - 1

    def financial_restore_available(self, now_utc: float) -> bool:
        """Whether a released hold could be restored now (read only).

        Mirrors the KIND_FINANCIAL_REASSERT cap of ``_held_back``: the released
        memory is still valid and the combined raise cap is not spent. The
        plan-slot cap on plan updates does not bind a restore.
        """
        ledger = self._real
        return (
            self._released_valid(now_utc)
            and ledger.financial_today + ledger.financial_reassert_today
            < RAISE_MAX_WRITES_PER_DAY
        )

    @property
    def financial_raised_level(self) -> int | None:
        """The financial level currently raised in the inverter, else ``None``."""
        return self._fin_level if self._fin_raised else None

    @property
    def financial_raised_until_ts(self) -> float | None:
        """End (epoch s) of the raise currently in place, else ``None``. Read only."""
        return self._fin_until_utc if self._fin_raised else None

    def financial_target_needs_write(self, target: float, soc: float) -> bool:
        """Whether holding ``target`` now would need a new or changed raise write.

        Read only; the rule is ``financial_level_needs_write``.
        """
        return financial_level_needs_write(self.financial_raised_level, target, soc)

    @property
    def financial_writes_remaining(self) -> int:
        """Financial raises left today under both caps (>= 0)."""
        ledger = self._real
        return max(
            0,
            min(
                _financial_plan_slots(self.charge_ahead, self.protects_charge)
                - ledger.financial_today,
                RAISE_MAX_WRITES_PER_DAY
                - ledger.financial_today
                - ledger.financial_reassert_today,
            ),
        )

    # -- diagnostics ----------------------------------------------------------

    def _capped_financial_target(self) -> int | None:
        soc = self._last_soc
        if self._fin_target is None or soc is None:
            return None
        if not (math.isfinite(self._fin_target) and math.isfinite(soc)):
            return None
        return math.floor(min(self._fin_target, soc))

    def _would_be_worthy_block(self) -> dict[str, Any]:
        observed = self.would_be_worthy_observation
        if isinstance(observed, dict):
            return dict(observed)
        return {
            "worthy": None,
            "would_be_worthy": None,
            "reason": "not_evaluated",
            "hold_value_eur": None,
            "hold_value_eur_old": None,
            "hold_value_eur_corrected": None,
            "option_on": None,
            "steers_nothing": True,
        }

    def _open_post_write_window(
        self, now: float, level: int, kind: str, previous_level: int | None = None
    ) -> None:
        """Start the observe-only peak window for a real write (display only)."""
        self._ppw_start = now
        self._ppw_start_at = datetime.now(UTC).isoformat()
        self._ppw_level = level
        self._ppw_ceiling = self._ceiling_kw
        self._ppw_peak = None
        self._ppw_closed = False
        self._ppw_kind = kind
        previous = previous_level
        self._ppw_previous = previous if isinstance(previous, int) else None
        if self._ppw_previous is None:
            self._ppw_direction = None
        elif level < self._ppw_previous:
            self._ppw_direction = "lowering"
        elif level > self._ppw_previous:
            self._ppw_direction = "raising"
        else:
            self._ppw_direction = "same"
        self._ppw_first_above_s = None
        self._ppw_peak_export = None
        self._ppw_above_n = 0
        self._ppw_above_s = 0.0
        self._ppw_last = now

    def _fold_post_write_sample(
        self,
        now: float,
        power_kw: float | None,
        export_kw: float | None = None,
    ) -> None:
        """Fold one sample into the open window; never decides."""
        if self._ppw_start is None or self._ppw_closed:
            return
        if now - self._ppw_start > POST_WRITE_WINDOW_S:
            self._ppw_closed = True
            return
        if (
            isinstance(power_kw, int | float)
            and not isinstance(power_kw, bool)
            and math.isfinite(power_kw)
            and power_kw > 0
        ):
            if self._ppw_peak is None or power_kw > self._ppw_peak:
                self._ppw_peak = float(power_kw)
            ceiling = self._ppw_ceiling
            if ceiling is not None and power_kw > ceiling:
                self._ppw_above_n += 1
                if self._ppw_first_above_s is None:
                    self._ppw_first_above_s = round(max(0.0, now - self._ppw_start), 3)
                last = self._ppw_last if self._ppw_last is not None else now
                self._ppw_above_s += max(0.0, now - last)
        self._ppw_last = now
        if (
            isinstance(export_kw, int | float)
            and not isinstance(export_kw, bool)
            and math.isfinite(export_kw)
            and export_kw >= 0
            and (self._ppw_peak_export is None or export_kw > self._ppw_peak_export)
        ):
            self._ppw_peak_export = float(export_kw)

    def _post_write_peak(self, ref: float | None) -> dict[str, Any]:
        closed = self._ppw_closed or bool(
            self._ppw_start is not None
            and ref is not None
            and ref - self._ppw_start > POST_WRITE_WINDOW_S
        )
        peak = self._ppw_peak
        ceiling = self._ppw_ceiling
        return {
            "peak_kw": peak,
            "window_start_at": self._ppw_start_at,
            "write_level": self._ppw_level,
            "ceiling_kw": ceiling,
            "above_ceiling": bool(
                peak is not None and ceiling is not None and peak > ceiling
            ),
            "window_closed": closed,
            "write_kind": self._ppw_kind,
            "previous_level": self._ppw_previous,
            "direction": self._ppw_direction,
            "first_above_ceiling_after_s": self._ppw_first_above_s,
            "peak_export_kw": self._ppw_peak_export,
            "samples_above_ceiling": self._ppw_above_n,
            "seconds_above_ceiling": round(self._ppw_above_s, 3),
        }

    def snapshot(
        self, now: float | None = None, now_iso: str | None = None
    ) -> dict[str, Any]:
        """The ``backup_reserve`` diagnostics block (no entity ids, no secrets)."""
        holds = (
            [dict(e) for e in self._unprotected_holds]
            if self._counted_day == self._real.day
            else []
        )
        valuable, self._valuable_hold_since = derive_unprotected_valuable_hold(
            holds,
            now_iso if now_iso is not None else datetime.now(UTC).isoformat(),
            self._valuable_hold_since,
            self.fresh_readback_pct(),
            self._last_soc,
        )
        ref = now if now is not None else self._now
        # Clamp at 0: the read-only refresh runs between steps and stamps
        # ``_readback_at`` later than the last step's ``_now``. The inverter
        # clock offset is handled separately (F-528).
        age = (
            max(0.0, round(ref - self._readback_at, 1))
            if ref is not None and self._readback_at is not None
            else None
        )
        guard, guard_reason = self.guard(now)
        differs = self._readback_differs(ref)
        differs_since = (
            max(0.0, round(ref - self._differs_since, 1))
            if differs and ref is not None and self._differs_since is not None
            else None
        )
        # A raise is in the inverter only when the last level actually written
        # is above the current emergency level. Not ``financial_active``: that
        # also reads true for a restored, still unvalidated raise.
        raised = bool(
            self.armed
            and self._emergency_level is not None
            and self._real.last_level is not None
            and self._real.last_level > self._emergency_level
        )
        return {
            "post_write_peak": self._post_write_peak(now),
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
            "readback_target_differs": differs,
            "readback_target_differs_since_s": differs_since,
            "last_write_at": self._real.last_iso,
            "writes_today": (
                self._real.today
                + self._real.financial_today
                + self._real.financial_end_today
                + self._real.financial_reassert_today
            ),
            "writes_today_emergency": self._real.today,
            "writes_today_financial": self._real.financial_today,
            "writes_today_financial_end": self._real.financial_end_today,
            "writes_today_financial_reassert": self._real.financial_reassert_today,
            "writes_total": self._real.total,
            "would_be_worthy": self._would_be_worthy_block(),
            "financial_hold_available": self.financial_hold_available,
            "financial_writes_remaining": self.financial_writes_remaining,
            "financial_slots_reserved": FINANCIAL_RESTORE_RESERVED_WRITES,
            "financial_charge_slots_reserved": FINANCIAL_CHARGE_PROTECT_WRITES,
            "financial_charge_ahead": self.charge_ahead,
            "financial_protects_charge": self.protects_charge,
            "slot_protection": self.slot_protection,
            "day_hold_planned": self.day_hold_planned,
            "last_slot_released_no_night_charge": bool(
                getattr(self, "last_slot_released_no_night_charge", False)
            ),
            "financial_plan_slots": _financial_plan_slots(
                self.charge_ahead, self.protects_charge
            ),
            "write_log_today": [dict(e) for e in self._real.write_log],
            "write_history": [dict(e) for e in self._real.write_history],
            "financial_write_summary": {
                "low_benefit_writes": self._real.low_benefit_writes_today,
                "hold_skips": dict(self._real.hold_skips_today),
                "unprotected_holds": holds,
            },
            "unprotected_valuable_hold": valuable,
            "last_hold_benefit": (
                dict(self.last_hold_benefit)
                if self.last_hold_benefit is not None
                else None
            ),
            # Raw last handover target: can be stale (restored) or above the SoC.
            "financial_target": self._fin_target,
            # The level allowed now: floor(min(raw target, last SoC)).
            "financial_target_capped": self._capped_financial_target(),
            "financial_until": self._financial_until_iso(),
            "raised_reserve_active": raised,
            "raised_reserve_until": self._financial_until_iso() if raised else None,
            # Intentional alias of raised_reserve_active: the register keeps the
            # level when Home Assistant stops. Its own key so the owner-facing
            # contract stays stable if raised_reserve_active is refined later.
            "raised_reserve_stays_if_ha_down": raised,
            "emergency_level": self._emergency_level,
            "effective_level": self.target_pct,
            "last_decision_reason": self.last_decision_reason,
            "last_return_to_emergency_at": self.last_return_to_emergency_at,
            "release_failed": self.release_failed_at is not None,
            "release_failed_at": self.release_failed_at,
            "last_unload_path": self.last_unload_path,
            "last_start_path": self.last_start_path,
            "restored_hold_state": self.restored_hold_state,
            "release_withheld": (
                None if self.release_withheld is None else dict(self.release_withheld)
            ),
            "mismatch": self.mismatch,
            "armed": self.armed,
            "reason": self.reason,
            "time_period_flag": self.time_period_flag,
        }


def would_be_worthy(
    protects: bool,
    plan_benefit: Any,
    hold_value: Any,
    window_seconds: float,
    value_old_eur: Any = None,
    value_corrected_eur: Any = None,
    option_on: bool = False,
) -> dict[str, Any]:
    """The live worthy rule and the same rule with the hold value as a benefit.

    Pure and shadow only. ``worthy`` is the live rule (``protects`` or the plan
    benefit over the threshold across a long enough window); ``would_be_worthy``
    adds the hold value as a second benefit input. ``reason`` names why the
    shadow had no hold value (``None`` when it had one).
    """
    window_ok = window_seconds >= FINANCIAL_LAST_SLOT_MIN_QUARTERS * 900
    live = bool(protects) or (
        isinstance(plan_benefit, float)
        and plan_benefit >= FINANCIAL_LAST_SLOT_MIN_BENEFIT_EUR
        and window_ok
    )
    held = (
        float(hold_value)
        if isinstance(hold_value, (int, float)) and not isinstance(hold_value, bool)
        else None
    )
    shadow = live or (
        held is not None and held >= FINANCIAL_LAST_SLOT_MIN_BENEFIT_EUR and window_ok
    )
    return {
        "worthy": live,
        "would_be_worthy": shadow,
        "reason": None if held is not None else "no_hold_value",
        "hold_value_eur": held,
        "hold_value_eur_old": value_old_eur,
        "hold_value_eur_corrected": value_corrected_eur,
        "option_on": bool(option_on),
        "steers_nothing": True,
    }


def reserve_holds_soc(
    writer: BackupReserveWriter | None, soc_pct: float | None
) -> bool | None:
    """Whether the reserve register really holds the battery at the SoC.

    Uses only the fresh read-back (never the intended target, the persisted
    financial target or the emergency floor). ``True`` when the read-back is at
    or above ``floor(SoC)`` (the writer rounds down), ``False`` when below,
    ``None`` when the read-back is stale or absent or the SoC is unknown.
    """
    if writer is None or soc_pct is None:
        return None
    readback = writer.fresh_readback_pct()
    if readback is None:
        return None
    from .ems.execution.decision import readback_holds_soc

    return readback_holds_soc(readback, soc_pct)
