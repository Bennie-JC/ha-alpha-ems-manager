"""Acceptance test of the passive storage migration on a generated beta.59 set.

Runs the step engine on a copy of the invented set of ``tests/fixtures/beta59``
and checks the ten acceptance points one by one. Check 9 (price integration)
is skipped until #518 merges. The rollback check (8) uses a vendored copy of
the beta.59 loader (``tests/fixtures/beta59/loader``, see its README), loaded
as the isolated package ``beta59_loader_pkg``.
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import importlib.util
import json
import pathlib
import re
import struct
import sys
from datetime import UTC, date, datetime
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import storage_migration as sm
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_flow_store import NetReturnStore
from custom_components.alpha_ems_manager.storage_layout import canonical_bytes
from tests.fixtures.beta59 import seed

ENTRY = seed.ENTRY_ID
NOW = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)
LOADER = pathlib.Path(__file__).parent / "fixtures" / "beta59" / "loader"
PREFIX = f"alpha_ems_manager.{ENTRY}"
NET_KEY = f"alpha_ems_manager.net_return.{ENTRY}"
#: Upper bound of one S1 month partition (bytes); the measured size is recorded.
PARTITION_LIMIT_BYTES = 256 * 1024


class Crash(Exception):
    """Injected crash."""


# --------------------------------------------------------------------- helpers


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _tree_sha(storage_dir: pathlib.Path) -> dict[str, str]:
    """sha256 of every file that is not a migration backup."""
    return {
        p.name: _sha(p.read_bytes())
        for p in sorted(storage_dir.iterdir())
        if p.is_file() and not p.name.endswith(sm.BACKUP_SUFFIX)
    }


def _disk_documents(storage_dir: pathlib.Path) -> dict[str, dict]:
    """The envelopes of every file in the directory except the backups."""
    return {
        p.name: json.loads(p.read_bytes())
        for p in storage_dir.iterdir()
        if not p.name.endswith(sm.BACKUP_SUFFIX)
    }


def _drop_backups(storage_dir: pathlib.Path) -> None:
    for bak in storage_dir.glob("*" + sm.BACKUP_SUFFIX):
        bak.unlink()


def _world(
    hass: HomeAssistant, tmp_path: pathlib.Path, variant: str = "healthy"
) -> pathlib.Path:
    hass.config.config_dir = str(tmp_path)
    storage_dir = tmp_path / ".storage"
    seed.write_set(storage_dir, variant)
    return storage_dir


async def _run(hass: HomeAssistant) -> dict:
    return await sm.async_run_migration_steps(hass, ENTRY, "1.2.3", NOW)


def _snapshot(hass_storage: dict) -> str:
    return json.dumps(hass_storage, sort_keys=True)


def _data(hass_storage: dict, key: str) -> dict:
    return hass_storage[key]["data"]


def _old(storage_dir: pathlib.Path, kind: str) -> dict:
    """The ``data`` of one old document, read from the original file."""
    envelope = json.loads((storage_dir / f"{PREFIX}.{kind}").read_bytes())
    return envelope["data"]


def _s1(hass_storage: dict) -> dict[str, dict]:
    return {
        key.rsplit(".", 1)[1]: doc["data"]
        for key, doc in hass_storage.items()
        if key.startswith(f"{PREFIX}.learning.")
    }


def _crash_on_nth(target: str, n: int):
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


@pytest.fixture
def storage_dir(hass: HomeAssistant, tmp_path: pathlib.Path) -> pathlib.Path:
    return _world(hass, tmp_path)


@pytest.fixture
async def migrated(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> dict:
    assert (await _run(hass))["state"] == "steps_done"
    return hass_storage


def _load_loader():
    spec = importlib.util.spec_from_file_location(
        "beta59_loader_pkg",
        LOADER / "__init__.py",
        submodule_search_locations=[str(LOADER)],
    )
    pkg = importlib.util.module_from_spec(spec)
    sys.modules["beta59_loader_pkg"] = pkg
    spec.loader.exec_module(pkg)
    return importlib.import_module("beta59_loader_pkg.storage")


@pytest.fixture
def beta59():
    try:
        yield _load_loader()
    finally:
        for name in [n for n in sys.modules if n.split(".")[0] == "beta59_loader_pkg"]:
            del sys.modules[name]


async def _beta59_view(
    hass: HomeAssistant, hass_storage: dict, beta59, storage_dir: pathlib.Path
) -> dict:
    """Read the directory the way beta.59 does and return what it sees."""
    hass_storage.clear()
    hass_storage.update(_disk_documents(storage_dir))
    store = beta59.LearningStore(hass, ENTRY)
    await store.async_load("Europe/Amsterdam")
    learned = store.learned_days()
    return {
        "document": store.to_dict(),
        "learned": [record.to_dict() for record in learned],
        "span": store.span,
        "sealed": (
            store.sealed_benefit_eur,
            store.sealed_day_count,
            store.sealed_through,
        ),
        "retained": store.retained_intervals,
        "_store": store,
    }


# ------------------------------------------------------- 1: source is untouched


async def test_1_source_sha256_is_equal_before_and_after(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    before = _tree_sha(storage_dir)
    assert len(before) >= 5 + 3  # learning, ems, ledger, ev_write, index, months
    await _run(hass)
    await sm.async_verify_migration(hass, ENTRY)
    assert _tree_sha(storage_dir) == before
    # Every backup holds exactly the original bytes of its source file.
    for name, sha in before.items():
        assert _sha((storage_dir / (name + sm.BACKUP_SUFFIX)).read_bytes()) == sha


async def test_1_a_single_changed_byte_is_detected(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    before = _tree_sha(storage_dir)
    await _run(hass)
    victim = storage_dir / f"{PREFIX}.ev_write"
    victim.write_bytes(victim.read_bytes() + b" ")
    assert _tree_sha(storage_dir) != before


# ------------------------------------------- 2: energy conservation and counts


def _series_sum(series, places=None) -> float:
    return sum(
        (round(v, places) if places is not None else v) for v in series if v is not None
    )


async def test_2_energy_is_conserved_and_quarter_counts_hold(
    migrated: dict, storage_dir: pathlib.Path
) -> None:
    old_days = _old(storage_dir, "learning")["days"]
    s1_days = {d: r for part in _s1(migrated).values() for d, r in part["days"].items()}
    s2_days = _data(migrated, NET_KEY)["daily"]["days"]
    assert set(old_days) == set(s1_days) == set(s2_days)
    assert len(old_days) == seed.DAY_COUNT
    counts = {92: 0, 96: 0, 100: 0}
    for day, record in old_days.items():
        new = s1_days[day]
        assert new["n"] == record["n"] == seed.quarters_of(date.fromisoformat(day))
        counts[new["n"]] += 1
        for key, name in (
            ("m", "load"),
            ("p", "pv"),
            ("gi", "import"),
            ("gx", "export"),
        ):
            assert len(new[key]) == len(record[key]) == new["n"]
            # ``None`` stays ``None`` (a gap is not turned into zero).
            assert [v is None for v in new[key]] == [v is None for v in record[key]]
            old_total = _series_sum(record[key])
            assert abs(_series_sum(new[key]) - old_total) <= 1e-4
            assert abs(s2_days[day]["tot"][name] - old_total) <= 1e-4
    assert counts[92] == 1 and counts[100] == 1
    assert counts[96] == seed.DAY_COUNT - 2
    # The engine's own verification agrees with the independent sums above.
    assert (
        sm.verify_migration(
            _old(storage_dir, "learning"),
            _data(migrated, NET_KEY)["daily"],
            _s1(migrated),
        )
        == []
    )


# ----------------------------------------------------------- 3: financial totals


async def test_3_financial_totals_are_carried_and_replay_adds_nothing(
    hass: HomeAssistant, migrated: dict, storage_dir: pathlib.Path
) -> None:
    old = _old(storage_dir, "learning")
    daily = _data(migrated, NET_KEY)["daily"]
    assert daily["sealed"]["through"] == old["sealed"]["through"]
    assert daily["sealed"]["eur"] == old["sealed"]["eur"]
    assert daily["sealed"]["days"] == old["sealed"]["days"]
    old_bf = sum(r["bf"]["v"] for r in old["days"].values() if "bf" in r)
    assert abs(sum(r["v"] for r in daily["sealed"]["bf"].values()) - old_bf) <= 1e-4
    # Ledger weeks: per source and value position the sums are equal.
    ledger = _old(storage_dir, "ledger")["weeks"]
    for source in ("lp", "baseline"):
        new_weeks = daily["weeks"][source]
        positions = len(ledger[source][0]) - 2
        for position in range(positions):
            old_sum = sum(row[2 + position] for row in ledger[source])
            new_sum = sum(values[position] for values in new_weeks.values())
            assert abs(old_sum - new_sum) <= 1e-3
    assert "dp" not in daily["weeks"]

    # Replay of a sealed day through the new store changes nothing.
    snapshot = json.dumps(daily, sort_keys=True)
    store = NetReturnStore(hass, ENTRY)
    await store.async_load()
    through = store.sealed_through
    assert through is not None
    assert store.seal_daily_day(through, {"tot": {"load": 99.0}}) is False
    assert store.seal_daily_day("2000-01-01", {"tot": {"load": 99.0}}) is False
    assert json.dumps(_data(migrated, NET_KEY)["daily"], sort_keys=True) == snapshot


async def test_3_old_loader_refuses_the_replay_of_a_sealed_day(
    hass: HomeAssistant, hass_storage: dict, beta59, storage_dir: pathlib.Path
) -> None:
    view = await _beta59_view(hass, hass_storage, beta59, storage_dir)
    store = view["_store"]
    through = store.sealed_through
    assert store.seal_day(through, 5.0) is False
    assert (store.sealed_benefit_eur, store.sealed_day_count) == view["sealed"][:2]


# ------------------------------------------------ 4: learned state and forecast


def _forecast(state: LearnedState) -> list[float]:
    """A deterministic forecast that reads the learned state (invented model)."""
    profile = state.load["profile"]
    scale = state.pv["scale"]
    eff = state.battery["efficiency"]
    return [value * scale * eff for value in profile] + [
        float(state.thermal["cop"]["heating"]) * scale
    ]


def _bits(values: list[float]) -> bytes:
    return b"".join(struct.pack(">d", v) for v in values)


async def test_4_learned_state_and_forecast_are_bit_equal(
    migrated: dict, storage_dir: pathlib.Path
) -> None:
    old_state = LearnedState.from_dict(_old(storage_dir, "ems"))
    new_state = LearnedState.from_dict(
        _data(migrated, sm.LEARNED_CARRY_KEY.format(entry_id=ENTRY))
    )
    assert new_state == old_state
    assert new_state.to_dict() == old_state.to_dict() == _old(storage_dir, "ems")
    assert _bits(_forecast(new_state)) == _bits(_forecast(old_state))


# ----------------------------------------- 5: idempotence and crash injection


async def test_5_second_run_changes_no_byte(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    await _run(hass)
    before_storage = _snapshot(hass_storage)
    before_files = _tree_sha(storage_dir)
    again = await _run(hass)
    assert again["state"] == "steps_done"
    assert _snapshot(hass_storage) == before_storage
    assert _tree_sha(storage_dir) == before_files


async def test_5_crash_at_every_write_then_restart_equals_uninterrupted(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    await _run(hass)
    expected = _snapshot(hass_storage)
    files = _tree_sha(storage_dir)
    total = {
        "_async_save_marker": 0,
        "_async_write_target": 0,
    }
    for target in total:
        hass_storage.clear()
        _drop_backups(storage_dir)
        total[target] = await _count_calls(hass, target)
        assert total[target] > 0
    for target, count in total.items():
        for n in range(1, count + 1):
            hass_storage.clear()
            _drop_backups(storage_dir)
            with _crash_on_nth(target, n), pytest.raises(Crash):
                await _run(hass)
            marker = await _run(hass)
            assert marker["state"] == "steps_done", (target, n)
            assert _snapshot(hass_storage) == expected, (target, n)
            assert _tree_sha(storage_dir) == files


# ------------------------------------------- 6: corrupt and newer-version paths


@pytest.mark.parametrize(
    ("variant", "state", "skipped"),
    [
        ("corrupt_learning", "steps_done", {"s1", "s2", "runtime"}),
        ("corrupt_forecast_partition", "steps_done", set()),
        ("newer_than_known", sm.STATE_REFUSED, None),
    ],
)
async def test_6_corrupt_and_newer_paths(
    hass: HomeAssistant,
    hass_storage: dict,
    tmp_path: pathlib.Path,
    variant: str,
    state: str,
    skipped,
) -> None:
    storage_dir = _world(hass, tmp_path, variant)
    before = _tree_sha(storage_dir)
    marker = await _run(hass)
    assert marker["state"] == state
    assert _tree_sha(storage_dir) == before  # the source never changes
    if skipped is None:
        # Refused before any target is written.
        assert [k for k in hass_storage if not k.endswith(".migration")] == []
        assert "s1" not in marker["steps"]
    else:
        assert set(marker.get("skipped", {})) == skipped
        assert all(v == sm.SKIPPED_CORRUPT for v in marker.get("skipped", {}).values())
        assert "learned" in marker["steps"]  # the rest of the run went on
        if variant == "corrupt_learning":
            assert not _s1(hass_storage)  # nothing invented for the lost days
            assert f"{PREFIX}.learned" in hass_storage
    # The backup is the original bytes also for the unreadable file.
    for name, sha in before.items():
        assert _sha((storage_dir / (name + sm.BACKUP_SUFFIX)).read_bytes()) == sha


async def test_6_newer_learned_state_version_is_refused() -> None:
    newer = {"version": seed.LEARNED_STATE_VERSION + 1, "load": {}}
    assert sm.step_learned(newer, ENTRY) == sm.STATE_REFUSED


# ------------------------------------------ 7: retention and partition size limit


async def test_7_retention_and_partition_size(
    migrated: dict, storage_dir: pathlib.Path, record_property
) -> None:
    parts = _s1(migrated)
    old_days = _old(storage_dir, "learning")["days"]
    # The migration drops no day: every old day is in exactly one month.
    assert sorted(d for p in parts.values() for d in p["days"]) == sorted(old_days)
    assert set(parts) == {d[:7] for d in old_days}
    sizes = {month: len(canonical_bytes(part)) for month, part in parts.items()}
    record_property("s1_partition_bytes_max", max(sizes.values()))
    record_property("s1_partition_bytes", json.dumps(sizes, sort_keys=True))
    print(f"S1 partition sizes (bytes): {sizes}")
    assert max(sizes.values()) <= PARTITION_LIMIT_BYTES
    # The written partitions are the canonical bytes that were measured.
    for part in parts.values():
        assert part == json.loads(canonical_bytes(part))


# --------------------------------------------------- 8: rollback to beta.59 loader


async def test_8_beta59_loader_reads_the_migrated_directory_as_before(
    hass: HomeAssistant, hass_storage: dict, beta59, storage_dir: pathlib.Path
) -> None:
    before = await _beta59_view(hass, hass_storage, beta59, storage_dir)
    assert before["learned"]  # the loader really read the set
    files_before = _tree_sha(storage_dir)
    hass_storage.clear()
    await _run(hass)
    await sm.async_verify_migration(hass, ENTRY)
    # The directory only gained backups: no old file was added or changed.
    assert _tree_sha(storage_dir) == files_before
    after = await _beta59_view(hass, hass_storage, beta59, storage_dir)
    for key in ("document", "learned", "span", "sealed", "retained"):
        assert after[key] == before[key], key


def test_8_the_loader_is_loaded_as_an_isolated_package(beta59) -> None:
    assert beta59.__name__ == "beta59_loader_pkg.storage"
    assert "custom_components.alpha_ems_manager.storage" not in {
        beta59.__name__,
    }
    assert beta59.LearningStore.__module__ == "beta59_loader_pkg.storage"


def test_8_the_loader_package_is_removed_after_the_test() -> None:
    assert "beta59_loader_pkg" not in sys.modules


def test_8_the_readme_pins_the_release_commit_and_every_file() -> None:
    readme = (LOADER / "README.md").read_text()
    assert "3eab7b5fbb403093e0aab456aac3097660b241ae" in readme
    for path in sorted(LOADER.glob("*.py")):
        match = re.search(rf"`{path.name}`\s*\|\s*`?([0-9a-f]{{64}})`?", readme)
        assert match, path.name
        assert _sha(path.read_bytes()) == match.group(1), path.name
    tree = ast.parse((LOADER / "storage.py").read_text())
    relative = {
        n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level
    }
    assert relative == {"const"}


# ----------------------------------------------------------- 9: price integration


@pytest.mark.skip(reason="price integration (#518) has not merged on agent/ems-beta60")
def test_9_price_integration() -> None:
    """#518 lifts the skip and fills this check."""


# --------------------------------------------------------------- 10: optimizer smoke


def _optimizer_input(days: dict[str, list[float | None]]) -> list[list[float]]:
    """Mean load per quarter-slot over the learned days (a 96-slot profile)."""
    profile = []
    for slot in range(96):
        values = [s[slot] for _, s in sorted(days.items()) if s[slot] is not None]
        profile.append(sum(values) / len(values))
    return profile


async def test_10_optimizer_input_from_s1_equals_input_from_learned_days(
    hass: HomeAssistant, hass_storage: dict, beta59, storage_dir: pathlib.Path
) -> None:
    view = await _beta59_view(hass, hass_storage, beta59, storage_dir)
    old_series = {
        record.day.isoformat(): record.measured
        for record in view["_store"].learned_days()
    }
    hass_storage.clear()
    await _run(hass)
    s1 = {d: r for part in _s1(hass_storage).values() for d, r in part["days"].items()}
    # Compare the 96-quarter learned days that both sides know.
    new_series = {d: s1[d]["m"] for d in old_series if s1[d]["n"] == 96}
    old_series = {d: m for d, m in old_series.items() if d in new_series}
    assert len(new_series) > 300
    assert _bits(_optimizer_input(new_series)) == _bits(_optimizer_input(old_series))


@pytest.mark.parametrize("doc", [None, [], "x", 3])
async def test_async_load_marker_returns_none_for_a_missing_or_non_dict_doc(
    hass: HomeAssistant, doc
) -> None:
    with patch.object(sm.Store, "async_load", return_value=doc):
        assert await sm.async_load_marker(hass, ENTRY) is None


async def test_async_load_marker_returns_the_dict_and_writes_nothing(
    hass: HomeAssistant,
) -> None:
    marker = {"state": "running", "steps": ["s1"]}
    with (
        patch.object(sm.Store, "async_load", return_value=marker),
        patch.object(sm.Store, "async_save") as save,
    ):
        assert await sm.async_load_marker(hass, ENTRY) == marker
    save.assert_not_called()


# ------------------------------------------------ async_activate_storage


async def _activate(hass: HomeAssistant) -> dict:
    return await sm.async_activate_storage(hass, ENTRY, "1.2.3", NOW)


def _stored_marker(hass_storage: dict) -> dict:
    return hass_storage[sm.MIGRATION_STORAGE_KEY.format(entry_id=ENTRY)]["data"]


async def test_activate_fresh_install_ends_verified(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    _world(hass, tmp_path, "empty")
    result = await _activate(hass)
    assert result == {"state": "verified", "failed_checks": []}
    assert sm.is_verified(_stored_marker(hass_storage))


async def test_activate_invented_data_ends_verified_and_keeps_old_files(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    before = _tree_sha(storage_dir)
    result = await _activate(hass)
    assert result == {"state": "verified", "failed_checks": []}
    assert sm.is_verified(_stored_marker(hass_storage))
    assert _tree_sha(storage_dir) == before


async def test_activate_mismatch_ends_failed(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    with patch.object(sm, "verify_migration", return_value=["days"]):
        result = await _activate(hass)
    assert result == {"state": "failed", "failed_checks": ["days"]}
    marker = _stored_marker(hass_storage)
    assert not sm.is_verified(marker)
    assert sm.is_failed(marker)


async def test_activate_second_call_after_verified_writes_nothing(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    await _activate(hass)
    before_storage = _snapshot(hass_storage)
    before_files = _tree_sha(storage_dir)
    with (
        patch.object(sm, "_async_save_marker") as save_marker,
        patch.object(sm, "_async_save_target") as save_target,
        patch.object(sm.Store, "async_save") as store_save,
    ):
        result = await _activate(hass)
    assert result["state"] == "verified"
    save_marker.assert_not_called()
    save_target.assert_not_called()
    store_save.assert_not_called()
    assert _snapshot(hass_storage) == before_storage
    assert _tree_sha(storage_dir) == before_files


async def test_activate_exception_in_a_step_returns_error(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    with patch.object(sm, "_async_write_target", side_effect=Crash("boom")):
        result = await _activate(hass)
    assert result["state"] == "error"
    marker = _stored_marker(hass_storage)
    assert "verified" not in marker["steps"]
    assert not sm.is_verified(marker)


async def test_activate_refused_marker_is_returned_without_verification(
    hass: HomeAssistant, hass_storage: dict, tmp_path: pathlib.Path
) -> None:
    _world(hass, tmp_path, "newer_than_known")
    with patch.object(sm, "async_verify_migration") as verify:
        result = await _activate(hass)
    assert result["state"] == "refused"
    verify.assert_not_called()
    assert not sm.is_verified(_stored_marker(hass_storage))


# ------------------------------------------------ rollback and resume


async def test_rollback_keeps_steps_but_is_not_verified(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    await _activate(hass)
    before = _tree_sha(storage_dir)
    marker = await sm.async_rollback_storage(hass, ENTRY)
    stored = _stored_marker(hass_storage)
    assert marker == stored
    assert sm.is_rolled_back(stored)
    assert not sm.is_verified(stored)
    assert sm.STEP_VERIFIED not in stored["steps"]
    assert "s1" in stored["steps"]
    assert _tree_sha(storage_dir) == before


async def test_rollback_is_idempotent_and_without_marker_is_a_noop(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    assert await sm.async_rollback_storage(hass, ENTRY) is None
    await _activate(hass)
    first = await sm.async_rollback_storage(hass, ENTRY)
    second = await sm.async_rollback_storage(hass, ENTRY)
    assert first == second == _stored_marker(hass_storage)


async def test_activation_after_rollback_verifies_again_and_is_idempotent(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    await _activate(hass)
    await sm.async_rollback_storage(hass, ENTRY)
    assert (await _activate(hass))["state"] == "verified"
    marker = _stored_marker(hass_storage)
    assert sm.is_verified(marker)
    assert marker["steps"].count(sm.STEP_VERIFIED) == 1
    assert (await _activate(hass))["state"] == "verified"
    assert _stored_marker(hass_storage) == marker


async def test_activation_resumes_a_marker_interrupted_between_steps(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    await _activate(hass)
    marker = dict(_stored_marker(hass_storage))
    marker.pop("state", None)
    marker["steps"] = [
        s
        for s in marker["steps"]
        if s not in ("s5", "runtime", "learned", sm.STEP_VERIFIED)
    ]
    hass_storage[sm.MIGRATION_STORAGE_KEY.format(entry_id=ENTRY)]["data"] = marker
    assert (await _activate(hass))["state"] == "verified"
    done = _stored_marker(hass_storage)
    assert all(s in done["steps"] for s in sm.CONVERSION_STEPS)
    assert sm.is_verified(done)


def test_needs_activation_rules() -> None:
    assert sm.needs_activation(None)
    assert sm.needs_activation({"state": sm.STATE_STEPS_DONE, "steps": ["s1"]})
    assert sm.needs_activation({"state": sm.STATE_FAILED, "steps": ["s1"]})
    assert sm.needs_activation({"steps": ["s1"]})
    assert not sm.needs_activation({"state": sm.STATE_ROLLED_BACK, "steps": ["s1"]})
    assert not sm.needs_activation({"state": sm.STATE_REFUSED, "steps": []})
    assert not sm.needs_activation({"steps": ["s1", sm.STEP_VERIFIED]})
