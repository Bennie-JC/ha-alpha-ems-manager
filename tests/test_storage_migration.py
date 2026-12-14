"""Migration backup and marker document (passive), with invented data."""

from __future__ import annotations

import hashlib
import pathlib
import re
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import storage_migration as sm

ENTRY = "e1"
P = f"alpha_ems_manager.{ENTRY}"
NOW = datetime(2030, 1, 2, 3, 4, tzinfo=UTC)
FILES = {
    f"{P}.learning": b'{"version": 1, "data": {"a": 1}}',
    f"{P}.ems": b'{"x": 2}',
    f"{P}.ev_write": b'{"w": 3}',
    f"{P}.ledger": b'{"l": 4}',
    f"{P}.forecast_index": b'{"i": 5}',
    f"{P}.forecast.2030-01": b'{"f": 6}',
}


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


@pytest.fixture
def storage(tmp_path: pathlib.Path) -> pathlib.Path:
    for name, raw in FILES.items():
        (tmp_path / name).write_bytes(raw)
    return tmp_path


def _hass(storage: pathlib.Path) -> MagicMock:
    hass = MagicMock()
    hass.config.path.return_value = str(storage)

    async def run(fn, *args):
        return fn(*args)

    hass.async_add_executor_job = run
    return hass


def test_backup_sha_equals_source_and_marker_for_every_file(storage) -> None:
    sha = sm.backup_sources(storage, ENTRY)
    assert set(sha) == set(FILES)
    assert f"{P}.ev_write" in sha
    marker = sm.build_marker(sha, "1.2.3", NOW)
    for name, raw in FILES.items():
        bak = storage / (name + sm.BACKUP_SUFFIX)
        assert _sha(bak.read_bytes()) == _sha(raw) == marker["source_sha256"][name]
    assert marker["fresh_install"] is False
    assert marker["counts"] == {"files": 6}
    assert marker["steps"] == ["backup"]


def test_existing_backup_is_never_replaced(storage) -> None:
    sm.backup_sources(storage, ENTRY)
    (storage / f"{P}.ems").write_bytes(b'{"x": 99}')
    sha = sm.backup_sources(storage, ENTRY)
    assert (storage / f"{P}.ems{sm.BACKUP_SUFFIX}").read_bytes() == FILES[f"{P}.ems"]
    assert sha[f"{P}.ems"] == _sha(FILES[f"{P}.ems"])


def test_empty_install_writes_no_backup_and_states_fresh(tmp_path) -> None:
    sha = sm.backup_sources(tmp_path, ENTRY)
    assert sha == {}
    assert list(tmp_path.iterdir()) == []
    marker = sm.build_marker(sha, "1.2.3", NOW)
    assert marker["fresh_install"] is True
    assert marker["source_sha256"] == {}


async def test_backup_runs_before_any_store_load(storage) -> None:
    calls: list[str] = []
    real = sm.backup_sources

    def spy_backup(*a):
        calls.append("backup")
        return real(*a)

    async def spy_load(self):
        calls.append("load")
        return None

    with (
        patch.object(sm, "backup_sources", spy_backup),
        patch.object(sm.Store, "async_load", spy_load),
        patch.object(sm.Store, "async_save", AsyncMock()),
    ):
        marker = await sm.async_backup_and_mark(_hass(storage), ENTRY, "1.2.3", NOW)
    assert calls == ["backup", "load"]
    assert marker["source_sha256"][f"{P}.ev_write"] == _sha(FILES[f"{P}.ev_write"])


async def test_existing_marker_is_returned_not_replaced(storage) -> None:
    saved = AsyncMock()
    done = {"steps": ["backup", "complete"], "layout": 1}
    with (
        patch.object(sm.Store, "async_load", AsyncMock(return_value=done)),
        patch.object(sm.Store, "async_save", saved),
    ):
        got = await sm.async_backup_and_mark(_hass(storage), ENTRY, "1.2.3", NOW)
    assert got is done
    assert sm.is_complete(got)
    saved.assert_not_called()


async def test_mark_complete_adds_step_once(storage) -> None:
    marker = {"steps": ["backup"]}
    saved = AsyncMock()
    with (
        patch.object(sm.Store, "async_load", AsyncMock(return_value=marker)),
        patch.object(sm.Store, "async_save", saved),
    ):
        await sm.async_mark_complete(_hass(storage), ENTRY)
        assert sm.is_complete(marker)
        await sm.async_mark_complete(_hass(storage), ENTRY)
    saved.assert_called_once()


async def test_remove_deletes_marker_backups_and_new_stores(storage) -> None:
    sm.backup_sources(storage, ENTRY)
    new = [k.format(entry_id=ENTRY) for k in sm.NEW_STORE_KEYS]
    new.append(sm.MIGRATION_STORAGE_KEY.format(entry_id=ENTRY))
    other = storage / "alpha_ems_manager.other.ems.beta59.bak"
    other.write_bytes(b"x")
    for n in new:
        (storage / n).write_bytes(b"{}")
    removed = await sm.async_remove_migration_files(_hass(storage), ENTRY)
    assert set(new) <= set(removed)
    assert not [
        p
        for p in storage.iterdir()
        if p.name.endswith(sm.BACKUP_SUFFIX) and ENTRY in p.name
    ]
    assert other.exists()
    for name in FILES:  # live old files are not touched here
        assert (storage / name).exists()


def test_migration_module_is_not_wired_into_the_integration() -> None:
    root = pathlib.Path(__file__).parent.parent / "custom_components/alpha_ems_manager"
    names = (
        "storage_migration",
        "async_backup_and_mark",
        "backup_sources",
        "remove_migration_files",
        "async_mark_complete",
        "async_run_migration_steps",
        "plan_steps",
        "read_sources",
        "CONVERSION_STEPS",
        "verify_migration",
        "async_verify_migration",
        "is_verified",
        "is_failed",
        "VERIFY_TOLERANCE",
    )
    # #592: storage_reader.py may import and call the read-only marker predicates
    # (it only checks the marker and never runs a step). Nothing else is allowed:
    # once that one import and the two predicate names are removed, the reader
    # must reference no migration name at all.
    reader_import = "from .storage_migration import is_failed, is_verified"
    reader_ok = {"is_verified", "is_failed"}

    def _uses(path: pathlib.Path) -> bool:
        text = path.read_text()
        check = names
        if path.name == "storage_reader.py":
            text = text.replace(reader_import, "")
            check = tuple(
                n for n in names if n not in reader_ok and n != "storage_migration"
            )
            if "storage_migration" in text:
                return True
        # Whole identifiers only: the write modules have an unrelated
        # ``VERIFY_TOLERANCE_C`` (a temperature in degrees).
        return any(re.search(rf"\b{re.escape(n)}\b", text) for n in check)

    # #810: __init__.py runs the activation at startup.
    users = sorted(p.name for p in root.rglob("*.py") if _uses(p))
    assert users == ["__init__.py", "storage_migration.py"]


# --- step engine (invented seed data, real Store through hass_storage) -------

import json  # noqa: E402

from homeassistant.core import HomeAssistant  # noqa: E402

from tests.fixtures.beta59 import seed  # noqa: E402

SEED_ENTRY = seed.ENTRY_ID
STEPS = list(sm.CONVERSION_STEPS)


class Crash(Exception):
    """Injected crash."""


def _world(
    hass: HomeAssistant, tmp_path: pathlib.Path, variant: str = "healthy"
) -> pathlib.Path:
    hass.config.config_dir = str(tmp_path)
    storage_dir = tmp_path / ".storage"
    seed.write_set(storage_dir, variant)
    return storage_dir


def _reset(hass_storage: dict, storage_dir: pathlib.Path) -> None:
    hass_storage.clear()
    for bak in storage_dir.glob("*" + sm.BACKUP_SUFFIX):
        bak.unlink()


def _snapshot(hass_storage: dict) -> str:
    return json.dumps(hass_storage, sort_keys=True)


def _targets(hass_storage: dict) -> dict:
    return {k: v for k, v in hass_storage.items() if not k.endswith(".migration")}


async def _run(hass: HomeAssistant) -> dict:
    return await sm.async_run_migration_steps(hass, SEED_ENTRY, "1.2.3", NOW)


def _crash_on_nth(target: str, n: int):
    """Raise ``Crash`` on the n-th call of ``sm.<target>`` (1-based)."""
    real = getattr(sm, target)
    calls = {"n": 0}

    async def wrapper(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == n:
            raise Crash(target)
        return await real(*args, **kwargs)

    return patch.object(sm, target, wrapper)


async def _count_calls(hass: HomeAssistant, target: str) -> int:
    real = getattr(sm, target)
    calls = {"n": 0}

    async def counter(*args, **kwargs):
        calls["n"] += 1
        return await real(*args, **kwargs)

    with patch.object(sm, target, counter):
        await _run(hass)
    return calls["n"]


async def test_rerun_after_steps_done_changes_no_bytes(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    _world(hass, tmp_path)
    marker = await _run(hass)
    assert marker["state"] == "steps_done"
    assert marker["steps"] == ["backup", *STEPS]
    before = _snapshot(hass_storage)
    with (
        patch.object(sm, "_async_save_marker", AsyncMock()) as marker_save,
        patch.object(sm, "_async_save_target", AsyncMock()) as target_save,
    ):
        again = await _run(hass)
    assert again["state"] == "steps_done"
    marker_save.assert_not_called()
    target_save.assert_not_called()
    assert _snapshot(hass_storage) == before


async def test_targets_hold_the_converted_documents(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    _world(hass, tmp_path)
    await _run(hass)
    keys = set(_targets(hass_storage))
    prefix = f"alpha_ems_manager.{SEED_ENTRY}"
    assert f"{prefix}.runtime" in keys
    assert f"{prefix}.learned" in keys
    assert f"{prefix}.learning.2026-12" in keys
    net = hass_storage[f"alpha_ems_manager.net_return.{SEED_ENTRY}"]["data"]
    assert net["version"] == 1
    assert set(net["daily"]) == {"days", "weeks", "sealed"}
    assert set(net["daily"]["weeks"]) == {"lp", "baseline"}
    assert len(net["daily"]["days"]) == seed.DAY_COUNT


@pytest.mark.parametrize("crash_in", ["_async_save_marker", "_async_save_target"])
async def test_crash_at_every_point_then_restart_equals_uninterrupted(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path, crash_in: str
) -> None:
    storage_dir = _world(hass, tmp_path)
    total = await _count_calls(hass, crash_in)
    expected = _snapshot(hass_storage)
    assert total >= len(STEPS)
    for n in range(1, total + 1):
        _reset(hass_storage, storage_dir)
        with _crash_on_nth(crash_in, n), pytest.raises(Crash):
            await _run(hass)
        marker = await _run(hass)
        assert marker["state"] == "steps_done", (crash_in, n)
        assert _snapshot(hass_storage) == expected, (crash_in, n)


async def test_crash_between_partition_write_and_marker_repeats_step(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    _world(hass, tmp_path)
    prefix = f"alpha_ems_manager.{SEED_ENTRY}.learning."
    # Marker save 1 is the backup marker, save 2 is the flag of the first step.
    with _crash_on_nth("_async_save_marker", 2), pytest.raises(Crash):
        await _run(hass)
    partitions = {
        k: _snapshot({k: v}) for k, v in hass_storage.items() if k.startswith(prefix)
    }
    assert partitions  # written, but the flag is not
    assert (
        "s1"
        not in hass_storage[f"alpha_ems_manager.{SEED_ENTRY}.migration"]["data"][
            "steps"
        ]
    )
    await _run(hass)
    for key, text in partitions.items():
        assert _snapshot({key: hass_storage[key]}) == text


async def test_learned_carry_over_equals_from_dict_to_dict() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState

    old = {
        "version": 3,
        "load": {"profile": [0.1, 0.2]},
        "pv": {"scale": 0.9},
        "thermal": {"cop": {"status": "learned", "heating": 3.4}},
        "price": {},
        "battery": {"efficiency": 0.9},
        "weather": {},
        "future_section": {"k": 1},
    }
    carried = sm.step_learned(old, ENTRY)[f"alpha_ems_manager.{ENTRY}.learned"]
    assert carried == LearnedState.from_dict(old).to_dict()
    assert carried["version"] == 3
    assert carried["thermal"]["cop"] == old["thermal"]["cop"]
    assert carried["future_section"] == {"k": 1}


async def test_learned_carry_over_is_written_for_the_seed(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    storage_dir = _world(hass, tmp_path)
    await _run(hass)
    raw = json.loads((storage_dir / seed.KEY_EMS).read_bytes())["data"]
    carried = hass_storage[f"alpha_ems_manager.{SEED_ENTRY}.learned"]["data"]
    assert carried["version"] == 3
    assert carried["thermal"]["cop"] == raw["thermal"]["cop"]


async def test_corrupt_learning_is_skipped_and_the_rest_runs(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    _world(hass, tmp_path, "corrupt_learning")
    marker = await _run(hass)
    assert marker["state"] == "steps_done"
    assert marker["skipped"] == {
        "s1": "skipped:corrupt",
        "s2": "skipped:corrupt",
        "runtime": "skipped:corrupt",
    }
    assert marker["steps"] == ["backup", *STEPS]
    keys = set(_targets(hass_storage))
    assert f"alpha_ems_manager.{SEED_ENTRY}.runtime" not in keys
    assert f"alpha_ems_manager.{SEED_ENTRY}.learned" in keys
    net = hass_storage[f"alpha_ems_manager.net_return.{SEED_ENTRY}"]["data"]
    assert set(net["daily"]) == {"weeks"}


async def test_newer_than_known_is_refused_and_writes_no_target(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    _world(hass, tmp_path, "newer_than_known")
    marker = await _run(hass)
    assert marker["state"] == "refused:newer_than_known"
    assert marker["steps"] == ["backup"]
    assert _targets(hass_storage) == {}


def test_newer_learned_state_version_is_refused() -> None:
    result = sm.step_learned({"version": 4}, ENTRY)
    assert result == "refused:newer_than_known"


async def test_old_store_files_are_unchanged(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    storage_dir = _world(hass, tmp_path)
    live = [
        p
        for p in sorted(storage_dir.iterdir())
        if not p.name.endswith(sm.BACKUP_SUFFIX)
    ]
    before = {p.name: _sha(p.read_bytes()) for p in live}
    await _run(hass)
    after = {p.name: _sha(p.read_bytes()) for p in live}
    assert after == before
    assert {
        p.name for p in storage_dir.iterdir() if not p.name.endswith(".bak")
    } == set(before)


async def test_fresh_install_reaches_steps_done_without_targets(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    _world(hass, tmp_path, "empty")
    marker = await _run(hass)
    assert marker["fresh_install"] is True
    assert marker["state"] == "steps_done"
    assert _targets(hass_storage) == {}


async def test_net_return_merge_keeps_foreign_keys(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    _world(hass, tmp_path)
    key = f"alpha_ems_manager.net_return.{SEED_ENTRY}"
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {"version": 1, "acc": {"x": 1}, "daily": {"extra": 7}},
    }
    await _run(hass)
    data = hass_storage[key]["data"]
    assert data["acc"] == {"x": 1}
    assert data["daily"]["extra"] == 7
    assert {"days", "weeks", "sealed"} <= set(data["daily"])


# --- verification and failed state (invented seed data) ----------------------

import copy  # noqa: E402


def _net_key() -> str:
    return f"alpha_ems_manager.net_return.{SEED_ENTRY}"


async def _migrated(
    hass: HomeAssistant, tmp_path: pathlib.Path
) -> tuple[pathlib.Path, dict]:
    storage_dir = _world(hass, tmp_path)
    return storage_dir, await _run(hass)


def _backups(storage_dir: pathlib.Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in storage_dir.glob("*" + sm.BACKUP_SUFFIX)}


async def test_healthy_ends_verified(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    await _migrated(hass, tmp_path)
    marker = await sm.async_verify_migration(hass, SEED_ENTRY)
    assert "verified" in marker["steps"]
    assert marker["state"] == "steps_done"
    assert "failed_checks" not in marker["counts"]
    assert sm.is_verified(marker) and not sm.is_failed(marker)


async def test_unverified_marker_does_not_let_readers_switch(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    _, marker = await _migrated(hass, tmp_path)
    assert not sm.is_verified(marker)


def _mutate_dropped_day(net: dict) -> None:
    del net["daily"]["days"][sorted(net["daily"]["days"])[5]]


def _mutate_kwh(net: dict) -> None:
    day = sorted(net["daily"]["days"])[5]
    net["daily"]["days"][day]["tot"]["load"] += 0.01


def _mutate_through(net: dict) -> None:
    net["daily"]["sealed"]["through"] = "2000-01-01"


def _mutate_bf(net: dict) -> None:
    for record in net["daily"]["days"].values():
        if "bf" in record:
            record["bf"]["v"] += 0.5
            break


@pytest.mark.parametrize(
    ("mutate", "check"),
    [
        (_mutate_dropped_day, "days"),
        (_mutate_kwh, "kwh"),
        (_mutate_through, "sealed"),
        (_mutate_bf, "bf"),
    ],
)
async def test_mismatch_fails_names_the_check_and_sets_no_verified(
    hass: HomeAssistant,
    hass_storage: dict,
    tmp_path: pathlib.Path,
    mutate,
    check: str,
) -> None:
    await _migrated(hass, tmp_path)
    mutate(hass_storage[_net_key()]["data"])
    marker = await sm.async_verify_migration(hass, SEED_ENTRY)
    assert marker["state"] == "failed"
    assert check in marker["counts"]["failed_checks"]
    assert "verified" not in marker["steps"]
    assert sm.is_failed(marker) and not sm.is_verified(marker)
    stored = hass_storage[sm.MIGRATION_STORAGE_KEY.format(entry_id=SEED_ENTRY)]["data"]
    assert stored["state"] == "failed"


async def test_failed_keeps_backups_and_old_files_untouched(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    storage_dir, _ = await _migrated(hass, tmp_path)
    old = {p.name: p.read_bytes() for p in storage_dir.glob("alpha_ems_manager.*")}
    _mutate_kwh(hass_storage[_net_key()]["data"])
    await sm.async_verify_migration(hass, SEED_ENTRY)
    assert _backups(storage_dir)
    assert {
        p.name: p.read_bytes() for p in storage_dir.glob("alpha_ems_manager.*")
    } == old


async def test_restart_after_failed_reverifies_without_steps(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    storage_dir, _ = await _migrated(hass, tmp_path)
    good = copy.deepcopy(hass_storage[_net_key()]["data"])
    _mutate_kwh(hass_storage[_net_key()]["data"])
    await sm.async_verify_migration(hass, SEED_ENTRY)
    backups = _backups(storage_dir)
    # A restart runs the engine again: it must not run a step or write a target.
    with patch.object(sm, "_async_save_target", AsyncMock()) as target_save:
        marker = await _run(hass)
    target_save.assert_not_called()
    assert marker["state"] == "failed"
    assert marker["steps"] == ["backup", *STEPS]
    # The verification runs again; with a repaired target it now passes.
    hass_storage[_net_key()]["data"] = good
    marker = await sm.async_verify_migration(hass, SEED_ENTRY)
    assert "verified" in marker["steps"] and marker["state"] == "steps_done"
    assert "failed_checks" not in marker["counts"]
    assert _backups(storage_dir) == backups


async def test_still_failing_after_restart_stays_failed(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    await _migrated(hass, tmp_path)
    _mutate_dropped_day(hass_storage[_net_key()]["data"])
    await sm.async_verify_migration(hass, SEED_ENTRY)
    marker = await sm.async_verify_migration(hass, SEED_ENTRY)
    assert marker["state"] == "failed"
    assert "days" in marker["counts"]["failed_checks"]


async def test_verified_is_not_rewritten_on_rerun(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    await _migrated(hass, tmp_path)
    await sm.async_verify_migration(hass, SEED_ENTRY)
    before = _snapshot(hass_storage)
    with patch.object(sm, "_async_save_marker", AsyncMock()) as save:
        await sm.async_verify_migration(hass, SEED_ENTRY)
    save.assert_not_called()
    assert _snapshot(hass_storage) == before


def test_tolerance_is_one_shared_constant() -> None:
    assert sm.VERIFY_TOLERANCE == 1e-4
    learning = {"days": {"2030-01-01": {"m": [1.0], "n": 1}}}
    daily = {
        "days": {
            "2030-01-01": {
                "tot": {"load": 1.00005, "pv": 0, "import": 0, "export": 0, "n": 1}
            }
        }
    }
    parts = {"2030-01": {"days": {"2030-01-01": {"m": [1.0]}}}}
    assert sm.verify_migration(learning, daily, parts) == []
    daily["days"]["2030-01-01"]["tot"]["load"] = 1.0002
    assert sm.verify_migration(learning, daily, parts) == ["kwh"]


async def test_old_outage_approval_file_loads_as_zero_evidence() -> None:
    from custom_components.alpha_ems_manager.const import STORAGE_VERSION_EMS
    from custom_components.alpha_ems_manager.ems_store import OutageApprovalStore

    assert STORAGE_VERSION_EMS == 1
    store = OutageApprovalStore.__new__(OutageApprovalStore)
    store._store = MagicMock()
    store._store.async_load = AsyncMock(
        return_value={"simulation_approved": True, "approved_at": "t"}
    )
    loaded = await store.async_load()
    assert loaded["simulation_approved"] is True
    assert loaded["shadow_days"] == []
    assert loaded["shadow_cycles_total"] == 0
    assert loaded["shadow_safety_hits"] == 0
    store._store.async_save.assert_not_called()
