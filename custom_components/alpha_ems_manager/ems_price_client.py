"""A small injected async HTTP GET client for price sources.

It knows nothing about any price source. It performs a GET with a timeout,
bounded retries, exponential backoff with jitter, and honours HTTP 429
``Retry-After``. It never raises and never logs a query string.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import aiohttp

_LOGGER = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 30.0
DEFAULT_ATTEMPTS = 3
BACKOFF_BASE_S = 2.0
BACKOFF_CAP_S = 60.0
JITTER_FRACTION = 0.25
RETRY_AFTER_CAP_S = 15 * 60.0
#: A source that keeps failing gets one more WARNING after this long.
OUTAGE_REWARN_AFTER = timedelta(hours=6)


@dataclass(frozen=True, slots=True)
class FetchResult:
    """Outcome of one fetch: the raw body, or a typed failure."""

    ok: bool
    body: str | None = None
    status: int | None = None
    error: str | None = None


def _safe_target(url: str) -> str:
    """Return host and path only; the query string may carry a token."""
    parts = urlsplit(url)
    return f"{parts.hostname or '?'}{parts.path}"


def backoff_delay(attempt: int, rng: Callable[[], float]) -> float:
    """Exponential backoff with jitter for a zero-based failed attempt."""
    raw = BACKOFF_BASE_S * (2**attempt)
    return min(BACKOFF_CAP_S, raw * (1.0 + JITTER_FRACTION * rng()))


def parse_retry_after(value: str | None, now: datetime) -> float | None:
    """Seconds from a Retry-After header (delta-seconds or HTTP date)."""
    if not value:
        return None
    text = value.strip()
    try:
        seconds = float(text)
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - now).total_seconds()
    if seconds != seconds:  # NaN
        return None
    return min(RETRY_AFTER_CAP_S, max(0.0, seconds))


def _utcnow() -> datetime:
    return datetime.now(UTC)


class PriceHttpClient:
    """GET with timeout, bounded retries, backoff and Retry-After."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        attempts: int = DEFAULT_ATTEMPTS,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        now: Callable[[], datetime] = _utcnow,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self._session = session
        self._timeout_s = timeout_s
        self._attempts = max(1, attempts)
        self._sleep = sleep
        self._now = now
        self._rng = rng
        # Per host: when the current outage episode started and when it last
        # logged a WARNING. Never keyed on the query string.
        self._episodes: dict[str, list[datetime]] = {}

    def _host(self, url: str) -> str:
        return urlsplit(url).hostname or "?"

    def _log_recovered(self, host: str, target: str) -> None:
        episode = self._episodes.pop(host, None)
        if episode is not None:
            _LOGGER.info(
                "Fetch of %s recovered after an outage since %s",
                target,
                episode[0].isoformat(timespec="seconds"),
            )

    def _log_exhausted(self, host: str, target: str, last: FetchResult) -> None:
        """One WARNING per outage episode, DEBUG while it repeats."""
        now = self._now()
        episode = self._episodes.get(host)
        level = logging.DEBUG
        if episode is None:
            self._episodes[host] = [now, now]
            level = logging.WARNING
        elif now - episode[1] >= OUTAGE_REWARN_AFTER:
            episode[1] = now
            level = logging.WARNING
        _LOGGER.log(
            level,
            "Fetch of %s failed after %d attempt(s): %s",
            target,
            self._attempts,
            last.error,
        )

    async def fetch(
        self,
        url: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> FetchResult:
        """Fetch ``url``; never raises."""
        target = _safe_target(url)
        last = FetchResult(ok=False, error="no_attempt")
        for attempt in range(self._attempts):
            wait: float | None = None
            try:
                last, wait = await self._once(url, params, headers)
            except asyncio.CancelledError:
                raise
            except (TimeoutError, aiohttp.ServerTimeoutError):
                last = FetchResult(ok=False, error="timeout")
            except aiohttp.ClientError as err:
                last = FetchResult(ok=False, error=f"client_error:{type(err).__name__}")
            except Exception as err:
                last = FetchResult(ok=False, error=f"unexpected:{type(err).__name__}")
            if last.ok:
                self._log_recovered(self._host(url), target)
                return last
            retryable = last.status is None or last.status == 429 or last.status >= 500
            if not retryable:
                # A 404 is the normal "not published yet" answer: keep it quiet.
                level = logging.DEBUG if last.status == 404 else logging.WARNING
                _LOGGER.log(level, "Fetch of %s failed: %s", target, last.error)
                return last
            if attempt + 1 >= self._attempts:
                break
            delay = wait if wait is not None else backoff_delay(attempt, self._rng)
            _LOGGER.debug(
                "Fetch of %s failed (%s); retrying in %.1f s", target, last.error, delay
            )
            await self._sleep(delay)
        self._log_exhausted(self._host(url), target, last)
        return last

    async def _once(
        self,
        url: str,
        params: dict[str, str] | None,
        headers: dict[str, str] | None,
    ) -> tuple[FetchResult, float | None]:
        timeout = aiohttp.ClientTimeout(total=self._timeout_s)
        async with self._session.get(
            url, params=params, headers=headers, timeout=timeout
        ) as response:
            status = response.status
            if 200 <= status < 300:
                return FetchResult(
                    ok=True, body=await response.text(), status=status
                ), None
            wait = None
            if status == 429:
                wait = parse_retry_after(
                    response.headers.get("Retry-After"), self._now()
                )
            return FetchResult(ok=False, status=status, error=f"http_{status}"), wait
