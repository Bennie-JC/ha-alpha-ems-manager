"""Input bundle: hourly rows for one simulation, as CSV.

Format (UTF-8 CSV, header required, one row per hour, UTC):

==================== =========================================================
column               meaning
==================== =========================================================
timestamp            ISO 8601 UTC start of the hour, e.g. ``2026-01-01T00:00:00Z``
actual_load_kwh      measured load in the hour, >= 0
actual_pv_kwh        measured PV yield in the hour, >= 0
import_price_eur_kwh price paid per imported kWh (may be negative)
export_price_eur_kwh price received per exported kWh (may be negative)
forecast_load_kwh    forecast load for the hour, >= 0
forecast_pv_kwh      forecast PV for the hour, >= 0
==================== =========================================================

Timestamps must be strictly increasing, exactly one hour apart (no gaps, no
duplicates). Every value must be finite. The sha256 of the file bytes is the
input fingerprint in the output record.
"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

from .privacy import sha256_file

COLUMNS = (
    "timestamp",
    "actual_load_kwh",
    "actual_pv_kwh",
    "import_price_eur_kwh",
    "export_price_eur_kwh",
    "forecast_load_kwh",
    "forecast_pv_kwh",
)
_NON_NEGATIVE = frozenset(
    {"actual_load_kwh", "actual_pv_kwh", "forecast_load_kwh", "forecast_pv_kwh"}
)
STEP = timedelta(hours=1)


class BundleError(ValueError):
    """The input bundle is malformed."""


@dataclass(frozen=True)
class Row:
    timestamp: datetime
    actual_load_kwh: float
    actual_pv_kwh: float
    import_price_eur_kwh: float
    export_price_eur_kwh: float
    forecast_load_kwh: float
    forecast_pv_kwh: float


@dataclass(frozen=True)
class Bundle:
    rows: tuple[Row, ...]
    sha256: str


def _timestamp(text: str, line: int) -> datetime:
    try:
        parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        raise BundleError(f"line {line}: unreadable timestamp") from None
    if parsed.tzinfo is None:
        raise BundleError(f"line {line}: timestamp has no timezone")
    return parsed.astimezone(UTC)


def _number(text: str | None, column: str, line: int) -> float:
    try:
        value = float(text)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise BundleError(f"line {line}: {column} is not a number") from None
    if not math.isfinite(value):
        raise BundleError(f"line {line}: {column} is not finite")
    if column in _NON_NEGATIVE and value < 0:
        raise BundleError(f"line {line}: {column} is negative")
    return value


def load_bundle(path: Path) -> Bundle:
    """Load and validate a bundle; raise ``BundleError`` with the line number."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise BundleError("cannot read the bundle file") from None
    reader = csv.DictReader(text.splitlines())
    if tuple(reader.fieldnames or ()) != COLUMNS:
        raise BundleError(f"header must be exactly: {','.join(COLUMNS)}")
    rows: list[Row] = []
    for line, raw in enumerate(reader, start=2):
        if None in raw or None in raw.values():
            raise BundleError(f"line {line}: wrong number of columns")
        stamp = _timestamp(raw["timestamp"], line)
        if rows:
            prev = rows[-1].timestamp
            if stamp == prev:
                raise BundleError(f"line {line}: duplicate timestamp")
            if stamp < prev:
                raise BundleError(f"line {line}: timestamps are not increasing")
            if stamp - prev != STEP:
                raise BundleError(f"line {line}: gap in timestamps (not hourly)")
        values = {c: _number(raw[c], c, line) for c in COLUMNS[1:]}
        rows.append(Row(timestamp=stamp, **values))
    if not rows:
        raise BundleError("the bundle has no rows")
    return Bundle(rows=tuple(rows), sha256=sha256_file(path))


def bundle_record(bundle: Bundle) -> dict:
    """Output-safe description of a bundle (allow-listed keys only)."""
    return {
        "bundle_sha256": bundle.sha256,
        "rows": len(bundle.rows),
        "start": bundle.rows[0].timestamp.isoformat(),
        "end": bundle.rows[-1].timestamp.isoformat(),
    }


QUARTERS_PER_DAY = 96
_QUARTER_COUNTS = (92, 96, 100)


@dataclass(frozen=True)
class ShadowDay:
    """One closed day for the load-forecast shadow replay (kWh, independent of
    the hourly columns)."""

    day: date
    lp_load_kwh: float
    addback_kwh: float
    actual_base_kwh: float
    base_quarters: tuple[tuple[float, float], ...] | None = None
    legacy_total_quarters: tuple[float, ...] | None = None

    def alignment_row(self) -> dict:
        """The mapping ``shadow_day_row`` takes as ``alignment_row``."""
        row: dict = {
            "day": self.day.isoformat(),
            "lp_load_kwh": self.lp_load_kwh,
            "addback_kwh": self.addback_kwh,
            "actual_base_kwh": self.actual_base_kwh,
        }
        if self.base_quarters is not None:
            row["base_quarters"] = [list(p) for p in self.base_quarters]
        return row


@dataclass(frozen=True)
class ShadowDays:
    days: tuple[ShadowDay, ...]
    sha256: str


def _finite(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BundleError(f"{what} is not a number")
    out = float(value)
    if not math.isfinite(out):
        raise BundleError(f"{what} is not finite")
    if out < 0:
        raise BundleError(f"{what} is negative")
    return out


def _pair(p: object, what: str) -> tuple[float, float]:
    if not isinstance(p, list) or len(p) != 2:
        raise BundleError(f"{what} entries must be [lp_base, actual_base]")
    return (_finite(p[0], what), _finite(p[1], what))


def _shadow_day(raw: object, index: int) -> ShadowDay:
    where = f"shadow_days[{index}]"
    if not isinstance(raw, dict):
        raise BundleError(f"{where} is not an object")
    try:
        day = date.fromisoformat(str(raw.get("day")))
    except ValueError:
        raise BundleError(f"{where}: unreadable day") from None
    kwh = {
        k: _finite(raw.get(k), f"{where}.{k}")
        for k in ("lp_load_kwh", "addback_kwh", "actual_base_kwh")
    }
    pairs = raw.get("base_quarters")
    quarters = None
    if pairs is not None:
        if not isinstance(pairs, list) or len(pairs) not in _QUARTER_COUNTS:
            raise BundleError(f"{where}.base_quarters must have 92, 96 or 100 pairs")
        quarters = tuple(_pair(p, f"{where}.base_quarters") for p in pairs)
    legacy = raw.get("legacy_total_quarters")
    legacy_t = None
    if legacy is not None:
        if not isinstance(legacy, list) or len(legacy) != QUARTERS_PER_DAY:
            raise BundleError(f"{where}.legacy_total_quarters must have 96 values")
        legacy_t = tuple(_finite(v, f"{where}.legacy_total_quarters") for v in legacy)
    return ShadowDay(day, **kwh, base_quarters=quarters, legacy_total_quarters=legacy_t)


def load_shadow_days(path: Path) -> ShadowDays:
    """Load the optional ``shadow_days`` section (JSON ``{"shadow_days": [...]}``).

    One entry per closed day, strictly increasing by date. Raises ``BundleError``.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        raise BundleError("cannot read the shadow_days file") from None
    entries = data.get("shadow_days") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        raise BundleError("shadow_days must be a non-empty list")
    days = tuple(_shadow_day(e, i) for i, e in enumerate(entries))
    for prev, cur in pairwise(days):
        if cur.day <= prev.day:
            raise BundleError("shadow_days are not strictly increasing by day")
    return ShadowDays(days=days, sha256=sha256_file(path))
