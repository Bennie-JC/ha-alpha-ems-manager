"""Achievable charge and discharge power per SoC band (pure, no HA imports).

State, status and the diagnostics block. The limits only ever lower the
configured power; nothing here writes to the inverter.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from ..forecast.power_learn import (
    HIGH_SOC_MAX_STEP_KW,
    MAX_STEP_KW,
    MIN_QUARTERS,
    BandEntry,
    all_band_keys,
    band_key,
    band_starts,
    charge_band_starts,
    effective_limit,
    is_high_soc_charge_key,
    migrate_band_key,
    observe,
    status,
)
from ..tariffs.netting_cap import split_export
from ..tariffs.rules import DUTCH_RULES, RuleSet, netting_active_at
from .value_labels import LABEL_MODEL, not_computed

INSUFFICIENT = "insufficient_evidence"
APPLIED_CONFIGURED = "configured"
APPLIED_LEARNED = "learned"
NOT_COMPUTED = "not computed"
NO_PLAN_YET = "no_plan_yet"
NOT_APPLICABLE = "not applicable"

#: A learned limit is applied without a human only when ``active``, confirmed
#: by at least this many quarters since the last (re)start of the guard ...
AUTO_LIMIT_MIN_CONFIRMATIONS = 3
#: ... and lowering the configured power by at most this share (relative).
AUTO_LIMIT_MAX_REDUCTION_REL = 0.5
#: Deeper reduction allowed for the charge bands at or above 90 % SoC (taper).
HIGH_SOC_AUTO_LIMIT_MAX_REDUCTION_REL = 0.8
#: An automatic limit lapses after this long; it is then retested, never kept.
AUTO_LIMIT_TTL = timedelta(days=5)

#: Headroom the planner keeps below the charge ceiling (``min(configured,
#: learned)``): conversion losses, ramps and catch-up need room. It lowers the
#: planner's charge bound only; discharge, SoC floors and the inverter cutoff are
#: untouched. Small on purpose: it costs plan value on very cheap nights.
CHARGE_POWER_MARGIN_FRACTION = 0.05

_NO_AUTO: dict[str, Any] = {
    "auto_applied": False,
    "capped_by_max_reduction": False,
    "guard_reason": None,
}
GUARD_NOT_ACTIVE = "not_active"
GUARD_INSUFFICIENT = "insufficient_confirmations"
GUARD_RETEST = "retest_pending"
GUARD_TTL = "ttl_expired"


@dataclass(frozen=True)
class LearnedLimit:
    """A learned limit as the guard sees it."""

    limit_kw: float | None
    status: str
    confirmations: int
    configured_kw: float | None
    max_reduction_rel: float = AUTO_LIMIT_MAX_REDUCTION_REL


@dataclass
class AutoGuard:
    """Per band guard state (stored additively in the runtime section).

    ``applied_since`` starts when the limit is first applied automatically;
    ``confirmations`` is the band's confirmation count when the guard last
    (re)started: new confirmations must come on top of it.
    """

    applied_since: datetime | None = None
    confirmations: int = 0
    guard_reason: str | None = None


@dataclass(frozen=True)
class AutoDecision:
    """Outcome of :func:`auto_limit_allowed`."""

    value_kw: float | None  # the bound to apply, None when nothing is applied
    capped: bool
    reason: str | None
    guard: AutoGuard


def auto_limit_allowed(
    limit: LearnedLimit, guard: AutoGuard, now: datetime
) -> AutoDecision:
    """Whether a learned limit may be applied without a human, and how far.

    Needs ``active`` status and ``AUTO_LIMIT_MIN_CONFIRMATIONS`` confirmations
    beyond the guard baseline; the reduction versus configured is capped at
    ``AUTO_LIMIT_MAX_REDUCTION_REL``. An applied limit lapses after
    ``AUTO_LIMIT_TTL``: the baseline moves to the current confirmations, so it
    comes back only after new confirmations (a retest); it never turns
    permanent. Pure: returns the new guard, mutates nothing.
    """
    kept = AutoGuard(guard.applied_since, guard.confirmations)
    value = limit.limit_kw
    if value is None or limit.status != "active":
        kept.applied_since, kept.guard_reason = None, GUARD_NOT_ACTIVE
        return AutoDecision(None, False, GUARD_NOT_ACTIVE, kept)
    if guard.applied_since is not None and now - guard.applied_since >= AUTO_LIMIT_TTL:
        lapsed = AutoGuard(None, limit.confirmations, GUARD_TTL)
        return AutoDecision(None, False, GUARD_TTL, lapsed)
    if limit.confirmations < guard.confirmations + AUTO_LIMIT_MIN_CONFIRMATIONS:
        reason = GUARD_RETEST if guard.confirmations > 0 else GUARD_INSUFFICIENT
        kept.applied_since, kept.guard_reason = None, reason
        return AutoDecision(None, False, reason, kept)
    kept.applied_since = guard.applied_since or now
    configured = limit.configured_kw
    capped = False
    if configured is not None and configured > 0:
        floor = configured * (1.0 - limit.max_reduction_rel)
        if value < floor:
            value, capped = floor, True
    return AutoDecision(value, capped, None, kept)


def effective_power_limits(
    configured: float | None, learned: float | None
) -> float | None:
    """``min(configured, learned)`` over the finite terms; never above configured.

    ``None`` (or a non-finite or negative value) is ignored. The learned limit
    only ever lowers the configured one.
    """
    terms = [
        float(x)
        for x in (configured, learned)
        if isinstance(x, (int, float))
        and not isinstance(x, bool)
        and math.isfinite(x)
        and x >= 0
    ]
    return min(terms) if terms else None


def applied_direction(
    configured: float | None, learned: float | None
) -> tuple[float | None, dict[str, Any]]:
    """The bound to use and how it came about (``applied_by`` entry)."""
    value = effective_power_limits(configured, learned)
    if learned is None or value is None:
        reason = INSUFFICIENT if learned is None else None
        return configured, {"source": APPLIED_CONFIGURED, "reason": reason}
    if configured is not None and value >= float(configured):
        return configured, {"source": APPLIED_CONFIGURED, "reason": None}
    return value, {"source": APPLIED_LEARNED, "reason": None}


def _guard_from_dict(raw: Any) -> AutoGuard | None:
    """Parse one stored guard; anything malformed gives None (defaults)."""
    try:
        since = raw.get("auto_applied_since")
        parsed = datetime.fromisoformat(since) if since else None
        if parsed is not None and parsed.tzinfo is None:
            return None
        reason = raw.get("guard_reason")
        return AutoGuard(
            parsed,
            max(0, int(raw.get("confirmations", 0))),
            reason if isinstance(reason, str) else None,
        )
    except Exception:
        return None


@dataclass
class AchievablePowerState:
    """Learned limit per band; round-trips through the runtime section."""

    bands: dict[str, BandEntry] = field(default_factory=dict)
    #: Last bounds handed to the planner (memory only, never stored).
    last_applied: dict[str, Any] | None = field(default=None, repr=False, compare=False)
    #: Automatic-application guard per band key.
    guards: dict[str, AutoGuard] = field(default_factory=dict)
    #: Guard changed since the last save (memory only, never stored).
    dirty: bool = field(default=False, repr=False, compare=False)

    def pop_dirty(self) -> bool:
        """Whether the guard state changed since the last call; resets it."""
        changed, self.dirty = self.dirty, False
        return changed

    def _auto_limit(
        self,
        direction: str,
        soc_percent: float,
        configured: float | None,
        now: datetime,
    ) -> tuple[float | None, dict[str, Any]]:
        """Learned bound after the automatic guard, plus its diagnostics."""
        key = band_key(direction, soc_percent)
        entry = self.bands.get(key) if key else None
        if key is None or entry is None:
            return None, dict(_NO_AUTO)
        old = self.guards.get(key, AutoGuard())
        decision = auto_limit_allowed(
            LearnedLimit(
                entry.limit_kw,
                status(entry, now),
                entry.confirmations,
                configured,
                HIGH_SOC_AUTO_LIMIT_MAX_REDUCTION_REL
                if is_high_soc_charge_key(key)
                else AUTO_LIMIT_MAX_REDUCTION_REL,
            ),
            old,
            now,
        )
        new = decision.guard
        new.guard_reason = decision.reason
        if (new.applied_since, new.confirmations, new.guard_reason) != (
            old.applied_since,
            old.confirmations,
            old.guard_reason,
        ) and (key in self.guards or new != AutoGuard()):
            self.guards[key] = new
            self.dirty = True
        return decision.value_kw, {
            "auto_applied": decision.value_kw is not None,
            "capped_by_max_reduction": decision.capped,
            "guard_reason": decision.reason,
        }

    def apply_limits(
        self,
        soc_percent: float | None,
        configured_charge_kw: float | None,
        configured_discharge_kw: float | None,
        now: datetime | None = None,
    ) -> tuple[float | None, float | None]:
        """Planner power bounds: ``min(configured, active learned)`` per direction.

        Only ``active`` learned limits count. Without a SoC the configured
        values stay. Records ``applied_by`` for the diagnostics.
        """
        now = now or datetime.now(UTC)
        learned = {"charge": None, "discharge": None}
        guard_info: dict[str, dict[str, Any]] = {}
        configured = {
            "charge": configured_charge_kw,
            "discharge": configured_discharge_kw,
        }
        if soc_percent is not None:
            for direction in learned:
                learned[direction], guard_info[direction] = self._auto_limit(
                    direction, soc_percent, configured[direction], now
                )
        charge, by_charge = applied_direction(configured_charge_kw, learned["charge"])
        discharge, by_discharge = applied_direction(
            configured_discharge_kw, learned["discharge"]
        )
        for direction, by in (("charge", by_charge), ("discharge", by_discharge)):
            by.update(guard_info.get(direction) or _NO_AUTO)
        if soc_percent is None:
            by_charge["reason"] = by_discharge["reason"] = "soc_unknown"
        self.last_applied = {
            "charge": by_charge,
            "discharge": by_discharge,
            "bms_limit": NOT_APPLICABLE,
        }
        return charge, discharge

    def charge_ceiling_table(
        self, configured_kw: float | None, now: datetime | None = None
    ) -> tuple[tuple[float, float], ...]:
        """Guard-approved charge ceilings as ``(band_start_percent, kw)``.

        Same ``_auto_limit`` path as ``apply_limits``; ``last_applied`` is not
        touched. Each value is ``min(configured, learned)`` times
        ``1 - CHARGE_POWER_MARGIN_FRACTION`` (as ``_margin_charge``). Bands
        without an approved limit are left out; empty without any.
        """
        if configured_kw is None:
            return ()
        now = now or datetime.now(UTC)
        rows: list[tuple[float, float]] = []
        for start in charge_band_starts():
            value, _info = self._auto_limit("charge", start, configured_kw, now)
            if value is None:
                continue
            ceiling = effective_power_limits(configured_kw, value)
            if ceiling is not None:
                rows.append((start, ceiling * (1.0 - CHARGE_POWER_MARGIN_FRACTION)))
        return tuple(rows)

    def row_cap_table(
        self, direction: str, configured_kw: float | None, now: datetime | None = None
    ) -> tuple[tuple[float, float], ...]:
        """Guard-approved ``(band_start_percent, kw)`` per band of ``direction``.

        Each value is ``quarter_ceiling_kw`` of that band start (charge with its
        margin); bands without an approved limit stay out. Reads only.
        """
        if configured_kw is None:
            return ()
        rows: list[tuple[float, float]] = []
        for start in charge_band_starts() if direction == "charge" else band_starts():
            cap = self.quarter_ceiling_kw(direction, start, configured_kw, now)
            if cap is not None:
                rows.append((start, cap))
        return tuple(rows)

    def quarter_ceiling_kw(
        self,
        direction: str,
        soc_percent: float | None,
        configured_kw: float | None,
        now: datetime | None = None,
    ) -> float | None:
        """Power ceiling the planner applies at ``soc_percent`` (read only).

        ``min(configured, guard-approved learned)``; charge also carries the
        ``1 - CHARGE_POWER_MARGIN_FRACTION`` margin, as ``_margin_charge`` and
        ``charge_ceiling_table``. The guard state is left untouched.
        """
        if configured_kw is None:
            return None
        learned = None
        if soc_percent is not None:
            saved_guards, saved_dirty = dict(self.guards), self.dirty
            try:
                learned, _info = self._auto_limit(
                    direction, soc_percent, configured_kw, now or datetime.now(UTC)
                )
            finally:
                self.guards, self.dirty = saved_guards, saved_dirty
        ceiling = effective_power_limits(configured_kw, learned)
        if ceiling is None:
            return None
        if direction == "charge":
            ceiling *= 1.0 - CHARGE_POWER_MARGIN_FRACTION
        return ceiling

    def record_quarter(
        self,
        soc_percent: float | None,
        commanded_kw: float | None,
        measured_kw: float | None,
        configured_charge_kw: float | None,
        configured_discharge_kw: float | None,
        now: datetime,
    ) -> bool:
        """Feed a closed quarter (charge positive); return whether state changed."""
        if soc_percent is None or commanded_kw is None or measured_kw is None:
            return False
        if commanded_kw == 0:
            return False
        direction = "charge" if commanded_kw > 0 else "discharge"
        configured = (
            configured_charge_kw if direction == "charge" else configured_discharge_kw
        )
        key = band_key(direction, soc_percent)
        if key is None or configured is None:
            return False
        sign = 1.0 if direction == "charge" else -1.0
        entry = self.bands.setdefault(key, BandEntry())
        return observe(
            entry,
            abs(commanded_kw),
            measured_kw * sign,
            float(configured),
            now,
            HIGH_SOC_MAX_STEP_KW if is_high_soc_charge_key(key) else MAX_STEP_KW,
        )

    def limit_kw(
        self, direction: str, soc_percent: float, now: datetime | None = None
    ) -> float | None:
        """The limit in force for the band of ``soc_percent``, or None."""
        key = band_key(direction, soc_percent)
        entry = self.bands.get(key) if key else None
        if entry is None:
            return None
        return effective_limit(entry, now or datetime.now(UTC))

    def to_dict(self) -> dict[str, Any]:
        return {
            "bands": {k: e.to_dict() for k, e in self.bands.items()},
            "auto": {
                k: {
                    "auto_applied_since": (
                        g.applied_since.isoformat() if g.applied_since else None
                    ),
                    "confirmations": g.confirmations,
                    "guard_reason": g.guard_reason,
                }
                for k, g in self.guards.items()
            },
        }

    @classmethod
    def from_dict(cls, raw: Any) -> AchievablePowerState:
        """Restore; anything malformed resets (never raises)."""
        state = cls()
        bands = raw.get("bands") if isinstance(raw, dict) else None
        if not isinstance(bands, dict):
            return state
        # Stale keys (older band edges) map to the band holding their lower edge;
        # a key that exists in the current layout always wins.
        valid = set(all_band_keys())
        for key, value in sorted(bands.items(), key=lambda kv: kv[0] not in valid):
            new_key = migrate_band_key(key)
            if new_key is None or (new_key in state.bands and new_key != key):
                continue
            entry = BandEntry.from_dict(value)
            if entry is not None:
                state.bands[new_key] = entry
        auto = raw.get("auto")
        if not isinstance(auto, dict):
            # Written before the guard existed: what is stored now counts as
            # unconfirmed, so nothing is applied until new quarters confirm it.
            for key, entry in state.bands.items():
                state.guards[key] = AutoGuard(None, entry.confirmations)
            return state
        for key, value in sorted(auto.items(), key=lambda kv: kv[0] not in valid):
            new_key = migrate_band_key(key)
            if new_key is None or (new_key in state.guards and new_key != key):
                continue
            guard = _guard_from_dict(value)
            if guard is not None:
                state.guards[new_key] = guard
        return state

    def diagnostics(
        self,
        now: datetime | None = None,
        configured_charge_kw: float | None = None,
    ) -> dict[str, Any]:
        """Per band ``limit_kw``, ``status``, ``confirmations`` and the ceilings."""
        now = now or datetime.now(UTC)
        out: dict[str, Any] = {}
        for key in all_band_keys():
            entry = self.bands.get(key)
            if entry is None or status(entry, now) == "not computed":
                out[key] = {
                    "limit_kw": None,
                    "status": "not computed",
                    "reason": INSUFFICIENT,
                    "confirmations": 0,
                }
                continue
            out[key] = {
                "limit_kw": entry.limit_kw,
                "status": status(entry, now),
                "reason": None,
                "confirmations": entry.confirmations,
            }
        applied = self.last_applied or {
            "charge": {"source": NOT_COMPUTED, "reason": NO_PLAN_YET},
            "discharge": {"source": NOT_COMPUTED, "reason": NO_PLAN_YET},
            "bms_limit": NOT_APPLICABLE,
        }
        table = self.charge_ceiling_table(configured_charge_kw, now)
        return {
            "min_quarters": MIN_QUARTERS,
            "bands": out,
            "applied_by": applied,
            "charge_ceiling_bands": [
                {"band_start_percent": s, "kw": kw} for s, kw in table
            ],
        }


def modelled_cost_effect(
    local_date: date,
    lost_export_kwh: float | None,
    ytd_import_kwh: float,
    ytd_export_kwh: float,
    import_price_eur_kwh: float | None,
    feed_in_price_eur_kwh: float | None,
    rules: RuleSet = DUTCH_RULES,
) -> dict[str, Any]:
    """Modelled revenue lost when the cap keeps ``lost_export_kwh`` from export.

    Labelled ``model``. While net metering applies (before ``netting_ends``)
    export within the year's import headroom is worth the import price and the
    rest the feed-in price; afterwards all of it the feed-in price. Missing
    inputs give ``not computed`` with a reason. Reporting only.
    """
    if lost_export_kwh is None or import_price_eur_kwh is None:
        return not_computed("missing_input")
    if feed_in_price_eur_kwh is None:
        return not_computed("missing_input")
    if netting_active_at(local_date, rules):
        at_import, at_feed_in = split_export(
            ytd_import_kwh, ytd_export_kwh, lost_export_kwh
        )
    else:
        at_import, at_feed_in = 0.0, max(0.0, lost_export_kwh)
    value = at_import * import_price_eur_kwh + at_feed_in * feed_in_price_eur_kwh
    return {"label": LABEL_MODEL, "value_eur": round(value, 6)}
