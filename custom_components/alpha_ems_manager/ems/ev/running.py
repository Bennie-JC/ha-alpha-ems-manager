"""Energy delivered by a running charge session since the SoC reading.

Pure standard-library code. The tracker integrates the measured car power per
cycle (each interval capped at five minutes) from the later of the moment the
session started and the moment of the SoC reading. The runner persists a
snapshot of it with the session start (``snapshot``/``restore``), so a restart
in the middle of a session keeps the counter; without a valid snapshot it starts
at 0, which can only over-plan, never under-plan.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

#: One interval never counts for more than this, so a gap does not invent energy.
MAX_INTERVAL_S = 300.0
#: The anchor may jitter by the rounding of the SoC age; a bigger jump is a new reading.
_ANCHOR_TOLERANCE_S = 60.0
#: A stored session older than this at restore time is ignored: the 300 s save
#: heartbeat plus a 600 s allowance for the restart itself.
EV_SESSION_RESTORE_MAX_GAP_S = 900.0


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def session_anchor(
    running_since: datetime, now: datetime, soc_age_min: float | None
) -> datetime:
    """Start of the integral: the later of the session start and the SoC reading."""
    if soc_age_min is None or not math.isfinite(soc_age_min):
        return running_since
    return max(running_since, now - timedelta(minutes=max(0.0, soc_age_min)))


@dataclass
class RunningEnergy:
    """Accumulates delivered grid kWh of one running session."""

    anchor: datetime | None = None
    last: datetime | None = None
    kwh: float = 0.0
    #: Whole-session totals (#4261): they survive a new SoC reading (which
    #: restarts ``kwh``) and only restart with a new session start.
    session_since: datetime | None = None
    session_kwh: float = 0.0
    session_cost_eur: float = 0.0
    priced_kwh: float = 0.0

    def reset(self) -> None:
        self.anchor = self.last = None
        self.kwh = 0.0
        self.session_since = None
        self.session_kwh = self.session_cost_eur = self.priced_kwh = 0.0

    @property
    def coverage(self) -> float | None:
        """Share of the session kWh that had a known price; ``None`` without kWh."""
        if self.session_kwh <= 0:
            return None
        return round(min(1.0, self.priced_kwh / self.session_kwh), 4)

    def update(
        self,
        now: datetime,
        running_since: datetime | None,
        power_kw: float | None,
        soc_age_min: float | None,
        price_eur_kwh: float | None = None,
    ) -> float:
        """Delivered kWh since the anchor; 0 when no session runs.

        ``price_eur_kwh`` is the price of the current quarter; unknown (``None``
        or not finite) adds the kWh to the session total but not to the priced
        share, so the cost is never a guess and the coverage drops.
        """
        if running_since is None:
            self.reset()
            return 0.0
        if self.session_since != running_since:
            self.session_since = running_since
            self.session_kwh = self.session_cost_eur = self.priced_kwh = 0.0
        anchor = session_anchor(running_since, now, soc_age_min)
        if (
            self.anchor is None
            or self.last is None
            or (anchor - self.anchor).total_seconds() > _ANCHOR_TOLERANCE_S
            or now < self.last
        ):
            # New session or a newer SoC reading: count from here.
            self.anchor, self.last, self.kwh = anchor, now, 0.0
            return 0.0
        seconds = min((now - self.last).total_seconds(), MAX_INTERVAL_S)
        if (
            power_kw is not None
            and not isinstance(power_kw, bool)
            and math.isfinite(power_kw)
            and power_kw > 0
        ):
            delta = power_kw * seconds / 3600.0
            self.kwh += delta
            self.session_kwh += delta
            if (
                price_eur_kwh is not None
                and not isinstance(price_eur_kwh, bool)
                and math.isfinite(price_eur_kwh)
            ):
                self.priced_kwh += delta
                self.session_cost_eur += delta * price_eur_kwh
        self.last = now
        return self.kwh

    def snapshot(self) -> dict[str, object] | None:
        """Stored form of the counter; ``None`` without a running session."""
        if self.anchor is None or self.last is None:
            return None
        return {
            "anchor": self.anchor.isoformat(),
            "last": self.last.isoformat(),
            "kwh": round(float(self.kwh), 6),
            "session_kwh": round(float(self.session_kwh), 6),
            "session_cost_eur": round(float(self.session_cost_eur), 6),
            "priced_kwh": round(float(self.priced_kwh), 6),
            "coverage": self.coverage,
        }

    def restore(self, data: object, now: datetime) -> datetime | None:
        """Load a stored session; return its ``running_since`` or ``None``.

        ``data`` holds ``running_since``, ``anchor``, ``last``, ``kwh`` and
        ``saved_at``. Nothing is changed unless every field is well formed,
        ``kwh`` is finite and not negative and ``saved_at`` lies in the past by
        at most ``EV_SESSION_RESTORE_MAX_GAP_S``. ``session_kwh``,
        ``session_cost_eur`` and ``priced_kwh`` are optional (an older record
        loads with 0); when present they must be finite numbers (cost may be
        negative at negative prices), else the record is ignored.
        """
        if not isinstance(data, dict):
            return None
        since = _parse_time(data.get("running_since"))
        anchor = _parse_time(data.get("anchor"))
        last = _parse_time(data.get("last"))
        saved_at = _parse_time(data.get("saved_at"))
        kwh = data.get("kwh")
        if None in (since, anchor, last, saved_at):
            return None
        if (
            isinstance(kwh, bool)
            or not isinstance(kwh, int | float)
            or not math.isfinite(kwh)
            or kwh < 0
        ):
            return None
        gap = (now - saved_at).total_seconds()
        if not 0 <= gap <= EV_SESSION_RESTORE_MAX_GAP_S:
            return None
        if last > now:
            return None
        extra = []
        for key in ("session_kwh", "session_cost_eur", "priced_kwh"):
            raw = data.get(key, 0.0)
            if (
                isinstance(raw, bool)
                or not isinstance(raw, int | float)
                or not math.isfinite(raw)
                or (key != "session_cost_eur" and raw < 0)
            ):
                return None
            extra.append(float(raw))
        if extra[2] > extra[0] + 1e-6:
            return None
        self.anchor, self.last, self.kwh = anchor, last, float(kwh)
        self.session_since = since
        self.session_kwh, self.session_cost_eur, self.priced_kwh = extra
        return since
