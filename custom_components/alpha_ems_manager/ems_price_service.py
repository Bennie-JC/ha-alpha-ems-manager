"""Price fetch service: publication-aware scheduling, store first.

``next_attempt`` is a pure policy: it says when the caller should run
``PriceService.async_refresh`` next. The service loads only the market days the
store does not hold completely, tries the sources in order (the first complete
valid day wins) and stores the winner through ``PriceStore``. Nothing here
creates a timer, calls a Home Assistant service or writes on its own; the token
of the optional ENTSO-E source goes into the query once and is never logged or
put in the status object.
"""

from __future__ import annotations

import json
import logging
import re
from collections import deque
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Protocol

from .const import (
    PRICE_SOURCE_ENERGYCHARTS,
    PRICE_SOURCE_ENTSOE,
    PRICE_SOURCE_NORDPOOL,
)
from .ems.prices.endpoints import ENERGYCHARTS_URL, ENTSOE_URL, NORDPOOL_URL
from .ems.prices.parse_energycharts import parse_energycharts
from .ems.prices.parse_entsoe import parse_entsoe
from .ems.prices.parse_nordpool import parse_nordpool
from .ems.prices.quarters import MARKET_TZ, market_day_quarters
from .ems.prices.select import STATUS_UNCHECKED, FetchPrices, select_prices
from .ems.prices.types import PriceDay, error_price_day
from .ems_price_client import FetchResult

_LOGGER = logging.getLogger(__name__)

# Schedule constants; publication times are unverified, so keep them tunable.
FIRST_ATTEMPT_LOCAL = time(12, 45)
BURST_END_LOCAL = time(15, 0)
BURST_INTERVAL = timedelta(minutes=12)
BURST_JITTER = timedelta(minutes=2)
LATE_INTERVAL = timedelta(minutes=15)
LATE_END_LOCAL = time(23, 0)
HOURLY_INTERVAL = timedelta(hours=1)
#: Poll interval for corrections once today and tomorrow are both held.
CORRECTION_INTERVAL = timedelta(minutes=30)
FAILURE_BASE_S = 60.0
FAILURE_CAP_S = 3600.0
#: Minimum seconds between two requests to one source.
MIN_INTERVAL_S: dict[str, float] = {
    PRICE_SOURCE_ENERGYCHARTS: 35.0,
    PRICE_SOURCE_ENTSOE: 35.0,
}
DEFAULT_MIN_INTERVAL_S = 35.0

ENTSOE_NL_DOMAIN = "10YNL----------L"


class _Fetcher(Protocol):
    async def fetch(
        self,
        url: str,
        *,
        params: dict[str, str] | None = ...,
        headers: dict[str, str] | None = ...,
    ) -> FetchResult: ...


def _local_at(day: date, at: time) -> datetime:
    return datetime.combine(day, at, tzinfo=MARKET_TZ)


def next_attempt(
    now: datetime,
    stored_days: Collection[date],
    last_failures: int = 0,
    *,
    jitter: float = 0.0,
    min_interval_s: float = DEFAULT_MIN_INTERVAL_S,
) -> datetime:
    """Return when to run the next refresh (timezone-aware, market clock).

    ``stored_days`` are the market days held completely. ``jitter`` is a
    caller-injected fraction in [0, 1) that stretches the burst interval.
    From the end of the burst until ``LATE_END_LOCAL`` a still-missing tomorrow
    is polled every ``LATE_INTERVAL``; after that, hourly.
    A failure streak lengthens the wait (exponential, capped at one hour) and
    the wait is never shorter than ``min_interval_s``.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(MARKET_TZ)
    today = local.date()
    tomorrow = today + timedelta(days=1)
    jitter = min(max(jitter, 0.0), 1.0)

    if today not in stored_days:
        candidate = now
    elif tomorrow not in stored_days:
        first = _local_at(today, FIRST_ATTEMPT_LOCAL)
        if local < first:
            candidate = first
        elif local.time() < BURST_END_LOCAL:
            candidate = now + BURST_INTERVAL + BURST_JITTER * jitter
        elif local.time() < LATE_END_LOCAL:
            candidate = now + LATE_INTERVAL
        else:
            candidate = now + HOURLY_INTERVAL
    else:
        first = _local_at(today, FIRST_ATTEMPT_LOCAL)
        following = first if local < first else _local_at(tomorrow, FIRST_ATTEMPT_LOCAL)
        # Nothing missing: failures do not apply. Re-poll for corrections.
        return min(following, now + CORRECTION_INTERVAL)

    if last_failures > 0:
        backoff = min(FAILURE_CAP_S, FAILURE_BASE_S * 2 ** (last_failures - 1))
        candidate = max(
            candidate,
            now + timedelta(seconds=max(backoff, min_interval_s)),
        )
    return candidate


@dataclass(frozen=True)
class DayStatus:
    """What happened to one missing day."""

    day: date
    stored: bool
    source: str | None = None
    attempts: tuple[tuple[str, bool, str | None], ...] = ()
    plausibility: str | None = None


@dataclass(frozen=True)
class PlausibilityRecord:
    """The last second-source cross-check that produced a verdict (memory only)."""

    status: str
    compared_with: str | None
    checked_at: datetime
    day: date


#: Maximum number of fallback events kept.
FALLBACK_HISTORY_MAX = 20
_URL_RE = re.compile(r"https?:/{2}\S+")
_REASON_MAX = 160

EVENT_FALLBACK = "fallback"
EVENT_RECOVERED = "recovered"
EVENT_ALL_DOWN = "all_down"

NOT_PUBLISHED = "not_published"


def _is_held_back(reason: str | None) -> bool:
    """True for an attempt that is neither a success nor a health failure."""
    text = reason or ""
    return text.endswith("min_interval") or text.endswith(NOT_PUBLISHED)


def _classify_missing(
    statuses: Iterable[DayStatus], still_missing: Iterable[date]
) -> str:
    """Why the days that are still missing are missing after one refresh.

    Returns ``"real_error"``, ``"not_published"`` or ``"held"``. A missing day
    without any attempt record (an exception, a refused store) is a real error.
    """
    by_day = {s.day: s for s in statuses}
    kinds: set[str] = set()
    for day in still_missing:
        status = by_day.get(day)
        attempts = status.attempts if status is not None else ()
        reasons = [reason for _source, ok, reason in attempts if not ok]
        if (
            not attempts
            or len(reasons) != len(attempts)
            or not all(_is_held_back(r) for r in reasons)
        ):
            kinds.add("real_error")
        elif all((r or "").endswith("min_interval") for r in reasons):
            kinds.add("held")
        else:
            kinds.add("not_published")
    if "real_error" in kinds:
        return "real_error"
    return "not_published" if "not_published" in kinds else "held"


class PriceProvider(Protocol):
    """One price source: a name and a way to fetch one market day."""

    name: str

    async def fetch_day(
        self, day: date, now: datetime
    ) -> tuple[PriceDay | None, str | None, bool]:
        """Return (day, failure reason, whether an HTTP call was made)."""


@dataclass(frozen=True)
class SourceHealth:
    """Health of one source; reasons never hold a token or a URL."""

    source: str
    last_success: datetime | None = None
    last_failure: datetime | None = None
    last_failure_reason: str | None = None
    consecutive_failures: int = 0


@dataclass(frozen=True)
class FallbackEvent:
    """A source switch: ``fallback``, ``recovered`` or ``all_down``."""

    at: datetime
    kind: str
    source: str | None = None
    previous: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class RefreshStatus:
    """Outcome of one refresh, safe for diagnostics (never holds a token)."""

    at: datetime
    http_calls: int
    days: tuple[DayStatus, ...] = ()
    failures: int = 0
    complete_days: tuple[date, ...] = ()
    next_attempt: datetime | None = None
    errors: tuple[str, ...] = field(default=())
    all_sources_down: bool = False
    last_plausibility: PlausibilityRecord | None = None


class _BoundProvider:
    """Adapter that makes one configured source a ``PriceProvider``."""

    def __init__(self, service: PriceService, name: str) -> None:
        self.name = name
        self._service = service

    async def fetch_day(
        self, day: date, now: datetime
    ) -> tuple[PriceDay | None, str | None, bool]:
        return await self._service._fetch_source(self.name, day, now)


class PriceService:
    """Load missing market days into the store; schedules nothing itself."""

    def __init__(
        self,
        store: Any,
        client: _Fetcher,
        *,
        source_order: Sequence[str] = (
            PRICE_SOURCE_NORDPOOL,
            PRICE_SOURCE_ENERGYCHARTS,
        ),
        entsoe_token: str | None = None,
        rng: Callable[[], float] = lambda: 0.0,
    ) -> None:
        self._store = store
        self._client = client
        self._token = (entsoe_token or "").strip() or None
        order = [s for s in source_order if s in _SOURCE_NAMES]
        if self._token is None:
            order = [s for s in order if s != PRICE_SOURCE_ENTSOE]
        self._order = tuple(dict.fromkeys(order))
        self._rng = rng
        self._failures = 0
        self._last_status: RefreshStatus | None = None
        self._last_plausibility: PlausibilityRecord | None = None
        self._last_request: dict[str, datetime] = {}
        self._health: dict[str, SourceHealth] = {
            name: SourceHealth(name) for name in self._order
        }
        self._providers: tuple[PriceProvider, ...] = tuple(
            _BoundProvider(self, name) for name in self._order
        )
        self._active: str | None = None
        self._all_down = False
        self._history: deque[FallbackEvent] = deque(maxlen=FALLBACK_HISTORY_MAX)

    @property
    def source_health(self) -> tuple[SourceHealth, ...]:
        """Health per configured source, in source order."""
        return tuple(self._health[s] for s in self._order)

    @property
    def active_source(self) -> str | None:
        """Source of the latest stored day; ``None`` before the first one."""
        return self._active

    @property
    def fallback_history(self) -> tuple[FallbackEvent, ...]:
        """The most recent source switches (at most 20), oldest first."""
        return tuple(self._history)

    def _safe_reason(self, text: str) -> str:
        return _URL_RE.sub("<url>", self._clean(text))[:_REASON_MAX]

    def _record_attempts(self, attempts: Sequence[Any], now: datetime) -> None:
        for a in attempts:
            health = self._health.get(a.source)
            if health is None:
                continue
            if a.ok:
                self._health[a.source] = SourceHealth(
                    a.source, now, health.last_failure, health.last_failure_reason, 0
                )
            elif not _is_held_back(a.reason):  # held back, not down
                self._health[a.source] = SourceHealth(
                    a.source,
                    health.last_success,
                    now,
                    self._safe_reason(a.reason or "failed"),
                    health.consecutive_failures + 1,
                )

    def _record_selected(self, source: str, now: datetime) -> None:
        primary = self._order[0]
        previous = self._active
        if source != previous:
            if source != primary:
                self._add_event(now, EVENT_FALLBACK, source, previous)
            elif previous is not None or self._all_down:
                self._add_event(now, EVENT_RECOVERED, source, previous)
        elif self._all_down and source == primary:
            self._add_event(now, EVENT_RECOVERED, source, None)
        self._active = source
        self._all_down = False

    def _record_none(self, attempts: Sequence[Any], now: datetime) -> bool:
        """Note a day nobody delivered; True when every source really failed."""
        failed = {
            a.source for a in attempts if not a.ok and not _is_held_back(a.reason)
        }
        down = bool(self._order) and failed >= set(self._order)
        if down and not self._all_down:
            reasons = "; ".join(
                f"{h.source}: {h.last_failure_reason}" for h in self.source_health
            )
            self._add_event(now, EVENT_ALL_DOWN, None, self._active, reasons)
            _LOGGER.warning(
                "All price sources are down: %s", self._safe_reason(reasons)
            )
        if down:
            self._all_down = True
        return down

    def _add_event(
        self,
        at: datetime,
        kind: str,
        source: str | None,
        previous: str | None,
        reason: str | None = None,
    ) -> None:
        self._history.append(
            FallbackEvent(
                at,
                kind,
                source,
                previous,
                self._safe_reason(reason) if reason else None,
            )
        )

    @property
    def sources(self) -> tuple[str, ...]:
        """The configured source names in order (ENTSO-E only with a token)."""
        return self._order

    @property
    def last_status(self) -> RefreshStatus | None:
        """The latest refresh result; ``None`` before the first refresh."""
        return self._last_status

    @property
    def failures(self) -> int:
        """Current failure streak."""
        return self._failures

    def _clean(self, text: str) -> str:
        return text.replace(self._token, "***") if self._token else text

    def _request(self, source: str, day: date) -> tuple[str, dict[str, str]]:
        if source == PRICE_SOURCE_NORDPOOL:
            return NORDPOOL_URL, {
                "date": day.isoformat(),
                "market": "DayAhead",
                "deliveryArea": "NL",
                "currency": "EUR",
            }
        if source == PRICE_SOURCE_ENERGYCHARTS:
            return ENERGYCHARTS_URL, {
                "bzn": "NL",
                "start": day.isoformat(),
                "end": day.isoformat(),
            }
        quarters = market_day_quarters(day)
        fmt = "%Y%m%d%H%M"
        return ENTSOE_URL, {
            "securityToken": self._token or "",
            "documentType": "A44",
            "in_Domain": ENTSOE_NL_DOMAIN,
            "out_Domain": ENTSOE_NL_DOMAIN,
            "periodStart": quarters[0].astimezone(UTC).strftime(fmt),
            "periodEnd": (quarters[-1] + timedelta(minutes=15))
            .astimezone(UTC)
            .strftime(fmt),
        }

    async def _fetch_source(
        self, source: str, day: date, now: datetime
    ) -> tuple[PriceDay | None, str | None, bool]:
        """Return (day, failure reason, whether an HTTP call was made)."""
        wait = MIN_INTERVAL_S.get(source, 0.0)
        last = self._last_request.get(source)
        if last is not None and (now - last).total_seconds() < wait:
            return None, "min_interval", False
        url, params = self._request(source, day)
        self._last_request[source] = now
        result = await self._client.fetch(url, params=params)
        if result.status in (204, 404) or (
            result.ok and (result.body is None or not result.body.strip())
        ):
            return None, NOT_PUBLISHED, True  # nothing published yet: not a failure
        if not result.ok or result.body is None:
            return None, self._clean(result.error or "fetch failed"), True
        try:
            if source == PRICE_SOURCE_ENTSOE:
                return parse_entsoe(result.body, day), None, True
            document = json.loads(result.body)
            if source == PRICE_SOURCE_NORDPOOL:
                return parse_nordpool(document, day), None, True
            return parse_energycharts(document, day), None, True
        except Exception as err:  # remote input: a bad document is a failure
            kind = type(err).__name__
            return error_price_day(day, source, f"unparseable:{kind}"), None, True

    async def _select_day(self, day: date, now: datetime) -> tuple[Any, int]:
        """Fetch sources lazily, in order, until select picks a valid day."""
        fetched: dict[str, PriceDay | str] = {}
        calls = 0
        selection = None
        for provider in self._providers:
            source = provider.name
            price_day, reason, called = await provider.fetch_day(day, now)
            calls += int(called)
            fetched[source] = price_day if price_day is not None else reason or "?"
            selection = select_prices(day, self._fetchers(fetched))
            if selection.day is not None:
                return selection, calls
        if selection is None:
            selection = select_prices(day, [])
        return selection, calls

    async def _cross_check(
        self, day: date, selection: Any, now: datetime
    ) -> tuple[str | None, int]:
        """Fetch the next source once to compare it with the stored day.

        Informational only: the result feeds ``DayStatus.plausibility`` and the
        carried record, never the store. A failure is recorded in that source's
        health and leaves the status unchecked. Returns (status, HTTP calls).
        """
        winner = selection.day.source
        if winner not in self._order:
            return None, 0
        later = self._order[self._order.index(winner) + 1 :]
        if not later:
            return None, 0
        other = later[0]
        provider = next(p for p in self._providers if p.name == other)
        try:
            price_day, reason, called = await provider.fetch_day(day, now)
            fetched: dict[str, PriceDay | str] = {
                winner: selection.day,
                other: price_day if price_day is not None else reason or "?",
            }
            checked = select_prices(day, self._fetchers(fetched))
        except Exception:  # informational: never let the check break a refresh
            return None, 0
        self._record_attempts([a for a in checked.attempts if a.source == other], now)
        plausibility = checked.plausibility
        if plausibility.status != STATUS_UNCHECKED:
            self._last_plausibility = PlausibilityRecord(
                plausibility.status, plausibility.compared_with, now, day
            )
        return plausibility.status, int(called)

    @staticmethod
    def _fetchers(
        fetched: dict[str, PriceDay | str],
    ) -> list[tuple[str, FetchPrices]]:
        def make(value: PriceDay | str) -> FetchPrices:
            def fetch(_day: date) -> PriceDay:
                if isinstance(value, str):
                    raise RuntimeError(value)
                return value

            return fetch

        return [(name, make(value)) for name, value in fetched.items()]

    async def async_refresh(
        self, now: datetime, *, recheck: bool = False
    ) -> RefreshStatus:
        """Load the missing days of today and tomorrow; never raises on fetch.

        With ``recheck`` and nothing missing, the held days are fetched again so
        a corrected price replaces the stored one. A failed recheck changes
        nothing: the held day stays and no failure is counted.
        """
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        today = now.astimezone(MARKET_TZ).date()
        window = [today, today + timedelta(days=1)]
        missing = self._store.missing_days(window)
        rechecking = recheck and not missing
        if rechecking:
            missing = list(window)
        statuses: list[DayStatus] = []
        errors: list[str] = []
        calls = 0
        all_down = False
        for day in missing:
            selection, made = await self._select_day(day, now)
            calls += made
            self._record_attempts(selection.attempts, now)
            if selection.day is not None:
                self._record_selected(selection.day.source, now)
            # Only today's day is needed now; tomorrow is often not published yet.
            elif (
                day == today
                and not rechecking
                and self._record_none(selection.attempts, now)
            ):
                all_down = True
            attempts = tuple(
                (a.source, a.ok, self._clean(a.reason) if a.reason else None)
                for a in selection.attempts
            )
            if selection.day is None:
                errors.append(f"{day.isoformat()}: no source delivered a valid day")
                statuses.append(DayStatus(day, False, None, attempts))
                continue
            kept = self._store.put_day(selection.day, now)
            plausibility = selection.plausibility.status
            if kept and not rechecking:
                checked, extra = await self._cross_check(day, selection, now)
                calls += extra
                plausibility = checked or plausibility
            statuses.append(
                DayStatus(
                    day,
                    kept,
                    selection.day.source,
                    attempts,
                    plausibility,
                )
            )
            if not kept:
                errors.append(f"{day.isoformat()}: store refused the day")
        # Today's absence also counts when the window is empty of failures.
        still_missing = self._store.missing_days(window)
        if not still_missing:
            self._failures = 0
        elif missing:
            kind = _classify_missing(statuses, still_missing)
            if kind == "real_error":
                self._failures += 1
            elif kind == "not_published":
                # The source answered healthily: nothing to back off from.
                self._failures = 0
        if errors:
            _LOGGER.info("Price refresh incomplete: %s", self._clean("; ".join(errors)))
        complete = tuple(d for d in window if d not in still_missing)
        self._last_status = RefreshStatus(
            at=now,
            http_calls=calls,
            days=tuple(statuses),
            failures=self._failures,
            complete_days=complete,
            next_attempt=next_attempt(
                now,
                complete,
                self._failures,
                jitter=self._rng(),
                min_interval_s=max(
                    (MIN_INTERVAL_S.get(s, 0.0) for s in self._order),
                    default=0.0,
                )
                or DEFAULT_MIN_INTERVAL_S,
            ),
            errors=tuple(self._clean(e) for e in errors),
            all_sources_down=all_down,
            last_plausibility=self._last_plausibility,
        )
        return self._last_status


_SOURCE_NAMES = (
    PRICE_SOURCE_NORDPOOL,
    PRICE_SOURCE_ENERGYCHARTS,
    PRICE_SOURCE_ENTSOE,
)
