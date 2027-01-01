"""beta.61 -> beta.62: unique_ids, learned Stores and options survive migration.

A synthetic beta.61 entry (2.5) with learned Stores is migrated through
``async_migrate_entry``. Everything is invented (``tests/fixtures/beta61``).

Learned domain -> Store key (all ``alpha_ems_manager.<entry_id>.<suffix>``):

=========================  =============================  =====================
Learned domain             Key constant                   Holder
=========================  =============================  =====================
load models, thermal/COP   ``STORAGE_KEY_TEMPLATE``       ``LearningStore``
forecast scoring           ``FORECAST_INDEX_KEY_TEMPLATE``  forecast index
learned EMS state          ``EMS_STORAGE_KEY``            ``EmsLearnedStore``
outage reserve evidence    ``OUTAGE_STORAGE_KEY``         outage store
shadow ledger              ``LEDGER_STORAGE_KEY``         ledger store
published prices           ``PRICE_STORAGE_KEY``          price store
runtime (balance, cursor)  ``RUNTIME_STORAGE_KEY``        runtime store
=========================  =============================  =====================
"""

from __future__ import annotations

import copy
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_migrate_entry
from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
    EMS_STORAGE_KEY,
    FORECAST_INDEX_KEY_TEMPLATE,
    LEDGER_STORAGE_KEY,
    PRICE_STORAGE_KEY,
    RUNTIME_STORAGE_KEY,
    SELECT_CONTROL_MODE,
    SENSOR_CONTROL_STATE,
    STORAGE_KEY_TEMPLATE,
)
from custom_components.alpha_ems_manager.ems.outage.store import OUTAGE_STORAGE_KEY
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from custom_components.alpha_ems_manager.migration import (
    map_ev_control_stage,
    map_permit_options,
)
from custom_components.alpha_ems_manager.sensor_provider import (
    REASON_SUPPLIER_UNCONFIRMED,
    REASON_SUPPLIER_UNRESOLVED,
    price_unavailable_reason,
)
from tests.fixtures.beta61 import entry as fx
from tests.fixtures.beta61 import stores as fs

STORE_BUILDERS = {
    STORAGE_KEY_TEMPLATE: fs.learning,
    FORECAST_INDEX_KEY_TEMPLATE: fs.forecast_index,
    EMS_STORAGE_KEY: fs.ems,
    OUTAGE_STORAGE_KEY: fs.outage,
    LEDGER_STORAGE_KEY: fs.ledger,
    PRICE_STORAGE_KEY: fs.prices,
    RUNTIME_STORAGE_KEY: fs.runtime,
}
#: Retired option keys; the 2.7 step moves them (value kept) into this container.
RETIRED = ("ev_label", "boiler_control_confirmed")
#: Moved by the 2.13 step; it records nothing in ``migration_backup``.
RETIRED_2_13 = ("control_horizon_minutes",)


def _entry(hass, *, minor=fx.MINOR_VERSION, options=None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=fx.TITLE,
        entry_id=fx.ENTRY_ID,
        data=dict(fx.DATA),
        options=dict(fx.OPTIONS if options is None else options),
        version=fx.VERSION,
        minor_version=minor,
    )
    entry.add_to_hass(hass)
    return entry


def _seed_stores(hass_storage: dict) -> dict[str, dict]:
    keys = {}
    for template, build in STORE_BUILDERS.items():
        key = template.format(entry_id=fx.ENTRY_ID)
        hass_storage[key] = build(key)
        keys[key] = copy.deepcopy(hass_storage[key])
    return keys


def _seed_registry(hass, entry) -> dict[str, str]:
    registry = er.async_get(hass)
    for platform, key, object_id in (
        ("select", SELECT_CONTROL_MODE, "test_ems_control_mode"),
        ("sensor", SENSOR_CONTROL_STATE, "test_ems_control_state"),
    ):
        registry.async_get_or_create(
            platform,
            DOMAIN,
            f"{fx.ENTRY_ID}_{key}",
            config_entry=entry,
            suggested_object_id=object_id,
        )
    return {e.unique_id: e.entity_id for e in registry.entities.values()}


def _state(hass, entry, hass_storage) -> dict:
    return {
        "registry": {
            e.unique_id: e.entity_id for e in er.async_get(hass).entities.values()
        },
        "stores": copy.deepcopy(hass_storage),
        "data": dict(entry.data),
        "options": copy.deepcopy(dict(entry.options)),
        "version": (entry.version, entry.minor_version),
    }


def test_store_key_constants_are_per_entry_keys() -> None:
    assert len(STORE_BUILDERS) == 7
    for template in STORE_BUILDERS:
        assert template.format(entry_id="X").startswith(f"{DOMAIN}.X.")


async def test_unique_ids_and_stores_survive(hass: HomeAssistant, hass_storage) -> None:
    entry = _entry(hass)
    before_ids = _seed_registry(hass, entry)
    before_stores = _seed_stores(hass_storage)
    assert len(before_ids) == 2

    assert await async_migrate_entry(hass, entry) is True

    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    after_ids = {e.unique_id: e.entity_id for e in er.async_get(hass).entities.values()}
    assert after_ids == before_ids
    assert hass_storage == before_stores
    assert dict(entry.data) == fx.DATA


async def test_options_kept_and_obsolete_keys_only_when_mapped(
    hass: HomeAssistant, hass_storage
) -> None:
    entry = _entry(hass)
    assert await async_migrate_entry(hass, entry) is True
    options = dict(entry.options)
    # Kept options are unchanged.
    for key in ("steering", "custom_note"):
        assert options[key] == fx.OPTIONS[key]
    # Retired keys leave the top level only into their recorded container,
    # with the value kept; nothing is dropped without a mapping.
    for key in RETIRED:
        assert key not in options
        assert options["_retired_options"][key] == fx.OPTIONS[key]
    for key in RETIRED_2_13:
        assert key not in options
        assert options["_retired_options"][key] == fx.OPTIONS[key]
    dropped = options["migration_backup"]["dropped"]
    assert {(d["key"], d["target"]) for d in dropped} == {
        (key, "_retired_options") for key in RETIRED
    }
    assert {d["key"]: d["value"] for d in dropped} == {
        key: fx.OPTIONS[key] for key in RETIRED
    }
    # Every other key is still there.
    # The 2.9 step adds the per-device permits (#1921) next to ``value_origin``
    # and defaults the EV shadow gate (#3522).
    added = (
        {"_retired_options", "migration_backup", "value_origin"}
        | set(map_permit_options({}))
        | set(map_ev_control_stage({}))
        | {"inverter_ac_max_kw", "inverter_model", "boiler_comfort_c"}
    )
    assert set(options) - added == {
        k for k in fx.OPTIONS if k not in RETIRED and k not in RETIRED_2_13
    }


async def test_key_mapping_removes_only_mapped_keys(hass: HomeAssistant) -> None:
    from custom_components.alpha_ems_manager import migration

    entry = _entry(hass, options={**fx.OPTIONS, "old_key": 1, "other_old_key": 2})
    with patch.dict(
        migration.KEY_MAPPING, {"old_key": "new_key", "other_old_key": None}
    ):
        assert await async_migrate_entry(hass, entry) is True
    assert entry.options["new_key"] == 1
    assert "old_key" not in entry.options and "other_old_key" not in entry.options
    assert entry.options["custom_note"] == fx.OPTIONS["custom_note"]


async def test_second_run_is_a_no_op(hass: HomeAssistant, hass_storage) -> None:
    entry = _entry(hass)
    _seed_registry(hass, entry)
    _seed_stores(hass_storage)
    assert await async_migrate_entry(hass, entry) is True
    first = _state(hass, entry, hass_storage)

    assert await async_migrate_entry(hass, entry) is True
    assert _state(hass, entry, hass_storage) == first

    # Forcing the 2.5 step again on the migrated entry keeps one marker and options.
    from custom_components.alpha_ems_manager import _migrate_2_5_to_2_6

    _migrate_2_5_to_2_6(hass, entry)
    assert dict(entry.options) == first["options"]
    assert hass_storage == first["stores"]


async def test_minor_9_entry_is_not_modified(hass: HomeAssistant, hass_storage) -> None:
    entry = _entry(hass, minor=CONFIG_ENTRY_MINOR_VERSION)
    _seed_registry(hass, entry)
    _seed_stores(hass_storage)
    before = _state(hass, entry, hass_storage)
    assert await async_migrate_entry(hass, entry) is True
    assert _state(hass, entry, hass_storage) == before
    assert "migration_backup" not in entry.options


def _config_from(entry) -> SimpleNamespace:
    return SimpleNamespace(
        supplier_id=entry.options.get("supplier_id", ""),
        contract_id=entry.options.get("contract_id", ""),
        user_terms=entry.options.get("user_terms") or {},
        tariff_rules_from=entry.options.get("tariff_rules_from", ""),
    )


async def test_unconfirmed_supplier_is_explained_after_upgrade(
    hass: HomeAssistant,
) -> None:
    """A supplier without ``confirmed_profile_version`` is never silently unknown.

    After the upgrade the entry must either resolve to a working profile or the
    user must get the ``supplier_unconfirmed`` (or ``supplier_unresolved``) reason.
    The unconfirmed supplier is explained through that reason only (D-0314: no
    repair issue); an unresolved supplier keeps its price repair issue.
    """
    entry = _entry(hass, options={**fx.OPTIONS, **fx.SUPPLIER_OPTIONS})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.options["supplier_id"] == "test-supplier"  # kept by the migration

    coordinator = SimpleNamespace(
        hass=hass,
        entry=entry,
        config=_config_from(entry),
        price_store=object(),
        price_service=object(),
        priced_quarters_error=None,
        tariff_rules_missing=False,
    )
    with patch.object(
        registry_notice.dt_util, "now", return_value=_Now(date(2026, 12, 14))
    ):
        resolution = registry_notice.resolve_supplier(coordinator.config)
        reason = price_unavailable_reason(coordinator)
        registry_notice.sync_price_supplier_issue(coordinator)
    working = resolution is not None and resolution.profile is not None
    registry_notice.sync_registry_issue(coordinator)
    registry = ir.async_get(hass)
    price_issue = registry.async_get_issue(
        DOMAIN, f"price_supplier_unresolved_{entry.entry_id}"
    )
    leftover = [i for i in registry.issues.values() if i.domain == DOMAIN]
    if working:
        assert reason not in (REASON_SUPPLIER_UNRESOLVED, REASON_SUPPLIER_UNCONFIRMED)
    elif resolution is not None and resolution.needs_confirmation:
        assert reason == REASON_SUPPLIER_UNCONFIRMED
        assert price_issue is None
        assert leftover == []  # explained by the reason, no repair issue (D-0314)
    else:
        assert reason == REASON_SUPPLIER_UNRESOLVED
        assert price_issue is not None


class _Now:
    def __init__(self, day: date) -> None:
        self._day = day

    def date(self) -> date:
        return self._day


async def test_permit_boiler_derived_from_legacy_flag_never_overwritten(
    hass: HomeAssistant, hass_storage
) -> None:
    old = {k: v for k, v in fx.OPTIONS.items() if k != "permit_boiler"}
    entry = _entry(hass, options={**old, "boiler_control_enabled": True})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.options["permit_boiler"] is True

    kept = _entry(
        hass, options={**old, "boiler_control_enabled": False, "permit_boiler": True}
    )
    assert await async_migrate_entry(hass, kept) is True
    assert kept.options["permit_boiler"] is True

    assert (
        map_permit_options({"permit_boiler": False, "boiler_control_enabled": True})[
            "permit_boiler"
        ]
        is False
    )
