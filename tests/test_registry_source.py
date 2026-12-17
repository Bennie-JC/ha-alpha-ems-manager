"""Opt-in remote registry fetch: default off, validation, caps (no real network)."""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.ems.tariffs import registry_source as rs
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.ems.tariffs.update_check import (
    MAX_UPDATE_BYTES,
    is_allowed_url,
)
from custom_components.alpha_ems_manager.ems_runtime.tariff_applied import (
    candidate_version,
)

DATA_DIR = Path(rs.__file__).parent / "data"
EXAMPLE = Path(__file__).parent / "ems" / "data" / "registry_example.json"
NOW = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)
NOW_FN = lambda: NOW  # noqa: E731
REPRIME = (
    "custom_components.alpha_ems_manager.ems_runtime.registry_notice"
    ".async_reprime_registry"
)


class _Resp:
    def __init__(self, body: bytes, status: int = 200, length: int | None = -1):
        self.status = status
        self.content_length = len(body) if length == -1 else length
        self.content = SimpleNamespace(read=AsyncMock(side_effect=self._read))
        self._body = body

    async def _read(self, n: int) -> bytes:
        return self._body[:n]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, routes: dict[str, _Resp | Exception]):
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        out = self.routes[url]
        if isinstance(out, Exception):
            raise out
        return out


def _hass():
    hass = MagicMock()
    hass.async_add_executor_job = AsyncMock(side_effect=lambda f, *a: f(*a))
    hass.config_entries.async_get_entry.return_value = None  # no auto-confirm
    return hass


def _candidate(version: int = 3, mutate=None) -> tuple[bytes, bytes]:
    doc = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    doc["data_version"] = version
    if mutate:
        mutate(doc)
    raw = json.dumps(doc).encode()
    index = json.dumps(
        {"data_version": version, "sha256": hashlib.sha256(raw).hexdigest()}
    ).encode()
    return raw, index


def _session(raw: bytes, index: bytes) -> _Session:
    return _Session(
        {const.REGISTRY_INDEX_URL: _Resp(index), const.REGISTRY_DATA_URL: _Resp(raw)}
    )


@pytest.fixture(autouse=True)
def _invented_bundled():
    """Invented example data stands in for the bundled registry (data_version 1)."""
    doc = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    doc["data_version"] = 1
    with patch.object(rs, "load_bundled", lambda: load_registry(doc)):
        yield


class _Cache:
    def __init__(self, state=None):
        self.entry_id = "e1"
        self.state = state or {}
        self.saved: list[dict] = []

    async def async_load(self):
        return dict(self.state)

    async def async_save(self, data):
        self.saved.append(data)
        self.state = data


def test_url_constants_pass_the_allow_list():
    assert is_allowed_url(const.REGISTRY_INDEX_URL)
    assert is_allowed_url(const.REGISTRY_DATA_URL)


def test_shipped_index_matches_the_bundled_file():
    # Guard: any registry.json change must regenerate registry_index.json
    # (sha256 of the file bytes and data_version) in the same commit.
    raw = (DATA_DIR / "registry.json").read_bytes()
    index = json.loads((DATA_DIR / "registry_index.json").read_text())
    assert index["sha256"] == hashlib.sha256(raw).hexdigest()
    assert index["data_version"] == json.loads(raw)["data_version"]


def test_no_repair_issue_is_created_for_an_accepted_candidate():
    raw, index = _candidate()
    with (
        patch.object(rs.ir, "async_create_issue") as create,
        patch(REPRIME, new=AsyncMock()),
    ):
        assert asyncio.run(
            rs.async_check_registry_update(
                _hass(), _Cache(), _session(raw, index), lambda: NOW
            )
        )
    create.assert_not_called()


@pytest.mark.parametrize("option", [True, False])
def test_leftover_repair_issue_is_deleted_at_startup(option):
    hass = _hass()
    entry = MagicMock()
    entry.options = {const.CONF_REGISTRY_REMOTE_UPDATE: option}
    with patch.object(rs.ir, "async_delete_issue") as delete:
        unsub = rs.async_setup_registry_update(hass, entry)
    delete.assert_called_once_with(hass, const.DOMAIN, "registry_update_available")
    unsub()
    if entry.async_create_background_task.call_args:
        entry.async_create_background_task.call_args.args[1].close()


def test_accepted_candidate_is_mirrored_for_the_sensor():
    hass = SimpleNamespace(
        data={}, async_add_executor_job=AsyncMock(side_effect=lambda f, *a: f(*a))
    )
    hass.config_entries = MagicMock()
    hass.config_entries.async_get_entry.return_value = None
    raw, index = _candidate()
    with patch(REPRIME, new=AsyncMock()):
        asyncio.run(
            rs.async_check_registry_update(
                hass, _Cache(), _session(raw, index), lambda: NOW
            )
        )
    assert candidate_version(hass, _Cache().entry_id) == 3


def test_option_defaults_to_off():
    assert const.DEFAULT_REGISTRY_REMOTE_UPDATE is False


def test_option_off_makes_no_network_call_and_no_timer():
    hass = MagicMock()
    entry = SimpleNamespace(
        options={}, entry_id="e1", async_create_background_task=MagicMock()
    )
    with (
        patch.object(rs, "async_get_clientsession") as sess,
        patch.object(rs, "async_track_time_interval") as track,
        patch.object(rs, "RegistryCache") as cache,
    ):
        unsub = rs.async_setup_registry_update(hass, entry)
        unsub()
    sess.assert_not_called()
    track.assert_not_called()
    cache.assert_not_called()
    entry.async_create_background_task.assert_not_called()
    hass.assert_not_called()


def test_option_on_schedules_a_daily_check():
    hass = MagicMock()
    entry = SimpleNamespace(
        options={const.CONF_REGISTRY_REMOTE_UPDATE: True},
        entry_id="e1",
        async_create_background_task=MagicMock(),
    )
    with (
        patch.object(rs, "async_track_time_interval") as track,
        patch.object(rs, "RegistryCache"),
    ):
        rs.async_setup_registry_update(hass, entry)
    assert track.call_args.args[2] == rs.CHECK_INTERVAL
    entry.async_create_background_task.call_args.args[1].close()


async def test_valid_update_is_cached_and_applied_by_the_reprime():
    raw, index = _candidate()
    session, cache = _session(raw, index), _Cache()
    with (
        patch.object(rs.ir, "async_create_issue") as create,
        patch(REPRIME, new=AsyncMock()) as reprime,
    ):
        assert await rs.async_check_registry_update(
            _hass(), cache, session, lambda: NOW
        )
    assert session.calls == [const.REGISTRY_INDEX_URL, const.REGISTRY_DATA_URL]
    assert cache.state["candidate_version"] == 3
    assert cache.state["candidate"]["data_version"] == 3
    assert cache.state["candidate_raw"] == raw.decode()
    assert cache.state["candidate_sha256"] == hashlib.sha256(raw).hexdigest()
    reprime.assert_awaited_once()
    assert reprime.await_args.args[1] == cache.entry_id
    create.assert_not_called()


async def test_no_reprime_for_a_rejected_or_failed_update():
    raw, index = _candidate(mutate=lambda d: d.update(schema_version=99))
    with patch(REPRIME, new=AsyncMock()) as reprime:
        await rs.async_check_registry_update(
            _hass(), _Cache(), _session(raw, index), lambda: NOW
        )
        failing = _Session({const.REGISTRY_INDEX_URL: TimeoutError()})
        await rs.async_check_registry_update(_hass(), _Cache(), failing, lambda: NOW)
    reprime.assert_not_awaited()


async def test_failed_download_keeps_the_last_good_cache():
    raw, index = _candidate()
    cache = _Cache()
    with patch.object(rs.ir, "async_create_issue"), patch(REPRIME, new=AsyncMock()):
        await rs.async_check_registry_update(
            _hass(), cache, _session(raw, index), NOW_FN
        )
        good = {k: v for k, v in cache.state.items() if k != "last_attempt"}
        later = lambda: datetime(2026, 12, 13, 8, 0, tzinfo=UTC)  # noqa: E731
        failing = _Session({const.REGISTRY_INDEX_URL: TimeoutError()})
        await rs.async_check_registry_update(_hass(), cache, failing, later)
        bad_raw, bad_index = _candidate(mutate=lambda d: d.update(schema_version=99))
        later2 = lambda: datetime(2026, 12, 14, 8, 0, tzinfo=UTC)  # noqa: E731
        await rs.async_check_registry_update(
            _hass(), cache, _session(bad_raw, bad_index), later2
        )
    for key, value in good.items():
        if key != "fetched_at":
            assert cache.state[key] == value
    assert cache.state["candidate_raw"] == raw.decode()


def test_load_cached_round_trips_and_names_the_reason():
    raw, _ = _candidate(version=3)
    digest = hashlib.sha256(raw).hexdigest()
    record = {
        "candidate_version": 3,
        "candidate_raw": raw.decode(),
        "candidate_sha256": digest,
    }
    bundled = rs.load_bundled()
    today = NOW.date()
    registry, state = rs.load_cached(record, bundled, today)
    assert registry.data_version == 3 and state.source == "cached"
    assert rs.load_cached({}, bundled, today) == rs.CACHE_ABSENT
    assert (
        rs.load_cached({**record, "candidate_sha256": "0" * 64}, bundled, today)
        == rs.CACHE_HASH_MISMATCH
    )
    assert (
        rs.load_cached({**record, "candidate_version": 4}, bundled, today)
        == rs.CACHE_CORRUPT
    )
    stale, _ = _candidate(version=1)
    old = {
        "candidate_version": 1,
        "candidate_raw": stale.decode(),
        "candidate_sha256": hashlib.sha256(stale).hexdigest(),
    }
    assert rs.load_cached(old, bundled, today) == rs.CACHE_STALE


async def test_invalid_update_is_ignored_and_bundled_stays():
    raw, index = _candidate(mutate=lambda d: d.update(schema_version=99))
    session, cache = _session(raw, index), _Cache()
    with patch.object(rs.ir, "async_create_issue") as create:
        assert not await rs.async_check_registry_update(
            _hass(), cache, session, lambda: NOW
        )
    create.assert_not_called()
    assert "candidate" not in cache.state


async def test_duplicate_kind_and_condition_is_refused():
    def dup(d):
        comps = d["profiles"][0]["components"]
        comps.append(dict(comps[0]))

    raw, index = _candidate(mutate=dup)
    session, cache = _session(raw, index), _Cache()
    with patch.object(rs.ir, "async_create_issue") as create:
        assert not await rs.async_check_registry_update(
            _hass(), cache, session, lambda: NOW
        )
    create.assert_not_called()
    assert "candidate" not in cache.state


async def test_hash_mismatch_is_ignored():
    raw, _index = _candidate()
    bad = json.dumps({"data_version": 3, "sha256": "0" * 64}).encode()
    session, cache = _session(raw, bad), _Cache()
    with patch.object(rs.ir, "async_create_issue") as create:
        assert not await rs.async_check_registry_update(
            _hass(), cache, session, lambda: NOW
        )
    create.assert_not_called()


async def test_stale_version_is_ignored():
    raw, index = _candidate(version=1)
    with patch.object(rs.ir, "async_create_issue") as create:
        assert not await rs.async_check_registry_update(
            _hass(), _Cache(), _session(raw, index), lambda: NOW
        )
    create.assert_not_called()


async def test_one_attempt_per_day_even_after_failure():
    session = _Session({const.REGISTRY_INDEX_URL: TimeoutError()})
    cache = _Cache()
    assert not await rs.async_check_registry_update(
        _hass(), cache, session, lambda: NOW
    )
    assert not await rs.async_check_registry_update(
        _hass(), cache, session, lambda: NOW
    )
    assert session.calls == [const.REGISTRY_INDEX_URL]


async def test_oversize_body_is_refused():
    big = b"x" * (MAX_UPDATE_BYTES + 1)
    resp = _Resp(big, length=None)  # no Content-Length: the read cap must hold
    session = _Session({const.REGISTRY_DATA_URL: resp})
    assert (
        await rs._get_bytes(session, const.REGISTRY_DATA_URL, MAX_UPDATE_BYTES) is None
    )
    declared = _Session(
        {const.REGISTRY_DATA_URL: _Resp(b"x", length=MAX_UPDATE_BYTES + 1)}
    )
    assert (
        await rs._get_bytes(declared, const.REGISTRY_DATA_URL, MAX_UPDATE_BYTES) is None
    )


async def test_non_https_or_foreign_host_is_never_requested():
    session = _Session({})
    for url in ("http://raw.githubusercontent.com/x", "https://example.invalid/x"):
        assert await rs._get_bytes(session, url, 10) is None
    assert session.calls == []


async def test_non_200_is_refused():
    session = _Session({const.REGISTRY_DATA_URL: _Resp(b"{}", status=404)})
    assert await rs._get_bytes(session, const.REGISTRY_DATA_URL, 100) is None


def test_fetch_timeout_is_set():
    assert 0 < rs.FETCH_TIMEOUT_S <= 30


@pytest.mark.parametrize("raw", [b"", b"[]", b'{"data_version": true, "sha256": "a"}'])
def test_bad_index_is_rejected(raw):
    assert rs._parse_index(raw) is None


# --- auto-confirm after an accepted update (through the real call site) ------

_LOAD_REGISTRY = (
    "custom_components.alpha_ems_manager.ems_runtime.registry_notice"
    ".async_load_registry"
)


def _applied_catalogue(new_markup: float):
    from datetime import date

    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        Component,
        Profile,
        Registry,
        Source,
    )

    def comp(value, confirmed=False):
        return Component(
            "purchase_markup", value, "eur_per_kwh", True, None, confirmed, None
        )

    def prof(version, start, end, markup):
        return Profile(
            "sup",
            "con",
            start,
            end,
            version,
            Source("https://example.invalid/a", date(2026, 1, 1), None),
            "quarter",
            "unknown",
            (comp(markup),),
        )

    return Registry(
        1,
        3,
        datetime(2026, 12, 1, tzinfo=UTC),
        (
            prof(1, date(2026, 1, 1), date(2026, 12, 1), 0.02),
            prof(2, date(2026, 12, 1), None, new_markup),
        ),
    )


async def _accepted_update(hass, new_markup: float, cache_state=None):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        ProfileConfirmation,
        UserTerms,
    )
    from custom_components.alpha_ems_manager.ems_runtime import (
        tariff_auto_confirm as ac,
    )
    from custom_components.alpha_ems_manager.ems_runtime.tariff_applied import (
        last_applied,
    )

    terms = UserTerms(
        confirmations=(
            ProfileConfirmation(1, date(2026, 1, 1), frozenset({"purchase_markup"})),
        )
    )
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        options={
            const.CONF_SUPPLIER_ID: "sup",
            const.CONF_CONTRACT_ID: "con",
            const.CONF_USER_TERMS: terms.to_dict(),
        },
    )
    entry.add_to_hass(hass)
    cache = rs.RegistryCache(hass, entry.entry_id)
    if cache_state:
        await cache.async_save(cache_state)
    raw, index = _candidate()
    registry = _applied_catalogue(new_markup)
    with (
        patch.object(rs.ir, "async_create_issue"),
        patch(REPRIME, new=AsyncMock()),
        patch(_LOAD_REGISTRY, new=AsyncMock(return_value=registry)),
        patch.object(
            ac.dt_util, "now", return_value=datetime(2026, 12, 20, 9, tzinfo=UTC)
        ),
    ):
        assert await rs.async_check_registry_update(
            hass, cache, _session(raw, index), lambda: NOW
        )
    confirmed = [
        c["version"] for c in entry.options[const.CONF_USER_TERMS]["confirmations"]
    ]
    return confirmed, last_applied(hass, entry.entry_id), cache


async def test_accepted_update_auto_confirms_a_same_terms_period(hass):
    confirmed, record, cache = await _accepted_update(hass, 0.02)
    assert confirmed == [1, 2]
    assert record is not None and record["version"] == 2
    assert record["catalogue_data_version"] == 3
    assert (await cache.async_load())["last_applied"] == record


async def test_accepted_update_leaves_a_materially_different_period(hass):
    confirmed, record, cache = await _accepted_update(hass, 0.05)
    assert confirmed == [1]
    # Only the user's own confirmation is recorded, never the catalogue period.
    assert record is not None and record["source"] == "user_confirmed"
    assert "version" not in record and "valid_from" not in record
    assert (await cache.async_load())["last_applied"] == record


async def test_candidate_save_keeps_last_applied(hass):
    kept = {"version": 1, "applied_at": "2026-06-01T00:00:00+00:00"}
    _, _, cache = await _accepted_update(hass, 0.05, {"last_applied": kept})
    state = await cache.async_load()
    assert state["last_applied"] == kept
    assert state["candidate_version"] == 3
