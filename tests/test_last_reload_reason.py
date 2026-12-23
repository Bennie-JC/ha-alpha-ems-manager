"""last_reload_reason: why the entry was last unloaded and set up (names only)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components import alpha_ems_manager as integ
from custom_components.alpha_ems_manager.const import LAST_RELOAD_REASON_DATA_KEY
from custom_components.alpha_ems_manager.reload_reason import (
    build_record,
    changed_keys,
    valid_record,
)

ENTRY = "entry-1"
T0 = datetime(2027, 1, 5, 10, 0, 0, tzinfo=UTC)


def test_changed_keys_are_sorted_names_over_options_and_data():
    old = ({"b": 1, "a": 1, "same": 0}, {"d": 1})
    new = ({"b": 2, "c": 9, "same": 0}, {"d": 2})
    assert changed_keys(old, new) == ["a", "b", "c", "d"]
    assert changed_keys(old, old) == []
    # The migration backup is never exported, not even by key name.
    assert changed_keys(({}, {}), ({"migration_backup": {"x": 1}}, {})) == []


def test_record_never_holds_values_and_keys_only_for_options_update():
    rec = build_record("options_update", T0, ["z", "a"])
    assert rec == {
        "reason": "options_update",
        "changed_keys": ["a", "z"],
        "at": T0.isoformat(),
        "start": "cold",
    }
    assert build_record("entry_reload", T0, ["a"])["changed_keys"] == []


def test_valid_record_rejects_unknown_reason_and_bad_timestamp():
    good = build_record("ha_stop", T0)
    assert valid_record(good) == good
    assert valid_record({**good, "reason": "crash"}) is None
    assert valid_record({**good, "at": "not a date"}) is None
    assert valid_record({**good, "at": None}) is None
    assert valid_record(None) is None
    assert valid_record("ha_stop") is None


async def test_listener_stores_the_changed_key_names_before_the_reload():
    entry = SimpleNamespace(options={"a": 1, "secret": "x"}, data={"d": 1})
    hass = SimpleNamespace(data={})
    entry.entry_id = ENTRY
    listener = integ._reload_unless_mode_only(dict(entry.options), dict(entry.data))
    seen_at_reload = {}

    async def _reload(h, e):
        seen_at_reload.update(h.data[LAST_RELOAD_REASON_DATA_KEY][ENTRY])

    with patch.object(integ, "async_reload_entry", side_effect=_reload):
        entry.options = {"a": 2, "secret": "x", "control_mode": "trial"}
        await listener(hass, entry)
    assert seen_at_reload["reason"] == "options_update"
    assert seen_at_reload["changed_keys"] == ["a"]
    assert "x" not in str(seen_at_reload)


async def test_mode_only_change_records_nothing():
    entry = SimpleNamespace(entry_id=ENTRY, options={"a": 1}, data={})
    hass = SimpleNamespace(data={})
    listener = integ._reload_unless_mode_only({"a": 1}, {})
    with patch.object(integ, "async_reload_entry") as reload:
        entry.options = {"a": 1, "control_mode": "trial"}
        await listener(hass, entry)
    reload.assert_not_called()
    assert LAST_RELOAD_REASON_DATA_KEY not in hass.data


async def _unload(data, stopping=False):
    coordinator = MagicMock()
    for name in (
        "async_shutdown",
        "async_release_financial_reserve",
        "async_keep_financial_reserve",
        "async_shutdown_store",
    ):
        setattr(coordinator, name, AsyncMock())
    coordinator.net_return_store = None
    coordinator.price_store = None
    entry = SimpleNamespace(entry_id=ENTRY, runtime_data=coordinator, disabled_by=None)
    hass = MagicMock()
    hass.data = data
    hass.is_stopping = stopping
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    hass.config_entries.async_loaded_entries.return_value = [entry]
    with (
        patch.object(integ, "async_unregister_services"),
        patch.object(integ, "clear_owner_issues"),
        patch.object(integ, "clear_health_issues"),
        patch.object(integ, "clear_dashboard_issue"),
        patch.object(integ, "clear_deprecation_issues"),
        patch(
            "custom_components.alpha_ems_manager.ems_runtime.registry_notice."
            "clear_price_supplier_issue"
        ),
        patch(
            "custom_components.alpha_ems_manager.ems_runtime.device_functions."
            "clear_device_function_issues"
        ),
        patch.object(integ, "async_save_reload_reason", AsyncMock()) as saved,
    ):
        assert await integ.async_unload_entry(hass, entry) is True
    return hass, entry, saved


async def test_unload_names_entry_reload_ha_stop_or_keeps_the_pending_record():
    hass, _, _ = await _unload({})
    assert hass.data[LAST_RELOAD_REASON_DATA_KEY][ENTRY]["reason"] == "entry_reload"
    hass, _, _ = await _unload({}, stopping=True)
    assert hass.data[LAST_RELOAD_REASON_DATA_KEY][ENTRY]["reason"] == "ha_stop"
    pending = build_record("options_update", T0, ["a"])
    hass, _, _ = await _unload({LAST_RELOAD_REASON_DATA_KEY: {ENTRY: pending}}, True)
    assert hass.data[LAST_RELOAD_REASON_DATA_KEY][ENTRY] == pending


async def test_unload_persists_the_decided_reason_in_the_restart_marker():
    """The real unload hands the decided record to the persisted writer."""
    hass, _, saved = await _unload({})
    saved.assert_awaited_once_with(
        hass, ENTRY, hass.data[LAST_RELOAD_REASON_DATA_KEY][ENTRY]
    )
    assert saved.await_args.args[2]["reason"] == "entry_reload"

    hass, _, saved = await _unload({}, stopping=True)
    assert saved.await_args.args[2]["reason"] == "ha_stop"

    pending = build_record("options_update", T0, ["a", "b"])
    hass, _, saved = await _unload({LAST_RELOAD_REASON_DATA_KEY: {ENTRY: pending}})
    saved.assert_awaited_once_with(hass, ENTRY, pending)
    assert saved.await_args.args[2]["changed_keys"] == ["a", "b"]


async def test_a_failing_record_write_never_breaks_the_unload():
    class _Broken(dict):
        def setdefault(self, *a):
            if a[0] == LAST_RELOAD_REASON_DATA_KEY:
                raise RuntimeError("boom")
            return super().setdefault(*a)

    hass, _, _ = await _unload(_Broken())
    assert hass is not None


async def test_consume_gives_warm_with_the_unload_reason_else_cold_startup():
    pending = build_record("options_update", T0, ["a"])
    hass = SimpleNamespace(data={LAST_RELOAD_REASON_DATA_KEY: {ENTRY: pending}})
    entry = SimpleNamespace(entry_id=ENTRY)
    with (
        patch.object(integ, "async_save_reload_reason", AsyncMock()),
        patch.object(integ, "async_load_reload_reason", AsyncMock(return_value=None)),
    ):
        rec = await integ._consume_reload_reason(hass, entry)
    assert (rec["reason"], rec["changed_keys"], rec["start"]) == (
        "options_update",
        ["a"],
        "warm",
    )
    assert ENTRY not in hass.data[LAST_RELOAD_REASON_DATA_KEY]
    again = await integ._consume_reload_reason(hass, entry)
    assert (again["reason"], again["start"]) == ("startup", "cold")
    hass.data[LAST_RELOAD_REASON_DATA_KEY][ENTRY] = {"reason": "bogus", "at": "x"}
    assert (await integ._consume_reload_reason(hass, entry))["reason"] == "startup"
