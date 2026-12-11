"""The invented beta.59 storage set loads through the real stores.

The generator (``tests/fixtures/beta59/seed.py``) is stdlib only. Loading happens
here: the real ``LearningStore``, ``EmsLearnedStore``, ``LedgerStore`` and
``ForecastHistoryStore`` read the generated files from a real ``.storage``
directory, so the Home Assistant Store (including its corrupt-file and migration
handling) is what judges them.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import storage

from custom_components.alpha_ems_manager.ems_ledger_store import LedgerStore
from custom_components.alpha_ems_manager.ems_store import EmsLearnedStore, EvWriteStore
from custom_components.alpha_ems_manager.history_store import ForecastHistoryStore
from custom_components.alpha_ems_manager.storage import LearningStore
from tests.fixtures.beta59 import seed


async def _read_from_disk(store: storage.Store) -> object:
    """The real Store read path (disk, corrupt-file handling, migration).

    The harness replaces ``Store._async_load`` by an in-memory one; this goes
    straight to the method that does the real work underneath it.
    """
    return await store._async_load_data()


#: variant -> (days in .learning, total quarters)
EXPECTED_COUNTS = {
    "healthy": (400, 38400),
    "corrupt_learning": (0, 0),
    "corrupt_forecast_partition": (400, 38400),
    "empty": (0, 0),
    "partial_migration": (400, 38400),
    "newer_than_known": (0, 0),
}


@pytest.fixture
def storage_dir(
    hass: HomeAssistant, hass_storage: dict, tmp_path: Path
) -> Iterator[Path]:
    """A real ``.storage`` directory that the real Store reads from.

    The loader is swapped by hand rather than by ``monkeypatch``: when the harness
    removes its own patch first, a ``monkeypatch`` undo would put the harness's
    mock back for every later test.
    """
    previous = storage.Store.__dict__["_async_load"]
    hass.config.config_dir = str(tmp_path)
    storage.Store._async_load = _read_from_disk
    try:
        yield tmp_path / ".storage"
    finally:
        if storage.Store.__dict__["_async_load"] is _read_from_disk:
            storage.Store._async_load = previous


async def _load_learning(hass: HomeAssistant) -> LearningStore:
    store = LearningStore(hass, seed.ENTRY_ID)
    await store.async_load(seed.TIMEZONE)
    return store


async def test_healthy_loads_through_every_store(
    hass: HomeAssistant, storage_dir: Path, hass_storage: dict
) -> None:
    seed.write_set(storage_dir, "healthy")

    learning = await _load_learning(hass)
    assert not learning.corrupt
    assert len(learning.days) == 400
    assert len(learning.decisions) == 192
    assert learning.sealed_through == seed.days_in_set()[0]
    assert learning.sealed_day_count == 31
    oldest = learning.days[seed.days_in_set()[0]]
    assert oldest.final_benefit is None
    assert any(r.final_benefit is not None for r in learning.days.values())
    assert any(r.final_benefit is None for r in learning.days.values())
    assert any(r.open_value is not None for r in learning.days.values())
    assert any(any(r.ev_expected) for r in learning.days.values())
    assert any(r.role_kwh for r in learning.days.values())
    assert any(None in r.measured for r in learning.days.values())

    ems_store = EmsLearnedStore(hass, seed.ENTRY_ID)
    state = await ems_store.async_load()
    assert not ems_store.read_only
    assert state.version == 3
    assert state.thermal["cop"]["status"] == "learned"

    ledger = LedgerStore(hass, seed.ENTRY_ID)
    await ledger.async_load()
    assert sorted(ledger.weeks) == ["baseline", "dp", "lp"]
    assert all(len(weeks) == seed.LEDGER_WEEKS for weeks in ledger.weeks.values())

    forecast = ForecastHistoryStore(hass, seed.ENTRY_ID)
    await forecast.async_load()
    assert not forecast.corrupt
    assert len(forecast.days) == seed.FORECAST_DAYS
    assert forecast.months == {"2026-10", "2026-11", "2026-12"}
    for month in sorted(forecast.months):
        partition = await forecast.async_partition(month)
        assert not partition.corrupt
        assert partition.snapshots and partition.outcomes

    ev = await EvWriteStore(hass, seed.ENTRY_ID).async_load()
    assert ev["last_written"] == [10.0, 10.0, 10.0]
    assert seed.KEY_LEARNING not in hass_storage  # nothing was written back


_NEWER_NOT_REJECTED = pytest.mark.xfail(
    strict=True,
    reason=(
        "LearningStore accepts a newer major version today: its migration "
        "hook hands the document back unchanged, so the 400 days load and the "
        "file is rewritten as 2.9. The fixture is as specified; this flips to a "
        "pass when the loader gets the rejection (strict, so it must then be "
        "unmarked)."
    ),
)


@pytest.mark.parametrize(
    "variant",
    [
        pytest.param(v, marks=_NEWER_NOT_REJECTED) if v == "newer_than_known" else v
        for v in seed.VARIANTS
    ],
)
async def test_variant_day_and_quarter_counts(
    hass: HomeAssistant, storage_dir: Path, variant: str
) -> None:
    seed.write_set(storage_dir, variant)
    learning = await _load_learning(hass)
    days = len(learning.days)
    quarters = sum(record.interval_count for record in learning.days.values())
    assert (days, quarters) == EXPECTED_COUNTS[variant]
    if variant == "healthy":
        assert quarters == 398 * 96 + 92 + 100


def test_empty_writes_no_files(storage_dir: Path) -> None:
    assert seed.write_set(storage_dir, "empty") == []
    assert not storage_dir.exists() or not any(storage_dir.iterdir())


def _bytes_survive(storage_dir: Path, key: str, original: bytes) -> bool:
    """The original bytes are still on disk, in place or as a ``.corrupt.*`` copy."""
    siblings = [storage_dir / key, *storage_dir.glob(f"{key}.corrupt.*")]
    return any(p.is_file() and p.read_bytes() == original for p in siblings)


async def test_corrupt_learning_and_newer_are_rejected(
    hass: HomeAssistant, storage_dir: Path, hass_storage: dict
) -> None:
    # corrupt_learning: invalid JSON, nothing loads, nothing is written back.
    original = seed.build_set("corrupt_learning")[seed.KEY_LEARNING]
    with pytest.raises(json.JSONDecodeError):
        json.loads(original)
    seed.write_set(storage_dir, "corrupt_learning")
    learning = await _load_learning(hass)
    assert len(learning.days) == 0
    assert seed.KEY_LEARNING not in hass_storage
    assert _bytes_survive(storage_dir, seed.KEY_LEARNING, original)
    # The other stores read the rest of the set as in `healthy`.
    ledger = LedgerStore(hass, seed.ENTRY_ID)
    await ledger.async_load()
    assert ledger.weeks

    # corrupt_forecast_partition: the damaged month loads empty, the rest is fine.
    hass_storage.clear()
    seed.write_set(storage_dir, "corrupt_forecast_partition")
    damaged_key = seed.forecast_key("2026-11")
    damaged = seed.build_set("corrupt_forecast_partition")[damaged_key]
    forecast = ForecastHistoryStore(hass, seed.ENTRY_ID)
    await forecast.async_load()
    november = await forecast.async_partition("2026-11")
    assert not november.snapshots and not november.outcomes
    assert damaged_key not in hass_storage
    assert _bytes_survive(storage_dir, damaged_key, damaged)
    december = await forecast.async_partition("2026-12")
    assert december.snapshots and december.outcomes


@_NEWER_NOT_REJECTED
async def test_newer_than_known_is_rejected(
    hass: HomeAssistant, storage_dir: Path, hass_storage: dict
) -> None:
    """A major version above the current one must not load, nor be rewritten."""
    seed.write_set(storage_dir, "newer_than_known")
    newer = seed.build_set("newer_than_known")[seed.KEY_LEARNING]
    assert json.loads(newer)["version"] > seed.LEARNING_VERSION[0]
    learning = await _load_learning(hass)
    assert len(learning.days) == 0
    assert seed.KEY_LEARNING not in hass_storage
    assert (storage_dir / seed.KEY_LEARNING).read_bytes() == newer


async def test_healthy_dst_days(hass: HomeAssistant, storage_dir: Path) -> None:
    seed.write_set(storage_dir, "healthy")
    learning = await _load_learning(hass)
    assert learning.days[date(2026, 3, 29)].interval_count == 92
    assert learning.days[date(2026, 10, 25)].interval_count == 100
    # The counts are the calendar's, not a number the generator made up.
    assert seed.local_day_quarters(date(2026, 3, 29)) == 92
    assert seed.local_day_quarters(date(2026, 10, 25)) == 100
    assert len(learning.days[date(2026, 3, 29)].measured) == 92


def test_two_runs_are_byte_identical(tmp_path: Path) -> None:
    first = seed.write_set(tmp_path / "a", "healthy", seed.SEED)
    second = seed.write_set(tmp_path / "b", "healthy", seed.SEED)
    assert [p.name for p in first] == [p.name for p in second]
    for left, right in zip(first, second, strict=True):
        assert left.read_bytes() == right.read_bytes()
    # A different seed gives a different set, so the equality above is not vacuous.
    assert seed.build_set("healthy", seed.SEED + 1) != seed.build_set("healthy")


def test_partial_migration_marker() -> None:
    files = seed.build_set("partial_migration")
    healthy = seed.build_set("healthy")
    assert all(files[key] == content for key, content in healthy.items())
    marker = json.loads(files[seed.KEY_MIGRATION])["data"]["steps"]
    assert marker["S1"]["done"] is True
    assert marker["S2"]["done"] is False
    assert marker["S5"]["done"] is False
    s1 = sorted(key for key in files if key.startswith(seed.s1_key("")))
    assert s1 == [seed.s1_key(m) for m in ("2025-11", "2025-12", "2026-01")]


def test_entity_id_guard() -> None:
    files = seed.build_set("healthy")
    assert seed.entity_ids_in(files) == {"sensor.test_house_load"}
    seed.assert_invented_entity_ids(files)
    bad = dict(files)
    bad["x"] = json.dumps({"ctx": {"source": "sensor.living_room_meter"}}).encode()
    with pytest.raises(ValueError, match=r"sensor\.living_room_meter"):
        seed.assert_invented_entity_ids(bad)
    bad["x"] = json.dumps({"ctx": ["switch.test_relay"]}).encode()
    with pytest.raises(ValueError, match=r"switch\.test_relay"):
        seed.assert_invented_entity_ids(bad)


def test_seed_module_has_no_ha_import() -> None:
    tree = ast.parse(Path(seed.__file__).read_text())
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    assert not roots & {"pytest", "homeassistant", "custom_components"}
