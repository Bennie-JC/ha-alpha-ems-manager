"""Invented beta.59 ``.storage`` generator, written as raw Home Assistant envelopes.

Standard library only: no ``homeassistant`` and no ``pytest`` import, so it can run
anywhere (``tests/test_beta59_seed.py`` pins that). It writes plain dicts and
bytes; loading them through the real store classes is the test module's job.

Everything here is invented: a fixed RNG seed, round numbers and ``sensor.test_*``
entity ids. It holds no household data, not even derived values.

A set is the documents a beta.59 installation keeps for one config entry:
``.learning`` (2 / 9), ``.ems`` (learned state v3), ``.ledger`` (v1),
``.forecast_index`` plus one ``.forecast.<YYYY-MM>`` partition per month (1 / 8)
and ``.ev_write``. Each file is a ``{version, minor_version, key, data}`` envelope.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

DOMAIN = "alpha_ems_manager"
ENTRY_ID = "01TESTBETA59ENTRY"
SEED = 59
TIMEZONE = "Europe/Amsterdam"

#: The newest local day in the set; 400 days end here.
LAST_DAY = date(2026, 12, 10)
DAY_COUNT = 400
DST_SPRING = date(2026, 3, 29)  # 92 quarters
DST_AUTUMN = date(2026, 10, 25)  # 100 quarters
FORECAST_DAYS = 60
DECISION_COUNT = 192
LEDGER_WEEKS = 30

LEARNING_VERSION = (2, 9)
EMS_VERSION = (1, 1)
LEDGER_VERSION = (1, 1)
FORECAST_VERSION = (1, 8)
EV_WRITE_VERSION = (1, 1)
LEARNED_STATE_VERSION = 3
NEWER_LEARNING_MAJOR = 3

VARIANTS = (
    "healthy",
    "corrupt_learning",
    "corrupt_forecast_partition",
    "empty",
    "partial_migration",
    "newer_than_known",
)

#: Invented entity ids, the only ones a document may mention.
ENTITY_IDS = (
    "sensor.test_house_load",
    "sensor.test_pv_power",
    "sensor.test_ev_power",
    "sensor.test_battery_soc",
)
ENTITY_ID_PATTERN = re.compile(r"^sensor\.test_[a-z0-9_]+$")
_ENTITY_DOMAINS = frozenset(
    {"sensor", "switch", "number", "select", "binary_sensor", "climate", "weather"}
)
_ENTITY_SHAPE = re.compile(r"^([a-z_]+)\.[a-z0-9_]+$")

KEY_LEARNING = f"{DOMAIN}.{ENTRY_ID}.learning"
KEY_EMS = f"{DOMAIN}.{ENTRY_ID}.ems"
KEY_LEDGER = f"{DOMAIN}.{ENTRY_ID}.ledger"
KEY_EV_WRITE = f"{DOMAIN}.{ENTRY_ID}.ev_write"
KEY_FORECAST_INDEX = f"{DOMAIN}.{ENTRY_ID}.forecast_index"
KEY_MIGRATION = f"{DOMAIN}.{ENTRY_ID}.migration"


def forecast_key(month: str) -> str:
    """Return the storage key of one monthly forecast partition."""
    return f"{DOMAIN}.{ENTRY_ID}.forecast.{month}"


def s1_key(month: str) -> str:
    """Return the key of one S1 migration partition (an invented layout)."""
    return f"{DOMAIN}.{ENTRY_ID}.learning.{month}"


def _envelope(key: str, version: tuple[int, int], data: Any) -> dict[str, Any]:
    return {
        "version": version[0],
        "minor_version": version[1],
        "key": key,
        "data": data,
    }


def _encode(document: dict[str, Any]) -> bytes:
    """Serialise deterministically (sorted keys, fixed separators)."""
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode()


def days_in_set() -> list[date]:
    """The 400 local days, oldest first."""
    first = LAST_DAY - timedelta(days=DAY_COUNT - 1)
    return [first + timedelta(days=offset) for offset in range(DAY_COUNT)]


def quarters_of(day: date) -> int:
    """The number of quarter-hours the local day ``day`` has."""
    if day == DST_SPRING:
        return 92
    if day == DST_AUTUMN:
        return 100
    return 96


def _series(
    rng: random.Random, count: int, low: float, high: float, gaps: set[int]
) -> list[float | None]:
    return [
        None if index in gaps else round(rng.uniform(low, high), 3)
        for index in range(count)
    ]


def _learning_day(
    rng: random.Random, position: int, day: date, sealed_cut: date
) -> dict[str, Any]:
    count = quarters_of(day)
    gaps = {rng.randrange(count) for _ in range(3)} if position % 7 == 0 else set()
    record: dict[str, Any] = {
        "tz": TIMEZONE,
        "n": count,
        "m": _series(rng, count, 0.05, 0.6, gaps),
        "s": _series(rng, count, 20.0, 95.0, set()),
        "p": _series(rng, count, 0.0, 0.4, set()),
        "gi": _series(rng, count, 0.0, 0.3, set()),
        "gx": _series(rng, count, 0.0, 0.2, set()),
    }
    if 300 <= position < 330:  # an EV period
        flags = [1 if 60 <= index < 80 else 0 for index in range(count)]
        record["x"] = flags
        record["e"] = [
            round(rng.uniform(0.5, 1.5), 3) if flag else 0.0 for flag in flags
        ]
    if position % 3 == 0:  # sub-meter roles
        record["ra"] = _series(rng, count, 0.0, 0.1, set())
        record["rb"] = _series(rng, count, 0.0, 0.15, {5})
    if position % 5 == 0:
        record["rd"] = _series(rng, count, 0.0, 0.2, set())
    at = f"{(day + timedelta(days=1)).isoformat()}T00:05:00+00:00"
    # The oldest day is covered by the ``sealed`` cursor, so its record no longer
    # carries ``bf``: its figure was folded forward when the evidence went.
    if day > sealed_cut and position % 4 != 0:
        record["ov"] = {
            "at": f"{day.isoformat()}T05:00:00+00:00",
            "e": round(rng.uniform(2.0, 9.0), 3),
            "v": round(rng.uniform(0.5, 3.0), 4),
            "f": 0.05,
            "b": 0.15,
        }
    if day > sealed_cut and position % 3 != 1 and day < LAST_DAY - timedelta(days=1):
        record["bf"] = {"at": at, "v": round(rng.uniform(-0.2, 2.5), 4), "bv": "b42"}
    return record


def _learning_data(rng: random.Random) -> dict[str, Any]:
    days = days_in_set()
    sealed_cut = days[0]
    decisions = [
        {
            "at": (
                datetime(2026, 12, 8, tzinfo=UTC) + timedelta(minutes=15 * n)
            ).isoformat(),
            "step": n,
            "action": "hold" if n % 3 else "charge",
            "soc": round(rng.uniform(20.0, 95.0), 1),
        }
        for n in range(DECISION_COUNT)
    ]
    return {
        "days": {
            day.isoformat(): _learning_day(rng, position, day, sealed_cut)
            for position, day in enumerate(days)
        },
        "balance": {"ok": 380, "total": 400},
        "last_finalized": days[-2].isoformat(),
        "sealed": {"through": sealed_cut.isoformat(), "eur": 41.25, "days": 31},
        "decisions": decisions,
    }


def _ems_data(rng: random.Random) -> dict[str, Any]:
    status = {"status": "learned", "heating": 3.4, "cooling": 3.1}
    return {
        "version": LEARNED_STATE_VERSION,
        "load": {"profile": [round(rng.uniform(0.1, 0.5), 3) for _ in range(24)]},
        "pv": {"scale": 0.92},
        "thermal": {"cop": status},
        "price": {},
        "battery": {"efficiency": 0.9},
        "weather": {},
    }


def _ledger_data(rng: random.Random) -> dict[str, Any]:
    last = datetime(2026, 12, 10, 22, 45, tzinfo=UTC)
    weeks: dict[str, list[list[float]]] = {}
    for source in ("dp", "lp", "baseline"):
        rows: list[list[float]] = []
        monday = LAST_DAY - timedelta(days=LAST_DAY.weekday() + 7 * (LEDGER_WEEKS - 1))
        for _ in range(LEDGER_WEEKS):
            year, week, _day = monday.isocalendar()
            rows.append(
                [
                    year,
                    week,
                    round(rng.uniform(-5.0, 15.0), 4),
                    round(rng.uniform(20.0, 60.0), 3),
                    round(rng.uniform(5.0, 30.0), 3),
                    round(rng.uniform(10.0, 40.0), 3),
                    round(rng.uniform(8.0, 36.0), 3),
                    672,
                ]
            )
            monday += timedelta(days=7)
        weeks[source] = rows
    return {
        "version": 1,
        "last_slot_start": {s: last.isoformat() for s in weeks},
        "weeks": weeks,
    }


def _fingerprint(*parts: Any) -> str:
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


def _forecast_documents(rng: random.Random) -> dict[str, dict[str, Any]]:
    """Return the index data and the monthly partition data (key = month)."""
    targets = days_in_set()[-FORECAST_DAYS:]
    index_days: dict[str, Any] = {}
    months: dict[str, dict[str, Any]] = {}
    for day in targets:
        count = quarters_of(day)
        snapshots, fingerprints = [], []
        for horizon in (1, 0):
            predicted = [round(rng.uniform(0.05, 0.6), 3) for _ in range(count)]
            fingerprint = _fingerprint(day.isoformat(), horizon, predicted)
            fingerprints.append(fingerprint)
            snapshots.append(
                {
                    "iat": datetime.combine(
                        day - timedelta(days=horizon), datetime.min.time(), UTC
                    ).isoformat(),
                    "tz": TIMEZONE,
                    "n": count,
                    "h": horizon,
                    "av": True,
                    "ur": None,
                    "fp": fingerprint,
                    "mv": 1,
                    "mp": "p1",
                    "bd": "none",
                    "ctx": {"source": ENTITY_IDS[0]},
                    "p": predicted,
                    "f": "0" * count,
                }
            )
        outcome = {
            "fin": datetime.combine(
                day + timedelta(days=1), datetime.min.time(), UTC
            ).isoformat(),
            "tz": TIMEZONE,
            "n": count,
            "a": [round(rng.uniform(0.05, 0.6), 3) for _ in range(count)],
            "s": "0" * count,
            "ev": 0.0,
            "fl": [],
        }
        month = f"{day.year:04d}-{day.month:02d}"
        months.setdefault(month, {"days": {}})["days"][day.isoformat()] = {
            "s": snapshots,
            "o": outcome,
        }
        index_days[day.isoformat()] = {
            "n": count,
            "fp": fingerprints,
            "fin": outcome["fin"],
            "sum": {"mae": round(rng.uniform(0.01, 0.05), 4), "days": 1},
        }
    return {"index": {"months": sorted(months), "days": index_days}, "months": months}


def build_set(variant: str = "healthy", seed: int = SEED) -> dict[str, bytes]:
    """Return the files of one variant as ``{storage key: file bytes}``."""
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}")
    if variant == "empty":
        return {}
    rng = random.Random(seed)
    learning = _learning_data(rng)
    forecast = _forecast_documents(rng)
    files = {
        KEY_LEARNING: _encode(_envelope(KEY_LEARNING, LEARNING_VERSION, learning)),
        KEY_EMS: _encode(_envelope(KEY_EMS, EMS_VERSION, _ems_data(rng))),
        KEY_LEDGER: _encode(_envelope(KEY_LEDGER, LEDGER_VERSION, _ledger_data(rng))),
        KEY_FORECAST_INDEX: _encode(
            _envelope(KEY_FORECAST_INDEX, FORECAST_VERSION, forecast["index"])
        ),
        KEY_EV_WRITE: _encode(
            _envelope(
                KEY_EV_WRITE,
                EV_WRITE_VERSION,
                {
                    "last_written": [10.0, 10.0, 10.0],
                    "written_at": "2026-12-10T21:00:00+00:00",
                },
            )
        ),
    }
    for month, data in forecast["months"].items():
        key = forecast_key(month)
        files[key] = _encode(_envelope(key, FORECAST_VERSION, data))

    if variant == "corrupt_learning":
        files[KEY_LEARNING] = files[KEY_LEARNING][: len(files[KEY_LEARNING]) // 2]
    elif variant == "corrupt_forecast_partition":
        key = forecast_key(sorted(forecast["months"])[1])
        files[key] = files[key][: len(files[key]) // 2]
    elif variant == "newer_than_known":
        document = _envelope(
            KEY_LEARNING, (NEWER_LEARNING_MAJOR, LEARNING_VERSION[1]), learning
        )
        files[KEY_LEARNING] = _encode(document)
    elif variant == "partial_migration":
        by_month: dict[str, dict[str, Any]] = {}
        for day, record in learning["days"].items():
            by_month.setdefault(day[:7], {})[day] = record
        first_months = sorted(by_month)[:3]
        for month in first_months:
            files[s1_key(month)] = _encode(
                _envelope(s1_key(month), (1, 0), {"days": by_month[month]})
            )
        marker = {
            "steps": {
                "S1": {"done": True, "months": first_months},
                "S2": {"done": False},
                "S5": {"done": False},
            }
        }
        files[KEY_MIGRATION] = _encode(_envelope(KEY_MIGRATION, (1, 0), marker))
    return files


def write_set(
    storage_dir: Path, variant: str = "healthy", seed: int = SEED
) -> list[Path]:
    """Write one variant into ``storage_dir`` (a ``.storage`` directory)."""
    storage_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for key, content in build_set(variant, seed).items():
        path = storage_dir / key
        path.write_bytes(content)
        paths.append(path)
    return paths


def iter_strings(value: Any) -> Iterator[str]:
    """Yield every string (keys and values) in a nested structure."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from iter_strings(key)
            yield from iter_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from iter_strings(item)


def entity_ids_in(files: dict[str, bytes]) -> set[str]:
    """Return every entity-id-shaped string in the readable files of a set."""
    found: set[str] = set()
    for content in files.values():
        try:
            document = json.loads(content)
        except ValueError:
            continue
        for text in iter_strings(document):
            match = _ENTITY_SHAPE.match(text)
            if match and match.group(1) in _ENTITY_DOMAINS:
                found.add(text)
    return found


def assert_invented_entity_ids(files: dict[str, bytes]) -> None:
    """Raise ``ValueError`` on any entity id that is not ``sensor.test_*``."""
    bad = sorted(
        entity for entity in entity_ids_in(files) if not ENTITY_ID_PATTERN.match(entity)
    )
    if bad:
        raise ValueError(f"entity ids outside sensor.test_*: {bad}")


def local_day_quarters(day: date) -> int:
    """Count the real quarter-hours of ``day`` in :data:`TIMEZONE` (a cross-check)."""
    zone = ZoneInfo(TIMEZONE)
    start = datetime.combine(day, datetime.min.time(), zone)
    end = datetime.combine(day + timedelta(days=1), datetime.min.time(), zone)
    return round((end.astimezone(UTC) - start.astimezone(UTC)).total_seconds() / 900)
