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
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Protocol

from .const import (
    PRICE_SOURCE_ENERGYCHARTS,
    PRICE_SOURCE_ENTSOE,
    PRICE_SOURCE_NORDPOOL,
)
from .ems.prices.parse_energycharts import parse_energycharts
from .ems.prices.parse_entsoe import parse_entsoe
from .ems.prices.parse_nordpool import parse_nordpool
from .ems.prices.quarters import MARKET_TZ, market_day_quarters
from .ems.prices.select import FetchPrices, select_prices
from .ems.prices.types import PriceDay, error_price_day
from .ems_price_client import FetchResult

_LOGGER = logging.getLogger(__name__)

# Schedule constants; publication times are unverified, so keep them tunable.
FIRST_ATTEMPT_LOCAL = time(12, 45)
BURST_END_LOCAL = time(15, 0)
BURST_INTERVAL = timedelta(minutes=12)
BURST_JITTER = timedelta(minutes=2)
HOURLY_INTERVAL = timedelta(hours=1)
FAILURE_BASE_S = 60.0
FAILURE_CAP_S = 3600.0
#: Minimum seconds between two requests to one source.
MIN_INTERVAL_S: dict[str, float] = {PRICE_SOURCE_ENERGYCHARTS: 35.0}
DEFAULT_MIN_INTERVAL_S = 35.0

NORDPOOL_URL = "https://dataportal-api.nordpoolgroup.com/api/DayAheadPrices"
ENERGYCHARTS_URL = "https://api.energy-charts.info/price"
ENTSOE_URL = "https://web-api.tp.entsoe.eu/api"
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
        else:
            candidate = now + HOURLY_INTERVAL
    else:
        first = _local_at(today, FIRST_ATTEMPT_LOCAL)
        candidate = first if local < first else _local_at(tomorrow, FIRST_ATTEMPT_LOCAL)
        return candidate  # nothing missing: failures do not apply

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
class RefreshStatus:
    """Outcome of one refresh, safe for diagnostics (never holds a token)."""

    at: datetime
    http_calls: int
    days: tuple[DayStatus, ...] = ()
    failures: int = 0
    complete_days: tuple[date, ...] = ()
    next_attempt: datetime | None = None
    errors: tuple[str, ...] = field(default=())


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
        self._last_request: dict[str, datetime] = {}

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
                "start": (day - timedelta(days=1)).isoformat(),
                "end": (day + timedelta(days=1)).isoformat(),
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
        for source in self._order:
            price_day, reason, called = await self._fetch_source(source, day, now)
            calls += int(called)
            fetched[source] = price_day if price_day is not None else reason or "?"
            selection = select_prices(day, self._fetchers(fetched))
            if selection.day is not None:
                return selection, calls
        if selection is None:
            selection = select_prices(day, [])
        return selection, calls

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

    async def async_refresh(self, now: datetime) -> RefreshStatus:
        """Load the missing days of today and tomorrow; never raises on fetch."""
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        today = now.astimezone(MARKET_TZ).date()
        window = [today, today + timedelta(days=1)]
        missing = self._store.missing_days(window)
        statuses: list[DayStatus] = []
        errors: list[str] = []
        calls = 0
        for day in missing:
            selection, made = await self._select_day(day, now)
            calls += made
            attempts = tuple(
                (a.source, a.ok, self._clean(a.reason) if a.reason else None)
                for a in selection.attempts
            )
            if selection.day is None:
                errors.append(f"{day.isoformat()}: no source delivered a valid day")
                statuses.append(DayStatus(day, False, None, attempts))
                continue
            kept = self._store.put_day(selection.day, now)
            statuses.append(
                DayStatus(
                    day,
                    kept,
                    selection.day.source,
                    attempts,
                    selection.plausibility.status,
                )
            )
            if not kept:
                errors.append(f"{day.isoformat()}: store refused the day")
        # Today's absence also counts when the window is empty of failures.
        still_missing = self._store.missing_days(window)
        if missing and still_missing:
            self._failures += 1
        elif not still_missing:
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
        )
        return self._last_status


_SOURCE_NAMES = (
    PRICE_SOURCE_NORDPOOL,
    PRICE_SOURCE_ENERGYCHARTS,
    PRICE_SOURCE_ENTSOE,
)
