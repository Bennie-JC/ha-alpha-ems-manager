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
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
