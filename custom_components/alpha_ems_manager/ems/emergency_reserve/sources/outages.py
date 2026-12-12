"""Grid outage source: Liander's open ArcGIS feed, queried per PC4.

Only the four-digit postcode (PC4) leaves the house, never a house number.
Other grid operators have no open machine-readable feed and report an
explicit ``unavailable`` status (use the calendar source instead).
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from ..types import Interruption, SourceReport, SourceStatus

_LOGGER = logging.getLogger(__name__)

SOURCE_ID = "grid_outages"
LIANDER_URL = (
    "https://services1.arcgis.com/v6W5HAVrpgSg3vts/ArcGIS/rest/services/"
    "IStoringen_Productie_V7/FeatureServer/0/query"
)
POLL_INTERVAL = timedelta(minutes=10)
MAX_AGE = timedelta(minutes=30)
TIMEOUT_S = 20
UNSUPPORTED_DETAIL = (
    "no open machine-readable source for this grid operator; use the calendar source"
)

_PC4_RE = re.compile(r"\d{4}")
_SPLIT_RE = re.compile(r"[;,\s]+")
_START_DIGITS_RE = re.compile(r"^\d{4}(?!\d)")


def _epoch_ms(value: Any) -> datetime | None:
    """Convert ArcGIS epoch milliseconds to a UTC datetime."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return datetime.fromtimestamp(float(value) / 1000.0, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _postcodes(raw: Any) -> set[str]:
    """Return the PC4 set of a postcode list string."""
    if not isinstance(raw, str):
        return set()
    return {
        token[:4] for token in _SPLIT_RE.split(raw) if _START_DIGITS_RE.match(token)
    }


def _is_planned(raw: Any) -> bool:
    """True only when the outage type clearly denotes planned work."""
    if not isinstance(raw, str):
        return False
    text = raw.strip().lower()
    if "ongepland" in text or "unplanned" in text:
        return False
    return "gepland" in text or "planned" in text


def parse_outages(payload: Any, pc4: str, now: datetime) -> tuple[Interruption, ...]:
    """Parse an ArcGIS query payload into the interruptions at ``pc4``."""
    if not isinstance(payload, dict):
        raise ValueError("payload is not an object")
    features = payload.get("features")
    if not isinstance(features, list):
        raise ValueError("payload has no feature list")
    result: list[Interruption] = []
    for feature in features:
        attrs = feature.get("attributes") if isinstance(feature, dict) else None
        if not isinstance(attrs, dict):
            continue
        if pc4 not in _postcodes(attrs.get("STORING_GETROFFEN_POSTCODES")):
            continue
        start = _epoch_ms(attrs.get("STORING_DATUM_GEMELD"))
        if start is None:
            continue
        end = _epoch_ms(attrs.get("STORING_DATUM_EIND"))
        if end is not None and end <= now:
            continue
        duration: timedelta | None = None
        if end is None:
            estimate = _epoch_ms(attrs.get("STORING_DATUM_SCHATTING"))
            if estimate is not None and estimate > start:
                duration = estimate - start
        ref = attrs.get("OBJECTID")
        result.append(
            Interruption(
                start=start,
                end=end,
                expected_duration=duration,
                planned=_is_planned(attrs.get("STORING_TYPE")),
                source_id=SOURCE_ID,
                reference=None if ref is None else str(ref),
            )
        )
    return tuple(result)


class GridOutageSource:
    """Outage source for the configured grid operator and PC4."""

    source_id = SOURCE_ID

    def __init__(self, session: Any, dso: str | None, postcode: str | None) -> None:
        """Store the shared HTTP session and the configuration."""
        self._session = session
        self._dso = (dso or "none").strip().lower()
        self._postcode = (postcode or "").strip()
        self._cached: SourceReport | None = None

    def _report(
        self, status: SourceStatus, now: datetime | None, detail: str | None
    ) -> SourceReport:
        return SourceReport(
            source_id=SOURCE_ID,
            status=status,
            fetched_at=now,
            max_age=MAX_AGE,
            detail=detail,
        )

    async def async_fetch(self, now: datetime) -> SourceReport:
        """Fetch the outages; never raises."""
        if self._dso == "none" or not self._postcode:
            return self._report(SourceStatus.NOT_CONFIGURED, None, None)
        if self._dso != "liander":
            return self._report(SourceStatus.UNAVAILABLE, None, UNSUPPORTED_DETAIL)
        if not _PC4_RE.fullmatch(self._postcode):
            return self._report(SourceStatus.NOT_CONFIGURED, None, "invalid postcode")
        cached = self._cached
        if (
            cached is not None
            and cached.fetched_at is not None
            and timedelta(0) <= now - cached.fetched_at < POLL_INTERVAL
        ):
            return cached
        try:
            async with asyncio.timeout(TIMEOUT_S):
                async with self._session.get(
                    LIANDER_URL,
                    params={
                        "f": "json",
                        "outFields": "*",
                        "where": (
                            f"STORING_GETROFFEN_POSTCODES LIKE '%{self._postcode}%'"
                        ),
                    },
                ) as response:
                    if response.status != 200:
                        return self._report(
                            SourceStatus.ERROR, None, f"http {response.status}"
                        )
                    payload = await response.json(content_type=None)
            if isinstance(payload, dict) and "error" in payload:
                return self._report(SourceStatus.ERROR, None, "feed returned an error")
            interruptions = parse_outages(payload, self._postcode, now)
        except TimeoutError:
            return self._report(SourceStatus.UNAVAILABLE, None, "request timed out")
        except Exception as err:
            _LOGGER.debug("Outage fetch failed: %s", type(err).__name__)
            return self._report(
                SourceStatus.ERROR, None, f"fetch failed: {type(err).__name__}"
            )
        report = SourceReport(
            source_id=SOURCE_ID,
            status=SourceStatus.OK,
            fetched_at=now,
            max_age=MAX_AGE,
            interruptions=interruptions,
        )
        self._cached = report
        return report
