"""Weather-warning source: KNMI warnings via the keyless MeteoAlarm CAP feed.

The primary feed carries no location in the request; the configured point is
matched locally against the area polygons. An optional KNMI Open Data key
enables a fallback when the primary feed fails.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import aiohttp

from ..types import SourceReport, SourceStatus, WarningLevel, WeatherWarning

_LOGGER = logging.getLogger(__name__)

SOURCE_ID = "weather_warnings"
FEED_URL = "https://feeds.meteoalarm.org/api/v1/warnings/feeds-netherlands"
KNMI_API_BASE = "https://api.dataplatform.knmi.nl/open-data/v1/datasets/knmi-public-weather-warnings/versions/1.0"
POLL_INTERVAL = timedelta(minutes=15)
MAX_AGE = timedelta(minutes=60)
REQUEST_TIMEOUT_S = 30
#: Total budget of one fetch: primary and fallback, each with its own request
#: timeout (the fallback makes two requests), plus a margin. The source ends
#: its own fetch here so the grace and cause logic always runs.
FETCH_BUDGET_S = 3 * REQUEST_TIMEOUT_S + 10
#: Budget the refresher grants this source: a hard outer cap just above the
#: source's own budget, so the source times out first and a hung source can
#: still never block the refresh loop.
SOURCE_TIMEOUT_S = FETCH_BUDGET_S + 5

_LEVELS = {
    "yellow": WarningLevel.YELLOW,
    "orange": WarningLevel.ORANGE,
    "red": WarningLevel.RED,
}


class _FetchError(Exception):
    """A fetch failed; the message becomes the report detail."""


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _after_semicolon(value: Any) -> str | None:
    """Return the word after the semicolon of values like ``2; yellow``."""
    if not isinstance(value, str) or ";" not in value:
        return None
    word = value.split(";", 1)[1].strip().lower()
    return word or None


def _parameter(info: dict[str, Any], name: str) -> str | None:
    for item in _as_list(info.get("parameter")):
        if isinstance(item, dict) and item.get("valueName") == name:
            value = item.get("value")
            return value if isinstance(value, str) else None
    return None


def _parse_polygon(text: Any) -> list[tuple[float, float]] | None:
    """Parse "lat,lon lat,lon ..." into (lat, lon) pairs."""
    if not isinstance(text, str):
        return None
    points: list[tuple[float, float]] = []
    try:
        for token in text.split():
            lat_s, lon_s = token.split(",")
            points.append((float(lat_s), float(lon_s)))
    except ValueError:
        return None
    return points if len(points) >= 3 else None


def point_in_polygon(
    lat: float, lon: float, polygon: list[tuple[float, float]]
) -> bool:
    """Ray-casting point-in-polygon test on (lat, lon) vertices."""
    inside = False
    j = len(polygon) - 1
    for i, (lat_i, lon_i) in enumerate(polygon):
        lat_j, lon_j = polygon[j]
        if (lat_i > lat) != (lat_j > lat) and lon < (lon_j - lon_i) * (lat - lat_i) / (
            lat_j - lat_i
        ) + lon_i:
            inside = not inside
        j = i
    return inside


def _matching_area(info: dict[str, Any], lat: float, lon: float) -> str | None:
    """Return the areaDesc of the first area whose polygon holds the point."""
    for area in _as_list(info.get("area")):
        if not isinstance(area, dict):
            continue
        for text in _as_list(area.get("polygon")):
            polygon = _parse_polygon(text)
            if polygon and point_in_polygon(lat, lon, polygon):
                desc = area.get("areaDesc")
                return desc if isinstance(desc, str) else ""
    return None


def _pick_info(alert: dict[str, Any]) -> dict[str, Any] | None:
    infos = [i for i in _as_list(alert.get("info")) if isinstance(i, dict)]
    for info in infos:
        if info.get("language") == "nl-NL":
            return info
    return infos[0] if infos else None


def parse_cap_feed(
    payload: Any, lat: float, lon: float, now: datetime
) -> tuple[WeatherWarning, ...]:
    """Parse a MeteoAlarm CAP-as-JSON payload into warnings at a point.

    Raises ``ValueError`` when the payload does not have the expected shape.
    Single malformed alerts are skipped.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("warnings"), list):
        raise ValueError("unexpected payload: no 'warnings' list")
    found: dict[tuple[str, int, datetime], WeatherWarning] = {}
    for entry in payload["warnings"]:
        alert = entry.get("alert") if isinstance(entry, dict) else None
        if not isinstance(alert, dict):
            continue
        if alert.get("status") != "Actual" or alert.get("msgType") == "Cancel":
            continue
        info = _pick_info(alert)
        if info is None or info.get("category") != "Met":
            continue
        expires = _parse_time(info.get("expires"))
        if expires is None or expires <= now:
            continue
        level = _LEVELS.get(_after_semicolon(_parameter(info, "awareness_level")) or "")
        phenomenon = _after_semicolon(_parameter(info, "awareness_type"))
        if level is None or phenomenon is None:
            continue
        area = _matching_area(info, lat, lon)
        if area is None:
            continue
        start = (
            _parse_time(info.get("onset"))
            or _parse_time(info.get("effective"))
            or _parse_time(alert.get("sent"))
            or now
        )
        found[(phenomenon, int(level), start)] = WeatherWarning(
            phenomenon=phenomenon,
            level=level,
            valid_from=start,
            valid_to=expires,
            area=area or None,
        )
    return tuple(sorted(found.values(), key=lambda w: (w.valid_from, w.phenomenon)))


class WeatherWarningsSource:
    """Emergency-reserve source for weather warnings at one location."""

    source_id = SOURCE_ID
    #: Read by the refresher instead of its default per-source timeout.
    timeout_s = SOURCE_TIMEOUT_S

    def __init__(
        self,
        session: aiohttp.ClientSession,
        latitude: float,
        longitude: float,
        knmi_api_key: str | None = None,
    ) -> None:
        self._session = session
        self._lat = latitude
        self._lon = longitude
        self._key = knmi_api_key or None
        self._report: SourceReport | None = None
        self._last_ok: datetime | None = None
        self._etag: str | None = None
        self._last_modified: str | None = None
        self._failing = False

    async def async_fetch(self, now: datetime) -> SourceReport:
        """Fetch a report; never raises (apart from cancellation)."""
        try:
            async with asyncio.timeout(FETCH_BUDGET_S):
                return await self._fetch(now)
        except TimeoutError:
            return self._error(now, "timeout")

    async def _fetch(self, now: datetime) -> SourceReport:
        if (
            self._report is not None
            and self._last_ok is not None
            and now - self._last_ok < POLL_INTERVAL
        ):
            return self._cached(now)
        try:
            return await self._fetch_primary(now)
        except asyncio.CancelledError:
            raise
        except Exception as err:
            primary = self._describe(err)
        if self._key:
            try:
                return await self._fetch_fallback(now)
            except asyncio.CancelledError:
                raise
            except Exception as err:
                return self._error(
                    now, f"{primary}; KNMI fallback: {self._describe(err)}"
                )
        return self._error(now, primary)

    @staticmethod
    def _describe(err: Exception) -> str:
        if isinstance(err, TimeoutError):
            return "request timed out"
        if isinstance(err, _FetchError):
            # Our own short messages: never built from a URL or the key.
            return str(err) or type(err).__name__
        # Library errors can embed the request URL (with query string), so
        # only the class name is kept.
        return type(err).__name__

    def _error(self, now: datetime, detail: str) -> SourceReport:
        if self._failing:
            _LOGGER.debug("Weather warnings source failed: %s", detail)
        else:
            _LOGGER.warning("Weather warnings source failed: %s", detail)
        self._failing = True
        if self._report is not None and self._last_ok is not None:
            # Keep the last good report through the grace window; the risk
            # model ages it out by max_age * stale_factor.
            warnings = tuple(
                w
                for w in self._report.warnings
                if w.valid_to is None or w.valid_to > now
            )
            return SourceReport(
                SOURCE_ID,
                SourceStatus.ERROR,
                self._last_ok,
                MAX_AGE,
                warnings=warnings,
                detail=detail,
            )
        return SourceReport(SOURCE_ID, SourceStatus.ERROR, None, MAX_AGE, detail=detail)

    def _cached(self, now: datetime) -> SourceReport:
        assert self._report is not None
        warnings = tuple(
            w for w in self._report.warnings if w.valid_to is None or w.valid_to > now
        )
        return SourceReport(
            SOURCE_ID,
            SourceStatus.OK,
            self._report.fetched_at,
            MAX_AGE,
            warnings=warnings,
        )

    def _ok(self, now: datetime, warnings: tuple[WeatherWarning, ...]) -> SourceReport:
        self._report = SourceReport(
            SOURCE_ID, SourceStatus.OK, now, MAX_AGE, warnings=warnings
        )
        self._last_ok = now
        self._failing = False
        return self._report

    async def _parse(self, payload: Any, now: datetime) -> tuple[WeatherWarning, ...]:
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(
                None, parse_cap_feed, payload, self._lat, self._lon, now
            )
        except ValueError as err:
            raise _FetchError(f"unexpected feed shape: {err}") from err

    async def _load_json(self, body: bytes) -> Any:
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(None, json.loads, body)
        except ValueError as err:
            raise _FetchError(f"invalid JSON: {err}") from err

    async def _fetch_primary(self, now: datetime) -> SourceReport:
        headers: dict[str, str] = {}
        if self._report is not None:
            if self._etag:
                headers["If-None-Match"] = self._etag
            if self._last_modified:
                headers["If-Modified-Since"] = self._last_modified
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S)
        async with self._session.get(
            FEED_URL, headers=headers, timeout=timeout
        ) as resp:
            if resp.status == 304 and self._report is not None:
                self._last_ok = now
                self._failing = False
                self._report = SourceReport(
                    SOURCE_ID,
                    SourceStatus.OK,
                    now,
                    MAX_AGE,
                    warnings=self._report.warnings,
                )
                return self._cached(now)
            if resp.status != 200:
                raise _FetchError(f"feed returned HTTP {resp.status}")
            body = await resp.read()
            etag = resp.headers.get("ETag")
            last_modified = resp.headers.get("Last-Modified")
        warnings = await self._parse(await self._load_json(body), now)
        self._etag, self._last_modified = etag, last_modified
        return self._ok(now, warnings)

    async def _get(self, url: str, headers: dict[str, str]) -> bytes:
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S)
        async with self._session.get(url, headers=headers, timeout=timeout) as resp:
            if resp.status != 200:
                raise _FetchError(f"KNMI Open Data returned HTTP {resp.status}")
            return await resp.read()

    async def _fetch_fallback(self, now: datetime) -> SourceReport:
        auth = {"Authorization": self._key or ""}
        listing = await self._load_json(
            await self._get(
                f"{KNMI_API_BASE}/files?orderBy=lastModified&sorting=desc&maxKeys=1",
                auth,
            )
        )
        files = listing.get("files") if isinstance(listing, dict) else None
        name = (
            files[0].get("filename")
            if isinstance(files, list) and files and isinstance(files[0], dict)
            else None
        )
        if not isinstance(name, str) or not name:
            raise _FetchError("KNMI file listing has an unexpected shape")
        link = await self._load_json(
            await self._get(f"{KNMI_API_BASE}/files/{name}/url", auth)
        )
        url = link.get("temporaryDownloadUrl") if isinstance(link, dict) else None
        if not isinstance(url, str) or not url.startswith("https://"):
            raise _FetchError("KNMI download link has an unexpected shape")
        payload = await self._load_json(await self._get(url, {}))
        warnings = await self._parse(payload, now)
        return self._ok(now, warnings)
