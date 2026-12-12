"""Pure parser for ENTSO-E Transparency day-ahead price documents (A44, NL).

Converts a ``Publication_MarketDocument`` (EUR/MWh) into a ``PriceDay`` in
EUR/kWh, keyed by UTC quarter start. Each ``Period`` carries its own
``resolution`` (PT15M or PT60M); hourly points are expanded to four equal
quarters. Positions are 1-based per Period.

Curve rule (A03 curve type): a position omitted inside a Period repeats the
price of the previous position. An omitted position 1 has nothing to repeat,
so the quarters it would cover stay missing and the result is incomplete.

The payload is remote input: documents containing a DTD or entity
declaration are rejected before parsing. Tags are matched by local name
because the schema namespace version changes between document versions.
Acknowledgement documents (no data) give an error result with their reason
text. Bad documents give an incomplete result, never an exception. Nothing
here fetches or imports Home Assistant.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime, timedelta
from xml.etree import ElementTree as ET

from .quarters import QUARTER_SECONDS, market_day_of
from .types import PriceDay, build_price_day, error_price_day

SOURCE = "entsoe"
_QUARTER = timedelta(seconds=QUARTER_SECONDS)
_RESOLUTION_SECONDS = {"PT15M": 900, "PT60M": 3600}
_FORBIDDEN = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _children(elem: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in elem if _local(c.tag) == name]


def _child_text(elem: ET.Element, name: str) -> str | None:
    found = _children(elem, name)
    if not found or found[0].text is None:
        return None
    return found[0].text.strip()


def _parse_instant(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _parse_period(
    period: ET.Element, day: date, points: dict[datetime, float]
) -> list[str]:
    """Add the quarters of one Period that fall on ``day``; return problems."""
    problems: list[str] = []
    interval = _children(period, "timeInterval")
    start = end = None
    if interval:
        start = _parse_instant(_child_text(interval[0], "start"))
        end = _parse_instant(_child_text(interval[0], "end"))
    step = _RESOLUTION_SECONDS.get(_child_text(period, "resolution") or "")
    if start is None or end is None or step is None or end <= start:
        return ["rejected a period with an invalid interval or resolution"]
    count, rest = divmod((end - start).total_seconds(), step)
    if rest:
        return ["rejected a period whose interval is not a multiple of its step"]
    count = int(count)

    raw: dict[int, float] = {}
    bad = 0
    for point in _children(period, "Point"):
        try:
            position = int(_child_text(point, "position") or "")
            amount = float(_child_text(point, "price.amount") or "")
        except ValueError:
            bad += 1
            continue
        if not math.isfinite(amount) or not 1 <= position <= count or position in raw:
            bad += 1
            continue
        raw[position] = amount
    if bad:
        problems.append(f"rejected {bad} points with an invalid position or price")
    if 1 not in raw:
        problems.append("period has no price at position 1")

    per_step = step // QUARTER_SECONDS
    previous: float | None = None
    for position in range(1, count + 1):
        previous = raw.get(position, previous)
        if previous is None:
            continue
        base = start + timedelta(seconds=step * (position - 1))
        for i in range(per_step):
            quarter = base + _QUARTER * i
            if market_day_of(quarter) != day:
                continue
            value = previous / 1000.0
            if points.get(quarter, value) != value:
                problems.append("conflicting prices for one quarter start")
            points.setdefault(quarter, value)
    return problems


def parse_entsoe(document: str | bytes, day: date) -> PriceDay:
    """Parse an ENTSO-E A44 XML document into the ``PriceDay`` of ``day``."""
    data = document.encode("utf-8") if isinstance(document, str) else document
    if not isinstance(data, bytes):
        return error_price_day(day, SOURCE, "invalid document: not text")
    if _FORBIDDEN.search(data):
        return error_price_day(day, SOURCE, "document contains a DTD or entity")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as err:
        return error_price_day(day, SOURCE, f"invalid document: {err}")

    root_name = _local(root.tag)
    if root_name == "Acknowledgement_MarketDocument":
        text = next(
            (
                (t.text or "").strip()
                for r in root.iter()
                if _local(r.tag) == "Reason"
                for t in r
                if _local(t.tag) == "text"
            ),
            "",
        )
        return error_price_day(
            day, SOURCE, f"acknowledgement document: {text or 'no data'}"
        )
    if root_name != "Publication_MarketDocument":
        return error_price_day(day, SOURCE, f"unexpected document {root_name!r}")

    points: dict[datetime, float] = {}
    problems: list[str] = []
    for series in _children(root, "TimeSeries"):
        for period in _children(series, "Period"):
            problems.extend(_parse_period(period, day, points))
    return build_price_day(day, SOURCE, points, list(dict.fromkeys(problems)))
