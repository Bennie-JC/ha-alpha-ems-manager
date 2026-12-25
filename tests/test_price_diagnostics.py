"""The price block in a diagnostics download.

Bounded, and honest about what each figure is. Three distinctions the block is
built to preserve, because a support request that loses any of them is unreadable:

* a capability probed **now** against one recorded at the last refresh -- printing
  a stale capability beside live readings is what made an earlier defect look
  like a self-contradiction;
* the next day being unpublished against the next day being broken;
* a reconstructed export figure against a published one.
"""

from __future__ import annotations

import copy
import dataclasses
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import (
    CONF_FRANK_ENTRY_ID,
    PRICE_CROSS_CHECK_AGREES,
    PRICE_EXPORT_BASIS_ADJUSTMENT,
    PRICE_MAPPING_VERSION,
    PRICE_TOMORROW_NOT_PUBLISHED,
    PRICE_UNAVAILABLE_ENTITY_MISSING,
)
from custom_components.alpha_ems_manager.coordinator import (
    AlphaEmsCoordinator,
    SourceConfig,
)
from custom_components.alpha_ems_manager.diagnostics import (
    REASON_NOT_BUILT,
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.prices.types import PriceDay
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.ems_runtime import registry_notice

from .conftest import FakeFrank
from .forecast_helpers import NORMAL, frozen, local
from .frank_capture import SYNTHETIC_FEED_IN_ADJUSTMENT, synthetic_day
from .test_price_capability import TOMORROW, drive

pytestmark = pytest.mark.usefixtures("supplier_price_path")


async def download(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    """Return the price block of a diagnostics download, on the driven day.

    The clock is pinned because the block reports *today*, and a download taken
    at the real wall clock would look up a civil day the refresh never built --
    reporting "not built" for a series that is sitting right there.
    """
    with frozen(local(NORMAL, 9, 6)):
        payload = await async_get_config_entry_diagnostics(hass, entry)
    return payload["price"]


async def test_the_block_reports_both_days_and_the_horizon(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """Counts, coverage, edges and the horizon -- and no series."""
    coordinator = setup_integration.runtime_data
    frank.publish(today=synthetic_day(NORMAL), tomorrow=synthetic_day(TOMORROW))
    await drive(coordinator, hour=9)

    price = await download(hass, setup_integration)

    assert price["entry_selected"] is True
    assert price["today"]["available"] is True
    assert price["today"]["intervals_known"] == 96
    assert price["today"]["coverage"] == 1.0
    assert price["today"]["economic_price_horizon_end"] is not None
    assert price["tomorrow"]["available"] is True
    assert price["mapping"]["blocks_received"] == 192
    assert price["provenance"]["mapping_version"] == PRICE_MAPPING_VERSION


async def test_the_unpublished_next_day_is_not_shown_as_a_fault(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """The whole reason the reason taxonomy exists, visible in the download.

    Somebody reading a support request at ten in the morning must be able to see
    that the next day being absent is the source working as designed.
    """
    coordinator = setup_integration.runtime_data
    frank.publish(today=synthetic_day(NORMAL), tomorrow=None)
    await drive(coordinator, hour=9)

    price = await download(hass, setup_integration)

    assert price["capability"]["usable"] is True
    assert price["capability"]["unavailable_reason"] is None
    assert price["today"]["available"] is True
    assert price["today"]["tomorrow_reason"] == PRICE_TOMORROW_NOT_PUBLISHED
    # Frank path: the next-day pair carries the Frank reason, per target day.
    assert price["today"]["next_day_available"] is False
    assert price["today"]["next_day_reason"] == PRICE_TOMORROW_NOT_PUBLISHED
    assert price["tomorrow"]["next_day_available"] is False


async def test_the_capability_is_probed_now_and_also_recorded(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """Two instants, labelled as two instants.

    An earlier release printed one capability computed at download time beside a
    forecast block carrying a snapshot from a refresh fifteen minutes earlier, and
    the two disagreed. Both are still reported -- that is useful -- but they are
    now named for what they are.
    """
    coordinator = setup_integration.runtime_data
    await drive(coordinator, hour=9)

    price = await download(hass, setup_integration)
    assert price["capability"]["usable"] is True
    assert price["capability_at_last_refresh"]["usable"] is True

    # The entities go away after the refresh. The live probe notices; the
    # recorded one still describes the instant it was taken.
    registry_ids = list(frank.entity_ids.values())
    for entity_id in registry_ids:
        hass.states.async_remove(entity_id)
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    for entity_id in registry_ids:
        registry.async_remove(entity_id)

    price = await download(hass, setup_integration)
    assert price["capability"]["usable"] is False
    assert price["capability"]["unavailable_reason"] == PRICE_UNAVAILABLE_ENTITY_MISSING
    assert price["capability_at_last_refresh"]["usable"] is True


async def test_the_options_are_reported_with_their_provenance(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """The two figures the export reconstruction depends on, and their origin."""
    coordinator = setup_integration.runtime_data
    await drive(coordinator, hour=9)

    price = await download(hass, setup_integration)

    assert price["options"]["readable"] is True
    assert price["options"]["feed_in_adjustment"] == SYNTHETIC_FEED_IN_ADJUSTMENT
    assert price["options"]["apply_feed_in_vat"] is False
    assert "never duplicated" in price["options"]["note"]


async def test_the_cross_check_result_is_reported(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """Agreement with the source's own two figures, and the figures themselves."""
    coordinator = setup_integration.runtime_data
    blocks = synthetic_day(NORMAL)
    active = blocks[9 * 4]
    frank.publish(
        today=blocks,
        tomorrow=None,
        current_price=active["total_price_eur_kwh"],
        current_return_price=round(
            active["market_price"] + SYNTHETIC_FEED_IN_ADJUSTMENT, 6
        ),
    )
    await drive(coordinator, hour=9)

    price = await download(hass, setup_integration)

    assert price["provenance"]["import_cross_check"] == PRICE_CROSS_CHECK_AGREES
    assert price["provenance"]["export_cross_check"] == PRICE_CROSS_CHECK_AGREES
    assert price["provenance"]["cross_check_status"] == "ran"
    assert price["provenance"]["cross_check_reason"] is None
    assert price["provenance"]["cross_check_compared"] == 2
    assert price["provenance"]["cross_check_max_deviation_eur_kwh"] is not None
    derived = price["derived_source_data"]
    assert derived["current_import_eur_kwh"] == active["total_price_eur_kwh"]
    assert "never overrides" in derived["note"]


async def test_the_derived_source_entities_are_named_as_not_read(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """Zones and optimal periods are reported as refused, not silently absent.

    They are configured by margins on the *source's* entry, so consuming them
    would make this integration's behaviour depend on somebody else's thresholds.
    Saying so in the download is cheaper than someone rediscovering it.
    """
    coordinator = setup_integration.runtime_data
    await drive(coordinator, hour=9)

    price = await download(hass, setup_integration)

    assert "not read" in price["derived_source_data"]["zones_and_optimal_periods"]


async def test_the_export_basis_is_visible_beside_the_export_price(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """A reconstruction must never be readable as a published figure."""
    coordinator = setup_integration.runtime_data
    frank.publish(today=synthetic_day(NORMAL), tomorrow=None)
    await drive(coordinator, hour=9)

    price = await download(hass, setup_integration)

    assert price["today"]["export_price_available"] is True
    assert "reconstructed" in price["provenance"]["export_note"]
    assert (
        coordinator.price_forecasts[NORMAL].intervals[0].export_basis
        == PRICE_EXPORT_BASIS_ADJUSTMENT
    )


async def test_the_evidence_counts_are_reported_without_the_arrays(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """How many issuances, when, and what was flagged. Never the series."""
    coordinator = setup_integration.runtime_data
    frank.publish(today=synthetic_day(NORMAL), tomorrow=None)
    await drive(coordinator, hour=9)

    evidence = (await download(hass, setup_integration))["evidence"]

    assert evidence["issuances_today"] == 1
    assert evidence["latest_intervals_known"] == 96
    assert evidence["latest_issued_at"] is not None
    assert evidence["latest_flags"] == []
    assert "no outcome half" in evidence["note"]


async def test_the_block_carries_no_price_series_and_no_long_list(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """The sixteen-item list ceiling holds throughout, recursively.

    Ninety-six prices truncated to sixteen would be worse than absent: it would
    read as a short day rather than as a clipped payload.
    """
    coordinator = setup_integration.runtime_data
    frank.publish(today=synthetic_day(NORMAL), tomorrow=synthetic_day(TOMORROW))
    await drive(coordinator, hour=9)

    price = await download(hass, setup_integration)

    def walk(value: object, path: str = "price") -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{path}.{key}")
        elif isinstance(value, (list, tuple)):
            assert len(value) <= 16, f"{path} holds {len(value)} entries"
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")

    walk(price)

    # No key anywhere is the source's raw array. Checked by *key name*, not by
    # searching the rendered text: the resolved entity ids contain the word
    # "prices", so a substring scan fails on a correct payload.
    def keys(value: object) -> set[str]:
        if isinstance(value, dict):
            return set(value) | {k for item in value.values() for k in keys(item)}
        if isinstance(value, (list, tuple)):
            return {k for item in value for k in keys(item)}
        return set()

    assert "prices" not in keys(price)
    assert "blocks" not in keys(price)


async def test_the_block_explains_that_prices_decide_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """Readable on its own, without cross-referencing the architecture notes."""
    coordinator = setup_integration.runtime_data
    await drive(coordinator, hour=9)

    price = await download(hass, setup_integration)

    assert "calls no service at all" in price["neutrality"]
    assert "market day" in price["boundaries"]
    assert "reaches no battery decision" in price["today"]["decides_nothing"]


async def test_an_installation_with_no_price_entities_still_reports_cleanly(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """No source, no exception, and a named reason rather than an empty block."""
    coordinator = setup_integration.runtime_data
    await drive(coordinator, hour=9)

    price = await download(hass, setup_integration)

    assert price["entry_selected"] is True
    assert price["capability"]["usable"] is False
    assert price["today"]["available"] is False
    assert price["today"]["today_reason"] == PRICE_UNAVAILABLE_ENTITY_MISSING
    assert price["evidence"]["issuances_today"] == 1


async def test_the_download_survives_a_day_with_no_forecast_built(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """A day the coordinator never built reports as such rather than raising."""
    coordinator = setup_integration.runtime_data
    await drive(coordinator, hour=9)
    coordinator.price_forecasts.pop(NORMAL + timedelta(days=1), None)

    price = await download(hass, setup_integration)

    assert price["tomorrow"]["available"] is False
    assert price["tomorrow"]["unavailable_reason"] == REASON_NOT_BUILT


async def test_price_block_manual_tariff_date_is_never_missing(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """A manual date reports source override and that date."""
    import dataclasses

    coordinator = setup_integration.runtime_data
    await drive(coordinator, hour=9)
    coordinator.config = dataclasses.replace(
        coordinator.config, tariff_rules_from="2027-01-01"
    )

    rules = (await download(hass, setup_integration))["tariff_rules"]

    assert rules["rules_from"] == "2027-01-01"
    assert rules["rules_from_source"] == "override"


async def test_price_block_reports_tariff_rules(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """The tariff rules flag sits nested in the price block."""
    coordinator = setup_integration.runtime_data
    await drive(coordinator, hour=9)

    price = await download(hass, setup_integration)

    rules = price["tariff_rules"]
    assert set(rules) == {
        "rules_from",
        "rules_from_source",
        "fields",
        "fields_at_rules_from",
        "confirmed",
    }
    assert rules["rules_from_source"] == "auto"
    assert rules["rules_from"] == "2027-01-01"
    names = {f["name"]: f for f in rules["fields"]}
    assert set(names) == {
        "energy_tax_eur_kwh",
        "tax_reduction_eur_year",
        "vat",
        "netting_end",
    }
    assert all(set(f) == {"name", "status", "value"} for f in rules["fields"])
    assert isinstance(rules["confirmed"], bool)
    reg = price["tariff_registry"]
    assert set(reg) == {
        "source",
        "valid",
        "expired",
        "reason",
        "uncertain",
        "any_uncertain",
        "profile_fields",
    }
    assert isinstance(reg["uncertain"], list)
    assert reg["any_uncertain"] is bool(reg["uncertain"])
    assert isinstance(reg["valid"], bool) and isinstance(reg["expired"], bool)


# --- the own price source block -------------------------------------------------


from custom_components.alpha_ems_manager.diagnostics import (  # noqa: E402
    price_source_diagnostics,
)
from custom_components.alpha_ems_manager.ems_price_service import (  # noqa: E402
    DayStatus,
    RefreshStatus,
)

_SECRET = "s3cr3t-key-value"
_DAY = date(2026, 12, 11)
_AT = datetime(2026, 12, 11, 13, 5, tzinfo=UTC)


class _Store:
    def days(self) -> list[date]:
        return [_DAY, date(2026, 12, 12)]

    def fetched_at(self, day: date) -> datetime:
        return _AT


def _status() -> RefreshStatus:
    return RefreshStatus(
        at=_AT,
        http_calls=2,
        days=(
            DayStatus(
                _DAY,
                True,
                "energycharts",
                (("nordpool", False, "http 500"), ("energycharts", True, None)),
                "ok",
            ),
        ),
        failures=0,
    )


def test_the_price_source_block_lists_the_allow_listed_fields() -> None:
    block = price_source_diagnostics(
        _status(),
        _Store(),
        sources=("nordpool", "energycharts"),
        retention_days=30,
    )

    assert block["enabled"] is True
    assert block["next_attempt"] is None  # the status carries no next attempt
    assert block["source_order"] == ["nordpool", "energycharts"]
    assert block["last_attempt"]["nordpool"] == {
        "ok": False,
        "reason": "http 500",
        "at": "2026-12-11T13:05:00+00:00",
    }
    assert block["last_attempt"]["energycharts"]["ok"] is True
    assert block["stored_days"] == 2
    assert block["stored_range"] == {"first": "2026-12-11", "last": "2026-12-12"}
    assert block["retention_days"] == 30
    assert block["last_plausibility"] == "ok"
    assert block["fetched_at"]["2026-12-11"] == "2026-12-11T13:05:00+00:00"
    assert {"backfilled_days", "backfill_last_run", "backfill_reason"} <= set(block)
    assert block["backfilled_days"] == 0
    assert block["backfill_last_run"] is None
    assert block["backfill_reason"] is None


def test_the_price_source_block_reads_the_carried_plausibility_record() -> None:
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems_price_service import (
        PlausibilityRecord,
    )

    record = PlausibilityRecord("deviation", "energycharts", _AT, _DAY)
    bare = replace(_status(), days=(), last_plausibility=record)
    block = price_source_diagnostics(bare, _Store(), sources=("nordpool",))
    assert block["last_plausibility"] == "deviation"
    assert block["plausibility_compared_with"] == "energycharts"
    assert block["plausibility_checked_at"] == "2026-12-11T13:05:00+00:00"
    empty = price_source_diagnostics(_status(), _Store(), sources=("nordpool",))
    assert empty["plausibility_compared_with"] is None
    assert empty["plausibility_checked_at"] is None


def test_the_price_source_block_reports_the_backfill_outcome() -> None:
    backfill = SimpleNamespace(
        backfilled_days=3, last_run=_AT, reason="source_has_no_history"
    )
    block = price_source_diagnostics(None, _Store(), backfill=backfill)
    assert block["backfilled_days"] == 3
    assert block["backfill_last_run"] == "2026-12-11T13:05:00+00:00"
    assert block["backfill_reason"] == "source_has_no_history"


def test_the_price_source_block_without_a_status_or_store() -> None:
    assert price_source_diagnostics(None, None) == {"enabled": False}
    block = price_source_diagnostics(None, _Store(), sources=("nordpool",))
    assert block["last_attempt"] == {"nordpool": None}
    assert block["last_refresh_at"] is None
    assert block["next_attempt"] is None


def test_the_price_source_block_next_attempt_is_a_flat_iso_value() -> None:
    from dataclasses import replace

    when = _AT + timedelta(minutes=12)
    block = price_source_diagnostics(
        replace(_status(), next_attempt=when), _Store(), sources=("nordpool",)
    )
    assert block["next_attempt"] == "2026-12-11T13:17:00+00:00"
    block = price_source_diagnostics(
        replace(_status(), next_attempt=None), _Store(), sources=("nordpool",)
    )
    assert block["next_attempt"] is None


async def test_the_price_source_is_disabled_without_a_service(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.price_service = None
    coordinator.price_store = None
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["price_source"] == {"enabled": False}


async def test_the_price_block_names_the_leading_source(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.price_leading_source = {date(2027, 3, 10): "own"}
    coordinator.price_own_rejected = {date(2027, 3, 11): "gap"}
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["price"]["leading_source"] == {"2027-03-10": "own"}
    assert payload["price"]["own_rejected"] == {"2027-03-11": "gap"}


@pytest.mark.parametrize(
    ("leading", "expected"),
    [
        ({}, "none"),
        ({date(2027, 3, 10): "own"}, "own"),
        ({date(2027, 3, 10): "own", date(2027, 3, 11): "own"}, "own"),
        ({date(2027, 3, 10): "frank"}, "frank"),
        ({date(2027, 3, 10): "unavailable"}, "unavailable"),
        ({date(2027, 3, 10): "own", date(2027, 3, 11): "frank"}, "mixed"),
    ],
)
async def test_the_price_block_names_the_source_in_use(
    hass: HomeAssistant, setup_integration: MockConfigEntry, leading, expected
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.price_leading_source = leading
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["price"]["source_in_use"] == expected


async def test_source_in_use_leaves_the_cross_check_not_run_without_an_entry(
    hass: HomeAssistant, setup_integration: MockConfigEntry, frank: FakeFrank
) -> None:
    """No selected entry: the cross-check stays not_run, source_in_use is added."""
    coordinator = setup_integration.runtime_data
    frank.publish(today=synthetic_day(NORMAL), tomorrow=None)
    await drive(coordinator, hour=9)
    with patch.object(hass.config_entries, "async_schedule_reload"):
        hass.config_entries.async_update_entry(
            setup_integration,
            data={**setup_integration.data, CONF_FRANK_ENTRY_ID: None},
        )
    await hass.async_block_till_done()
    # The update reloaded the entry: carry the driven series to the new coordinator.
    forecasts = coordinator.price_forecasts
    coordinator = setup_integration.runtime_data
    coordinator.price_forecasts.update(forecasts)
    # The state of an installation without a selected entry: the coordinator
    # records the check as not run (``capability.usable`` is false).
    coordinator.price_forecasts[NORMAL] = coordinator._cross_check_not_run(
        coordinator.price_forecasts[NORMAL], "no_supplier_source"
    )
    coordinator.price_leading_source = {NORMAL: "own"}

    price = await download(hass, setup_integration)

    assert price["entry_selected"] is False
    assert price["source_in_use"] == "own"
    assert price["provenance"]["cross_check_status"] == "not_run"
    assert price["provenance"]["cross_check_reason"] == "no_supplier_source"


async def test_a_configured_key_never_reaches_the_download(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The key lives in the service; the block copies only allow-listed fields."""
    coordinator = setup_integration.runtime_data
    service = SimpleNamespace(
        sources=("nordpool",), _token=_SECRET, last_status=_status()
    )
    coordinator.price_service = service
    coordinator.price_store = _Store()

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert payload["price_source"]["enabled"] is True
    assert _SECRET not in json.dumps(payload, default=str)


async def test_the_price_block_nests_the_fallback_view(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from datetime import datetime

    from custom_components.alpha_ems_manager.ems_price_service import (
        FallbackEvent,
        SourceHealth,
    )

    at = datetime(2026, 12, 11, 13, 5, tzinfo=UTC)
    events = tuple(
        FallbackEvent(at=at, kind="fallback", source="b", previous="a", reason=f"r{i}")
        for i in range(25)
    )
    coordinator = setup_integration.runtime_data
    coordinator.price_service = SimpleNamespace(
        sources=("a", "b"),
        _token=_SECRET,
        last_status=_status(),
        active_source="b",
        source_health=(
            SourceHealth("a", None, at, "<url> http 500", 3),
            SourceHealth("b", at, None, None, 0),
        ),
        fallback_history=events,
    )
    coordinator.price_store = _Store()

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["price_source"]["fallback"]

    assert set(block) == {"active_source", "source_health", "history"}
    assert block["active_source"] == "b"
    assert block["source_health"][0] == {
        "source": "a",
        "last_success": None,
        "last_failure": "2026-12-11T13:05:00+00:00",
        "last_failure_reason": "<url> http 500",
        "consecutive_failures": 3,
    }
    assert len(block["history"]) == 20
    assert block["history"][-1]["reason"] == "r24"
    assert set(block["history"][0]) == {"at", "kind", "source", "previous", "reason"}
    assert _SECRET not in json.dumps(payload, default=str)


async def test_the_fallback_block_degrades_without_service_attributes(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.price_service = SimpleNamespace(sources=("a",), last_status=_status())
    coordinator.price_store = _Store()
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["price_source"]["fallback"] == {
        "active_source": None,
        "source_health": [],
        "history": [],
    }


def test_the_price_source_block_key_set_is_pinned() -> None:
    block = price_source_diagnostics(None, _Store(), sources=("nordpool",))
    assert set(block) == {
        "enabled",
        "source_order",
        "last_attempt",
        "last_refresh_at",
        "next_attempt",
        "stored_days",
        "stored_range",
        "retention_days",
        "last_plausibility",
        "plausibility_compared_with",
        "plausibility_checked_at",
        "fetched_at",
        "backfilled_days",
        "backfill_last_run",
        "backfill_reason",
    }


async def _price_with_entry_id(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    *,
    data_id: object,
    options: dict | None,
) -> dict:
    """Rebuild the live config from chosen data/options and download the block."""
    coordinator = entry.runtime_data
    new_data = {**entry.data, CONF_FRANK_ENTRY_ID: data_id}
    new_options = {
        k: v for k, v in entry.options.items() if k != CONF_FRANK_ENTRY_ID
    } | (options or {})
    with patch.object(hass.config_entries, "async_schedule_reload"):
        hass.config_entries.async_update_entry(
            entry, data=new_data, options=new_options
        )
    coordinator.config = SourceConfig.from_entry(entry)
    return await download(hass, entry)


async def test_entry_selected_follows_truthiness_of_the_effective_id(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Empty string and None read as not selected; a real id reads selected."""
    for value, expected in (("", False), (None, False), ("abc123", True)):
        price = await _price_with_entry_id(
            hass, setup_integration, data_id=value, options=None
        )
        assert price["entry_selected"] is expected
        assert ("cross_check_note" in price) is (not expected)


async def test_cleared_in_options_shadows_the_id_in_data(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """An explicit None in the options wins over the id still in the data."""
    price = await _price_with_entry_id(
        hass,
        setup_integration,
        data_id="abc123",
        options={CONF_FRANK_ENTRY_ID: None},
    )

    assert price["entry_selected"] is False
    assert price["entry_cleared_in_options"] is True
    assert price["entry_in_data"] is True
    note = price["cross_check_note"]
    assert "no price entry is selected" in note
    assert "inactive" in note
    for word in ("deliberate", "cleared", "intentional", "chose"):
        assert word not in note


async def test_id_set_and_not_cleared_is_not_flagged_as_cleared(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """With the id set and no explicit None, nothing reads as cleared."""
    price = await _price_with_entry_id(
        hass, setup_integration, data_id="abc123", options=None
    )

    assert price["entry_selected"] is True
    assert price["entry_cleared_in_options"] is False
    assert price["entry_in_data"] is True
    assert "cross_check_note" not in price


# --- import_price_breakdown (#3687) ---

_BUNDLED = (
    Path(coordinator_module.__file__).parent
    / "ems"
    / "tariffs"
    / "data"
    / "registry.json"
)
_QUARTER = datetime(2026, 8, 19, 7, 0, tzinfo=UTC)  # 09:00 local
_NOW = local(NORMAL, 9, 6)


def _synthetic_registry(markup: float, incl_vat: bool):
    doc = json.loads(_BUNDLED.read_text(encoding="utf-8"))
    prof = copy.deepcopy(
        next(
            p
            for p in doc["profiles"]
            if p["supplier_id"] == "zonneplan" and p["valid_to"] is None
        )
    )
    prof.update(version=1, valid_from="2026-01-01", valid_to=None)
    prof["components"] = [
        c for c in prof["components"] if c["kind"] == "purchase_markup"
    ]
    prof["components"][0].update(value=markup, incl_vat=incl_vat, confirmed=True)
    doc["profiles"] = [prof]
    return load_registry(doc)


class _BreakdownStore:
    def __init__(self) -> None:
        day = PriceDay(
            day=NORMAL,
            source="invented",
            prices=((_QUARTER, 0.05),),
            complete=False,
        )
        self._day = day

    def days(self) -> list[date]:
        return [NORMAL]

    def get_day(self, day: date) -> PriceDay | None:
        return self._day if day == NORMAL else None


def _wire(
    coordinator: AlphaEmsCoordinator,
    monkeypatch: pytest.MonkeyPatch,
    markup: float,
    incl_vat: bool,
    supplier: bool = True,
    priced: bool = True,
) -> None:
    reg = _synthetic_registry(markup, incl_vat)
    monkeypatch.setattr(registry_notice, "_registry", lambda: reg)
    config = dataclasses.replace(
        coordinator.config,
        tariff_rules_from="2026-01-01",
        energy_tax_eur_kwh=0.09,
        supplier_id="zonneplan" if supplier else "",
        contract_id="dynamic" if supplier else "",
        user_terms={
            "confirmations": [
                {
                    "version": 1,
                    "valid_from": "2026-01-01",
                    "components": [],
                    "conditions": [],
                }
            ]
        },
    )
    coordinator.config = config
    state = SimpleNamespace(
        price_store=_BreakdownStore(), price_service=object(), config=config
    )
    state._own_prices_active = lambda: True
    if priced:
        monkeypatch.setattr(
            coordinator,
            "priced_quarters",
            lambda: AlphaEmsCoordinator.priced_quarters(state),
        )
    else:
        monkeypatch.setattr(coordinator, "priced_quarters", lambda: [])


async def _breakdown(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    with frozen(_NOW):
        payload = await async_get_config_entry_diagnostics(hass, entry)
    return payload["price"]["import_price_breakdown"]


async def test_breakdown_reproduces_the_sensor_price_for_an_incl_vat_markup(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1 and AC-2: synthetic markup 0.0121 incl. VAT is 0.01 excl. VAT."""
    coordinator = setup_integration.runtime_data
    _wire(coordinator, monkeypatch, 0.0121, True)

    block = await _breakdown(hass, setup_integration)

    assert block["import_price"] == pytest.approx(0.1815, abs=1e-6)
    assert block["purchase_markup_excl_vat"] == pytest.approx(0.01, abs=1e-6)
    assert block["market"] == pytest.approx(0.05)
    assert block["energy_tax_excl_vat"] == pytest.approx(0.09)
    assert block["vat_rate"] == pytest.approx(0.21)
    total = (
        block["market"]
        + block["purchase_markup_excl_vat"]
        + block["energy_tax_excl_vat"]
    ) * (1 + block["vat_rate"])
    assert total == pytest.approx(block["import_price"], abs=1e-6)
    sensor = next(r for r in coordinator.priced_quarters() if r[0] == _QUARTER)
    assert block["import_price"] == pytest.approx(sensor[2], abs=1e-9)
    assert block["reason"] is None


@pytest.mark.parametrize(
    ("incl_vat", "basis", "excl"),
    [(True, "incl_vat", 0.01), (False, "excl_vat", 0.0121)],
)
async def test_breakdown_names_the_markup_basis(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    incl_vat: bool,
    basis: str,
    excl: float,
) -> None:
    """AC-3: the basis is the one entered; the markup shown is always excl. VAT."""
    _wire(setup_integration.runtime_data, monkeypatch, 0.0121, incl_vat)

    block = await _breakdown(hass, setup_integration)

    assert block["purchase_markup_basis"] == basis
    assert block["purchase_markup_excl_vat"] == pytest.approx(excl, abs=1e-6)


async def test_breakdown_without_a_priced_quarter_has_a_reason(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-4: no priced current quarter -> None values, a reason, no exception."""
    _wire(setup_integration.runtime_data, monkeypatch, 0.0121, True, priced=False)

    block = await _breakdown(hass, setup_integration)

    assert block["reason"] == "no_priced_current_quarter"
    assert block["import_price"] is None
    assert block["market"] is None


async def test_breakdown_without_a_supplier_profile_has_a_reason(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-4: a priced quarter but no supplier profile -> reason, no markup."""
    coordinator = setup_integration.runtime_data
    _wire(coordinator, monkeypatch, 0.0121, True, supplier=False)
    monkeypatch.setattr(
        coordinator,
        "priced_quarters",
        lambda: [(_QUARTER, 0.05, 0.19, 0.05)],
    )

    block = await _breakdown(hass, setup_integration)

    assert block["reason"] == "no_supplier_profile"
    assert block["purchase_markup_excl_vat"] is None
    assert block["purchase_markup_basis"] is None


async def test_breakdown_never_raises(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-4: a failing price read still builds the diagnostics."""
    coordinator = setup_integration.runtime_data

    def boom() -> list:
        raise RuntimeError("synthetic")

    monkeypatch.setattr(coordinator, "priced_quarters", boom)

    block = await _breakdown(hass, setup_integration)

    assert block["reason"] == "error:RuntimeError"
    assert block["import_price"] is None
