"""Diagnostics content and, just as importantly, what it leaves out."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import const, diagnostics
from custom_components.alpha_ems_manager import diagnostics as diagnostics_module
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    CHARGE_FAMILY,
    DISPATCH_TIMER,
)
from custom_components.alpha_ems_manager.backup_reserve import (
    FINANCIAL_CHARGE_PROTECT_WRITES,
    FINANCIAL_RESTORE_RESERVED_WRITES,
    BackupReserveWriter,
)
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.forecast.backtest import REASON_FEW_DAYS

from .conftest import BATTERY_POWER, GRID_POWER, HOUSE_LOAD


async def test_diagnostics_report_every_documented_section(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The payload carries all the sections a support request needs."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    # ``ems_shadow`` is present: the setup refresh skips a round (``last_failure``).
    assert set(payload) == {
        "ems_shadow",
        "ev_plan_inputs",
        "ev_sessions",
        "ev_shadow_exit_checks",
        "ev_switch_over",
        "boiler_shadow_exit_checks",
        "boiler_other_writer",
        "climate_rooms",
        "shadow_log",
        "ev_write",
        "entry",
        "options",
        "price_source",
        "integration",
        "sources",
        "sign_conventions",
        "normalized_flows_now",
        "daily_validation_kwh",
        "daily_validation",
        "learning",
        "flexible_load",
        "forecast",
        "confidence",
        "energy_balance",
        "storage",
        "forecast_history",
        "battery_plan",
        # Why the expected-boiler sensor shows nothing while planning is on.
        "boiler_plan",
        "battery_efficiency",
        "battery_capacity",
        "emergency_reserve_normal",
        "insight",
        "log_summary",
        # Neutral contract comparison report (aggregates, component status,
        # disclaimers); empty with a reason while no quarter flows are offered.
        "contract_comparison",
        # Redacted installation profile; null until a workstream sets one.
        "installation_profile",
        "last_reload_reason",
        "dashboard",
        "control",
        "dispatch_gap_records",
        "campaign_boundary_quarters",
        "reserve_readback_pending",
        # Shadow record of the running quarter's export row (#4939).
        "export_row_trace",
        "reserve_decision_log",
        "campaign_booking",
        # Stage B, new in beta.19. What the physical controller measured, what it
        # would ask the inverter for, and why not more. Zero on every path in this
        # release: the execution barrier is closed.
        "execution",
        "plan_publications",
        "quarter_history",
        # Phase 5. Sixteen sections to seventeen: a dict key rather than a list
        # entry, so the sixteen-item list ceiling every payload is held to is
        # untouched.
        "pv",
        # Phase 6, on the same reasoning. What electricity costs, and the
        # structural reasons it changes nothing.
        "price",
        "consumed_integrations",
        # Emergency backup reserve: level, reason, percent, kWh, hours, cost,
        # next change and per-source health; no postcode, key or coordinates.
        "emergency_reserve",
        "reserve_gate",
        "ems_load_gate",
        # Forecast error trend summary (#910): sample counts and MAE only.
        "ems_forecast_error_trend",
        "ems_runtime_store",
        # Learned achievable battery power per SoC band (limit, status, count).
        "achievable_power",
        # Admitted LP charge quarters at the margin-adjusted ceiling.
        "charge_ceiling",
        "dwell_smoothing",
        # Plan against the learned power ceiling plus skipped holds (#4149).
        "planned_vs_feasible",
        # Write-budget feasibility of the planned holds (shadow, #4150).
        "write_feasibility",
        # Old against new hold-gate rule per decision and day (#5026).
        "hold_gate_comparison",
        "hold_amounts",
        # Wear exposure counter: cycles, C-rate, SoC dwell hours, temperature.
        "wear_exposure",
        # Capacity trend: band, expectation, status and the wear raise factor.
        "capacity_trend",
        # Advice from learned behaviour (diagnostics only): reserve, derating.
        "advice",
        # Bounded forecast bias correction per quantity (load, pv).
        "bias_correction",
        "bias_evidence",
        "flex_bias_shadow",
        "load_forecast_alignment",
        # Seven-day double-counting verdict for the LP load series (#3658).
        "load_double_count_check",
        # Learned base with and without airco, read-only shadow (#5135).
        "learned_base_airco_shadow",
        # Quarters missing a role measurement per closed day, record only.
        "role_gap_report",
        "tolerant_shadow",
        # Recorder back-filled role quarters and the shadow heating fit (#5418).
        "role_backfill",
        "heating_fit_backfill_shadow",
        # Leading load-forecast metric, 7/14/30 day windows (#3657).
        "load_forecast_metric",
        # Bounded learned reserve raise in the volatile floor hold.
        "reserve_raise",
        # Outage shadow validation export (#939): counts and categories only.
        "outage",
        # Why control is not steering (#1119): blocker codes, reason and step.
        "steering",
        # Installation health checks: status, counts and failing check ids.
        "health",
        # Empty sensors with reason code and class (expected_empty or fault).
        "sensor_states",
        # Where wear, minimum trade gain and grid margin came from (#1712).
        "parameter_provenance",
        # The one wear value (EUR per DC kWh) and its basis.
        "wear_cost",
        # Complete flag and incomplete-minute reasons per payback day (#4937).
        "payback_window",
        # Shadow hold value and the last-slot worthy rule with it (display only).
        "hold_value_shadow",
        "write_budget_shadow",
        # When the current LP plan was computed (#2823).
        "plan_meta",
        # Why the plan may leave energy above reserve unused (#4511).
        "plan_residual_explain",
        # Avoided price difference of a missed night charge (rule Q input).
        "missed_night_charge",
        # Stored finance day rows and their aggregates (#2824).
        "finance_days",
        "savings_definitions",
        "savings_reconciliation",
        # Most recent charge cycles with their settled net yield (display only).
        "cycle_settlements",
        # Compact decision rows of the newest closed days (O-0125).
        "decision_days",
        "price_estimate_check",
        # Learning journal lines and counts (record only).
        "learning_journal",
        # Settled hold decisions of the stored decision rows (display only).
        "hold_settlements",
        # Battery purchase-value inventory, sunk cost, display only.
        "purchase_value",
        # Year-to-date battery flow register totals with coverage (estimated).
        "battery_flow_register",
        # KPIs over 7/14/30 closed days from the finance rows.
        "performance_windows",
        # Per-day regret attribution and recurring categories (O-0125).
        "regret_attribution",
        # Read-only inverter register probe: hex addresses, status, raw value.
        "register_probe",
        # Managed backup reserve writer: intent and counters (disabled, no write).
        "backup_reserve",
        # Proven practice events, observe only (P-2017/P-2018).
        "practice_evidence",
    }


async def test_outage_block_always_carries_the_grid_entry(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-2/AC-7: grid is always present; no status stays unknown."""
    coordinator = setup_integration.runtime_data
    coordinator.outage_status = None
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert set(payload["outage"]["grid"]) == {
        "source",
        "status",
        "unknown",
        "inputs",
    }
    assert payload["outage"]["grid"] == {
        "source": "none",
        "status": "unknown",
        "unknown": True,
        "inputs": {},
    }
    inputs = {
        "phase_1": {"age_s": 12.0, "reason": "ok", "available": True},
        "work_mode": {"age_s": None, "reason": "missing", "available": False},
    }
    coordinator.outage_status = {
        "state": "normal",
        "grid": {
            "source": "phase_voltage",
            "status": "good",
            "unknown": False,
            "inputs": inputs,
        },
    }
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["outage"]["grid"] == {
        "source": "phase_voltage",
        "status": "good",
        "unknown": False,
        "inputs": inputs,
    }
    # A grid entry without inputs falls back to an empty block.
    coordinator.outage_status = {
        "state": "normal",
        "grid": {"source": "phase_voltage", "status": "good", "unknown": False},
    }
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["outage"]["grid"]["inputs"] == {}
    # No usable source reading: unknown; an explicit false is kept.
    assert payload["outage"]["source_unknown"] is True
    coordinator.outage_status["source_unknown"] = False
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["outage"]["source_unknown"] is False
    # The existing shadow export keys are kept next to it.
    assert {"cycles", "modes_visited", "safety_hit_total"} <= set(payload["outage"])


async def test_outage_discovery_summary_is_pinned_and_has_no_entity_ids(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator._outage_discovery = None
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["outage"]["discovery"] is None
    coordinator._outage_discovery = {
        "scope": "config_entry",
        "candidates": {"1": 1, "2": 0, "3": 2},
        "dropped": {"1": None, "2": "none", "3": "ambiguous"},
    }
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    discovery = payload["outage"]["discovery"]
    assert set(discovery) == {"scope", "candidates", "dropped"}
    assert "sensor." not in json.dumps(discovery)


async def test_outage_listener_block_is_pinned_and_has_no_ids(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    keys = {
        "subscribed",
        "watched_inputs",
        "last_trigger_at",
        "last_step_result",
        "steps_handled",
    }
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert set(payload["outage"]["listener"]) == keys
    coordinator._outage_voltage_unsub = lambda: None
    coordinator._outage_voltage_entities = ("sensor.l1", "sensor.l2")
    coordinator._outage_voltage_steps = 3
    coordinator._outage_voltage_last_result = "ok"
    coordinator._outage_voltage_last_trigger_at = dt_util.utcnow()
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    listener = payload["outage"]["listener"]
    assert set(listener) == keys
    assert listener["subscribed"] is True
    assert listener["watched_inputs"] == 2
    assert listener["steps_handled"] == 3
    assert listener["last_step_result"] == "ok"
    assert isinstance(listener["last_trigger_at"], str)
    assert "sensor." not in json.dumps(listener)
    coordinator._outage_voltage_unsub = None


async def test_source_availability_and_units_are_reported(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Each configured source reports its entity id, state and unit."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    house = payload["sources"]["house_load"]

    assert house["configured"] is True
    assert house["entity_id"] == HOUSE_LOAD
    assert house["exists"] is True
    assert house["unit"] == "W"
    assert house["device_class"] == "power"


async def test_an_unconfigured_source_is_reported_as_such(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """An optional source that was never selected says so plainly."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert payload["sources"]["house_load"]["configured"] is True
    # The test fixture configures every source, so check the shape holds for a
    # source that exists but has no value rather than inventing one.
    assert "state" in payload["sources"]["battery_power"]


async def test_normalised_flows_use_the_canonical_convention(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The reported flows are already sign-normalised and non-negative.

    The fixture has the battery at -664 W (charging) and the grid at -336 W
    (exporting), which is precisely the case where a sign mistake would show.
    """
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    flows = payload["normalized_flows_now"]

    # Exact key set: the six flows plus the two plausibility marker keys.
    assert set(flows) == {
        "house_load_w",
        "pv_w",
        "battery_charge_w",
        "battery_discharge_w",
        "grid_import_w",
        "grid_export_w",
        "plausible",
        "implausible_reason",
    }
    assert flows["house_load_w"] == 2000.0
    assert flows["battery_charge_w"] == 664.0
    assert flows["battery_discharge_w"] == 0.0
    assert flows["grid_import_w"] == 0.0
    assert flows["grid_export_w"] == 336.0

    # The fixture balances (pv 3000 = house 2000 + charge 664 + export 336).
    assert flows["plausible"] is True
    assert flows["implausible_reason"] is None

    for key, value in flows.items():
        if key in ("plausible", "implausible_reason"):
            continue
        assert value is None or value >= 0, f"{key} is negative"


async def test_sign_conventions_are_reported(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Both configured conventions and the canonical rule are visible."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    signs = payload["sign_conventions"]

    assert signs["battery_power"] == "negative_is_charge"
    assert signs["grid_power"] == "positive_is_import"
    assert "house_load >= 0" in signs["canonical"]


async def test_learning_and_storage_metadata_are_reported(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Coverage, retention and schema version are all present."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    learning = payload["learning"]
    assert learning["learned_days"] == 0
    assert learning["min_quarter_coverage"] == 0.80
    assert learning["min_day_completeness"] == 0.80
    # Measured and baseline coverage are reported separately, so a gap can be
    # attributed to the house-load source or to the flexible-load source.
    assert "measured_valid_intervals" in learning
    assert "measured_missing_intervals" in learning
    assert "baseline_valid_intervals" in learning
    assert "retained_real_intervals" in learning

    storage = payload["storage"]
    assert storage["schema_version"] == 2
    assert storage["retention_days"] == 365
    assert storage["corrupt_on_load"] is False


async def test_consumed_integration_availability_is_reported(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Frank and Solcast availability is surfaced without extra entities."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    consumed = payload["consumed_integrations"]

    assert consumed["frank_entry_id"] == setup_integration.data["frank_entry_id"]
    assert consumed["frank_available"] is False
    assert consumed["pv_forecast_enabled"] is False
    assert consumed["solcast_available"] is False


async def test_diagnostics_expose_no_credentials(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """There are no secrets to leak, and the payload proves it."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    flattened = repr(payload).lower()

    for secret in (
        "token",
        "password",
        "api_key",
        "apikey",
        "secret",
        "bearer",
        "credential",
        "serial",
    ):
        assert secret not in flattened


async def test_diagnostics_do_not_contain_the_migration_backup(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The backup may hold user-entered values and must never be exported."""
    backup = {
        "source_minor_version": 5,
        "timestamp": "2026-01-01T00:00:00+00:00",
        "dropped": [{"key": "ev_label", "value": "Marker-Car", "target": None}],
    }
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "migration_backup": backup},
    )
    assert "migration_backup" in setup_integration.options
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    flattened = repr(payload)
    assert "migration_backup" not in flattened
    assert "Marker-Car" not in flattened


async def test_diagnostics_do_not_dump_the_full_history(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A year of quarter buckets must not end up in a diagnostics download.

    Only the summary is included; the raw slots stay in ``.storage``.
    """
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    # Counts and dates only -- no per-day or per-slot structures.
    assert "days" not in payload["learning"]
    assert isinstance(payload["learning"]["learned_days"], int)
    assert isinstance(payload["learning"]["measured_valid_intervals"], int)

    from custom_components.alpha_ems_manager.steering_status import ALL_CODES

    def walk(value: object, path: str = "") -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{path}.{key}")
        elif isinstance(value, (list, tuple)):
            # The steering status lists every blocker of its fixed catalogue (#1248),
            # so that list is bounded by the catalogue, not by the generic cap.
            limit = len(ALL_CODES) if path == ".steering.blockers" else 24
            assert len(value) <= limit, f"{path}: a {len(value)}-item list is too large"
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")

    walk(payload)


async def test_diagnostics_are_json_serialisable(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Home Assistant writes the payload out as JSON."""
    import json

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    encoded = json.dumps(payload, default=str)
    assert HOUSE_LOAD in encoded
    assert BATTERY_POWER in encoded
    assert GRID_POWER in encoded


async def test_energy_balance_diagnostics_expose_the_robustness_counters(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Everything needed to judge live source timing is downloadable.

    These are the exact fields the manual validation checklist reads, so a
    rename here would silently break that procedure.
    """
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    balance = payload["energy_balance"]

    assert {
        "eligible_samples",
        "passed_samples",
        "failed_samples",
        "skipped_incoherent_samples",
        "unavailable_samples",
        "pass_rate",
        "pass_rate_basis",
        "consecutive_failures",
        "worst_consecutive_failures",
        "load_transition_failures",
        "sustained_failure_threshold",
        "max_allowed_skew_seconds",
        "max_allowed_age_seconds",
        "source_time_skew_seconds",
        "source_entities",
        "last_sample",
        "last_coherent_sample",
        "last_warning",
        "persisted_pass_rate",
        "persisted_samples",
    } <= set(balance)

    # The pass-rate denominator is documented in the payload itself.
    assert "incoherent samples excluded" in balance["pass_rate_basis"]


async def test_energy_balance_diagnostics_expose_the_failure_attribution(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A pass rate alone cannot say *why* samples failed.

    These fields are what turn "25 failures out of 265" into a diagnosis: which
    operating modes failed, which source was holding the comparison back, and how
    far the worst residual actually overshot its allowance.
    """
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    balance = payload["energy_balance"]

    assert {
        "passed_samples_by_mode",
        "failed_samples_by_mode",
        "skipped_due_to_skew",
        "skipped_due_to_stale_source",
        "least_recently_reported_source_counts",
        "worst_skew_seconds",
        "worst_residual_w",
        "worst_relative_error",
        "worst_excess_sample",
        "last_failed_sample",
        "active_balance_mode",
    } <= set(balance)

    # The two skip causes must account for the combined total exactly, or a high
    # skip rate stays unattributable.
    assert (
        balance["skipped_due_to_skew"] + balance["skipped_due_to_stale_source"]
        == balance["skipped_incoherent_samples"]
    )


async def test_the_reported_mode_cannot_contradict_the_last_sample(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """``active_balance_mode`` is lifted from the sample, not re-read.

    Re-reading the state machine let the payload assert an operating mode for a
    snapshot ``evaluate_balance`` had refused to judge, so diagnostics described
    a mode while reporting no verdict for it.
    """
    coordinator = setup_integration.runtime_data
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    balance = payload["energy_balance"]

    if coordinator.last_balance is None:
        assert balance["active_balance_mode"] is None
        assert balance["last_sample"] is None
    else:
        assert balance["active_balance_mode"] == balance["last_sample"]["mode"]


async def test_the_load_step_delta_is_pinned_in_the_sample_payloads(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """``house_load_delta_w_since_previous`` rides on both sample dicts."""
    from custom_components.alpha_ems_manager.energy_balance import evaluate_balance
    from custom_components.alpha_ems_manager.normalization import PowerFlows

    coordinator = setup_integration.runtime_data
    sample = evaluate_balance(
        PowerFlows(1000.0, 0.0, 0.0, 0.0, 600.0, 0.0),
        house_load_delta_w_since_previous=400.0,
    )
    assert sample is not None and not sample.within_tolerance
    coordinator.last_balance = sample
    coordinator.balance.record(sample)

    balance = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "energy_balance"
    ]
    assert balance["last_sample"]["house_load_delta_w_since_previous"] == 400.0
    assert balance["last_failed_sample"]["house_load_delta_w_since_previous"] == 400.0
    assert balance["load_transition_failures"] == 1


async def test_learned_days_agrees_with_the_learning_days_data(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """One question, one answer -- including on the day it changes.

    Diagnostics recomputed this with ``store.learned_days()`` and no ``before``,
    so it counted the in-progress day the moment its baseline coverage crossed
    ``MIN_DAY_COMPLETENESS`` -- around 19:15 on a clean day. A download taken that
    evening then reported one more learned day than the sensor showed, in the one
    artefact a support conversation relies on.
    """
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.storage import DayRecord

    from .conftest import TEST_TIMEZONE

    coordinator = setup_integration.runtime_data
    # The coordinator derives "today" from ``dt_util.now()``; deriving it the
    # same way here keeps the test independent of the machine's real date.
    today = dt_util.now().date()

    # Two complete past days, plus a today that has already crossed the bar.
    for offset in (2, 1):
        day = today - timedelta(days=offset)
        record = DayRecord(day=day, tz_key=TEST_TIMEZONE, interval_count=96)
        record.measured = [0.2] * 96
        coordinator.store.days[day] = record
    today_record = DayRecord(day=today, tz_key=TEST_TIMEZONE, interval_count=96)
    today_record.measured = [0.2] * 90 + [None] * 6  # 93.75 %
    coordinator.store.days[today] = today_record

    await coordinator.async_refresh()
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert payload["learning"]["learned_days"] == coordinator.data["learning_days"]
    # And the in-progress day is genuinely excluded, not merely consistent.
    assert payload["learning"]["learned_days"] == 2
    assert payload["learning"]["retained_days"] == 3


async def test_learned_day_dates_also_excludes_the_in_progress_day(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The same defect existed in a second, unfiltered helper."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.storage import DayRecord

    from .conftest import TEST_TIMEZONE

    coordinator = setup_integration.runtime_data
    # The coordinator derives "today" from ``dt_util.now()``; deriving it the
    # same way here keeps the test independent of the machine's real date.
    today = dt_util.now().date()

    for offset in (2, 1):
        day = today - timedelta(days=offset)
        record = DayRecord(day=day, tz_key=TEST_TIMEZONE, interval_count=96)
        record.measured = [0.2] * 96
        coordinator.store.days[day] = record
    today_record = DayRecord(day=today, tz_key=TEST_TIMEZONE, interval_count=96)
    today_record.measured = [0.2] * 90 + [None] * 6
    coordinator.store.days[today] = today_record

    await coordinator.async_refresh()
    dates = coordinator.learned_day_dates()

    assert today not in dates
    assert len(dates) == 2


async def test_the_balance_source_list_matches_the_configuration(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Only configured, timestamped sources take part in the coherence check."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    sources = payload["energy_balance"]["source_entities"]

    assert HOUSE_LOAD in sources
    assert BATTERY_POWER in sources
    assert GRID_POWER in sources
    # The fixture has PV enabled, so it participates too.
    assert len(sources) == 4


async def test_a_pv_less_system_omits_pv_from_the_coherence_check(
    hass: HomeAssistant, freezer, config_data: dict
) -> None:
    """With no panels, PV is a known zero rather than an unread sensor."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry as MCE

    from custom_components.alpha_ems_manager.const import (
        CONF_HAS_PV,
        CONFIG_ENTRY_VERSION,
        DOMAIN,
    )

    from .conftest import TEST_TIMEZONE

    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    entry = MCE(
        domain=DOMAIN,
        title="Alpha EMS",
        data={**config_data, CONF_HAS_PV: False},
        options={},
        version=CONFIG_ENTRY_VERSION,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    payload = await async_get_config_entry_diagnostics(hass, entry)
    sources = payload["energy_balance"]["source_entities"]

    assert len(sources) == 3
    assert all("pv" not in entity for entity in sources)


async def test_the_forecast_history_block_reports_the_evidence_layer(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Everything the two published sensors deliberately do not show.

    The per-horizon breakdown is the part that could not exist without keeping
    both the day-ahead and the day-of prediction for the same target.
    """
    from datetime import timedelta

    from .forecast_helpers import (
        NORMAL,
        frozen,
        history_before,
        local,
        refresh_at,
        reseed,
        seed,
    )
    from .synthetic import flat_day

    coordinator = setup_integration.runtime_data
    tomorrow = NORMAL + timedelta(days=1)
    seed(coordinator, history_before(NORMAL))

    # A day-ahead prediction, then a day-of one, then the day is matched.
    await refresh_at(coordinator, local(NORMAL, 23, 50))
    reseed(coordinator, history_before(tomorrow))
    await refresh_at(coordinator, local(tomorrow, 0, 5))
    reseed(
        coordinator,
        {**history_before(tomorrow), tomorrow: flat_day(tomorrow, 9.6)},
    )
    await refresh_at(coordinator, local(tomorrow + timedelta(days=1), 0, 5))

    with frozen(local(tomorrow + timedelta(days=1), 9, 0)):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["forecast_history"]

    assert block["available"] is True
    assert block["provenance"]["forecast_schema_version"] == 1
    assert block["provenance"]["baseline_definition"] == "none"
    # Both days resolved: NORMAL was matched when the day turned, and
    # tomorrow when the one after it did.
    assert block["inventory"]["lifecycle"]["validated"] == 2
    assert block["inventory"]["lifecycle"]["unresolved"] == 0
    assert block["inventory"]["finalization_suspended"] is False
    assert block["issuance"]["duplicates_suppressed"] >= 0
    assert "predicted - actual" in block["quality"]["sign_convention"]
    assert block["quality"]["base_basis"]["days_used"] == 0
    assert "including flexible" in block["quality"]["rolling_label"]["en"]
    # Both horizons were kept, so both can be scored separately.
    assert set(block["quality"]["by_horizon"]) == {"0", "1"}
    assert block["quality"]["by_horizon"]["1"]["days_compared"] == 1
    # Two fully measured days, so 192 valid intervals and no other code.
    assert block["matching"]["interval_status_counts"] == {"0": 192}
    assert block["matching"]["excluded_day_flags"] == {}
    assert block["storage"]["writes_suspended"] is False
    assert block["storage"]["partitions"]


async def test_base_basis_bias_is_wired_through_diagnostics_with_role_history(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Populated airco history reaches ``base_basis`` and changes no forecast."""
    from datetime import timedelta

    from .forecast_helpers import (
        NORMAL,
        frozen,
        history_before,
        local,
        refresh_at,
        reseed,
        seed,
    )
    from .synthetic import flat_day

    def with_airco(records):
        for record in records.values():
            record.role_kwh["airco"] = [0.05] * record.interval_count
        return records

    coordinator = setup_integration.runtime_data
    tomorrow = NORMAL + timedelta(days=1)
    seed(coordinator, with_airco(history_before(NORMAL)))
    await refresh_at(coordinator, local(NORMAL, 23, 50))
    reseed(coordinator, with_airco(history_before(tomorrow)))
    await refresh_at(coordinator, local(tomorrow, 0, 5))
    reseed(
        coordinator,
        with_airco(
            {**history_before(tomorrow), tomorrow: flat_day(tomorrow, 9.6)},
        ),
    )
    await refresh_at(coordinator, local(tomorrow + timedelta(days=1), 0, 5))

    def evidence():
        return {
            day: [
                (s.predicted, s.baseline_definition)
                for s in coordinator.history.snapshots(day)
            ]
            for day in coordinator.history.days
        }

    before = evidence()
    assert before
    with frozen(local(tomorrow + timedelta(days=1), 9, 0)):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    base_basis = payload["forecast_history"]["quality"]["base_basis"]

    assert base_basis["days_used"] > 0
    assert base_basis["days_excluded_no_role_samples"] == 0
    assert base_basis["roles"] == ["airco", "boiler"]
    assert base_basis["bias_pct"] is not None
    # Reporting only: the forecast and its baseline definition are untouched.
    assert evidence() == before


async def test_the_forecast_history_block_survives_an_unreadable_index(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Diagnostics is the first thing asked for when storage misbehaves."""
    coordinator = setup_integration.runtime_data
    coordinator.history.corrupt = True

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["forecast_history"]

    assert block["available"] is False
    assert block["storage"]["writes_suspended"] is True
    assert "nothing is being written" in block["note"]
    assert set(block["provenance"]["load_components"]) == LOAD_COMPONENT_KEYS


LOAD_COMPONENT_KEYS = {
    "fallback_reason",
    "load_source",
    "weather_addback_shadow_kwh_per_day",
    "weather_addback_shadow_by_role_kwh_per_day",
    "deferrable_expectation",
    "addback_skipped_immature",
    "mean_forecast_kw_next_24h",
    "base_profile",
    "heating_status",
    "heating_slope_kwh_per_k",
    "balance_temp_c",
    "boiler_status",
    "base",
    "heating",
    "boiler",
}


@pytest.mark.parametrize(
    ("reason", "heating"),
    [
        ("none", {"status": "ok", "slope_kwh_per_k": 0.7, "t_heat": 16.0}),
        ("no_temperature", {"status": "too_few_days", "slope_kwh_per_k": 0.0}),
        ("no_heating", {"status": "no_slope", "slope_kwh_per_k": 0.0}),
        ("no_history", {}),
    ],
)
async def test_load_components_block_reports_every_state(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    reason: str,
    heating: dict[str, Any],
) -> None:
    """Per-component forecast, bias, heating fit and fallback reason."""
    from datetime import UTC, datetime, timedelta

    coordinator = setup_integration.runtime_data
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    coordinator._ems_issued_components = {
        t0 + timedelta(minutes=15 * i): (0.1, 0.05, 0.0) for i in range(100)
    }
    coordinator._ems_load_fallback = reason
    coordinator.ems_learned.thermal["heating"] = heating

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["forecast_history"]["provenance"]["load_components"]

    assert set(block) == LOAD_COMPONENT_KEYS
    assert block["fallback_reason"] == reason
    assert block["heating_status"] == heating.get("status", "too_few_days")
    assert block["boiler_status"] == "no_boiler"
    assert block["base"] == {"forecast_kwh_next_24h": 9.6, "bias": 1.0}
    assert block["heating"]["forecast_kwh_next_24h"] == 4.8
    assert block["boiler"]["bias"] == 1.0
    # 96 counted quarters of 0.15 kWh over 24 h: 0.6 kW.
    assert block["mean_forecast_kw_next_24h"] == 0.6
    assert "load_bias" not in block
    assert "entity" not in json.dumps(block)


async def test_load_source_is_null_before_any_refresh(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """No refresh yet: ``source`` is null, the gate is read, nothing raises."""
    coordinator = setup_integration.runtime_data
    coordinator.ems_shadow.load_source = None

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["forecast_history"]["provenance"]["load_components"]

    assert set(block["load_source"]) == {
        "source",
        "fallback_reason",
        "promotion_gate_switched",
    }
    assert block["load_source"]["source"] is None
    assert block["load_source"]["fallback_reason"] == block["fallback_reason"]
    assert block["load_source"]["promotion_gate_switched"] is False


async def test_weather_addback_shadow_is_published_per_day(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator._ems_weather_addback_shadow = {"2026-12-29": 4.8}

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["forecast_history"]["provenance"]["load_components"]

    assert block["weather_addback_shadow_kwh_per_day"] == {"2026-12-29": 4.8}


@pytest.mark.parametrize("source", ["weather", "learned", "legacy"])
async def test_load_source_reports_the_runner_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry, source: str
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.ems_shadow.load_source = source

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["forecast_history"]["provenance"]["load_components"]

    assert block["load_source"]["source"] == source


def test_load_source_unknown_value_and_unreadable_gate_give_null(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import diagnostics
    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState

    def boom(_state: Any) -> dict[str, Any]:
        raise ValueError("unreadable")

    monkeypatch.setattr(diagnostics, "read_gate", boom)
    coordinator = SimpleNamespace(
        ems_shadow=SimpleNamespace(load_source="bogus"), ems_learned=LearnedState()
    )
    block = diagnostics._load_source_report(coordinator, "none")
    assert block == {
        "source": None,
        "fallback_reason": "none",
        "promotion_gate_switched": None,
    }
    # Not a LearnedState at all: also null, no raise.
    coordinator.ems_learned = None
    assert (
        diagnostics._load_source_report(coordinator, "none")["promotion_gate_switched"]
        is None
    )


async def test_load_components_reports_the_skipped_immature_add_back(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The skipped add-back (this plan and the persistent per-day counter)."""
    from datetime import UTC, datetime, timedelta

    from homeassistant.util import dt as dt_util

    coordinator = setup_integration.runtime_data
    t0 = datetime(2027, 1, 5, 11, 0, tzinfo=UTC)
    keys = [(t0 + timedelta(minutes=15 * i)).isoformat() for i in range(4)]
    coordinator._ems_addback_skipped = dict.fromkeys(keys, 0.15)
    coordinator.load_alignment = None
    coordinator.runtime_store = None
    from custom_components.alpha_ems_manager.ems_runtime import learned

    state = learned.restore_load_alignment(coordinator)
    state["addback_skipped"] = dict.fromkeys(keys, 0.15)

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["forecast_history"]["provenance"]["load_components"]
    day = dt_util.as_local(t0).date().isoformat()
    assert block["addback_skipped_immature"] == {
        "quarters": 4,
        "kwh": 0.6,
        "per_day": {day: {"quarters": 4, "kwh": 0.6}},
    }


async def test_load_components_skipped_add_back_is_empty_without_data(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Nothing skipped (or unreadable counter state) reports zeros, never raises."""
    coordinator = setup_integration.runtime_data
    coordinator._ems_addback_skipped = "garbage"
    coordinator.load_alignment = {"addback_skipped": "garbage"}

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["forecast_history"]["provenance"]["load_components"]
    assert block["addback_skipped_immature"] == {
        "quarters": 0,
        "kwh": 0.0,
        "per_day": {},
    }


async def test_load_components_mean_kw_and_missing_inputs(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Mean kW over four quarters; empty and missing inputs never raise."""
    from datetime import UTC, datetime, timedelta
    from unittest.mock import patch

    coordinator = setup_integration.runtime_data
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    coordinator._ems_issued_components = {
        t0 + timedelta(minutes=15 * i): (0.1, 0.05, 0.05) for i in range(4)
    }
    block = diagnostics_module._load_components_report(coordinator)
    assert block["mean_forecast_kw_next_24h"] == 0.8

    coordinator._ems_issued_components = {}
    block = diagnostics_module._load_components_report(coordinator)
    assert block["mean_forecast_kw_next_24h"] == 0.0

    del coordinator._ems_issued_components
    with (
        patch.object(
            diagnostics_module.storage_reader,
            "learned_days",
            side_effect=RuntimeError("boom"),
        ),
        patch.object(diagnostics_module, "entry_options", return_value={}),
    ):
        block = diagnostics_module._load_components_report(coordinator)
    assert block["mean_forecast_kw_next_24h"] == 0.0
    assert block["base_profile"] == {"learned_days": 0, "flex_roles_subtracted": []}


async def test_load_components_base_profile_counts_full_days_only(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Only stored days with a full 96 quarters feed the base profile."""
    from types import SimpleNamespace
    from unittest.mock import patch

    n = diagnostics_module.SLOTS_PER_DAY
    records = [SimpleNamespace(interval_count=n) for _ in range(3)] + [
        SimpleNamespace(interval_count=n - 1)
    ]
    with patch.object(
        diagnostics_module.storage_reader, "learned_days", return_value=records
    ):
        block = diagnostics_module._load_components_report(
            setup_integration.runtime_data
        )
    assert block["base_profile"]["learned_days"] == 3


async def test_bias_evidence_block_is_exposed_and_never_applied(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The passive flex evidence appears next to bias_correction (#3659)."""
    from unittest.mock import patch

    coordinator = setup_integration.runtime_data
    coordinator.bias_evidence_rows = [
        {"day": "2027-01-05", "eligible": True, "forecast_share": 0.8, "bias_pct": 3.0}
    ]
    with patch.object(
        diagnostics_module,
        "entry_options",
        return_value={const.CONF_DEVICE_ROLES: {"sensor.synthetic_boiler": "boiler"}},
    ):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["bias_evidence"]
    assert block["route"] == "flex"
    assert block["evidence_days"] == 1
    assert block["required_days"] is None
    assert block["status"] == "not_applied_by_design"
    assert block["applied"] is False
    assert block["applied"] is False
    assert "positive means over-forecast" in block["sign_convention"]
    assert block["days"][0]["day"] == "2027-01-05"


async def test_flex_bias_shadow_block_carries_gate_and_is_never_applied(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The shadow block shows the read-only gate verdict (#4000)."""
    from unittest.mock import patch

    coordinator = setup_integration.runtime_data
    coordinator.flex_bias_shadow_rows = [
        {"day": f"2027-01-{d:02d}", "improvement_kwh": 0.3} for d in range(1, 8)
    ]
    with patch.object(
        diagnostics_module,
        "entry_options",
        return_value={const.CONF_DEVICE_ROLES: {"sensor.synthetic_boiler": "boiler"}},
    ):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["flex_bias_shadow"]
    assert block["route"] == "flex"
    assert block["applied"] is False
    assert block["gate"]["status"] == "passed"
    assert block["gate"]["streak_days"] == 7
    assert block["gate"]["required_days"] == 7
    promo = block["promotion"]
    assert promo["criterion_met"] is False
    assert promo["reason"] == "collecting_days"
    assert promo["days"] == 0
    assert promo["thresholds"]["max_under_pct"] == 5.0
    for key in ("promotion_fast", "promotion_intraday"):
        assert block[key]["reason"] == "collecting_days"
        assert block[key]["criterion_met"] is False
    assert block["flagged_days"] == {"count": 0, "fast_better": 0, "days": []}
    rule = block["outlier_rule"]
    assert rule["days_with_rule"] == 0
    assert rule["mean_err_7d_with_rule_kwh"] is None
    assert "promotion" not in payload.get("bias_correction", {})


async def test_bias_correction_load_reason_follows_flex_role_options(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A mapped boiler turns the load reason into not_applied_by_design."""
    from unittest.mock import patch

    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        BiasCorrectionState,
    )

    setup_integration.runtime_data.bias_correction = BiasCorrectionState()

    async def _bias(roles: dict[str, str]) -> dict[str, Any]:
        with patch.object(
            diagnostics_module,
            "entry_options",
            return_value={const.CONF_DEVICE_ROLES: roles},
        ):
            payload = await async_get_config_entry_diagnostics(hass, setup_integration)
        return payload["bias_correction"]

    mapped = await _bias({"sensor.synthetic_boiler": "boiler"})
    assert mapped["load"]["reason"] == "not_applied_by_design"
    assert mapped["load"]["applied_factor"] == 1.0
    assert mapped["load"]["evidence_block"] == "bias_evidence"
    assert "Not applied by design" in mapped["load"]["note"]
    assert mapped["pv"]["reason"] == "below_minimum_evidence"
    assert "evidence_block" not in mapped["pv"]
    unmapped = await _bias({})
    assert "evidence_block" not in unmapped["load"]
    assert "note" not in unmapped["load"]
    assert unmapped["load"]["reason"] == "below_minimum_evidence"


@pytest.mark.parametrize(
    ("roles", "reason", "boiler", "expected"),
    [
        (
            {"sensor.synthetic_boiler": "boiler"},
            "no_history",
            0.0,
            "fallback_no_history",
        ),
        ({}, "no_history", 0.0, "no_boiler"),
        ({"sensor.synthetic_boiler": "boiler"}, "none", 0.0, "no_forecast"),
        ({}, "none", 0.0, "no_boiler"),
        ({"sensor.synthetic_boiler": "boiler"}, "no_history", 0.05, "ok"),
        ({}, "no_history", 0.05, "ok"),
        ({"sensor.synthetic_boiler": "boiler"}, "none", 0.05, "ok"),
    ],
)
async def test_load_components_boiler_status_names_the_cause(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    roles: dict[str, str],
    reason: str,
    boiler: float,
    expected: str,
) -> None:
    """A mapped boiler with an empty forecast never reads ``no_boiler``."""
    from datetime import UTC, datetime
    from unittest.mock import patch

    coordinator = setup_integration.runtime_data
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    coordinator._ems_issued_components = {
        t0 + timedelta(minutes=15 * i): (0.1, 0.05, boiler) for i in range(100)
    }
    coordinator._ems_load_fallback = reason

    with patch.object(
        diagnostics_module,
        "entry_options",
        return_value={const.CONF_DEVICE_ROLES: roles},
    ):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["forecast_history"]["provenance"]["load_components"]

    assert set(block) == LOAD_COMPONENT_KEYS
    assert block["boiler_status"] == expected
    assert block["base_profile"]["flex_roles_subtracted"] == (
        ["boiler"] if roles else []
    )
    assert "sensor." not in json.dumps(block)


def test_current_reserve_kwh_from_percent_and_capacity() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _current_reserve_kwh,
    )

    def coord(pct, capacity=20.0):
        return SimpleNamespace(
            _reserve_floor_percent=lambda: pct,
            config=SimpleNamespace(battery_capacity_kwh=capacity),
        )

    assert _current_reserve_kwh(coord(40)) == pytest.approx(8.0)
    assert _current_reserve_kwh(coord(None)) is None
    assert _current_reserve_kwh(coord(40, 0)) is None
    assert _current_reserve_kwh(SimpleNamespace()) is None


async def test_insight_passes_current_reserve_to_comparison(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    import dataclasses
    from datetime import timedelta
    from unittest.mock import patch

    from homeassistant.util import dt as dt_util

    coordinator = setup_integration.runtime_data
    yesterday = (dt_util.now().date() - timedelta(days=1)).isoformat()
    coordinator.evidence_store.merge_section(
        yesterday,
        "evaluation",
        {"end_soc_kwh": {"baseline": {"value": 2.5, "label": "model"}}},
    )
    with (
        patch.object(coordinator, "_reserve_floor_percent", return_value=40),
        patch.object(
            coordinator,
            "config",
            dataclasses.replace(coordinator.config, battery_capacity_kwh=20.0),
        ),
    ):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    cmp = payload["insight"]["comparison"]
    assert cmp["baseline_reserve_respected"] is False
    assert cmp["baseline_end_soc_below_reserve_kwh"] == 5.5
    with patch.object(coordinator, "_reserve_floor_percent", return_value=None):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    cmp = payload["insight"]["comparison"]
    assert cmp["baseline_reserve_respected"] is None
    assert cmp["baseline_end_soc_below_reserve_kwh"] is None


async def test_insight_block_has_all_keys_and_none_without_data(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The insight block is present, complete, JSON-serialisable and null-safe."""
    import json

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    insight = payload["insight"]
    assert set(insight) == {
        "active_strategy",
        "fallback_reason",
        "solve_time_ms",
        "plan_horizon_h",
        "plan_horizon_steps",
        "plan_horizon_limit_reason",
        "plan_day2_pv_used",
        "plan_net_cost_eur",
        "plan_terminal_value_eur",
        "plan_terminal_slope_eur_kwh",
        "plan_terminal_basis",
        "plan_terminal_share",
        "plan_terminal_detail",
        "plan_objective_breakdown",
        "plan_terminal_breakeven_avoided_ac_eur_kwh",
        "plan_terminal_share_explanation",
        "net_today_eur",
        "net_month_eur",
        "cash_result_today_eur",
        "stored_value_today_eur",
        "net_incl_stored_value_today_eur",
        "last_campaign_trade_result_eur",
        "last_campaign_ended_at",
        "comparison",
        "forecast_quality",
        "missed",
        "price_fill",
        "curtailment",
        "valuation_basis",
        "weekly_ledger",
        "year_totals",
        "netting_headroom",
        "reconciliation",
        "weather_quality",
        "trading_gain_vs_self_consumption_eur",
        "trading_gain_explanation",
    }
    basis = insight["valuation_basis"]
    assert basis["figures"]["net_result_eur"] == "stored_value_rate"
    assert basis["figures"]["grid_bucket_value_eur"] == "inventory_average_cost"
    assert basis["authoritative_for_realised"] == "stored_value_rate"
    assert basis["inventory_in_realised_sum"] is False
    assert basis["conversion_loss_counted_once"] is True
    assert basis["wear_counted_once"] is True
    assert insight["weather_quality"] is None
    assert insight["trading_gain_vs_self_consumption_eur"] is None
    assert insight["trading_gain_explanation"]["unit"] == "EUR"
    json.dumps(insight)


async def test_insight_missed_reads_stored_evaluation_when_memory_is_empty(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Empty in-memory reports fall back to the newest stored day evaluation."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    coordinator = setup_integration.runtime_data
    coordinator.insight_reports.pop("missed", None)
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["insight"]["missed"]["reason"] == "no_closed_day"
    assert payload["insight"]["missed"]["lost_eur"] is None

    yesterday = (dt_util.now().date() - timedelta(days=1)).isoformat()
    coordinator.evidence_store.merge_section(
        yesterday,
        "evaluation",
        {"regret_eur": {"value": 0.8, "label": "model"}, "bound_label": "upper_bound"},
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    missed = payload["insight"]["missed"]
    assert missed["lost_eur"] == 0.8
    assert missed["regret_eur"] == 0.8
    assert missed["source"] == "stored"
    assert missed["day"] == yesterday
    assert missed["bound_label"] == "upper-bound"

    coordinator.evidence_store.merge_section(
        yesterday,
        "evaluation",
        {"regret_eur": {"label": "not computed", "reason": "no_prices"}},
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["insight"]["missed"]["lost_eur"] is None
    assert payload["insight"]["missed"]["reason"] == "no_prices"


async def test_insight_comparison_settles_the_stored_day(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The comparison shows the stored day's costs in EUR, or says why not."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    coordinator = setup_integration.runtime_data
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    empty = payload["insight"]["comparison"]
    assert empty["realised_cost_eur"] is None
    assert empty["saving_vs_baseline_eur"] is None
    assert empty["reason"] == "no_closed_day"
    assert empty["baseline_reserve_respected"] is None
    assert empty["baseline_end_soc_below_reserve_kwh"] is None

    yesterday = (dt_util.now().date() - timedelta(days=1)).isoformat()
    coordinator.evidence_store.merge_section(
        yesterday,
        "evaluation",
        {
            "realised_cost_eur": {"value": 2.0, "label": "derived"},
            "baseline_cost_eur": {"value": 3.5, "label": "derived"},
            "hindsight_cost_eur": {"value": 1.5, "label": "model"},
            "regret_eur": {"value": 0.5, "label": "model"},
        },
    )
    coordinator.evidence_store.merge_section(
        yesterday, "regret", {"steps": {"issued": {"value": 2.25, "label": "model"}}}
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    cmp = payload["insight"]["comparison"]
    assert cmp["day"] == yesterday
    assert cmp["realised_cost_eur"] == 2.0
    assert cmp["baseline_cost_eur"] == 3.5
    assert cmp["hindsight_cost_eur"] == 1.5
    assert cmp["regret_eur"] == 0.5
    assert cmp["issued_plan_cost_eur"] == 2.25
    assert cmp["saving_vs_baseline_eur"] == 1.5
    assert cmp["reason"] is None
    assert cmp["assumptions"] is None
    assert cmp["flags"] == ["assumptions_unrecorded"]
    one = {
        "round_trip_percent": 88.0,
        "round_trip_source": "learned",
        "wear_eur_per_dc_kwh": 0.03,
        "wear_source": "derived",
    }
    coordinator.evidence_store.merge_section(
        yesterday, "evaluation", {"assumptions": one}
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    cmp = payload["insight"]["comparison"]
    assert cmp["assumptions"] == one
    assert cmp["flags"] == []


async def test_insight_reconciliation_with_data(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A stored week result is serialised as plain JSON types."""
    import json
    from datetime import date

    from custom_components.alpha_ems_manager.ems.insight.reconcile_summary import (
        WeekReconciliation,
    )

    coordinator = setup_integration.runtime_data
    coordinator.insight_reports["reconciliation"] = WeekReconciliation(
        "failing", (date(2026, 3, 4),), 7
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["insight"]["reconciliation"] == {
        "reconciliation_ok": False,
        "status": "failing",
        "failing_days": ["2026-03-04"],
        "days": 7,
    }
    json.dumps(payload["insight"])


async def test_ev_write_evidence_block_reaches_the_diagnostics_payload(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The read-only evidence of the EV write path is in ``ev_write``."""
    ev_write = setup_integration.runtime_data.ems_shadow.ev_write
    now = dt_util.utcnow()
    ev_write.last_written = 12.0
    ev_write.written_at = now - timedelta(minutes=10)
    ev_write.max_written = 14.0
    ev_write.writes_over_limit = 3
    ev_write.last_readback = 12.0
    ev_write.readback_at = now
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    evidence = payload["ev_write"]["evidence"]
    assert evidence["max_written_a"] == 14.0
    assert evidence["writes_over_16a"] == 3
    assert evidence["last_written_a"] == 12.0
    assert evidence["last_readback_a"] == 12.0
    assert evidence["readback_matches_write"] is True
    assert 9.5 <= evidence["ttl_age_min"] <= 10.5
    assert evidence["ttl_min"] == const.EV_WRITE_TIME_TO_LIVE_MINUTES


async def test_planned_release_failure_reaches_the_diagnostics_payload(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The planned-release marker is in ``ev_write``; None when nothing failed."""
    runner = setup_integration.runtime_data.ems_shadow
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert "ev_write" in payload
    assert payload["ev_write"]["planned_release_failure"] is None
    runner.ev_planned_release_failure = "authorization_required"
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["ev_write"]["planned_release_failure"] == "authorization_required"


async def test_insight_year_totals_show_source_and_flag(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The last year totals of the runner appear with source and partial flag."""
    from custom_components.alpha_ems_manager.ems.tariffs.year_totals import YearTotals

    coordinator = setup_integration.runtime_data
    coordinator.ems_shadow.year_totals = None
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["insight"]["year_totals"] is None
    coordinator.ems_shadow.year_totals = YearTotals(4.0, 1.5, "ledger", True)
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["insight"]["year_totals"] == {
        "source": "ledger",
        "partial_year": True,
        "import_kwh": 4.0,
        "export_kwh": 1.5,
        "import_reason": "ok",
        "export_reason": "ok",
    }
    coordinator.ems_shadow.year_totals = YearTotals(
        0.0, 0.0, "ledger", True, "not_configured", "no_row_at_year_start"
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["insight"]["year_totals"]
    assert block["import_reason"] == "not_configured"
    assert block["export_reason"] == "no_row_at_year_start"


_NETTING_HEADROOM_KEYS = {
    "headroom_source",
    "period_start",
    "period_end",
    "period_start_source",
    "headroom_kwh",
    "lower_bound_kwh",
    "reliability",
    "covered_from",
    "uncovered_days",
    "gap_days",
    "reset_events",
    "last_row_age_h",
    "fallback_active",
    "fallback_reason",
}


def _headroom(**kw):
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.tariffs.netting_headroom import (
        NettingHeadroom,
    )

    base = {
        "headroom_kwh": 120.0,
        "lower_bound_kwh": 0.0,
        "reliability": "complete",
        "source": "statistics",
        "period_start": datetime(2026, 12, 31, 23, tzinfo=UTC),
        "period_end": datetime(2027, 12, 31, 23, tzinfo=UTC),
        "covered_from": datetime(2026, 12, 31, 23, tzinfo=UTC),
        "uncovered_days": 0,
        "gap_days": 0,
        "reset_events": 0,
        "last_row_age_h": 0.5,
        "fallback_reason": None,
    }
    return NettingHeadroom(**{**base, **kw})


async def test_insight_netting_headroom_missing_is_all_none(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """No runner result: the 14 keys are present, all None, JSON-safe."""
    import json

    coordinator = setup_integration.runtime_data
    coordinator.ems_shadow.netting_headroom = None
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["insight"]["netting_headroom"]
    assert set(block) == _NETTING_HEADROOM_KEYS
    assert all(v is None for v in block.values())
    json.dumps(payload["insight"])


async def test_insight_netting_headroom_complete_has_no_fallback(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Complete statistics: fallback inactive, reason None, exactly 14 keys."""
    import json

    coordinator = setup_integration.runtime_data
    coordinator.ems_shadow.netting_headroom = _headroom()
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["insight"]["netting_headroom"]
    assert set(block) == _NETTING_HEADROOM_KEYS
    assert block["fallback_active"] is False
    assert block["fallback_reason"] is None
    assert block["headroom_source"] == "statistics"
    assert block["headroom_kwh"] == 120.0
    assert block["period_start"] == "2026-12-31T23:00:00+00:00"
    json.dumps(payload["insight"])


async def test_insight_netting_headroom_fallback_shows_reason(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A lower-bound fallback is flagged active with its reason."""
    import json

    coordinator = setup_integration.runtime_data
    coordinator.ems_shadow.netting_headroom = _headroom(
        headroom_kwh=40.0,
        lower_bound_kwh=40.0,
        reliability="partial_lower_bound",
        source="statistics_lower_bound",
        uncovered_days=30,
        fallback_reason="lower_bound_used",
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["insight"]["netting_headroom"]
    assert block["fallback_active"] is True
    assert block["fallback_reason"] == "lower_bound_used"
    assert block["reliability"] == "partial_lower_bound"
    assert block["uncovered_days"] == 30
    json.dumps(payload["insight"])


async def test_insight_netting_headroom_non_statistics_source_is_fallback(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A manual source without a reason still counts as fallback."""
    coordinator = setup_integration.runtime_data
    coordinator.ems_shadow.netting_headroom = _headroom(source="manual")
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["insight"]["netting_headroom"]
    assert block["fallback_active"] is True
    assert block["fallback_reason"] is None


async def test_insight_netting_headroom_period_start_source(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Default calendar year without option, ``option`` with a stored date."""
    coordinator = setup_integration.runtime_data
    coordinator.ems_shadow.netting_headroom = _headroom()
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert (
        payload["insight"]["netting_headroom"]["period_start_source"]
        == "default_calendar_year"
    )
    coordinator.config = replace(
        coordinator.config, netting_period_start_month=7, netting_period_start_day=1
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["insight"]["netting_headroom"]["period_start_source"] == "option"


async def test_unloaded_entry_reports_the_price_source_disabled(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The early-return branch carries ``price_source`` and the integration block."""
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert payload["price_source"] == {"enabled": False}
    assert payload["integration"]["loaded"] is False
    assert payload["installation_profile"] is None


# --- Privacy scan -----------------------------------------------------------
#
# The repository is public and diagnostics downloads get pasted into issues, so
# the payload must not carry identifying strings beyond what is documented. The
# scan walks every string (and every key) of the payload.

#: Home Assistant entity-id shape: ``<domain>.<object_id>`` for the domains an
#: energy setup uses. Anchoring on real domains keeps prose such as "beta.19"
#: or "e.g." from matching.
_ENTITY_ID = re.compile(
    r"\b(?:sensor|binary_sensor|switch|input_boolean|input_number|input_select|"
    r"input_text|input_datetime|timer|number|select|button|climate|light|"
    r"device_tracker|person|zone|weather|water_heater|cover|fan|lock|"
    r"automation|script|scene|sun|calendar)\.[a-z0-9][a-z0-9_]*\b"
)
#: A long opaque run with both a letter and a digit (API keys, JWTs, ULIDs, hex
#: digests). Snake_case reason codes have no digits and ISO timestamps contain
#: ``:`` so neither matches.
_TOKEN_RUN = re.compile(r"[A-Za-z0-9+/_=\-]{20,}")
#: Well-known credential prefixes, whatever their length.
_TOKEN_PREFIX = re.compile(r"\b(?:eyJ|sk-|xox[bp]-|Bearer\s)", re.IGNORECASE)
#: Address-like values: IPv4, e-mail, URL, MAC address.
_ADDRESS_VALUE = re.compile(
    r"\b\d{1,3}(?:\.\d{1,3}){3}\b"
    r"|[^\s@]+@[^\s@]+\.[a-z]{2,}"
    r"|\b[a-z][a-z0-9+.-]*://"
    r"|\b[0-9a-f]{2}(?::[0-9a-f]{2}){5}\b",
    re.IGNORECASE,
)
#: Config-field names that carry an address, even when the value looks harmless.
_ADDRESS_KEY = re.compile(
    r"(?:^|_)(?:address|street|postcode|postal|zip|city|latitude|longitude|host|"
    r"hostname|url|email|mail|phone|ssid)(?:_|$)",
    re.IGNORECASE,
)


def _privacy_allow_list(entry: MockConfigEntry) -> dict[str, set[str]]:
    """Return the only places an entity id or opaque id may appear.

    Narrow on purpose: a payload path (list indexes collapsed to ``[]``) maps to
    the exact values allowed there, so the same id turning up anywhere else, or
    a different id turning up at an allowed path, still fails.
    """
    configured = {
        value
        for key, value in entry.data.items()
        if key.endswith("_entity") and isinstance(value, str)
    }
    # Documented: the user's own configured source sensors, reported so a support
    # request can see which sensors are wired and whether they exist.
    allowed = {
        f"sources.{name}.entity_id": configured
        for name in (
            "house_load",
            "daily_house_load_validation",
            "battery_soc",
            "battery_power",
            "pv_power",
            "grid_power",
        )
    }
    allowed["energy_balance.source_entities[]"] = configured
    # Documented: helper entities the integration (or the vendor integration it
    # drives) owns. These are constants of the code base, not user data.
    allowed["control.device.owner_marker_entity"] = {BOOLEAN_EXECUTION_OWNER}
    allowed["control.device.charge_timer_entity"] = {CHARGE_FAMILY.timer}
    allowed["control.device.dispatch_timer_entity"] = {DISPATCH_TIMER}
    # Documented: the config-entry id of the Frank Energie entry, an opaque
    # Home Assistant id rather than a credential.
    allowed["consumed_integrations.frank_entry_id"] = {
        str(entry.data["frank_entry_id"])
    }
    # Documented: the ``entry`` block lists the config entry data as stored, so
    # the same source entity ids and the opaque Frank entry id show up there.
    for key, value in entry.data.items():
        if key.endswith("_entity") and isinstance(value, str):
            allowed[f"entry.data.{key}"] = {value}
    allowed["entry.data.frank_entry_id"] = {str(entry.data["frank_entry_id"])}
    # Documented: the top-level ``options`` block is the effective merge of the
    # entry data and options, so the same configured ids show up there.
    for key, value in {**entry.data, **entry.options}.items():
        if isinstance(value, str):
            allowed[f"options.{key}"] = {value}
    # Documented: the backtest comparison reason is a fixed code constant that
    # happens to contain a digit run ("fewer_than_14_scored_days").
    allowed["forecast_history.provenance.load_backtest.comparison.reason"] = {
        REASON_FEW_DAYS
    }
    # Documented: the sourced warranty terms of the wear resolver cite the public
    # vendor warranty document (a constant of the code base, not user data).
    for name, term in const.WARRANTY_TERMS.items():
        allowed[f"parameter_provenance.wear.inputs.warranty_terms.{name}.source"] = {
            term["source"]
        }
    return allowed


def _privacy_findings(
    payload: object, allowed: dict[str, set[str]], path: str = ""
) -> list[str]:
    """Return one finding per privacy-sensitive string in ``payload``."""
    findings: list[str] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            if _ADDRESS_KEY.search(str(key)) and value not in (None, "", False):
                findings.append(f"{path}.{key}: address-like key")
            findings += _privacy_findings(value, allowed, f"{path}.{key}".lstrip("."))
    elif isinstance(payload, (list, tuple, set)):
        for item in payload:
            findings += _privacy_findings(item, allowed, f"{path}[]")
    elif isinstance(payload, str):
        if payload in allowed.get(path, ()):
            return findings
        if _ENTITY_ID.search(payload):
            findings.append(f"{path}: entity id {payload!r}")
        if _ADDRESS_VALUE.search(payload):
            findings.append(f"{path}: address {payload!r}")
        if _TOKEN_PREFIX.search(payload) or any(
            re.search(r"\d", run) and re.search(r"[A-Za-z]", run)
            for run in _TOKEN_RUN.findall(payload)
        ):
            findings.append(f"{path}: token-like value {payload!r}")
    return findings


async def test_diagnostics_payload_passes_the_privacy_scan(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """No entity id, token or address outside the documented allow-list."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert _privacy_findings(payload, _privacy_allow_list(setup_integration)) == []


@pytest.mark.parametrize(
    ("where", "value"),
    [
        # A configured entity id in a block that has no business carrying one.
        (("integration", "note"), "sensor.example_x"),
        # The same id inside a list, and inside free text.
        (("learning", "ids"), ["sensor.example_x"]),
        (("forecast", "detail"), "reads sensor.example_x every minute"),
        # An unlisted id at an allow-listed path.
        (("sources", "house_load", "entity_id"), "sensor.example_x"),
        # Tokens and addresses.
        (("integration", "note"), "eyJhbGciOiJIUzI1NiJ9.payload"),
        (("integration", "note"), "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6"),
        (("integration", "note"), "192.0.2.10"),
        (("integration", "note"), "user@example.com"),
        (("integration", "note"), "http://example.invalid/hook"),
        (("integration", "host"), "example-host"),
    ],
)
async def test_the_privacy_scan_fails_on_an_injected_leak(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    where: tuple[str, ...],
    value: Any,
) -> None:
    """The scan is not vacuous: injecting a leak makes it report one."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    allowed = _privacy_allow_list(setup_integration)
    assert _privacy_findings(payload, allowed) == []

    node = payload
    for key in where[:-1]:
        node = node.setdefault(key, {})
    node[where[-1]] = value

    assert _privacy_findings(payload, allowed)


async def test_emergency_reserve_section_reports_the_live_decision(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Off: a bare section. With a decision on the coordinator: its figures."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
        ReserveDecision,
        RiskAssessment,
        RiskLevel,
        SourceReport,
        SourceStatus,
    )

    off = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert off["emergency_reserve"] == {
        "enabled": False,
        "next_change_status": "reserve_unavailable",
        "next_change_status_reason": "reserve_disabled",
        "next_change_horizon_end": None,
        "manual_min_soc_ignored": False,
        "manual_min_soc_stored_percent": (
            setup_integration.runtime_data.config.battery_min_soc_percent
        ),
    }
    # One guard block: the duplicate hold and enforcement blocks are gone.
    assert "enforcement" not in off["emergency_reserve"]
    assert "floor_hold" not in off["emergency_reserve"]
    guard = off["backup_reserve"]
    assert {"reserve_guard", "reserve_guard_reason", "readback_pct"} <= set(guard)
    assert set(guard["post_write_peak"]) == {
        "peak_kw",
        "window_start_at",
        "write_level",
        "ceiling_kw",
        "above_ceiling",
        "window_closed",
        "write_kind",
        "previous_level",
        "direction",
        "first_above_ceiling_after_s",
        "peak_export_kw",
        "samples_above_ceiling",
        "seconds_above_ceiling",
    }
    # #3789: the shadow worthy record sits in the guard block.
    assert set(guard["would_be_worthy"]) == {
        "worthy",
        "would_be_worthy",
        "reason",
        "hold_value_eur",
        "hold_value_eur_old",
        "hold_value_eur_corrected",
        "option_on",
        "steers_nothing",
    }
    assert not [k for k in guard if k.startswith("fallback_hold_")]
    # #3254: the daily write slots kept for restoring a released hold.
    assert guard["financial_slots_reserved"] == FINANCIAL_RESTORE_RESERVED_WRITES
    assert guard["financial_charge_slots_reserved"] == FINANCIAL_CHARGE_PROTECT_WRITES
    # #3385: the persistent daily summary of wasted financial writes.
    assert guard["financial_write_summary"] == {
        "low_benefit_writes": 0,
        "hold_skips": {},
        "unprotected_holds": [],
    }
    # #3806: the last hold benefit sits next to it, not inside it.
    assert guard["last_hold_benefit"] is None

    now = dt_util.utcnow()
    setup_integration.runtime_data.emergency_reserve = ReserveDecision(
        enabled=True,
        risk=RiskAssessment(
            level=RiskLevel.ANNOUNCED,
            reason_code="planned_interruption",
            reason="planned",
            window_start=now,
            window_end=now + timedelta(hours=4),
            expected_duration=timedelta(hours=4),
            since=now,
        ),
        floor_frac_per_step=(1.0,),
        current_reserve_frac=1.0,
        current_reserve_kwh=10.0,
        backup_hours=5.5,
        next_change_at=now + timedelta(hours=4),
        next_change_frac=0.3,
        horizon_end=now + timedelta(hours=24),
        cost_eur=0.42,
        sources=(
            SourceReport(
                source_id="calendar",
                status=SourceStatus.OK,
                fetched_at=now,
                max_age=timedelta(hours=6),
            ),
        ),
    )
    on = await async_get_config_entry_diagnostics(hass, setup_integration)
    section = on["emergency_reserve"]
    assert section["level"] == "announced"
    assert section["percent"] == 100.0 and section["kwh"] == 10.0
    assert section["usable_reserve_hours"] is None
    assert section["backup_hours"] == 5.5 and section["cost_eur"] == 0.42
    assert section["next_change_percent"] == 30.0
    assert section["next_change_status"] == "scheduled"
    assert section["next_change_status_reason"] is None
    assert section["next_change_horizon_end"] == (now + timedelta(hours=24)).isoformat()
    assert section["sources"][0]["source"] == "calendar"
    assert section["sources"][0]["status"] == "ok"
    assert section["percent_basis"] is None  # decision built without the field
    # Built without season detail: the block is there, with empty values.
    assert section["season"] == {
        "mean_temp_c": None,
        "threshold_c": None,
        "weather_source": None,
        "basis": None,
        "step_levels": [],
        "window_start_month": None,
        "window_end_month": None,
    }
    assert section["reason_kind"] == "risk"
    assert section["unavailable_sources"] == []
    assert "enforcement" not in section and "floor_hold" not in section
    # A source-health reason code is a label: kind and unavailable names only.
    health = replace(
        setup_integration.runtime_data.emergency_reserve,
        risk=RiskAssessment(
            level=RiskLevel.NORMAL,
            reason_code="source_unavailable:weather_warnings",
            reason="weather_warnings unavailable",
            window_start=None,
            window_end=None,
            expected_duration=None,
            since=now,
        ),
        percent_basis="load",
        sources=(
            SourceReport(
                source_id="weather_warnings",
                status=SourceStatus.ERROR,
                fetched_at=None,
                max_age=timedelta(hours=1),
                detail="secret detail",
            ),
            SourceReport(
                source_id="calendar",
                status=SourceStatus.OK,
                fetched_at=now,
                max_age=timedelta(hours=6),
            ),
        ),
    )
    setup_integration.runtime_data.emergency_reserve = health
    unhealthy = await async_get_config_entry_diagnostics(hass, setup_integration)
    section = unhealthy["emergency_reserve"]
    assert section["reason_kind"] == "source_status"
    assert section["percent_basis"] == "load"
    assert section["unavailable_sources"] == ["weather_warnings"]
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import diagnostics as diagnostics_module
    from custom_components.alpha_ems_manager.battery import BatteryReserve
    from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
        physical_floor_percent,
    )

    coordinator = setup_integration.runtime_data
    coordinator.data = {
        **(coordinator.data or {}),
        "battery_plan": SimpleNamespace(
            target_day=None,
            reserve=BatteryReserve(
                configured_min_soc_percent=12.0,
                effective_min_soc_percent=12.0,
                source="configured",
                discharge_floor_percent=37.0,
            ),
        ),
    }
    coordinator.ems_shadow._emergency.reserve_source = "last_good"
    # The plan section needs a full plan; only the reserve is under test here.
    monkeypatch.setattr(diagnostics_module, "_battery_report", lambda *a, **k: {})
    wired = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "emergency_reserve"
    ]
    # Sourced from the corrected physical floor, not the plan reserve (12.0).
    assert wired["protection_floor_percent"] == physical_floor_percent(
        coordinator.config.battery_min_soc_percent,
        {**setup_integration.data, **setup_integration.options},
        None,
    )
    assert wired["write_floor_percent"] == 37.0
    assert wired["reserve_source"] == "last_good"
    assert wired["floor_source"] == "default"
    assert wired["floor_confirmed"] is False
    assert wired["inverter_cutoff_percent"] is None
    assert wired["backup_reserve_readback_percent"] is None
    hass.states.async_set(
        "number.alphaess_discharge_cutoff_soc", "10", {"unit_of_measurement": "%"}
    )
    read = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "emergency_reserve"
    ]
    # Configured minimum (reserve OFF) vs a read cutoff of 10: the option binds
    # when it is higher; the cutoff is only reported separately.
    configured = coordinator.config.battery_min_soc_percent
    assert read["manual_min_soc_stored_percent"] == configured
    assert read["inverter_cutoff_percent"] == 10.0
    assert read["inverter_cutoff_entity_class"] == "number"
    assert read["backup_reserve_readback_percent"] == read["inverter_cutoff_percent"]
    assert read["floor_confirmed"] is True
    if configured >= 10.0:
        assert read["binding"] == "configured_min"
        assert read["floor_source"] == "configured_minimum"
    else:
        assert read["binding"] == "inverter_cutoff"
        assert read["floor_source"] == "inverter_register"

    # Reserve ON, option 15, read-back cutoff 12 (synthetic): the manual option
    # is ignored; the floor is the read-back cutoff, never below it.
    from custom_components.alpha_ems_manager.const import (
        CONF_EMERGENCY_RESERVE_ENABLED,
    )

    real_options = diagnostics_module.entry_options
    monkeypatch.setattr(
        diagnostics_module,
        "entry_options",
        lambda c: {**real_options(c), CONF_EMERGENCY_RESERVE_ENABLED: True},
    )
    import dataclasses

    monkeypatch.setattr(
        coordinator,
        "config",
        dataclasses.replace(coordinator.config, battery_min_soc_percent=15.0),
    )
    hass.states.async_set(
        "number.alphaess_discharge_cutoff_soc", "12", {"unit_of_measurement": "%"}
    )
    on = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "emergency_reserve"
    ]
    # The read-back is reported but never the floor: it is the fixed protection.
    assert on["protection_floor_percent"] == 10.0
    assert on["floor_source"] == "hard_minimum"
    assert on["binding"] == "hard_minimum"
    assert on["manual_min_soc_stored_percent"] == 15.0
    assert on["inverter_cutoff_percent"] == 12.0
    assert on["backup_reserve_readback_percent"] == 12.0
    # A cutoff above the option is not followed either.
    hass.states.async_set(
        "number.alphaess_discharge_cutoff_soc", "30", {"unit_of_measurement": "%"}
    )
    high = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "emergency_reserve"
    ]
    assert high["protection_floor_percent"] == 10.0
    assert high["inverter_cutoff_percent"] == 30.0
    assert high["backup_reserve_readback_percent"] == 30.0


@pytest.mark.parametrize("state", ["off", "on_not_raised", "on_raised"])
async def test_manual_min_soc_is_reported_ignored_while_the_reserve_is_on(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    state: str,
) -> None:
    """On: the stored manual 20 is ignored and the resolved floor is reported."""
    import dataclasses
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager import diagnostics as diagnostics_module
    from custom_components.alpha_ems_manager.const import (
        CONF_EMERGENCY_RESERVE_ENABLED,
    )
    from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
        physical_floor,
    )
    from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
        ReserveDecision,
        RiskAssessment,
        RiskLevel,
    )

    coordinator = setup_integration.runtime_data
    monkeypatch.setattr(
        coordinator,
        "config",
        dataclasses.replace(coordinator.config, battery_min_soc_percent=20.0),
    )
    reserve_on = state != "off"
    real_options = diagnostics_module.entry_options
    monkeypatch.setattr(
        diagnostics_module,
        "entry_options",
        lambda c: {**real_options(c), CONF_EMERGENCY_RESERVE_ENABLED: reserve_on},
    )
    hass.states.async_set(
        "number.alphaess_discharge_cutoff_soc", "12", {"unit_of_measurement": "%"}
    )
    now = dt_util.utcnow()
    coordinator.emergency_reserve = ReserveDecision(
        enabled=reserve_on,
        risk=RiskAssessment(
            level=RiskLevel.ANNOUNCED if state == "on_raised" else RiskLevel.NORMAL,
            reason_code="planned_interruption" if state == "on_raised" else "none",
            reason="x",
            window_start=None,
            window_end=None,
            expected_duration=timedelta(hours=1),
            since=now,
        ),
        floor_frac_per_step=(0.8 if state == "on_raised" else 0.0,),
        current_reserve_frac=0.8 if state == "on_raised" else 0.0,
        current_reserve_kwh=8.0 if state == "on_raised" else 0.0,
        backup_hours=1.0,
        next_change_at=None,
        next_change_frac=None,
        horizon_end=None,
        cost_eur=None,
        sources=(),
    )
    section = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "emergency_reserve"
    ]
    expected = physical_floor(
        20.0,
        {**real_options(coordinator), CONF_EMERGENCY_RESERVE_ENABLED: reserve_on},
        12.0,
    )
    assert section["manual_min_soc_ignored"] is reserve_on
    assert section["manual_min_soc_stored_percent"] == 20.0
    assert section["protection_floor_percent"] == expected.percent
    assert section["floor_source"] == expected.source
    if reserve_on:
        assert expected.percent == 10.0  # fixed protection, not the read-back 12
    else:
        assert expected.percent == 20.0


async def test_the_control_block_reports_the_extended_dispatch_gate(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """With default options the gate is reported closed, with a named reason."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    control = payload["control"]

    assert control["extended_dispatch_gate"] == {
        "open": False,
        "reason": "not_recognised",
    }
    assert control["pv_switch_gate"] == {"open": False, "reason": "mode1_closed"}


async def test_the_control_block_reports_skipped_overlapping_writes(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """#4780: the counter is in the control block, 0 by default, live after a skip."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["control"]["skipped_overlapping_writes"] == 0

    coordinator = setup_integration.runtime_data
    coordinator.control_write_guard.skipped = 3
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["control"]["skipped_overlapping_writes"] == 3


async def test_the_control_block_reports_the_recognition(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """control.recognition is present, fails closed, and pins its key set."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    recognition = payload["control"]["recognition"]

    assert set(recognition) == {"recognised", "checks"}
    assert recognition["recognised"] is False
    for check in recognition["checks"]:
        assert set(check) == {"name", "ok", "detail"}


def _stored_report(hass: HomeAssistant, coordinator: Any, read_at: str) -> dict:
    from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot

    device = {**read_snapshot(hass).as_dict(), "read_at": read_at}
    return {**(coordinator.control_report or {}), "device": device}


async def test_control_device_is_read_fresh_and_stamped(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-1/AC-2: device is read at call time, carries read_at and age_s."""
    coordinator = setup_integration.runtime_data
    old = "2026-01-01T10:00:00+00:00"
    hass.states.async_set(
        DISPATCH_TIMER, "active", {"finishes_at": "2026-01-01T10:05:00+00:00"}
    )
    coordinator.data = {
        **(coordinator.data or {}),
        "control": _stored_report(hass, coordinator, old),
    }
    fresh = "2026-01-01T10:30:00+00:00"
    hass.states.async_set(DISPATCH_TIMER, "active", {"finishes_at": fresh})

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    device = payload["control"]["device"]

    assert device["dispatch_timer_finishes_at"] == fresh
    assert dt_util.parse_datetime(device["read_at"]) is not None
    assert device["age_s"] == 0.0


async def test_control_device_falls_back_to_stored_block_with_age(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-3: a failing read keeps the stored block, aged from its read_at."""
    coordinator = setup_integration.runtime_data
    read_at = dt_util.utcnow() - timedelta(seconds=480)
    coordinator.data = {
        **(coordinator.data or {}),
        "control": _stored_report(hass, coordinator, read_at.isoformat()),
    }

    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("read failed")

    monkeypatch.setattr(diagnostics_module, "read_snapshot", boom)
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    device = payload["control"]["device"]

    assert device["read_at"] == read_at.isoformat()
    assert 480.0 <= device["age_s"] < 540.0


def _room_coordinator(shadow, block_state=None, mode="active") -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(
        ems_shadow=SimpleNamespace(_room_shadow=tuple(shadow)),
        room_block_state=block_state,
        control_mode=mode,
    )


def _shadow(room_id: str, **kw: Any) -> Any:
    from custom_components.alpha_ems_manager.ems_runner import RoomShadow

    base = {"start_temp_c": 20.5, "band_min_c": 19.0, "band_max_c": 23.0}
    return RoomShadow(
        room_id,
        kw.pop("source", "legacy_fallback"),
        kw.pop("stage", "active"),
        **{**base, **kw},
    )


def test_climate_rooms_planning_off_three_legacy_units() -> None:
    """AC-1, AC-2, AC-6: three entries, exact fields, JSON serialisable."""
    coord = _room_coordinator(
        [_shadow(f"r{i}", reason="planning_off") for i in range(3)]
    )
    rooms = diagnostics_module._climate_rooms_report(coord)
    assert len(rooms) == 3
    for entry in rooms:
        assert tuple(entry) == diagnostics_module.CLIMATE_ROOM_KEYS
        assert set(entry["comfort_band_c"]) == {"min", "max"}
        assert entry["computed"] is True
        assert entry["writes_sent"] == 0 and entry["would_write"] is False
        assert entry["planned_kw"] is None
        assert entry["blocker"] == "planning_off"
        assert entry["source"] == "legacy_fallback"
    json.dumps(rooms)


def test_climate_rooms_settlement_7d_planning_off_and_no_meter() -> None:
    """#4093: every room reports settlement_7d; unknown values are None, never 0."""
    coord = _room_coordinator(
        [_shadow(f"r{i}", reason="planning_off") for i in range(3)]
    )
    coord.entry = SimpleNamespace(data={}, options={})
    rooms = diagnostics_module._climate_rooms_report(coord)
    for entry in rooms:
        settle = entry["settlement_7d"]
        assert tuple(settle) == (
            "planned_kwh",
            "measured_kwh",
            "planned_eur",
            "measured_eur",
            "delta_eur",
            "days_with_coverage",
            "reasons",
        )
        assert settle["planned_kwh"] is None and settle["measured_kwh"] is None
        assert settle["days_with_coverage"] == 0
        assert "planning_off" in settle["reasons"]
        assert "no_energy_meter" in settle["reasons"]
    json.dumps(rooms)


def test_climate_rooms_blocker_names_block_reason_and_unreadable() -> None:
    """AC-3: an active room block, an unreadable room and stage/control states."""
    from custom_components.alpha_ems_manager.ems.execution.room_block import (
        REASON_CENTRAL_OFF,
        RoomBlockState,
    )

    blocked = RoomBlockState(central_on=False)
    rooms = diagnostics_module._climate_rooms_report(
        _room_coordinator([_shadow("a")], blocked)
    )
    assert rooms[0]["blocker"] == REASON_CENTRAL_OFF
    rooms = diagnostics_module._climate_rooms_report(
        _room_coordinator(
            [_shadow("a", start_temp_c=None, reason="no_indoor_signal")], blocked
        )
    )
    assert rooms[0]["blocker"] == "no_indoor_signal"
    assert rooms[0]["computed"] is False
    free = RoomBlockState()
    rooms = diagnostics_module._climate_rooms_report(
        _room_coordinator([_shadow("a", stage="shadow")], free)
    )
    assert rooms[0]["blocker"] == "stage_shadow"
    rooms = diagnostics_module._climate_rooms_report(
        _room_coordinator([_shadow("a")], free, mode="shadow")
    )
    assert rooms[0]["blocker"] == "control_off"
    rooms = diagnostics_module._climate_rooms_report(
        _room_coordinator([_shadow("a")], free)
    )
    assert rooms[0]["blocker"] is None


def test_climate_rooms_empty_without_rooms() -> None:
    """AC-4: no rooms (or no runner) gives an empty list."""
    from types import SimpleNamespace

    assert diagnostics_module._climate_rooms_report(_room_coordinator([])) == []
    assert diagnostics_module._climate_rooms_report(SimpleNamespace()) == []


def test_climate_room_keys_are_documented() -> None:
    """AC-5: every field is in docs/ARCHITECTURE.md; renaming one fails here."""
    from pathlib import Path

    text = (Path(__file__).parent.parent / "docs" / "ARCHITECTURE.md").read_text(
        encoding="utf-8"
    )
    assert tuple(diagnostics_module.CLIMATE_ROOM_KEYS) == (
        "room_id",
        "source",
        "stage",
        "computed",
        "blocker",
        "comfort_band_c",
        "planned_kw",
        "would_write",
        "writes_sent",
        "settlement_7d",
    )
    assert "`climate_rooms`" in text
    assert not [k for k in diagnostics_module.CLIMATE_ROOM_KEYS if f"`{k}`" not in text]


async def test_climate_rooms_key_present_in_report(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-4/AC-6 through the real report: the key exists and serialises."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert isinstance(payload["climate_rooms"], list)
    json.dumps(payload["climate_rooms"])


async def test_control_device_keys_and_no_writes(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-4/AC-5: the two new keys are present; building diagnostics writes nothing."""
    from unittest.mock import AsyncMock, patch

    coordinator = setup_integration.runtime_data
    stored = _stored_report(hass, coordinator, "2026-01-01T10:00:00+00:00")
    coordinator.data = {**(coordinator.data or {}), "control": stored}
    with (
        patch.object(type(hass.services), "async_call", AsyncMock()) as call,
        patch.object(type(hass.states), "async_set") as sets,
    ):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    device = payload["control"]["device"]
    assert {"read_at", "age_s"} <= set(device)
    assert isinstance(device["age_s"], float) and device["age_s"] >= 0
    call.assert_not_called()
    sets.assert_not_called()
    # The stored report is left untouched (shallow copy only).
    assert coordinator.control_report is stored
    assert "age_s" not in stored["device"]


def _stale_execution_report(hass: HomeAssistant, coordinator: Any) -> dict:
    stored = _stored_report(hass, coordinator, "2026-01-01T10:00:00+00:00")
    stored["execution"] = {
        "lifecycle": {"state": "starting"},
        "ownership": {"state": "none"},
        "last_successful_write": None,
        "power": None,
    }
    return stored


async def test_control_execution_overlays_live_lifecycle_and_ownership(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale stored execution block shows the live state; stored is untouched."""
    coordinator = setup_integration.runtime_data
    stored = _stale_execution_report(hass, coordinator)
    execution_before = {**stored["execution"]}
    coordinator.data = {**(coordinator.data or {}), "control": stored}
    coordinator._lifecycle = "executing"
    written = dt_util.utcnow()
    coordinator._last_control_write = written
    monkeypatch.setattr(
        type(coordinator), "_ownership_now", lambda self, snapshot, now: "owned"
    )

    block = diagnostics_module._control_block(hass, coordinator)

    execution = block["execution"]
    assert execution["lifecycle"]["state"] == "executing"
    assert execution["ownership"]["state"] == "owned"
    assert execution["last_successful_write"] == written.isoformat()
    assert dt_util.parse_datetime(execution["live_overlay_at"]) is not None
    assert execution["power"] is None  # other stored keys are kept
    # The stored report is not mutated.
    assert coordinator.control_report is stored
    assert stored["execution"] == execution_before
    assert "live_overlay_at" not in stored["execution"]


async def test_control_execution_overlay_failure_keeps_stored_block(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the overlay raises, the stored execution block is returned unchanged."""
    coordinator = setup_integration.runtime_data
    stored = _stale_execution_report(hass, coordinator)
    coordinator.data = {**(coordinator.data or {}), "control": stored}

    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("overlay failed")

    monkeypatch.setattr(type(coordinator), "_live_execution_overlay", boom)

    block = diagnostics_module._control_block(hass, coordinator)

    assert block["execution"] is stored["execution"]
    assert block["execution"]["lifecycle"]["state"] == "starting"
    assert block["device"]["age_s"] == 0.0


async def test_the_gate_report_stays_closed_whatever_the_allowlist_says(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The allowlist option is no longer read: production wiring stays closed."""
    coordinator = setup_integration.runtime_data
    coordinator.config = replace(
        coordinator.config, alphaess_extended_allowlist="G3-T10|1.2.3"
    )

    report = coordinator._extended_dispatch_gate_report(None)

    assert report == {"open": False, "reason": "not_recognised"}


async def test_production_wiring_has_no_shadow_evidence_so_the_flag_is_closed(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Even a recognised setup with every helper present stays closed."""
    from unittest.mock import patch

    from custom_components.alpha_ems_manager import coordinator as coord_mod
    from tests.test_dispatch_surface import _gate_snapshot, _recognised

    coordinator = setup_integration.runtime_data
    with patch.object(coord_mod, "recognise", return_value=_recognised(True)):
        gate = coordinator._mode1_gate(_gate_snapshot())

    assert (gate.open, gate.reason) == (False, "shadow_evidence_missing")


def _recognition_report(*failed: tuple[str, str]) -> Any:
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        CheckResult,
        RecognitionReport,
    )

    checks = [CheckResult("registry_identity", True, "informational")]
    checks += [CheckResult(name, False, detail) for name, detail in failed]
    return RecognitionReport(tuple(checks), not failed)


def _planned(coordinator: Any) -> None:
    from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome

    coordinator.ems_shadow.last_outcome = PlannerOutcome(None, "ok", 1.0, "quarter")


async def test_shadow_evidence_lists_the_failed_recognition_checks(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A failing check is named in the shadow_evidence diagnostics section."""
    coordinator = setup_integration.runtime_data
    _planned(coordinator)
    coordinator.ems_shadow.recognition_report = _recognition_report(
        ("helpers_present", "2 of 9 helpers missing")
    )

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    evidence = payload["ems_shadow"]["shadow_evidence"]
    assert evidence["recognition_evaluated"] is True
    assert evidence["recognition_failed_checks"] == [
        {"name": "helpers_present", "detail": "2 of 9 helpers missing"}
    ]


async def test_shadow_evidence_lists_no_failure_when_every_check_passes(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Evaluated and recognised: the flag is true and the list is empty."""
    coordinator = setup_integration.runtime_data
    _planned(coordinator)
    coordinator.ems_shadow.recognition_report = _recognition_report()

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    evidence = payload["ems_shadow"]["shadow_evidence"]
    assert evidence["recognition_evaluated"] is True
    assert evidence["recognition_failed_checks"] == []


async def test_shadow_evidence_ends_at_skipped_gate_open_after_a_restart(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """First run not_recognised, then recognition holds with the gate open."""
    coordinator = setup_integration.runtime_data
    _planned(coordinator)
    runner = coordinator.ems_shadow
    runner.recognition_ok = False
    runner.shadow_evidence.observe("not_recognised")
    runner.recognition_report = _recognition_report()
    runner.recognition_ok = True
    runner.extended_dispatch_open = True

    await runner._async_shadow_pv_only(coordinator, object())

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    evidence = payload["ems_shadow"]["shadow_evidence"]
    assert evidence["last_verdict"] == "skipped_gate_open"
    assert evidence["refreshes"] == 0
    assert evidence["recognition_failed_checks"] == []


async def test_shadow_evidence_says_not_evaluated_before_the_first_run(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """No report yet: not evaluated, and no failure list."""
    coordinator = setup_integration.runtime_data
    _planned(coordinator)
    coordinator.ems_shadow.recognition_report = None

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    evidence = payload["ems_shadow"]["shadow_evidence"]
    assert evidence["recognition_evaluated"] is False
    assert "recognition_failed_checks" not in evidence


async def test_sync_shadow_evidence_hands_the_recognition_report_to_diagnostics(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The real gate + sync call path stores the report the diagnostics show."""
    from unittest.mock import patch

    from custom_components.alpha_ems_manager import coordinator as coord_mod
    from tests.test_dispatch_surface import _gate_snapshot

    coordinator = setup_integration.runtime_data
    _planned(coordinator)
    coordinator.ems_shadow.recognition_report = None
    report = _recognition_report(("select_options", "EMS modes missing [1]"))
    with patch.object(coord_mod, "recognise", return_value=report):
        gate = coordinator._mode1_gate(_gate_snapshot())
    coordinator._sync_shadow_evidence(gate.reason)

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    evidence = payload["ems_shadow"]["shadow_evidence"]
    assert evidence["recognition_failed_checks"] == [
        {"name": "select_options", "detail": "EMS modes missing [1]"}
    ]
    assert coordinator.ems_shadow.recognition_ok is False
    assert gate.reason == "not_recognised"


async def test_installation_profile_is_set_by_setup_and_has_no_entity_ids(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Setup fills the profile: the block is non-null and holds no entity id."""
    import re

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    block = payload["installation_profile"]
    assert block is not None
    assert not re.search(r"\b[a-z_]+\.[a-z0-9_]+\b", repr(block).replace("'", " "))


async def test_installation_profile_is_null_without_a_profile(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """No profile on the coordinator: the block is present and null."""
    setup_integration.runtime_data.installation_profile = None
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert payload["installation_profile"] is None


async def test_installation_profile_is_the_redacted_export(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A profile set on the coordinator is exported redacted."""
    from custom_components.alpha_ems_manager.ems.discovery import (
        Confidence,
        GridMeterInfo,
        InstallationProfile,
        Source,
        discovered,
    )
    from custom_components.alpha_ems_manager.ems.discovery.export import (
        redacted_profile,
    )

    profile = InstallationProfile(
        grid_meter=GridMeterInfo(
            ref="sensor.test_grid",
            power_entity=discovered(
                "sensor.test_grid",
                Confidence.LIKELY,
                Source("entity", "sensor.test_grid"),
            ),
        )
    )
    setup_integration.runtime_data.installation_profile = profile

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert payload["installation_profile"] == redacted_profile(
        profile, with_evidence=True
    )
    assert "sensor.test_grid" not in repr(payload["installation_profile"])


async def test_diagnostics_do_not_leak_registry_names(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Area, device and entity names of the snapshot never reach diagnostics."""
    import json

    from custom_components.alpha_ems_manager.ems.discovery import (
        AreaSnap,
        DeviceSnap,
        EntitySnap,
        RegistrySnapshot,
    )
    from custom_components.alpha_ems_manager.ems.discovery.classify import (
        run_classifiers,
    )

    names = ("Zorbulon Area", "Quuxfrob Gadget", "Wibblesnarf Entity")
    snapshot = RegistrySnapshot(
        devices=(
            DeviceSnap(
                device_id="dev1",
                name="Quuxfrob Raw",
                name_by_user=names[1],
                area_id="zorb",
            ),
        ),
        entities=(
            EntitySnap(
                entity_id="sensor.wibble_power",
                platform="acme",
                device_id="dev1",
                device_class="power",
                unit="W",
                area_id="zorb",
                name=names[2],
            ),
        ),
        areas=(AreaSnap(area_id="zorb", name=names[0]),),
    )
    setup_integration.runtime_data.installation_profile = run_classifiers(snapshot)

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    dumped = json.dumps(payload, default=str)
    for name in names:
        assert name not in dumped
    assert "Quuxfrob" not in dumped


async def test_parameter_provenance_reports_defaults_and_overrides(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The block carries value, unit and source, and matches what the planner reads."""
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "parameter_provenance"
    ]
    capacity = block["wear"]["inputs"]["used_capacity_kwh"]
    # No history: the 365/yr prior is applied (factor 365 / (10000 / 15)).
    factor = 365.0 / (10000 / 15)
    assert block["wear"]["value"] == pytest.approx(
        9750.0 / (10000 * capacity * 2) * factor
    )
    assert block["wear"]["unit"] == "EUR/kWh throughput"
    assert block["wear"]["source"] == "derived"
    assert block["minimum_trade_gain"]["value"] == 0.10
    assert block["minimum_trade_gain"]["unit"] == "EUR/run"
    assert block["grid_charge_margin"]["value"] == 0.0
    assert block["grid_charge_margin"]["unit"] == "EUR/kWh grid"
    assert set(block) == {
        "wear",
        "minimum_trade_gain",
        "grid_charge_margin",
        "season",
    }
    assert block["wear"]["stress_factor"]["label"] == "not computed"
    assert block["wear"]["bounds"]["max"] == 2 * block["wear"]["bounds"]["min"]
    assert block["season"]["value"] == {"winter": 1.0, "summer": 1.0}
    assert block["season"]["unit"] == "factor on grid_charge_margin"
    # The capacity-trend evidence state is reported apart from the wear source.
    assert block["wear"]["capacity_evidence"] == "insufficient_evidence"
    assert {b["source"] for n, b in block.items() if n != "wear"} == {
        "default_unconfirmed"
    }

    # Stored trade-gain and margin are overrides, and the planner's config reads the
    # same numbers. A stored wear of 0.0 is inert (only a floor): the resolver
    # still reports the no-investment fallback, never ``override``.
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "battery_throughput_cost_eur_per_kwh": 0.0,
            "minimum_trade_gain_eur": 0.25,
            "grid_charge_margin_eur_per_kwh": 0.02,
        },
    )
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "parameter_provenance"
    ]
    assert {k: b["source"] for k, b in block.items()} == {
        "wear": "derived",
        "minimum_trade_gain": "override",
        "grid_charge_margin": "override",
        "season": "default_unconfirmed",
    }
    config = SourceConfig.from_entry(setup_integration)
    assert block["wear"]["inputs"]["floor_binding"] is False
    assert block["minimum_trade_gain"]["value"] == config.minimum_trade_gain_eur
    assert block["grid_charge_margin"]["value"] == (
        config.grid_charge_margin_eur_per_kwh
    )
    assert config.minimum_trade_gain_eur == 0.25


async def test_parameter_provenance_reports_the_derived_wear(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """With an investment and no override the block shows the derived value."""
    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k != "battery_throughput_cost_eur_per_kwh"
    }
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **options,
            "battery_investment_eur": 10000.0,
            "battery_subsidy_eur": 0.0,
        },
    )
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "parameter_provenance"
    ]["wear"]
    capacity = block["inputs"]["used_capacity_kwh"]
    assert block["source"] == "derived"
    assert block["inputs"]["capacity_source"] in ("system", "option")
    assert block["unit"] == "EUR/kWh throughput"
    # No history: the 365/yr prior gives factor 365 / (10000 / 15).
    assert block["value"] == pytest.approx(
        10000.0 / (10000 * capacity * 2) * (365.0 / (10000 / 15))
    )


@pytest.mark.parametrize("basis", ["current", "marginal", "throughput_bound"])
async def test_wear_derivation_chain_matches_resolved_wear(
    hass: HomeAssistant, setup_integration: MockConfigEntry, basis: str
) -> None:
    """The chain reads the same resolution as ``wear_cost.value``."""
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "battery_wear_basis": basis,
            "battery_investment_eur": 10000.0,
            "battery_subsidy_eur": 0.0,
        },
    )
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "wear_cost"
    ]
    chain = block["wear_derivation_chain"]
    assert len(chain) == 17
    assert chain["applied_eur_per_dc_kwh"]["value"] == block["value"]
    assert chain["wear_basis"]["value"] == basis
    assert chain["net_investment_eur"]["value"] == block["inputs"]["net_investment_eur"]
    assert chain["average_eur_per_dc_kwh"]["value"] == block["average_eur_per_dc_kwh"]
    assert (
        chain["wear_basis_eur_per_dc_kwh"]["value"]
        == block["wear_basis_eur_per_dc_kwh"]
    )
    if basis == "current":
        assert chain["marginal_factor"]["value"] == block["marginal_factor"]
    else:
        assert chain["marginal_factor"]["value"] is None
        assert chain["marginal_factor_binding"]["value"] == "not_applicable"


async def test_wear_cost_block_shape_and_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The wear_cost block is the derived value on the DC-discharge basis."""
    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k != "battery_throughput_cost_eur_per_kwh"
    }
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **options,
            "battery_investment_eur": 10000.0,
            "battery_subsidy_eur": 0.0,
        },
    )
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "wear_cost"
    ]
    assert set(block) == {
        "value",
        "unit",
        "eur_per_dc_kwh_discharged",
        "eur_per_kwh_throughput",
        "throughput_unit",
        "throughput_factor",
        "eur_per_equivalent_full_cycle",
        "eur_per_equivalent_full_cycle_note",
        "trade_hurdle",
        "source",
        "capacity_source",
        "warranty_basis",
        "inputs",
        "base_value",
        "undiscounted_eur_per_dc_kwh",
        "applied_eur_per_dc_kwh",
        "stress_eur_per_dc_kwh",
        "evidence_days",
        "marginal_factor",
        "cpy_est",
        "cpy_unavailable_reason",
        "days_of_data",
        "evidence_breakdown",
        "calendar_life_years",
        "calendar_life_years_source",
        "marginal_wear_floor",
        "marginal_wear_floor_source",
        "wear_basis",
        "expected_cycles_over_warranty",
        "wear_basis_eur_per_dc_kwh",
        "expected_life_cycles",
        "capacity_kwh",
        "value_per_kwh_throughput",
        "cost_per_full_cycle",
        "average_eur_per_dc_kwh",
        "floor_from_option",
        "floor_eur_per_ac_kwh",
        "floor_eur_per_dc_kwh",
        "floor_binding",
        "soh_percent",
        "wear_eur_per_dc_kwh_at_nominal_capacity",
        "nominal_floor_binding",
        "warranty_terms",
        "formula",
        "basis",
        "time_bound",
        "calendar_ageing",
        "wear_derivation_chain",
        "wear_rate_audit",
    }
    assert block["wear_rate_audit"]["applied_now"] == block["value"]
    assert block["basis"] == "dc_discharge"
    assert block["source"] == "derived"
    assert block["capacity_source"] in ("system", "option")
    assert block["warranty_basis"]["warranty_cycles"] == 10000
    assert block["warranty_basis"]["residual_applied_in_wear"] is True
    assert block["inputs"]["net_investment_eur"] == 10000.0
    assert block["value"] > 0
    assert block["unit"] == "eur_per_kwh_discharged_dc"
    assert block["eur_per_dc_kwh_discharged"] == block["value"]
    assert block["throughput_factor"] == 2
    assert block["eur_per_kwh_throughput"] == pytest.approx(block["value"] / 2)
    assert block["throughput_unit"] == "EUR/kWh throughput"
    cap = block["inputs"]
    assert 0 < cap["used_capacity_kwh"] < cap["capacity_kwh"]
    assert cap["nominal_capacity_kwh"] > 0
    assert cap["learned_capacity_kwh"] is None or cap["learned_capacity_kwh"] > 0
    assert cap["capacity_range_frac"] == [0.7, 1.05]
    hurdle = block["trade_hurdle"]
    assert hurdle["binding_margin"] in {
        "none",
        "wear",
        "trade_gain",
        "grid_charge_margin",
        "hold_threshold",
        "export_margin",
    }
    assert hurdle["effective_hurdle_eur_per_kwh"] >= 0
    assert set(hurdle["inputs"]) == {
        "hold_threshold_eur_per_kwh",
        "export_margin_eur_per_kwh",
        "minimum_trade_gain_eur",
        "usable_kwh",
        "grid_charge_margin_eur_per_kwh",
        "wear_eur_per_dc_kwh",
        "eta_charge",
    }
    assert "out_of_band" not in block


async def _wear_options(hass, entry, investment=9750.0):
    options = {
        k: v
        for k, v in entry.options.items()
        if k != "battery_throughput_cost_eur_per_kwh"
    }
    hass.config_entries.async_update_entry(
        entry,
        options={
            **options,
            "battery_investment_eur": investment,
            "battery_subsidy_eur": 0.0,
            "battery_warranty_cycles": 10000,
        },
    )


def _audit_coordinator(sealed, evaluations, store_days=None):
    days = {
        d: {"evaluation": {"assumptions": a} if a is not None else {}}
        for d, a in evaluations.items()
    }
    store = SimpleNamespace(days=lambda: sorted(days), get_day=days.get)
    net = SimpleNamespace(
        sealed_days=lambda: tuple(
            SimpleNamespace(
                date=d,
                wear_rate_eur_per_dc_kwh=r,
                wear_inputs=(
                    known
                    if isinstance(known, dict) or known is None
                    else {"cpy_known": known}
                ),
            )
            for d, r, *rest in sealed
            for known in [rest[0] if rest else None]
        )
    )
    return SimpleNamespace(
        ems_shadow=SimpleNamespace(net_return=net), evidence_store=store
    )


def test_wear_rate_audit_flags_only_real_differences():
    coord = _audit_coordinator(
        [
            ("2026-03-01", 0.0202),
            ("2026-03-02", 0.0477),
            ("2026-03-03", None),
            ("2026-03-04", 0.03),
        ],
        {
            "2026-03-01": {"wear_eur_per_dc_kwh": 0.0202},
            "2026-03-02": {"wear_eur_per_dc_kwh": 0.0202},
            "2026-03-03": {"wear_eur_per_dc_kwh": 0.05},
            "2026-03-04": None,
        },
    )
    audit = diagnostics._wear_rate_audit(coord, 0.0477)
    assert audit["applied_now"] == 0.0477
    assert audit["mismatch_days"] == ["2026-03-02"]
    assert {"date": "2026-03-03", "rate": None} in audit["sealed_days"]
    assert {"date": "2026-03-04", "rate": None} in audit["evaluation_days"]
    assert "reason" not in audit


def test_wear_rate_audit_flags_sealed_days_against_applied_now():
    coord = _audit_coordinator(
        [("2026-03-01", 0.02024), ("2026-03-02", 0.04774)],
        {
            "2026-03-01": {"wear_eur_per_dc_kwh": 0.02024},
            "2026-03-02": {"wear_eur_per_dc_kwh": 0.04774},
        },
    )
    audit = diagnostics._wear_rate_audit(coord, 0.04774)
    assert audit["mismatch_days"] == []
    # No stored inputs: reference unknown, listed apart, never a mismatch.
    assert audit["reference_unknown_days"] == ["2026-03-01", "2026-03-02"]
    assert audit["applied_now_mismatch_days"] == []
    assert audit["applied_now_mismatch"] is False


def _own(avg, factor):
    return {"average": avg, "marginal_factor": factor, "cpy_known": True}


def test_wear_rate_audit_compares_a_day_with_its_own_inputs():
    coord = _audit_coordinator(
        [
            ("2026-03-01", 0.02, _own(0.04, 0.5)),
            ("2026-03-02", 0.0477, _own(0.0477, 1.0)),
            ("2026-03-03", 0.03, None),
        ],
        {},
    )
    # Live rate differs from every day, yet consistent days are no mismatch.
    audit = diagnostics._wear_rate_audit(coord, 0.021052)
    assert audit["applied_now_mismatch"] is False
    assert audit["reference_unknown_days"] == ["2026-03-03"]
    assert audit["applied_now_mismatch_days"] == []
    bad = _audit_coordinator([("2026-03-01", 0.03, _own(0.04, 0.5))], {})
    audit = diagnostics._wear_rate_audit(bad, 0.021)
    assert audit["applied_now_mismatch"] is True
    assert audit["applied_now_mismatch_days"] == ["2026-03-01"]
    # Inconsistent day whose rate equals the live rate, and no live rate.
    for live in (0.03, None):
        audit = diagnostics._wear_rate_audit(bad, live)
        assert audit["applied_now_mismatch"] is True
        assert audit["applied_now_mismatch_days"] == ["2026-03-01"]
    assert audit["reference_unknown_days"] == []
    partial = _audit_coordinator(
        [("2026-03-01", 0.03, {"cpy_known": False, "average": None})], {}
    )
    audit = diagnostics._wear_rate_audit(partial, 0.03)
    assert audit["reference_unknown_days"] == ["2026-03-01"]
    assert audit["applied_now_mismatch"] is False


def test_wear_rate_audit_lists_days_sealed_with_unknown_cpy():
    coord = _audit_coordinator(
        [
            ("2026-03-01", 0.0477, False),
            ("2026-03-02", 0.03, True),
            ("2026-03-03", 0.03),
            ("2026-03-04", 0.0477, False),
        ],
        {},
    )
    audit = diagnostics._wear_rate_audit(coord, 0.03)
    assert audit["sealed_cpy_unknown_days"] == ["2026-03-01", "2026-03-04"]
    old = _audit_coordinator([("2026-03-03", 0.03)], {})
    assert diagnostics._wear_rate_audit(old, 0.03)["sealed_cpy_unknown_days"] == []


def test_wear_rate_audit_matching_rates_have_no_mismatch():
    coord = _audit_coordinator(
        [("2026-03-01", 0.0202)], {"2026-03-01": {"wear_eur_per_dc_kwh": 0.0202}}
    )
    audit = diagnostics._wear_rate_audit(coord, 0.0202)
    assert audit["mismatch_days"] == []
    assert audit["applied_now_mismatch_days"] == []
    assert audit["applied_now_mismatch"] is False


def test_wear_rate_audit_caps_at_31_days_and_survives_a_broken_store():
    sealed = [(f"2026-01-{d:02d}", 0.02) for d in range(1, 32)] + [("2026-02-01", 0.02)]
    coord = _audit_coordinator(sealed, {})
    audit = diagnostics._wear_rate_audit(coord, 0.02)
    assert len(audit["sealed_days"]) == 31
    assert audit["sealed_days"][-1]["date"] == "2026-02-01"
    broken = SimpleNamespace()
    audit = diagnostics._wear_rate_audit(broken, 0.02)
    assert audit["sealed_days"] == [] and audit["evaluation_days"] == []
    assert audit["mismatch_days"] == [] and audit["reason"]


async def test_wear_cost_shows_the_wear_basis(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The basis, the expected cycles and the basis value are published."""
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "battery_investment_eur": 10000.0,
            "battery_subsidy_eur": 0.0,
            "battery_wear_basis": "throughput_bound",
        },
    )
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "wear_cost"
    ]
    assert block["wear_basis"] == "throughput_bound"
    assert block["expected_cycles_over_warranty"] > 0
    assert block["wear_basis_eur_per_dc_kwh"] is not None


async def test_wear_cost_publishes_both_units_consistently(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Both unit values agree with each other, the resolver and provenance."""
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    await _wear_options(hass, setup_integration)
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = diag["wear_cost"]
    resolved = resolved_wear_dc(setup_integration.runtime_data)
    assert block["eur_per_kwh_throughput"] == block["eur_per_dc_kwh_discharged"] / 2
    assert block["eur_per_kwh_throughput"] == resolved.eur_per_kwh_throughput
    assert block["value"] == resolved.eur_per_dc_kwh
    # No capacity-trend raise (factor 1.0): provenance shows the same value.
    assert block["eur_per_kwh_throughput"] == pytest.approx(
        diag["parameter_provenance"]["wear"]["value"]
    )


async def test_wear_cost_publishes_cost_per_equivalent_full_cycle(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Cycle cost is value x used capacity; with factor 1 it is investment / cycles."""
    await _wear_options(hass, setup_integration, investment=9750.0)
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "wear_cost"
    ]
    used = block["inputs"]["used_capacity_kwh"]
    assert "equal charge and discharge" in block["eur_per_equivalent_full_cycle_note"]
    assert block["eur_per_equivalent_full_cycle"] == pytest.approx(
        block["value"] * used
    )
    if block["marginal_factor"] == 1 and not block["floor_binding"]:
        assert block["eur_per_equivalent_full_cycle"] == pytest.approx(
            block["inputs"]["net_investment_eur"] / block["inputs"]["warranty_cycles"]
        )
    assert block["unit"] == "eur_per_kwh_discharged_dc"
    assert block["eur_per_kwh_throughput"] == pytest.approx(block["value"] / 2)
    assert block["throughput_factor"] == 2


@pytest.mark.parametrize(
    ("value", "used"),
    [
        (0.04, None),
        (0.04, 0),
        (None, 10.0),
        (0.0, 10.0),
        (0.04, "n/a"),
    ],
)
async def test_wear_cost_cycle_cost_is_none_when_input_unknown(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    value,
    used,
) -> None:
    """Unknown or non-positive wear value or used capacity gives None, no raise."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import diagnostics

    real = diagnostics.resolved_wear_dc(setup_integration.runtime_data)
    fake = SimpleNamespace(
        eur_per_dc_kwh=value,
        eur_per_kwh_throughput=None,
        source=real.source,
        inputs={**real.inputs, "used_capacity_kwh": used, "capacity_kwh": 10.0},
    )
    monkeypatch.setattr(diagnostics, "resolved_wear_dc", lambda *a, **k: fake)
    block = diagnostics._wear_cost_block(setup_integration.runtime_data)
    assert block["eur_per_equivalent_full_cycle"] is None


async def test_wear_cost_units_match_parameter_provenance(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With a raise above 1.0 the block follows the resolver, not provenance."""
    from custom_components.alpha_ems_manager import ems_bridge
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    await _wear_options(hass, setup_integration)
    base = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "wear_cost"
    ]
    monkeypatch.setattr(ems_bridge, "capacity_raise_for", lambda *a, **k: 1.3)
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = diag["wear_cost"]
    resolved = resolved_wear_dc(setup_integration.runtime_data)
    assert block["value"] == resolved.eur_per_dc_kwh
    assert block["value"] == pytest.approx(base["value"] * 1.3)
    assert block["eur_per_kwh_throughput"] == resolved.eur_per_kwh_throughput
    # Provenance reports the pre-raise base, so only the no-raise case is equal.
    prov = diag["parameter_provenance"]["wear"]["value"]
    assert prov == pytest.approx(base["eur_per_kwh_throughput"])
    assert block["eur_per_kwh_throughput"] != pytest.approx(prov)


async def test_wear_cost_inputs_show_nominal_learned_used_capacity(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await _wear_options(hass, setup_integration)
    inputs = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "wear_cost"
    ]["inputs"]
    assert inputs["nominal_capacity_kwh"] == setup_integration.options.get(
        "battery_capacity_kwh", inputs["nominal_capacity_kwh"]
    )
    assert inputs["nominal_capacity_kwh"] > 0
    assert "learned_capacity_kwh" in inputs
    assert 0 < inputs["used_capacity_kwh"] < inputs["capacity_kwh"]
    assert inputs["capacity_range_frac"] == [0.7, 1.05]


async def test_wear_cost_publishes_soh_and_nominal_wear(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await _wear_options(hass, setup_integration)
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "wear_cost"
    ]
    assert "soh_percent" in block
    assert "wear_eur_per_dc_kwh_at_nominal_capacity" in block
    assert isinstance(block["nominal_floor_binding"], bool)
    nominal = block["wear_eur_per_dc_kwh_at_nominal_capacity"]
    assert nominal is not None and nominal > 0


async def test_wear_cost_time_bound_block(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """time_bound has six fields, uses the warranty terms (not the life option)."""
    import json

    options = dict(setup_integration.options)
    hass.config_entries.async_update_entry(
        setup_integration, options={**options, "battery_warranty_cycles": 5000}
    )
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = diag["wear_cost"]["time_bound"]
    wear = diag["wear_cost"]
    assert wear["inputs"]["warranty_cycles"] == 5000  # technical life
    terms = wear["warranty_terms"]["guaranteed_throughput_cycles"]
    assert (terms["value"], terms["status"]) == (3110, "confirmed")
    assert set(block) == {
        "efc_per_year_rolling",
        "efc_definition",
        "time_bound_efc_per_year",
        "ratio",
        "days_of_data",
        "below_time_bound",
        "lifetime_throughput_kwh",
        "lifetime_days_observed",
        "expected_life_years",
        "expected_life_binding_limit",
        "expected_life_status",
    }
    assert block["time_bound_efc_per_year"] == pytest.approx(311.0)
    json.dumps(diag, default=str)
    json.dumps(block)


def test_wear_cost_time_bound_publishes_expected_life() -> None:
    """Lifetime totals and expected life come through the diagnostics block."""
    from datetime import date, timedelta
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _time_bound_block
    from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
        WearExposureState,
        _new_day,
    )

    state = WearExposureState()
    for i in range(120):
        day = (date(2026, 1, 1) + timedelta(days=i)).isoformat()
        state.days[day] = {
            **_new_day(),
            "step_quarters": 96,
            "throughput_kwh": 6.0,
        }
        state._prune()
    coordinator = SimpleNamespace(
        wear_exposure=state,
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        entry=SimpleNamespace(data={}, options={"battery_expected_life_cycles": 10000}),
    )
    block = _time_bound_block(coordinator)
    assert block["lifetime_days_observed"] == 120
    assert block["lifetime_throughput_kwh"] == pytest.approx(720.0)
    # 6 kWh/day over 2 x 10 kWh = 0.3 cycles/day = 109.5 per year: 10 years bind.
    assert block["expected_life_status"] == "ok"
    assert block["expected_life_binding_limit"] == "time"
    assert block["expected_life_years"] == pytest.approx(10.0)
    coordinator.entry.options = {"battery_expected_life_cycles": 500}
    block = _time_bound_block(coordinator)
    assert block["expected_life_binding_limit"] == "throughput"
    assert block["expected_life_years"] == pytest.approx(500 / 109.5, abs=0.01)


async def test_wear_cost_calendar_ageing_block(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-2/AC-4: the block pins its key set and labels the share an aanname."""
    import json

    options = dict(setup_integration.options)
    hass.config_entries.async_update_entry(
        setup_integration, options={**options, "battery_investment_eur": 10000.0}
    )
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = diag["wear_cost"]["calendar_ageing"]
    assert set(block) == {
        "expected_remaining_years",
        "binding_limit",
        "calendar_eur_per_day",
        "calendar_share",
        "source",
        "status",
    }
    assert block["status"] == "aanname"
    assert block["calendar_eur_per_day"] > 0
    assert block["expected_remaining_years"] is None  # no counted days yet
    json.dumps(block)


def test_calendar_ageing_block_through_the_diagnostics_helper() -> None:
    """AC-4: synthetic exposure and inputs reach the block."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _calendar_ageing_block,
    )

    days = {f"d{i}": {"step_quarters": 96, "throughput_kwh": 20.0} for i in range(40)}
    inputs = {
        "capacity_kwh": 10.0,
        "warranty_cycles": 5000,
        "warranty_years": 10,
        "net_investment_eur": 5000.0,
        "residual_value_percent": 20,
    }
    block = _calendar_ageing_block(
        SimpleNamespace(wear_exposure=SimpleNamespace(days=days)), inputs
    )
    # The warranty cycles come from the sourced terms (3110), not from inputs.
    assert block["binding_limit"] == "throughput"
    assert block["expected_remaining_years"] == 8.52
    assert block["calendar_eur_per_day"] == round(
        5000 * 0.8 * block["calendar_share"] / 3650, 4
    )
    empty = _calendar_ageing_block(SimpleNamespace(), {})
    assert empty["expected_remaining_years"] is None
    assert empty["calendar_eur_per_day"] is None


def test_time_bound_uses_warranty_terms_not_life_option() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _time_bound_block

    coordinator = SimpleNamespace(
        wear_exposure=SimpleNamespace(days={}),
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        entry=SimpleNamespace(options={"battery_expected_life_cycles": 5000}),
    )
    block = _time_bound_block(coordinator)
    assert block["time_bound_efc_per_year"] == pytest.approx(311.0)


def test_calendar_ageing_uses_warranty_terms_cycles() -> None:
    """A tiny life option must not shorten the calendar report: 3110 cycles."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _calendar_ageing_block,
    )

    days = {f"d{i}": {"step_quarters": 96, "throughput_kwh": 20.0} for i in range(40)}
    inputs = {
        "capacity_kwh": 10.0,
        "warranty_cycles": 200,  # the technical life, must be ignored here
        "warranty_years": 10,
        "net_investment_eur": 5000.0,
        "residual_value_percent": 20,
    }
    block = _calendar_ageing_block(
        SimpleNamespace(wear_exposure=SimpleNamespace(days=days)), inputs
    )
    # 20 kWh/day throughput on 10 kWh = 365 EFC/year: 3110 cycles last 8.52
    # years; the life value of 200 would give 0.55 years.
    assert block["binding_limit"] == "throughput"
    assert block["expected_remaining_years"] == 8.52


def test_time_bound_block_without_wear_exposure() -> None:
    """A coordinator without wear_exposure gives null values, no exception."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _time_bound_block

    block = _time_bound_block(SimpleNamespace())
    assert block["efc_per_year_rolling"] is None
    assert block["ratio"] is None
    assert block["days_of_data"] == 0
    assert block["below_time_bound"] is False


async def test_wear_cost_block_reports_the_floor(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A binding stored floor is the source and its converted value the block value."""
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "battery_throughput_cost_eur_per_kwh": 0.5,
        },
    )
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    # 0.5 AC is about 1.0 DC, above the derived default of this fixture.
    assert diag["wear_cost"]["source"] == "floor"
    assert diag["wear_cost"]["value"] > 0.06
    # the block is per DC kWh discharged, the provenance per kWh throughput
    assert diag["wear_cost"]["value"] == pytest.approx(
        2 * diag["parameter_provenance"]["wear"]["value"]
    )
    # the counter rate is the same number as the diagnostics value
    from custom_components.alpha_ems_manager.ems_runner import _configured_wear_dc

    assert diag["wear_cost"]["value"] == pytest.approx(
        _configured_wear_dc(setup_integration.runtime_data)
    )


def test_plan_meta_generated_at() -> None:
    """AC-1/3/4/5: generated_at is the build time with its offset."""
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _plan_meta_block
    from custom_components.alpha_ems_manager.ems_plan_view import (
        LpPlanView,
        build_plan_view,
    )

    now = datetime(2026, 12, 17, 10, 7, 30, tzinfo=timezone(timedelta(hours=1)))
    problem = SimpleNamespace(
        step_h=0.25,
        import_price=[0.2],
        export_price=[0.1],
        load_kwh=[0.1],
        pv_kwh=[0.0],
        soc0_kwh=1.0,
    )
    view = build_plan_view(SimpleNamespace(steps=[]), problem, now)
    block = _plan_meta_block(SimpleNamespace(lp_plan_view=lambda: view))
    assert set(block) == {"generated_at", "anchor", "step_h"}
    assert block["generated_at"] == "2026-12-17T10:07:30+01:00"
    assert block["step_h"] == 0.25
    json.dumps(block)
    # A view built without the field still works and says why it is unknown.
    bare = LpPlanView(now, 0.25, None, (), (), (), (), 0.0)
    assert bare.generated_at is None
    unknown = _plan_meta_block(SimpleNamespace(lp_plan_view=lambda: bare))
    assert unknown["generated_at"] is None and unknown["reason"]


def test_plan_meta_without_plan() -> None:
    """AC-2: no plan view gives None and a reason."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _plan_meta_block

    block = _plan_meta_block(SimpleNamespace(lp_plan_view=lambda: None))
    assert block["generated_at"] is None
    assert block["reason"]
    json.dumps(block)


async def _wear_block(hass, entry, **extra):
    options = {
        k: v
        for k, v in entry.options.items()
        if k != "battery_throughput_cost_eur_per_kwh"
    }
    hass.config_entries.async_update_entry(entry, options={**options, **extra})
    return (await async_get_config_entry_diagnostics(hass, entry))["wear_cost"]


async def test_wear_cost_warranty_terms_are_sourced(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-2/3/4: five terms, confirmed ones cite the document, assumptions stay."""
    block = await _wear_block(hass, setup_integration, battery_investment_eur=10000.0)
    terms = block["warranty_terms"]
    assert set(terms) == {
        "warranty_years",
        "guaranteed_throughput_cycles",
        "end_of_warranty_capacity_percent",
        "residual_value_percent",
        "product_family",
    }
    for term in terms.values():
        assert set(term) == {"value", "source", "status"}
    assert terms["warranty_years"]["value"] == 10
    assert terms["guaranteed_throughput_cycles"]["value"] == 3110
    assert terms["end_of_warranty_capacity_percent"]["value"] == 70
    for name in (
        "warranty_years",
        "guaranteed_throughput_cycles",
        "end_of_warranty_capacity_percent",
    ):
        assert terms[name]["status"] == "confirmed"
        assert "SMILE-G3" in terms[name]["source"]
    assert terms["residual_value_percent"]["value"] == 0
    assert terms["residual_value_percent"]["status"] == "assumption"
    assert terms["product_family"]["status"] == "assumption"


async def test_wear_cost_user_warranty_cycles_is_an_assumption(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The life option never turns the sourced warranty cycles into an assumption."""
    block = await _wear_block(
        hass,
        setup_integration,
        battery_investment_eur=10000.0,
        battery_warranty_cycles=3110,
    )
    term = block["warranty_terms"]["guaranteed_throughput_cycles"]
    assert term["value"] == 3110
    assert term["source"] != "user option"
    assert term["status"] == "confirmed"


async def test_wear_cost_without_stored_option_is_derived(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-1/5: new keys present; derived, no floor origin."""
    block = await _wear_block(hass, setup_integration, battery_investment_eur=10000.0)
    assert block["source"] == "derived"
    assert block["floor_from_option"] is False
    assert block["floor_eur_per_ac_kwh"] is None
    assert block["floor_eur_per_dc_kwh"] is None
    assert block["floor_binding"] is False
    assert block["marginal_factor"] > 0
    assert block["average_eur_per_dc_kwh"] > 0


async def test_wear_cost_stored_floor_below_derived_is_not_binding(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-6: a stored 0.05 below the derived value is a floor, not binding."""
    block = await _wear_block(
        hass,
        setup_integration,
        battery_investment_eur=100000.0,
        battery_throughput_cost_eur_per_kwh=0.05,
    )
    assert block["source"] == "derived"
    assert block["floor_from_option"] is True
    assert block["floor_eur_per_ac_kwh"] == 0.05
    assert block["floor_eur_per_dc_kwh"] > 0.05
    assert block["floor_binding"] is False
    assert block["value"] > block["floor_eur_per_dc_kwh"]


async def test_wear_cost_floor_above_derived_binds(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-7: a stored value above the derived value is the source."""
    block = await _wear_block(
        hass,
        setup_integration,
        battery_investment_eur=1000.0,
        battery_throughput_cost_eur_per_kwh=0.05,
    )
    assert block["source"] == "floor"
    assert block["floor_binding"] is True
    assert block["value"] == pytest.approx(block["floor_eur_per_dc_kwh"])


def test_wear_evidence_breakdown_block_is_none_safe_and_counts_only() -> None:
    """AC-4/AC-5: counts incl. dropped_on_restore; None without a window."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _wear_evidence_breakdown,
    )

    assert _wear_evidence_breakdown(SimpleNamespace()) is None
    state = SimpleNamespace(
        days={"2026-01-01": {"step_quarters": 71}, "2026-01-02": {"step_quarters": 72}},
        dropped_on_restore=2,
    )
    out = _wear_evidence_breakdown(SimpleNamespace(wear_exposure=state))
    assert out == {
        "window_days": 2,
        "counted_days": 1,
        "below_min_step_quarters": 1,
        "no_step_data": 0,
        "min_step_quarters": 72,
        "backfilled_days": 0,
        "dropped_on_restore": 2,
    }


async def test_wear_cost_cpy_est_is_the_prior_with_little_history(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """No history: cpy_est is the 365 prior and the block renders."""
    import json

    block = await _wear_block(hass, setup_integration, battery_investment_eur=10000.0)
    assert block["cpy_est"] == pytest.approx(365.0)
    assert block["days_of_data"] == 0
    assert block["evidence_days"] == 0
    assert block["cpy_unavailable_reason"] is None
    # Below the prior length the blended estimate still applies (no gate).
    assert block["marginal_factor"] == pytest.approx(365.0 / (10000 / 15))
    assert block["calendar_life_years"] == 15
    assert block["calendar_life_years_source"].startswith("assumption")
    assert block["value"] == pytest.approx(
        block["average_eur_per_dc_kwh"] * block["marginal_factor"]
    )
    assert block["base_value"] == block["wear_basis_eur_per_dc_kwh"]
    assert block["value_per_kwh_throughput"] == pytest.approx(block["value"] / 2)
    assert block["cost_per_full_cycle"] == pytest.approx(
        block["value"] * block["inputs"]["used_capacity_kwh"]
    )
    json.dumps(block)


async def test_parameter_provenance_wear_states_the_investment_basis(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The wear provenance says its investment basis is an upper bound."""
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert (
        diag["parameter_provenance"]["wear"]["investment_basis"]
        == "full_installation_upper_bound"
    )


async def test_wear_cost_floor_origin_for_a_stored_option(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A stored 0.5 binds as a floor; clearing it returns to a non-floor source."""
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    options = dict(setup_integration.options)
    options["battery_throughput_cost_eur_per_kwh"] = 0.5
    hass.config_entries.async_update_entry(setup_integration, options=options)
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    inputs = resolved_wear_dc(setup_integration.runtime_data).inputs
    assert diag["wear_cost"]["source"] == "floor"
    assert inputs["floor_binding"] is True
    assert inputs["floor_eur_per_ac_kwh"] == pytest.approx(0.5)
    assert diag["wear_cost"]["floor_from_option"] is True
    assert diag["wear_cost"]["floor_binding"] is True

    options.pop("battery_throughput_cost_eur_per_kwh")
    hass.config_entries.async_update_entry(setup_integration, options=options)
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert diag["wear_cost"]["source"] != "floor"


def test_weather_diagnosis_block_has_pinned_keys() -> None:
    """The weather backtest diagnosis keeps exactly these keys, even when empty."""
    from custom_components.alpha_ems_manager.diagnostics import _weather_diagnosis

    out = _weather_diagnosis(object(), {})
    assert set(out) == {
        "obs_hours_closed",
        "obs_hours_with_value",
        "obs_last_sample_age_min",
        "obs_open_hour_samples",
        "outdoor_entity_readable",
        "heating_status",
        "backtest_rows",
        "backtest_scored_quarters",
    }
    assert out["outdoor_entity_readable"] is False
    json.dumps(out)


async def test_installation_profile_evidence_shape_is_pinned(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Per role: origin, source kind, score and whether the wizard asks."""
    import re

    from custom_components.alpha_ems_manager.ems.discovery import (
        BatteryInfo,
        Confidence,
        GridMeterInfo,
        InstallationProfile,
        Source,
        discovered,
    )

    profile = InstallationProfile(
        grid_meter=GridMeterInfo(
            ref="sensor.test_grid",
            power_entity=discovered(
                "sensor.test_grid",
                Confidence.LIKELY,
                Source("classifier.grid", "sensor.test_grid"),
                safety_critical=True,
            ),
        ),
        batteries=(
            BatteryInfo(
                ref="sensor.test_pack",
                capacity_kwh_net=discovered(
                    9.5, Confidence.LIKELY, Source("learned", "sensor.test_pack")
                ),
                round_trip_efficiency=discovered(
                    0.9, Confidence.CERTAIN, Source("register", "sensor.test_pack")
                ),
            ),
        ),
    )
    setup_integration.runtime_data.installation_profile = profile

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    evidence = payload["installation_profile"]["evidence"]
    assert evidence == [
        {
            "section": "batteries",
            "field": "capacity_kwh_net",
            "origin": "learned",
            "source_kind": "learned",
            "source_ref": "entity_1",
            "confidence": "likely",
            "score": 0.7,
            "safety_critical": False,
            "asked_in_wizard": False,
            "index": 0,
        },
        {
            "section": "batteries",
            "field": "round_trip_efficiency",
            "origin": "found",
            "source_kind": "register",
            "source_ref": "entity_1",
            "confidence": "certain",
            "score": 1.0,
            "safety_critical": False,
            "asked_in_wizard": False,
            "index": 0,
        },
        {
            "section": "grid_meter",
            "field": "power_entity",
            "origin": "unconfirmed",
            "source_kind": "classifier_grid",
            "source_ref": "entity_2",
            "confidence": "likely",
            "score": 0.7,
            "safety_critical": True,
            "asked_in_wizard": True,
            "index": 0,
        },
    ]
    text = repr(evidence).replace("'", " ")
    assert not re.search(r"\b[a-z_]+\.[a-z0-9_]+\b", text)
    assert "unique_id" not in text
    assert "sensor." not in text


_REDACTED = "**REDACTED**"
_SECRET_NAMES = (
    "token",
    "password",
    "api_key",
    "secret",
    "email",
    "latitude",
    "longitude",
    "postcode",
)


async def test_entry_block_reports_versions_and_known_options(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The block carries version, minor_version and the current options."""
    options = {
        "pv_investment_eur": 1234.5,
        "heat_pump_investment_eur": 99.0,
        "max_export_kw": 3.5,
        "allow_grid_charging": True,
        "allow_battery_export": False,
    }
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **options}
    )
    await hass.async_block_till_done()
    assert setup_integration.state.value == "loaded"

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    block = payload["entry"]
    assert block["version"] == setup_integration.version
    assert block["minor_version"] == setup_integration.minor_version
    for key, value in options.items():
        assert block["options"][key] == value
    assert block["data"]["house_load_entity"] == HOUSE_LOAD


async def test_entry_block_excludes_the_migration_backup(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Neither the backup key nor its contents appear in the block."""
    backup = {"vehicle": "Marker-Car"}
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "migration_backup": backup},
        data={**setup_integration.data, "migration_backup": backup},
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    dumped = json.dumps(payload["entry"])
    assert "migration_backup" not in dumped
    assert "Marker-Car" not in dumped


async def test_entry_block_redacts_secret_like_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Secret-like keys read as redacted at top level and one level deep."""
    flat = {f"x_{name}_x": f"Synthetic-{name}" for name in _SECRET_NAMES}
    nested = {f"n_{name}_n": f"Nested-{name}" for name in _SECRET_NAMES}
    real = {
        "entsoe_token": "Real-token",
        "emergency_latitude": 52.123456,
        "emergency_longitude": 4.654321,
        "emergency_knmi_api_key": "Real-knmi",
        "emergency_postcode": "Synthetic-PC-4471",
    }
    options = {**setup_integration.options, **flat, **real, "group": dict(nested)}
    data = {**setup_integration.data, **flat, "group": dict(nested)}
    hass.config_entries.async_update_entry(
        setup_integration, options=options, data=data
    )
    before = (dict(setup_integration.options), dict(setup_integration.data))

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    block = payload["entry"]
    for section in ("options", "data"):
        for key in flat:
            assert block[section][key] == _REDACTED
        for key in nested:
            assert block[section]["group"][key] == _REDACTED
    for key in real:
        assert block["options"][key] == _REDACTED
    text = repr(payload)
    for marker in (
        *flat.values(),
        *nested.values(),
        "Real-token",
        "Real-knmi",
        "Synthetic-PC-4471",
        "52.123456",
        "4.654321",
    ):
        assert marker not in text
    assert payload["options"]["emergency_postcode"] == _REDACTED
    json.dumps(payload["entry"])
    assert (dict(setup_integration.options), dict(setup_integration.data)) == before


async def test_postcode_redacted_in_data_nested_and_unloaded(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The postcode is redacted in entry.data, one level deep and when unloaded."""
    marker = "Synthetic-PC-4471"
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "emergency_postcode": marker,
            "group": {"home_postcode": marker},
        },
        data={**setup_integration.data, "emergency_postcode": marker},
    )
    # The update listener reloads the entry in a background task. Let that
    # reload finish first: an explicit unload while it is still unloading
    # raises OperationNotAllowed (UNLOAD_IN_PROGRESS).
    await hass.async_block_till_done()
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["entry"]["data"]["emergency_postcode"] == _REDACTED
    assert payload["entry"]["options"]["group"]["home_postcode"] == _REDACTED
    assert marker not in repr(payload)

    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["entry"]["options"]["emergency_postcode"] == _REDACTED
    assert marker not in repr(payload)


def test_backup_config_block_redacts_the_postcode() -> None:
    """The backup_config block redacts the postcode, also one level deep."""
    from custom_components.alpha_ems_manager.diagnostics import _add_backup_config

    marker = "Synthetic-PC-4471"
    config = {
        "emergency_postcode": marker,
        "group": {"emergency_postcode": marker},
        "emergency_dso": "Synthetic-DSO",
    }
    block: dict = {}
    _add_backup_config(block, config)
    assert block["backup_config"]["emergency_postcode"] == _REDACTED
    assert block["backup_config"]["group"]["emergency_postcode"] == _REDACTED
    assert block["backup_config"]["emergency_dso"] == "Synthetic-DSO"
    assert marker not in repr(block)


async def test_every_secret_like_conf_constant_is_redacted(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """No CONF_* constant whose name looks secret can leak its value."""
    keys = {
        value
        for name, value in vars(const).items()
        if name.startswith("CONF_")
        and isinstance(value, str)
        and any(part in value.lower() for part in _SECRET_NAMES)
    }
    assert keys
    marker = "Leak-Marker-7731"
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, **dict.fromkeys(keys, marker)},
    )

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert marker not in repr(payload)


async def test_unloaded_entry_reports_the_entry_block(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The early-return branch carries the entry block as well."""
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert payload["entry"]["version"] == setup_integration.version
    assert payload["entry"]["minor_version"] == setup_integration.minor_version
    assert payload["entry"]["data"]["house_load_entity"] == HOUSE_LOAD


async def test_options_block_is_the_redacted_effective_merge(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Options win over data, secrets are redacted, the backup key is dropped."""
    from custom_components.alpha_ems_manager.migration import MIGRATION_BACKUP_KEY

    hass.config_entries.async_update_entry(
        setup_integration,
        data={**setup_integration.data, "max_export_kw": 1.0, "dup_key": "from-data"},
        options={
            **setup_integration.options,
            "dup_key": "from-options",
            "entsoe_token": "Real-token",
            "x_password_x": "Real-pw",
            MIGRATION_BACKUP_KEY: {"a": 1},
        },
    )

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    block = payload["options"]
    assert block["dup_key"] == "from-options"
    assert block["max_export_kw"] == 1.0
    assert block["house_load_entity"] == HOUSE_LOAD
    assert block["entsoe_token"] == _REDACTED
    assert block["x_password_x"] == _REDACTED
    assert MIGRATION_BACKUP_KEY not in block
    assert "Real-token" not in repr(block)
    assert payload["entry"]["data"]["dup_key"] == "from-data"
    json.dumps(block)


async def test_options_block_shows_the_ev_charge_stop_time(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    for stored in ("03:00:00", None):
        hass.config_entries.async_update_entry(
            setup_integration,
            options={**setup_integration.options, "ev_charge_stop_time": stored},
        )
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
        assert payload["options"]["ev_charge_stop_time"] == stored
        json.dumps(payload["options"])


async def test_unloaded_entry_reports_the_options_block(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The early-return branch carries the options block too."""
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert payload["options"]["house_load_entity"] == HOUSE_LOAD


# --- import_price_breakdown block (#3687) ---

IMPORT_PRICE_BREAKDOWN_KEYS = (
    "market",
    "purchase_markup_excl_vat",
    "purchase_markup_basis",
    "energy_tax_excl_vat",
    "vat_rate",
    "import_price",
    "reason",
)


# --- tariff_gate block (#2198) ---

TARIFF_GATE_KEYS = (
    "regime_today",
    "regime_window_start",
    "regime_window_end",
    "supplier_id",
    "contract_id",
    "tariff_status",
    "blocked_steps",
    "reasons",
    "safe_behaviour",
    "planning_basis",
    "confirmed_quarters",
    "awaiting_components",
    "blocked_from",
    "next_year_missing_kinds",
    "next_year_unconfirmed_kinds",
    "next_year_ready",
    "next_year_block_reason",
)


def _gate_for(
    start, confirmed_steps, status="announced", reasons=("missing_energy_tax",)
):
    from datetime import timedelta
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.gate import (
        build_tariff_gate,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.rule_status import (
        FieldStatus,
    )

    tz = ZoneInfo("Europe/Amsterdam")
    starts = [start + timedelta(minutes=15 * i) for i in range(288)]
    fields = [FieldStatus("energy_tax_eur_kwh", status, None, "test")]
    by_date = {s.astimezone(tz).date(): fields for s in starts}
    blocked = [s.astimezone(tz).year >= 2027 for s in starts]
    gate = build_tariff_gate(
        starts,
        tz,
        by_date,
        list(reasons),
        blocked,
        confirmed_steps is None,
        confirmed_steps,
        False,
    )
    return SimpleNamespace(
        ems_shadow=SimpleNamespace(tariff_gate=gate),
        config=SimpleNamespace(supplier_id="s", contract_id="c"),
    )


def test_tariff_gate_block_names_awaited_components_and_blocked_from() -> None:
    import json
    from datetime import date, datetime
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block

    start = datetime(2026, 12, 30, 0, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
    reasons = ("unconfirmed_supplier_profile:purchase_markup",)
    block = _tariff_gate_block(
        _gate_for(start, 96, reasons=reasons), date(2026, 12, 30)
    )
    assert block["awaiting_components"] == ["purchase_markup"]
    assert block["blocked_from"] == "2027-01-01"
    json.dumps(block)


def test_tariff_gate_block_awaiting_filters_fixed_monthly_maps_energy_tax() -> None:
    from datetime import date, datetime
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block

    start = datetime(2026, 12, 30, 0, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
    fixed = _tariff_gate_block(
        _gate_for(start, 96, reasons=("unconfirmed_supplier_profile:fixed_monthly",)),
        date(2026, 12, 30),
    )
    assert fixed["awaiting_components"] == []
    both = _tariff_gate_block(
        _gate_for(
            start,
            96,
            reasons=(
                "missing_energy_tax",
                "unconfirmed_supplier_profile:purchase_markup",
            ),
        ),
        date(2026, 12, 30),
    )
    assert both["awaiting_components"] == ["energy_tax", "purchase_markup"]


def test_tariff_gate_block_confirmed_gate_awaits_nothing() -> None:
    from datetime import date, datetime
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block
    from custom_components.alpha_ems_manager.ems.tariffs.gate import (
        build_tariff_gate,
    )

    tz = ZoneInfo("Europe/Amsterdam")
    starts = [datetime(2027, 1, 5, 0, 0, tzinfo=tz)]
    gate = build_tariff_gate(starts, tz, {}, [], [False], False, None, True)
    coord = SimpleNamespace(
        ems_shadow=SimpleNamespace(tariff_gate=gate),
        config=SimpleNamespace(supplier_id="s", contract_id="c"),
    )
    block = _tariff_gate_block(coord, date(2027, 1, 5))
    assert block["awaiting_components"] == []
    assert block["blocked_from"] is None


def test_tariff_gate_block_has_exactly_the_documented_keys() -> None:
    from datetime import date, datetime
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block

    start = datetime(2026, 12, 30, 0, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
    block = _tariff_gate_block(_gate_for(start, 96), date(2026, 12, 30))
    assert tuple(block) == TARIFF_GATE_KEYS
    assert block["supplier_id"] == "s" and block["contract_id"] == "c"
    assert block["regime_today"] == "netting_2026"
    json.dumps(block)


def test_tariff_gate_block_truncates_with_96_confirmed_quarters() -> None:
    from datetime import date, datetime
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block

    start = datetime(2026, 12, 30, 0, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
    block = _tariff_gate_block(_gate_for(start, 96), date(2026, 12, 30))
    assert block["safe_behaviour"] == "truncate_horizon"
    assert block["tariff_status"] == "announced"
    assert "missing_energy_tax" in block["reasons"]
    assert block["regime_window_start"] == "netting_2026"
    assert block["regime_window_end"] == "post_netting_2027"


def _block_for(start, confirmed_steps, check=None):
    from datetime import date

    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block

    coordinator = _gate_for(start, confirmed_steps)
    coordinator.tariff_status_check = check
    return _tariff_gate_block(coordinator, date(2026, 12, 30))


def test_tariff_gate_block_planning_basis_truncate_and_blocked() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Amsterdam")
    block = _block_for(datetime(2026, 12, 30, 0, 0, tzinfo=tz), 96)
    assert block["planning_basis"] == "confirmed_quarters_only"
    assert block["confirmed_quarters"] == 96
    # No usable prefix: the whole window is blocked, nothing is planned on tariffs.
    block = _block_for(datetime(2026, 12, 31, 12, 0, tzinfo=tz), None)
    assert block["safe_behaviour"] == "block_arbitrage"
    assert block["planning_basis"] == "none_arbitrage_blocked"
    assert block["confirmed_quarters"] is None


def test_tariff_gate_block_planning_basis_confirmed_window() -> None:
    from datetime import date, datetime
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block
    from tests.ems.financial_validation.test_year_transition import _gate

    gate = _gate(datetime(2026, 12, 30, 0, 0), 96)
    coordinator = SimpleNamespace(
        ems_shadow=SimpleNamespace(tariff_gate=gate), config=None
    )
    block = _tariff_gate_block(coordinator, date(2026, 12, 30))
    assert gate.safe_behaviour == "none"
    assert block["planning_basis"] == "confirmed"


def test_tariff_gate_block_new_values_none_before_plan_and_check() -> None:
    from datetime import date
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block

    block = _tariff_gate_block(SimpleNamespace(), date(2026, 12, 30))
    assert tuple(block) == TARIFF_GATE_KEYS
    assert block["planning_basis"] is None
    assert block["confirmed_quarters"] is None
    assert block["awaiting_components"] is None
    assert block["blocked_from"] is None
    assert block["next_year_missing_kinds"] is None
    assert block["next_year_unconfirmed_kinds"] is None


def test_tariff_gate_block_next_year_kinds_sorted_from_status_check() -> None:
    from datetime import date, datetime
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.status_check import (
        TariffStatusCheck,
    )

    start = datetime(2026, 12, 30, 0, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
    check = TariffStatusCheck(
        checked_local_date=date(2026, 12, 30),
        year=2027,
        supplier_id="s",
        contract_id="c",
        profile_status="incomplete",
        missing_kinds=("purchase_markup", "fixed_monthly"),
        unconfirmed_kinds=("energy_tax",),
        condition_pending_kinds=(),
        statutory_status=(),
        next_year_ready=False,
        next_year_block_reason="kind_missing",
    )
    block = _block_for(start, 96, check)
    assert block["next_year_block_reason"] == "kind_missing"
    assert block["next_year_ready"] is False
    assert block["next_year_missing_kinds"] == ["fixed_monthly", "purchase_markup"]
    assert block["next_year_unconfirmed_kinds"] == ["energy_tax"]
    json.dumps(block)


def _real_check(components, terms=None):
    from datetime import date

    from custom_components.alpha_ems_manager.ems.tariffs.rules import DUTCH_RULES
    from custom_components.alpha_ems_manager.ems.tariffs.status_check import (
        check_next_year,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import UserTerms
    from custom_components.alpha_ems_manager.ems.tariffs.timeline import (
        ProfileTimeline,
    )
    from tests.ems.test_tariffs_status_check import AMS, _registry

    registry = _registry(2027, components)
    timeline = ProfileTimeline.build(registry, terms or UserTerms(), "s", "c", AMS)
    return check_next_year(timeline, DUTCH_RULES, date(2026, 12, 30))


def test_gate_block_unconfirmed_next_year_profile_is_not_ready() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from tests.ems.test_tariffs_status_check import _comp

    start = datetime(2026, 12, 30, 0, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
    check = _real_check([_comp("feed_in_fee_fixed_month", 0.5)])
    block = _block_for(start, 96, check)
    assert block["next_year_ready"] is False
    assert block["next_year_block_reason"] == "profile_unconfirmed"


def test_gate_block_confirmed_next_year_profile_reports_none() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from tests.ems.test_tariffs_status_check import _comp

    start = datetime(2026, 12, 30, 0, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
    check = _real_check([_comp("purchase_markup", 0.01)])
    block = _block_for(start, 96, check)
    assert block["next_year_block_reason"] == "none"
    assert block["next_year_ready"] is check.next_year_ready


def test_tariff_gate_block_carries_no_supplier_profile_without_new_key() -> None:
    from datetime import date, datetime, timedelta
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block
    from custom_components.alpha_ems_manager.ems.tariffs.gate import (
        build_tariff_gate,
    )

    tz = ZoneInfo("Europe/Amsterdam")
    start = datetime(2026, 12, 30, 0, 0, tzinfo=tz)
    starts = [start + timedelta(minutes=15 * i) for i in range(288)]
    blocked = [s.astimezone(tz).year >= 2027 for s in starts]
    gate = build_tariff_gate(
        starts, tz, {}, ["no_supplier_profile"], blocked, False, 96, False
    )
    coordinator = SimpleNamespace(
        ems_shadow=SimpleNamespace(tariff_gate=gate),
        config=SimpleNamespace(supplier_id="", contract_id=""),
    )
    block = _tariff_gate_block(coordinator, date(2026, 12, 30))
    assert tuple(block) == TARIFF_GATE_KEYS
    assert "no_supplier_profile" in block["reasons"]
    assert block["tariff_status"] == "missing"
    assert block["safe_behaviour"] == "truncate_horizon"


def test_tariff_gate_block_blocks_arbitrage_with_48_confirmed_quarters() -> None:
    from datetime import date, datetime
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block

    start = datetime(2026, 12, 31, 12, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
    block = _tariff_gate_block(_gate_for(start, None), date(2026, 12, 31))
    assert block["safe_behaviour"] == "block_arbitrage"
    assert block["regime_window_start"] == "netting_2026"
    assert block["regime_window_end"] == "post_netting_2027"
    assert block["tariff_status"] == "announced"
    assert "missing_energy_tax" in block["reasons"]


def test_tariff_gate_block_before_any_plan_is_none_but_has_the_regime() -> None:
    from datetime import date
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block

    coord = SimpleNamespace(
        ems_shadow=SimpleNamespace(tariff_gate=None),
        config=SimpleNamespace(supplier_id="", contract_id=""),
    )
    block = _tariff_gate_block(coord, date(2027, 1, 5))
    assert tuple(block) == TARIFF_GATE_KEYS
    assert block["regime_today"] == "post_netting_2027"
    plan_keys = [k for k in TARIFF_GATE_KEYS if k != "regime_today"]
    assert all(block[k] is None for k in plan_keys)


async def test_diagnostics_price_block_carries_the_tariff_gate(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert tuple(payload["price"]["tariff_gate"]) == TARIFF_GATE_KEYS


async def test_diagnostics_price_block_carries_the_import_price_breakdown(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert (
        tuple(payload["price"]["import_price_breakdown"]) == IMPORT_PRICE_BREAKDOWN_KEYS
    )


async def test_diagnostics_price_block_carries_the_price_watch(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    import json

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["price"]["watch"]
    assert set(block) == {
        "last_price_update_seen_at",
        "last_signature",
        "watched_entities",
        "events_seen",
        "events_ignored_identical",
    }
    assert block["events_seen"] == 0
    assert block["events_ignored_identical"] == 0
    json.dumps(block)


async def test_diagnostics_price_block_carries_the_tariff_status_check(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["price"]["tariff_status_check"]
    # The coordinator ran the check at startup (no network, no remote update).
    assert tuple(block) == (
        "checked_local_date",
        "year",
        "supplier_id",
        "contract_id",
        "profile_status",
        "missing_kinds",
        "unconfirmed_kinds",
        "condition_pending_kinds",
        "statutory_status",
        "next_year_ready",
        "next_year_block_reason",
    )
    assert block["year"] == int(block["checked_local_date"][:4]) + 1


async def test_diagnostics_price_block_carries_the_all_supplier_check(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    rows = payload["price"]["tariff_status_check_all"]
    assert isinstance(rows, list)
    for row in rows:
        assert tuple(row) == (
            "supplier_id",
            "contract_id",
            "profile_status",
            "missing_kinds",
            "unconfirmed_kinds",
            "condition_pending_kinds",
            "next_year_ready",
            "next_year_block_reason",
        )


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_tariff_status_check_is_documented(lang: str) -> None:
    from pathlib import Path

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    assert "`tariff_status_check`" in text
    assert "`tariff_status_check_all`" in text


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_tariff_gate_key_is_documented(lang: str) -> None:
    from pathlib import Path

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    missing = [k for k in TARIFF_GATE_KEYS if f"`{k}`" not in text]
    assert not missing


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_write_budget_shadow_key_is_documented(lang: str) -> None:
    from pathlib import Path

    from custom_components.alpha_ems_manager.diagnostics import (
        WRITE_BUDGET_SHADOW_KEYS,
    )

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    start = text.index("(`write_budget_shadow`")
    end = text.index("\n## ", start)
    section = text[start:end]
    assert "<" not in section and "TODO" not in section
    at = 0
    for key in WRITE_BUDGET_SHADOW_KEYS:
        found = section.find(f"`{key}`", at)
        assert found >= 0, f"{key} missing or out of order in docs/{lang}"
        at = found + 1


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_import_price_breakdown_key_is_documented(lang: str) -> None:
    from pathlib import Path

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    assert "`import_price_breakdown`" in text
    missing = [k for k in IMPORT_PRICE_BREAKDOWN_KEYS if f"`{k}`" not in text]
    assert not missing


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_backup_reserve_readback_key_is_documented(lang: str) -> None:
    """The new key and the compatibility note on the old one are in both docs."""
    from pathlib import Path

    text = (Path(__file__).parents[1] / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    assert "- `backup_reserve_readback_percent`" in text
    line = next(
        ln for ln in text.splitlines() if ln.startswith("- `inverter_cutoff_percent`")
    )
    assert "backup_reserve_readback_percent" in line
    assert "10" in text.split("- `backup_reserve_readback_percent`")[1].splitlines()[0]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_return_levels_and_recurring_faults_fields_are_documented(
    lang: str,
) -> None:
    """Every key of the two finance_days blocks and the stored fields is documented."""
    from dataclasses import fields
    from datetime import date
    from pathlib import Path

    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        FAULT_CAUSES,
        FinanceDay,
    )
    from custom_components.alpha_ems_manager.ems.insight.recurring_faults import (
        recurring_faults,
    )
    from custom_components.alpha_ems_manager.ems.insight.return_levels import (
        return_levels,
    )

    rows = [
        FinanceDay(
            date=date(2026, 3, 1 + i).isoformat(),
            actual_net_cost_eur=1.0,
            planned_net_cost_eur=0.9,
            hindsight_cost_eur=0.5,
            plain_self_consumption_cost_eur=2.0,
            fault_causes=dict.fromkeys(FAULT_CAUSES, 0.1),
        )
        for i in range(3)
    ]
    levels = return_levels(rows)
    faults = recurring_faults(rows)
    names: set[str] = set()
    for scope in levels.values():
        names.update(scope)
    names.update(faults)
    assert faults["causes"], "invented rows must produce causes"
    for entry in faults["causes"]:
        names.update(entry)
    names.update(levels)
    names.update(
        f.name
        for f in fields(FinanceDay)
        if f.name
        in (
            "hindsight_cost_eur",
            "fault_causes",
            "meter_basis_diff_kwh",
            "meter_basis_diff_eur",
            "meter_basis_source",
            "meter_basis_day_reason",
            "battery_standby_kwh",
            "battery_standby_eur",
            "discharge_value_eur",
            "discharge_wear_eur",
            "discharge_saving_eur",
            "end_soc_hindsight_kwh",
            "end_inventory_gap_kwh",
            "end_inventory_unequal",
            "regret_equal_inventory_eur",
            "cost_no_solar_no_battery_eur",
        )
    )
    names.update(FAULT_CAUSES)
    names.update(
        (
            "numerator_eur",
            "denominator_eur",
            "days_end_inventory_unequal",
            "end_soc_basis",
            "minimum_equal",
            "denominator_too_small",
            "utilisation_ratio",
            "utilisation_numerator_eur",
            "utilisation_denominator_eur",
        )
    )
    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    missing = sorted(n for n in names if f"`{n}`" not in text)
    assert not missing


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_recurring_faults_unclassified_is_documented(lang: str) -> None:
    from pathlib import Path

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    assert "`unclassified`" in text


# --- netting block (#2646) ---

NETTING_KEYS = (
    "source",
    "headroom_kwh",
    "partial_year",
    "quarters_at_import",
    "quarters_at_feed_in",
    "price_basis",
)


def test_netting_block_is_none_without_plan_or_shadow() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _netting_block

    assert _netting_block(SimpleNamespace()) is None
    assert _netting_block(SimpleNamespace(ems_shadow=None)) is None
    assert (
        _netting_block(SimpleNamespace(ems_shadow=SimpleNamespace(netting=None)))
        is None
    )


def test_netting_block_has_exactly_the_documented_keys() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _netting_block

    report = {
        "source": "ledger",
        "headroom_kwh": 0.0,
        "partial_year": True,
        "quarters_at_import": 0,
        "quarters_at_feed_in": 2,
        "price_basis": ["feed_in", "feed_in"],
    }
    block = _netting_block(SimpleNamespace(ems_shadow=SimpleNamespace(netting=report)))
    assert tuple(block) == NETTING_KEYS
    assert block == report
    json.dumps(block)


async def test_diagnostics_price_block_carries_the_netting_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert "netting" in payload["price"]
    block = payload["price"]["netting"]
    assert block is None or tuple(block) == NETTING_KEYS


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_netting_key_is_documented(lang: str) -> None:
    from pathlib import Path

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    assert [k for k in NETTING_KEYS if f"`{k}`" not in text] == []


# --- payback_window (#4937) ---

PAYBACK_WINDOW_KEYS = (
    "days",
    "sample_days",
    "complete_days",
    "needed_days",
    "invested_on",
)
PAYBACK_WINDOW_DAY_KEYS = (
    "date",
    "complete",
    "incomplete_minutes",
    "covered_share",
    "counts_for_payback",
    "reasons",
)


def _payback_day(day: str, minutes: float, reasons: dict | None):
    from custom_components.alpha_ems_manager.net_return import SealedDay

    return SealedDay(
        day, 1.0, 0.0, -0.1, 0.0, 0.9, 96, minutes, minutes <= 0, None,
        incomplete_reasons=reasons,
    )  # fmt: skip


def _payback_coordinator(days, invested_on=None):
    from types import SimpleNamespace

    accumulator = SimpleNamespace(sealed_days=lambda: tuple(days))
    return SimpleNamespace(
        ems_shadow=SimpleNamespace(net_return=accumulator),
        config=SimpleNamespace(battery_investment_date=invested_on),
    )


def test_payback_window_block_has_exactly_the_documented_keys() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _payback_window_block

    days = [
        _payback_day("2027-01-01", 0.0, {}),
        _payback_day("2027-01-02", 40.0, {"measurement_gap": 40.0}),
    ]
    block = _payback_window_block(_payback_coordinator(days))
    assert tuple(block) == PAYBACK_WINDOW_KEYS
    assert all(tuple(d) == PAYBACK_WINDOW_DAY_KEYS for d in block["days"])
    assert block["days"][1]["reasons"] == {"measurement_gap": 40.0}
    assert block["days"][0]["reasons"] == {}
    assert block["days"][0]["covered_share"] == 1.0
    assert block["days"][1]["covered_share"] == round(1 - 40 / 1440, 4)
    assert block["days"][1]["counts_for_payback"] is True
    assert block["complete_days"] == block["sample_days"] == 2
    json.dumps(block)


def test_payback_window_block_95_percent_rule() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _payback_window_block

    days = [
        _payback_day("2027-01-01", 72.0, {"measurement_gap": 72.0}),
        _payback_day("2027-01-02", 86.0, {"measurement_gap": 86.0}),
        _payback_day("2027-01-03", 5.0, {"unpriced_quarter": 5.0}),
    ]
    block = _payback_window_block(_payback_coordinator(days))
    assert [d["counts_for_payback"] for d in block["days"]] == [True, False, False]
    assert block["complete_days"] == block["sample_days"] == 1


def test_payback_window_reasons_remainder_and_older_days() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _payback_window_block

    days = [
        _payback_day("2027-01-01", 50.0, {"unpriced_quarter": 15.0}),
        _payback_day("2027-01-02", 100.0, None),  # sealed before the field
        _payback_day("2027-01-03", 0.0, None),
    ]
    block = _payback_window_block(_payback_coordinator(days))
    by_date = {d["date"]: d for d in block["days"]}
    assert by_date["2027-01-01"]["reasons"] == {
        "unpriced_quarter": 15.0,
        "unattributed": 35.0,
    }
    assert by_date["2027-01-02"]["reasons"] == {"unattributed": 100.0}
    assert by_date["2027-01-03"]["reasons"] == {}
    assert block["complete_days"] == 1


def test_payback_window_applies_the_invested_on_filter() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _payback_window_block

    days = [_payback_day("2027-01-01", 0.0, {}), _payback_day("2027-01-05", 0.0, {})]
    block = _payback_window_block(_payback_coordinator(days, "2027-01-03"))
    assert [d["date"] for d in block["days"]] == ["2027-01-05"]
    assert block["invested_on"] == "2027-01-03"


def test_payback_window_failure_returns_an_error_entry(monkeypatch) -> None:
    from custom_components.alpha_ems_manager import sensor_provider
    from custom_components.alpha_ems_manager.diagnostics import _payback_window_block

    def boom(_coordinator):
        raise RuntimeError("no ledger")

    monkeypatch.setattr(sensor_provider, "battery_sealed_days", boom)
    block = _payback_window_block(object())
    assert tuple(block) == ("error",)


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_payback_window_key_is_documented(lang: str) -> None:
    from pathlib import Path

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    keys = (
        "payback_window",
        *PAYBACK_WINDOW_KEYS,
        *PAYBACK_WINDOW_DAY_KEYS,
        "measurement_gap",
        "unpriced_quarter",
        "unattributed",
    )
    assert [k for k in keys if f"`{k}`" not in text] == []


# --- strategy_season (#2200) ---


async def test_diagnostics_price_block_carries_the_strategy_season(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    # The fixture already ran a plan, so a resolved season shows (date-dependent).
    assert payload["price"]["strategy_season"] in ("winter", "summer")


def test_fresh_shadow_runner_has_no_strategy_season() -> None:
    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

    assert ShadowRunner.__new__(ShadowRunner).strategy_season is None


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_strategy_season_is_documented(lang: str) -> None:
    from pathlib import Path

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    assert "`strategy_season`" in text


# --- curtailment block (#2195) ---

CURTAILMENT_KEYS = ("allowed", "reason")


@pytest.mark.parametrize(
    ("reason", "allowed"),
    [
        (None, None),
        ("allowed", True),
        ("pv_curtail_not_supported", False),
        ("no_executable_curtail_path", False),
    ],
)
def test_curtailment_block_has_exactly_the_documented_keys(reason, allowed) -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _curtailment_block

    coord = SimpleNamespace(ems_shadow=SimpleNamespace(curtail_reason=reason))
    block = _curtailment_block(coord)
    assert tuple(block) == CURTAILMENT_KEYS
    assert block == {"allowed": allowed, "reason": reason}


EXPORT_LIMIT_SHADOW_KEYS = ("would_apply", "reason", "day", "quarters", "kwh", "eur")


def test_export_limit_shadow_block_has_exactly_the_documented_keys() -> None:
    import json
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _export_limit_shadow_block,
    )

    empty = _export_limit_shadow_block(SimpleNamespace(ems_shadow=SimpleNamespace()))
    assert tuple(empty) == EXPORT_LIMIT_SHADOW_KEYS
    assert (empty["would_apply"], empty["reason"], empty["day"]) == (None,) * 3
    assert (empty["quarters"], empty["kwh"], empty["eur"]) == (0, 0.0, 0.0)
    json.dumps(empty)


async def test_diagnostics_price_block_carries_the_export_limit_shadow(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    import json

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["price"]["export_limit_shadow"]
    assert tuple(block) == EXPORT_LIMIT_SHADOW_KEYS
    json.dumps(block)


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_export_limit_shadow_keys_are_documented(lang: str) -> None:
    from pathlib import Path

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    missing = [
        k
        for k in ("export_limit_shadow", *EXPORT_LIMIT_SHADOW_KEYS)
        if f"`{k}`" not in text
    ]
    assert not missing


async def test_diagnostics_price_block_carries_the_curtailment(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert tuple(payload["price"]["curtailment"]) == CURTAILMENT_KEYS


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_curtailment_key_and_reason_is_documented(lang: str) -> None:
    from pathlib import Path

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    reasons = (
        "allowed",
        "pv_curtail_not_supported",
        "no_executable_curtail_path",
    )
    missing = [k for k in (*CURTAILMENT_KEYS, *reasons) if f"`{k}`" not in text]
    assert not missing


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_price_cross_check_key_and_reason_is_documented(lang: str) -> None:
    from pathlib import Path

    from custom_components.alpha_ems_manager.price_forecast import PriceProvenance

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    keys = [k for k in PriceProvenance().as_dict() if "cross_check" in k]
    reasons = (
        "ran",
        "not_run",
        "no_supplier_source",
        "source_unreadable",
        "no_current_interval",
        "no_all_in_price",
    )
    assert "cross_check_max_deviation_eur_kwh" in keys
    missing = [k for k in (*keys, *reasons) if f"`{k}`" not in text]
    assert not missing


def _walk_keys(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _walk_keys(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk_keys(item)


def _walk_values(node):
    if isinstance(node, dict):
        for value in node.values():
            yield from _walk_values(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk_values(item)
    else:
        yield node


@pytest.mark.parametrize(
    "floor_percent", [None, 10.0, 30.0], ids=["off", "on_not_raised", "on_raised"]
)
async def test_diagnostics_carry_no_battery_advice_beside_a_hold_plan(
    hass: HomeAssistant, setup_integration: MockConfigEntry, floor_percent
) -> None:
    """The price-blind advice is gone; the leading plan's hold is the only word."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.execution.decision import (
        QuarterDecision,
    )

    from .test_reserve_published import _plan_for

    coordinator = setup_integration.runtime_data
    plan = _plan_for(floor_percent)
    coordinator.data = {**(coordinator.data or {}), "battery_plan": plan}
    held = QuarterDecision(
        datetime(2027, 1, 6, 12, 0, tzinfo=UTC),
        "hold",
        0.0,
        "below_reserve",
        None,
        0.0,
        None,
    )
    coordinator.current_quarter_decision = lambda: held

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["battery_plan"]

    keys = set(_walk_keys(payload))
    assert "battery_recommendation" not in keys
    assert "legacy_decision" not in keys
    assert "legacy_decision" not in block
    assert "battery_recommendation" not in block["published"]
    assert "planned_battery_power_kw" not in block["published"]
    assert "usable_battery_energy_kwh" in block["published"]
    assert "decision" not in block
    assert block["executed_decision_key"] == "quarter_decision"
    assert payload[block["executed_decision_key"]]["action"] == "hold"
    assert set(payload["quarter_decision"]) == {
        "start",
        "action",
        "power_kw",
        "reason",
        "refusal",
        "hold_reason",
        "effective_hold",
        "plan_id",
    }
    assert payload["quarter_decision"]["effective_hold"] is None
    assert set(payload["quarter_plan_mismatch"]) == {
        "mismatch",
        "plan_action",
        "decision_action",
        "reason",
    }
    assert payload["quarter_plan_mismatch"]["mismatch"] is False
    # Nothing in the report names a discharge as an action value.
    assert "discharge" not in {v for v in _walk_values(payload) if isinstance(v, str)}


async def test_diagnostics_show_a_sub_tolerance_run_as_held(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A run execution treats as target met shows in diagnostics as a 0 kW hold."""
    from dataclasses import replace
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.execution.decision import (
        attach_decisions,
    )
    from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec

    start = datetime(2030, 1, 10, 4, 15, tzinfo=UTC)
    row = RowSpec(
        start, start.replace(minute=30), "charge", 0.1451, 0.1451, 0.0, 0.0, 0.0
    )
    row = replace(row, recovery=True)
    held = attach_decisions([row], floor_kwh=9.348, soc_kwh=9.2112)[0].decision
    coordinator = setup_integration.runtime_data
    coordinator.current_quarter_decision = lambda: held

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert payload["quarter_decision"]["reason"] == "below_minimum_delivery"
    assert payload["quarter_decision"]["power_kw"] == 0.0
    assert payload["quarter_decision"]["action"] == "hold"


async def test_diagnostics_show_a_not_executed_hold_and_keep_the_raw_action(
    hass: HomeAssistant, setup_integration: MockConfigEntry, freezer, monkeypatch
) -> None:
    """#3893: the real payload shows self_consume and keeps the LP action raw."""
    from custom_components.alpha_ems_manager import sensor as sensor_module
    from custom_components.alpha_ems_manager.const import (
        HOLD_NOT_EXECUTED_NO_BENEFIT,
    )
    from custom_components.alpha_ems_manager.ems.execution.decision import (
        QuarterDecision,
    )
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
    from custom_components.alpha_ems_manager.ems_plan_view import (
        HoldExecutionRecord,
        build_plan_view,
    )

    from .ems.test_hold_quarter_end_to_end import _PREFER_KEEP, START, _problem

    monkeypatch.setattr(sensor_module, "_lp_not_steering", lambda _c: False)
    freezer.move_to(START)
    coordinator = setup_integration.runtime_data
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    coordinator.lp_plan_view = lambda: view
    coordinator.display_plan_view = lambda: view
    coordinator._hold_not_executed_record = HoldExecutionRecord(
        START.isoformat(),
        "model_self_consume",
        HOLD_NOT_EXECUTED_NO_BENEFIT,
        window_end=(START + timedelta(hours=1)).isoformat(),
    )
    coordinator.current_quarter_decision = lambda: QuarterDecision(
        START, "hold", 0.0, "lp_hold", None, 0.0, None
    )

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    intent = payload["battery_plan"]["lp_intent"]
    assert intent["lp_intent_raw"] == "hold"
    assert intent["ng_next_action"] == "self_consume"
    assert payload["quarter_decision"]["action"] == "self_consume"
    assert payload["quarter_decision"]["reason"] == HOLD_NOT_EXECUTED_NO_BENEFIT


# -- persisted diagnostics counters (#2234) -----------------------------------


def _counters_coordinator(store: Any) -> Any:
    """A coordinator shell with just what the counters restore and save touch."""
    from collections import deque

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator.store = store
    coordinator._completed_quarters = deque()
    coordinator._control_events = []
    coordinator._dispatch_gap_records = []
    coordinator._reserve_decisions = []
    coordinator._export_refusals = {}
    coordinator._recent_stops = deque(maxlen=10)
    coordinator._last_stop = None
    coordinator._restart_count = 0
    coordinator._last_saved_counters = None
    return coordinator


class _FakeStore:
    def __init__(self) -> None:
        self.diagnostics_counters: dict[str, Any] | None = None
        self.saves = 0

    def schedule_save(self) -> None:
        self.saves += 1


def _restart(store: _FakeStore) -> Any:
    coordinator = _counters_coordinator(store)
    coordinator._restore_diagnostics_counters()
    return coordinator


def test_campaign_starts_of_the_same_day_survive_a_restart() -> None:
    store = _FakeStore()
    first = _restart(store)
    first._restored_campaign_starts = 3
    first._restored_starts_day = dt_util.now().date()
    first._schedule_counters_save()
    assert store.diagnostics_counters["campaign_starts"] == 3

    second = _restart(store)
    assert second.campaign_starts_today() == 3


def test_daily_counters_reset_on_a_new_day_but_restart_count_is_kept() -> None:
    store = _FakeStore()
    store.diagnostics_counters = {
        "day": "2020-01-01",
        "campaign_starts": 5,
        "restart_count": 7,
        "events": [],
        "gaps": [],
    }
    coordinator = _restart(store)
    assert coordinator.campaign_starts_today() == 0
    assert coordinator._restart_count == 8


def test_restart_count_rises_by_exactly_one_per_restart() -> None:
    store = _FakeStore()
    counts = [_restart(store)._restart_count for _ in range(4)]
    assert counts == [1, 2, 3, 4]


def test_the_event_tail_is_bounded_and_round_trips() -> None:
    store = _FakeStore()
    first = _restart(store)
    first._control_events = [
        {"at": str(i), "state": "x", "refusal": None}
        for i in range(const.MAX_CONTROL_EVENTS_REPORTED + 10)
    ]
    first._schedule_counters_save()
    persisted = json.loads(json.dumps(store.diagnostics_counters))
    store.diagnostics_counters = persisted
    assert len(persisted["events"]) <= 16

    second = _restart(store)
    assert len(second._control_events) == const.MAX_CONTROL_EVENTS_REPORTED
    assert second._control_events[0]["at"] == "0"


@pytest.mark.parametrize(
    "raw", [None, "junk", 5, [], {"restart_count": "x", "events": "bad"}]
)
def test_a_corrupt_or_missing_block_loads_as_empty(raw: Any) -> None:
    from custom_components.alpha_ems_manager.storage import (
        sanitise_diagnostics_counters,
    )

    block = sanitise_diagnostics_counters(raw)
    if block is not None:
        assert block["restart_count"] == 0
        assert block["campaign_starts"] == 0
        assert block["events"] == [] and block["gaps"] == []
    store = _FakeStore()
    store.diagnostics_counters = raw
    assert _restart(store)._restart_count >= 1


def test_save_is_scheduled_once_per_changed_block_only() -> None:
    store = _FakeStore()
    coordinator = _restart(store)
    baseline = store.saves
    for _ in range(5):
        coordinator._schedule_counters_save()
    assert store.saves == baseline
    coordinator._control_events.insert(0, {"at": "t", "state": "s"})
    coordinator._schedule_counters_save()
    coordinator._schedule_counters_save()
    assert store.saves == baseline + 1


async def test_the_store_round_trips_the_block(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    from custom_components.alpha_ems_manager.storage import LearningStore

    block = {
        "day": "2026-12-15",
        "campaign_starts": 2,
        "restart_count": 4,
        "events": [{"at": "t", "state": "s"}],
        "gaps": [],
        "export_refusals": [],
        "reserve_decisions": [],
        "stops": [],
        "completed_campaign": None,
    }
    store = LearningStore(hass, "entry-counters")
    store.diagnostics_counters = dict(block)
    await store.async_save_now()

    reloaded = LearningStore(hass, "entry-counters")
    await reloaded.async_load("Europe/Amsterdam")
    assert reloaded.diagnostics_counters == block


def test_the_physical_tick_requests_one_counters_save_and_no_event_save() -> None:
    """The save is wired once per tick; no per-event or direct save call (#2234)."""
    import inspect

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    tick = inspect.getsource(AlphaEmsCoordinator._async_correct_setpoint)
    assert tick.count("self._schedule_counters_save()") == 1
    source = inspect.getsource(AlphaEmsCoordinator)
    # tick + restore + the reserve decision log (#3257) + the campaign close (#5233)
    assert source.count("self._schedule_counters_save()") == 4
    helper = inspect.getsource(AlphaEmsCoordinator._schedule_counters_save)
    assert helper.count("schedule_save()") == 1
    assert "async_save" not in helper and "async_delay_save" not in helper


_QH_NOTE = (
    "rolling_first_row_per_quarter; do_not_sum_across_quarters; "
    "basis ac (measured_battery_kwh is dc)"
)


def _qh_zero_totals() -> dict:
    return {
        "quarters": 0,
        "planned_sum_kwh": 0.0,
        "measured_sum_kwh": 0.0,
        "quarters_without_value": 0,
        "planned_sum_not_a_plan": True,
        "planned_sum_basis": "rolling_first_rows",
    }


def test_quarter_history_block_shape_with_and_without_a_store() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _quarter_history_block

    rows = [{"quarter_start": "2030-01-01T10:00:00+00:00"}]
    store = SimpleNamespace(recent_quarter_history=lambda limit: rows[:limit])
    block = _quarter_history_block(SimpleNamespace(evidence_store=store))
    assert block == {
        "quarters": rows,
        "limit": 96,
        "battery_discharge_during_ev_quarters": 0,
        "field_notes": {"planned_battery_kwh": _QH_NOTE},
        "window_totals": {
            **_qh_zero_totals(),
            "quarters_without_value": 1,
        },
    }
    empty = {
        "quarters": [],
        "limit": 96,
        "battery_discharge_during_ev_quarters": 0,
        "field_notes": {"planned_battery_kwh": _QH_NOTE},
        "window_totals": _qh_zero_totals(),
    }
    assert _quarter_history_block(SimpleNamespace(evidence_store=None)) == empty
    assert _quarter_history_block(SimpleNamespace()) == empty

    def boom(limit: int) -> list:
        raise RuntimeError("unreadable")

    broken = SimpleNamespace(recent_quarter_history=boom)
    assert _quarter_history_block(SimpleNamespace(evidence_store=broken)) == empty


def _qh_totals(rows: list, capacity) -> dict:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _quarter_history_block

    coordinator = SimpleNamespace(
        evidence_store=SimpleNamespace(recent_quarter_history=lambda limit: rows),
        config=SimpleNamespace(battery_capacity_kwh=capacity),
    )
    return _quarter_history_block(coordinator)["window_totals"]


def _qh_rows() -> list:
    return [
        {"planned_battery_kwh": -10.0, "measured_battery_kwh": -3.0},
        {"planned_battery_kwh": -20.0, "measured_battery_kwh": -4.0},
        {"planned_battery_kwh": None, "measured_battery_kwh": -1.0},
        {"planned_battery_kwh": -5.0, "measured_battery_kwh": None},
    ]


def test_quarter_history_window_totals_above_capacity_is_not_a_plan() -> None:
    above = _qh_totals(_qh_rows(), 22.8)
    assert above == {
        "quarters": 2,
        "planned_sum_kwh": -30.0,
        "measured_sum_kwh": -7.0,
        "quarters_without_value": 2,
        "planned_sum_not_a_plan": True,
        "planned_sum_basis": "rolling_first_rows",
    }


def test_quarter_history_window_totals_below_capacity_is_still_not_a_plan() -> None:
    rows = [{"planned_battery_kwh": -5.2, "measured_battery_kwh": 0.45}]
    below = _qh_totals(rows, 40.0)
    assert below["planned_sum_not_a_plan"] is True
    assert below["planned_sum_basis"] == "rolling_first_rows"
    assert below["planned_sum_kwh"] == -5.2
    assert below["measured_sum_kwh"] == 0.45
    assert below["quarters"] == 1
    assert below["quarters_without_value"] == 0
    assert "capacity_reason" not in below


def test_quarter_history_window_totals_unknown_capacity_is_not_a_plan() -> None:
    for capacity in (None, 0, -5.0, "x"):
        totals = _qh_totals(_qh_rows(), capacity)
        assert totals["planned_sum_not_a_plan"] is True
        assert totals["planned_sum_basis"] == "rolling_first_rows"
        assert "capacity_reason" not in totals
        assert totals["planned_sum_kwh"] == -30.0
        assert totals["measured_sum_kwh"] == -7.0
        assert totals["quarters"] == 2
        assert totals["quarters_without_value"] == 2


def _finance_row(day: str, version: str, cost: float) -> dict:
    return {
        "schema": 1,
        "date": day,
        "version": version,
        "actual_net_cost_eur": cost,
        "cost_without_battery_eur": cost + 1,
        "plain_self_consumption_cost_eur": cost + 0.5,
        "planned_net_cost_eur": cost,
        "wear_eur": 0.1,
        "cycles": 0.5,
        "missed_eur": 0.0,
        "efficiency_source": "measured",
        "reasons": {},
    }


class _FakeFinanceStore:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def rows(self) -> list[dict]:
        return list(self._rows)


_FINANCE_ROWS = [
    {
        **_finance_row("2026-12-01", "v1", 1.0),
        "cash_saving_eur": 1.0,
        "stored_value_eur": 0.25,
        "net_result_eur": 1.0,
        "conversion_loss_eur": 0.5,
    },
    {
        **_finance_row("2026-12-02", "v1", 2.0),
        "cash_saving_eur": 2.0,
        "stored_value_eur": 0.5,
        "net_result_eur": 2.0,
        "conversion_loss_eur": 0.25,
    },
    _finance_row("2027-01-05", "v2", 4.0),
]


def test_diagnostics_finance_days_rows() -> None:
    """All stored rows are listed, JSON serialisable."""
    import json
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    coord = SimpleNamespace(finance_day_store=_FakeFinanceStore(_FINANCE_ROWS))
    block = _finance_days_block(coord)
    assert [r["date"] for r in block["rows"]] == [
        "2026-12-01",
        "2026-12-02",
        "2027-01-05",
    ]
    assert block["reason"] is None
    assert block["retention_days"] == 400
    assert block["seal_gap_days"] == []
    assert set(block) == {
        "schema",
        "retention_days",
        "rows",
        "aggregates",
        "reason",
        "seal_gap_days",
        "missing_days",
        "unfigured_days",
        "baseline_meter_basis_by_day",
        "return_levels",
        "six_figures",
        "correction_overlay",
        "utilisation",
        "recurring_faults",
        "planned_cost_by_day",
        "planned_cost_reason_counts",
        "periods",
    }
    assert block["baseline_meter_basis_by_day"] == {}
    assert set(block["return_levels"]) == {
        "day",
        "last_7_days",
        "last_7_days_by_regime",
        "month",
    }
    assert block["return_levels"]["day"]["realised_cost_eur"] == 4.0
    assert set(block["utilisation"]) == {"7d", "30d"}
    json.dumps(block)


def _ledger_day(day: str, imp: float, plain_total: float):
    from custom_components.alpha_ems_manager.net_return import SealedDay

    return SealedDay(
        day, imp, 0.0, 0.0, 0.0, imp, 96, 0.0, True, None, None, None, plain_total
    )


_LEDGER_DAYS = (
    _ledger_day("2026-11-30", 1.0, 0.0),
    _ledger_day("2026-12-01", 5.0, 1.0),
    _ledger_day("2026-12-02", 2.0, 1.5),
)


def _assert_populated_reconciliation(block: dict) -> None:
    import json

    json.dumps(block)
    assert [r["date"] for r in block["rows"]] == ["2026-12-01", "2026-12-02"]
    first, second = block["rows"]
    # Ledger: total_eur - self_consumption_total_eur; evaluation: plain - actual.
    assert (first["ledger_saving_eur"], first["evaluation_saving_eur"]) == (4.0, 0.5)
    assert first["difference_eur"] == 3.5
    assert set(first["terms"]) == {
        "ledger_soc_adjust_eur",
        "load_basis_offset_eur",
        "baseline_soc_value_eur",
    }
    assert "explained_eur" in first and "unexplained_eur" in first
    assert "common_total_explained_eur" in block
    assert (second["ledger_saving_eur"], second["evaluation_saving_eur"]) == (0.5, 0.5)
    assert second["difference_eur"] == 0.0
    assert block["only_in_ledger"] == ["2026-11-30"]
    assert block["only_in_evaluation"] == ["2027-01-05"]
    assert block["common_days"] == 2
    assert block["common_total_difference_eur"] == 3.5
    split = block["headline_gap_split"]
    assert split["common_days_difference_eur"] == 3.5
    assert split["ledger_only_eur"] == 1.0
    assert split["evaluation_only_eur"] == 0.5
    assert split["headline_gap_eur"] == 5.0
    assert abs(split["headline_gap_residual_eur"] - 1.0) < 1e-9
    assert set(block["windows"]) == {"ledger", "last_7_days", "month"}
    assert block["windows"]["ledger"] == {
        "window": "2026-11-30/2026-12-02",
        "dates": ["2026-11-30", "2026-12-01", "2026-12-02"],
    }
    assert block["windows"]["last_7_days"]["window"] == "2027-01-05/2027-01-05"
    assert block["windows"]["last_7_days"]["dates"] == ["2027-01-05"]
    # Sensor headline: all three ledger days carry a baseline total.
    ledger = block["ledger_headline"]
    assert ledger["days"] == 3
    assert ledger["window"] == "2026-11-30/2026-12-02"
    assert ledger["value_eur"] == 5.5
    # Evaluation headline: last_7_days window ends at 2027-01-05 (one row).
    evaluation = block["evaluation_headline"]
    assert evaluation["days"] == 1
    assert evaluation["window"] == "2027-01-05/2027-01-05"
    assert evaluation["value_eur"] == 0.5
    # Ledger total against the sum of the sealed rows (AC-2): 11-30 has a ledger
    # day but no row, so the block flags a mismatch and names it.
    flag = block["ledger_rows"]
    assert flag["status"] == "mismatch"
    assert flag["missing_rows_for_days"] == ["2026-11-30"]


def test_diagnostics_savings_reconciliation_block_populated() -> None:
    """Overlapping ledger and finance days give rows, totals and both headlines."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _finance_days_block,
        _savings_reconciliation_block,
    )

    ledger = SimpleNamespace(sealed_days=lambda: _LEDGER_DAYS, no_soc_source=False)
    coord = SimpleNamespace(
        finance_day_store=_FakeFinanceStore(_FINANCE_ROWS),
        ems_shadow=SimpleNamespace(net_return=ledger, last_plan_view=None),
        lp_plan_view=lambda: None,
    )
    _assert_populated_reconciliation(
        _savings_reconciliation_block(coord, _finance_days_block(coord))
    )


async def test_diagnostics_export_carries_populated_savings_reconciliation(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The real diagnostics export holds the block built from live stores."""
    from types import SimpleNamespace

    coordinator = setup_integration.runtime_data
    coordinator.finance_day_store = _FakeFinanceStore(_FINANCE_ROWS)
    coordinator.ems_shadow.net_return = SimpleNamespace(
        sealed_days=lambda: _LEDGER_DAYS, no_soc_source=False
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    _assert_populated_reconciliation(payload["savings_reconciliation"])


async def test_diagnostics_export_carries_runtime_savings_reconciliation(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The export shows the stored daily check: status and its figures (#5240)."""
    coordinator = setup_integration.runtime_data
    coordinator._savings_reconciliation = {
        "status": "mismatch",
        "sensor_eur": 12.07,
        "rows_eur": 4.2,
        "difference_eur": 7.87,
        "dates": ["2026-12-01"],
    }
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "savings_reconciliation"
    ]
    assert block["status"] == "mismatch"
    assert block["runtime"]["difference_eur"] == 7.87
    assert block["runtime"]["dates"] == ["2026-12-01"]
    coordinator._savings_reconciliation = None
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "savings_reconciliation"
    ]
    assert block["status"] == "unavailable" and block["runtime"] is None


def test_diagnostics_savings_reconciliation_block_degrades_and_serialises() -> None:
    """The block never raises and is JSON-serialisable, also without a ledger."""
    import json
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _finance_days_block,
        _savings_reconciliation_block,
    )

    coord = SimpleNamespace(finance_day_store=_FakeFinanceStore(_FINANCE_ROWS))
    block = _savings_reconciliation_block(coord, _finance_days_block(coord))
    json.dumps(block)
    assert block["rows"] == []
    assert block["reason"] == "no date present in both sources"
    assert len(block["only_in_evaluation"]) == len(_FINANCE_ROWS)
    assert block["ledger_headline"]["value_eur"] is None
    broken = _savings_reconciliation_block(SimpleNamespace(), {"rows": 5})
    assert broken["rows"] == [] and "could not be built" in broken["reason"]


def test_diagnostics_savings_definitions_block_key_set() -> None:
    """One block lists every savings figure with level, days and window."""
    import json
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _finance_days_block,
        _savings_definitions_block,
    )

    coord = SimpleNamespace(finance_day_store=_FakeFinanceStore(_FINANCE_ROWS))
    block = _savings_definitions_block(coord, _finance_days_block(coord))
    assert set(block) == {"levels", "figures", "headline_per_period"}
    assert block["headline_per_period"] == {
        "day": "ng_net_return_today",
        "month": "ng_net_return_month",
        "total": "net_return_after_wear",
    }
    assert block["levels"] == [
        "realised_cash",
        "realised_incl_stored_value",
        "after_wear",
    ]
    assert set(block["figures"]) == {
        "sensor_savings_vs_no_battery",
        "sensor_savings_vs_self_consumption",
        "sensor_net_return_after_wear",
        "return_levels_day_realised_saving",
        "return_levels_last_7_days_realised_saving",
        "return_levels_month_realised_saving",
        "finance_days_month_net_result",
    }
    basis_keys = {"baseline", "wear_included", "stored_value_included"}
    for name, entry in block["figures"].items():
        has_basis = name.startswith(("sensor_savings_", "return_levels_"))
        want = {"level", "days", "window", "value"} | (
            basis_keys if has_basis else set()
        )
        assert set(entry) == want
        assert entry["level"] in block["levels"]
    figures = block["figures"]
    no_bat = figures["sensor_savings_vs_no_battery"]
    assert (no_bat["baseline"], no_bat["wear_included"]) == ("no_battery", False)
    assert no_bat["stored_value_included"] is False
    for scope in ("day", "last_7_days", "month"):
        rl = figures[f"return_levels_{scope}_realised_saving"]
        assert rl["level"] == "realised_incl_stored_value"
        assert rl["wear_included"] is True and rl["stored_value_included"] is True
        assert rl["baseline"] == "plain_self_consumption"
        assert rl["baseline"] != no_bat["baseline"]
    assert figures["sensor_savings_vs_self_consumption"]["baseline"] == (
        "plain_self_consumption"
    )
    assert figures["sensor_net_return_after_wear"]["level"] == "after_wear"
    assert figures["return_levels_day_realised_saving"]["window"] == (
        "2027-01-05/2027-01-05"
    )
    assert figures["finance_days_month_net_result"]["window"] == "2027-01"
    json.dumps(block)


def test_diagnostics_finance_days_shows_the_idle_residuals() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    row = {
        **_FINANCE_ROWS[0],
        "idle_residual_eur": 0.291,
        "idle_residual_kwh": 0.96,
    }
    coord = SimpleNamespace(finance_day_store=_FakeFinanceStore([row]))
    shown = _finance_days_block(coord)["rows"][0]
    assert shown["idle_residual_eur"] == 0.291
    assert shown["idle_residual_kwh"] == 0.96


def test_diagnostics_finance_days_shows_the_meter_basis_diff() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    row = {
        **_FINANCE_ROWS[0],
        "meter_basis_diff_kwh": 0.96,
        "meter_basis_diff_eur": 0.24,
        "meter_basis_source": "counters",
    }
    coord = SimpleNamespace(
        finance_day_store=_FakeFinanceStore([row, _FINANCE_ROWS[1]])
    )
    rows = _finance_days_block(coord)["rows"]
    assert rows[0]["meter_basis_diff_kwh"] == 0.96
    assert rows[0]["meter_basis_diff_eur"] == 0.24
    assert rows[0]["meter_basis_source"] == "counters"
    assert rows[1].get("meter_basis_diff_kwh") is None


def test_diagnostics_finance_days_shows_the_battery_standby() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    row = {
        **_FINANCE_ROWS[0],
        "battery_standby_kwh": 0.02,
        "battery_standby_eur": 0.006,
    }
    coord = SimpleNamespace(
        finance_day_store=_FakeFinanceStore([row, _FINANCE_ROWS[1]])
    )
    rows = _finance_days_block(coord)["rows"]
    assert rows[0]["battery_standby_kwh"] == 0.02
    assert rows[0]["battery_standby_eur"] == 0.006
    assert rows[1].get("battery_standby_kwh") is None


def test_diagnostics_finance_days_shows_the_sealed_baseline_meter_basis() -> None:
    """A day sealed through the real accumulator shows ``p1``; an old day None."""
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block
    from custom_components.alpha_ems_manager.net_return import (
        NetReturnAccumulator,
        SealedDay,
    )

    acc = NetReturnAccumulator()
    start = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
    flows = SimpleNamespace(
        house_load_w=1000.0,
        pv_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
        grid_import_w=1000.0,
        grid_export_w=0.0,
    )
    for i in range(8):
        acc.add(start + timedelta(minutes=15 * i), flows, 5.0, (0.3, 0.1), UTC, 0.0)
    acc._seal_finished_days(
        datetime(2027, 1, 6, 0, 5, tzinfo=UTC), UTC, 0.0, (0.3, 0.1)
    )
    old = SealedDay("2027-01-01", 0.5, 0.25, -0.0625, 0.125, 0.8125, 96, 0.0, True)
    acc._sealed_days = acc._merge_sealed(acc._sealed_days, [old])
    coord = SimpleNamespace(
        finance_day_store=_FakeFinanceStore(_FINANCE_ROWS),
        ems_shadow=SimpleNamespace(net_return=acc),
    )
    block = _finance_days_block(coord)
    assert block["baseline_meter_basis_by_day"] == {
        "2027-01-01": None,
        "2027-01-05": "p1",
    }


def test_diagnostics_finance_days_recurring_faults() -> None:
    """Same cause on two stored days is flagged; the empty store has a reason."""
    import json
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    rows = [
        {**_finance_row(d, "v1", 1.0), "fault_causes": {"not_executed": 0.5}}
        for d in ("2026-12-09", "2026-12-10")
    ]
    block = _finance_days_block(
        SimpleNamespace(finance_day_store=_FakeFinanceStore(rows))
    )
    cause = block["recurring_faults"]["causes"][0]
    assert cause["flagged"] is True
    assert cause["annualised_eur"] == 182.5
    json.dumps(block)
    empty = _finance_days_block(
        SimpleNamespace(finance_day_store=_FakeFinanceStore([]))
    )
    assert empty["recurring_faults"]["causes"] == []
    assert empty["recurring_faults"]["reason"]


def test_diagnostics_finance_days_hold_charge_from_evidence_store() -> None:
    """The evidence store feeds the reason code; a raising store keeps the old one."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    rows = [
        {**_finance_row(d, "v1", 1.0), "missed_execution_eur": 0.9}
        for d in ("2026-12-09", "2026-12-10")
    ]
    sections = {
        "quarter_history": {
            "quarters": {
                "04:30": {"planned_action": "hold", "measured_battery_kwh": 0.51}
            }
        },
        "execution": {"quarters": {"04:30": {"execution_gap": "hold_leak"}}},
    }

    class _Evidence:
        def __init__(self, fail=False):
            self.fail = fail
            self.calls = []

        def get_day(self, day):
            self.calls.append(day)
            if self.fail:
                raise RuntimeError("boom")
            return sections if day == "2026-12-10" else None

    def unclassified(evidence):
        block = _finance_days_block(
            SimpleNamespace(
                finance_day_store=_FakeFinanceStore(rows), evidence_store=evidence
            )
        )
        return next(
            c
            for c in block["recurring_faults"]["causes"]
            if c["cause"] == "unclassified"
        )

    def codes(evidence):
        return unclassified(evidence)["reason_codes"]

    ev = _Evidence()
    assert unclassified(ev)["gap_code_counts"] == {"hold_leak": 1}
    assert "gap_code_counts" not in unclassified(_Evidence(fail=True))
    assert codes(ev) == {"charge_while_plan_hold": 1, "no_cause_recorded": 1}
    assert set(ev.calls) == {"2026-12-09", "2026-12-10"}
    assert codes(_Evidence(fail=True)) == {"no_cause_recorded": 2}


def test_diagnostics_finance_days_lists_the_day_flow_fields() -> None:
    """The stored day flows pass through the finance_days rows verbatim."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        FLOW_FIELDS,
    )

    flows = {name: 1.0 + i for i, name in enumerate(FLOW_FIELDS)}
    row = {**_finance_row("2026-12-03", "v1", 1.0), **flows}
    block = _finance_days_block(
        SimpleNamespace(finance_day_store=_FakeFinanceStore([row]))
    )
    assert {k: block["rows"][0][k] for k in FLOW_FIELDS} == flows


def test_diagnostics_finance_days_lists_the_new_row_fields() -> None:
    """The conversion-loss and sum-check fields pass through verbatim."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    row = {
        **_finance_row("2026-12-03", "v1", 1.0),
        "conversion_loss_eur": 0.4,
        "cash_saving_eur": 2.0,
        "stored_value_eur": 0.1,
        "net_result_eur": 1.7,
        "sum_check": "ok",
        "sum_check_diff_eur": 0.0,
    }
    coord = SimpleNamespace(finance_day_store=_FakeFinanceStore([row]))
    block = _finance_days_block(coord)
    assert block["rows"][0]["conversion_loss_eur"] == 0.4
    assert block["rows"][0]["sum_check"] == "ok"
    assert set(block) == {
        "schema",
        "retention_days",
        "rows",
        "aggregates",
        "reason",
        "seal_gap_days",
        "missing_days",
        "unfigured_days",
        "baseline_meter_basis_by_day",
        "return_levels",
        "six_figures",
        "correction_overlay",
        "utilisation",
        "recurring_faults",
        "planned_cost_by_day",
        "planned_cost_reason_counts",
        "periods",
    }


def test_diagnostics_finance_days_aggregates() -> None:
    """Four aggregate groups; the version group separates two versions."""
    import json
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    coord = SimpleNamespace(finance_day_store=_FakeFinanceStore(_FINANCE_ROWS))
    agg = _finance_days_block(coord)["aggregates"]
    assert set(agg) == {"week", "month", "year", "version"}
    assert set(agg["version"]) == {"v1", "v2"}
    assert agg["version"]["v1"]["days"] == 2
    assert agg["version"]["v1"]["actual_net_cost_eur"] == 3.0
    assert agg["version"]["v2"]["actual_net_cost_eur"] == 4.0
    assert set(agg["year"]) == {"2026", "2027"}
    assert len(agg["month"]) == 2
    keys = ("cash_saving_eur", "stored_value_eur", "net_result_eur")
    for by in agg:
        for group in agg[by].values():
            assert set(group) >= {*keys, "conversion_loss_eur"}
            assert "price_revaluation_eur" in group
    v1 = agg["version"]["v1"]
    assert (v1["cash_saving_eur"], v1["stored_value_eur"]) == (3.0, 0.75)
    assert (v1["net_result_eur"], v1["conversion_loss_eur"]) == (3.0, 0.75)
    # The 2027 row carries no extras: None, not 0.
    assert agg["version"]["v2"]["net_result_eur"] is None
    assert agg["year"]["2027"]["conversion_loss_eur"] is None
    json.dumps(agg)


def test_diagnostics_finance_days_empty_reason() -> None:
    """An absent or empty store gives no rows and a reason."""
    import json
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    for coord in (
        SimpleNamespace(),
        SimpleNamespace(finance_day_store=_FakeFinanceStore([])),
    ):
        block = _finance_days_block(coord)
        assert block["rows"] == []
        assert block["reason"]
        assert block["aggregates"] == {
            k: {} for k in ("week", "month", "year", "version")
        }
        json.dumps(block)


def test_diagnostics_finance_days_empty_lists_unsealed_reasons() -> None:
    """With no sealed days each unsealed day is listed with its reason."""
    import json
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    coord = SimpleNamespace(
        finance_day_store=_FakeFinanceStore([]),
        unsealed_day_reasons=lambda today: {
            "unsealed_by_reason": {"a": 1, "b": 1},
            "unsealed_recent": [
                {"d": "2026-12-01", "r": "a", "terminal": True},
                {"d": "2026-12-02", "r": "b", "terminal": False},
            ],
        },
        _seal_pass_report=lambda: {"seal_pass_blocked_reason": "pass_blocked"},
    )
    block = _finance_days_block(coord)
    assert block["rows"] == []
    assert block["unsealed_days"] == [
        {"day": "2026-12-01", "reason": "a"},
        {"day": "2026-12-02", "reason": "b"},
    ]
    assert block["unsealed_by_reason"] == {"a": 1, "b": 1}
    assert block["seal_pass_blocked_reason"] == "pass_blocked"
    json.dumps(block)


def test_diagnostics_finance_days_empty_unsealed_detail_tolerates_failure() -> None:
    """A coordinator that cannot state the reasons still gives the empty block."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    def boom(*_a: object) -> dict:
        raise RuntimeError("x")

    coord = SimpleNamespace(
        finance_day_store=_FakeFinanceStore([]),
        unsealed_day_reasons=boom,
        _seal_pass_report=boom,
    )
    block = _finance_days_block(coord)
    assert block["unsealed_days"] == []
    assert block["seal_pass_blocked_reason"] is None


def test_diagnostics_finance_days_sealed_unchanged_by_unsealed_detail() -> None:
    """With sealed days the unsealed detail is not added."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    coord = SimpleNamespace(
        finance_day_store=_FakeFinanceStore(_FINANCE_ROWS),
        unsealed_day_reasons=lambda today: {"unsealed_recent": [{"d": "x"}]},
        _seal_pass_report=lambda: {"seal_pass_blocked_reason": "pass_blocked"},
    )
    block = _finance_days_block(coord)
    assert set(block) == {
        "schema",
        "retention_days",
        "rows",
        "aggregates",
        "reason",
        "seal_gap_days",
        "missing_days",
        "unfigured_days",
        "baseline_meter_basis_by_day",
        "return_levels",
        "six_figures",
        "correction_overlay",
        "utilisation",
        "recurring_faults",
        "planned_cost_by_day",
        "planned_cost_reason_counts",
        "periods",
    }


def test_diagnostics_finance_days_publishes_seal_gap_days() -> None:
    """The last pass's gap days are published and the block stays serialisable."""
    import json
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    gap = {"d": "2026-12-01", "excluded_quarters": 3, "coverage_percent": 96.9}
    coord = SimpleNamespace(
        finance_day_store=_FakeFinanceStore(_FINANCE_ROWS),
        _seal_pass_report=lambda: {"gap_days_sealed_last_pass": [gap]},
    )
    block = _finance_days_block(coord)
    assert block["seal_gap_days"] == [gap]
    json.dumps(block)

    def boom() -> dict:
        raise RuntimeError("boom")

    coord = SimpleNamespace(
        finance_day_store=_FakeFinanceStore(_FINANCE_ROWS), _seal_pass_report=boom
    )
    assert _finance_days_block(coord)["seal_gap_days"] == []


async def test_wear_cost_names_why_the_cpy_estimate_is_missing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A missing wear_exposure shows as a reason string in the wear block."""
    await _wear_block(hass, setup_integration, battery_investment_eur=10000.0)
    # The option update reloads the entry: clear the exposure afterwards.
    setup_integration.runtime_data.wear_exposure = None
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "wear_cost"
    ]
    assert block["cpy_unavailable_reason"] == "wear_exposure_missing"
    # Unknown estimate: the prior of 365 cycles per year, never factor 1.0.
    assert block["marginal_factor"] == pytest.approx(365 / (10000 / 15))


def test_current_day_report_counts_unsplit_ev_quarters() -> None:
    """Three measured quarters lack an EV sample; an unmeasured one is not counted."""
    import json
    from datetime import date, datetime
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.diagnostics import _current_day_report
    from custom_components.alpha_ems_manager.storage import DayRecord

    tz = ZoneInfo("Europe/Amsterdam")
    day = date(2026, 6, 1)
    record = DayRecord(day=day, tz_key="Europe/Amsterdam", interval_count=96)
    record.measured = [0.2, 0.2, 0.2, 0.2, None] + [None] * 91
    record.ev = [0.1] + [None] * 95
    record.ev_expected = [True] * 5 + [False] * 91
    now = datetime(2026, 6, 1, 12, 0, tzinfo=tz)

    assert record.unsplit_ev_count == 3
    report = _current_day_report(record, day, tz, now)
    assert report["unsplit_ev_intervals"] == 3
    assert _current_day_report(None, day, tz, now)["unsplit_ev_intervals"] == 0
    json.dumps(report)


def test_forecast_error_trend_diagnostics_days_and_basis() -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        forecast_error_trend_diagnostics,
    )
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        ErrorTrend,
    )
    from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore

    trend = ErrorTrend()
    today = dt_util.now().date()
    for back in (0, 1):
        trend.record(
            "load",
            "a",
            today - timedelta(days=back),
            ForecastScore(1.0, 2.0, 0.0, 0.0, 0.0, 1.0, 96),
        )
    out = forecast_error_trend_diagnostics(SimpleNamespace(forecast_error_trend=trend))
    window = out["quantities"]["load"]["a"]["7d"]
    assert window["days"] == 2 and window["span_days"] == 2
    assert window["samples"] == 192
    assert "base load" in out["basis"]


def _attribution_coord(days: dict) -> object:
    from types import SimpleNamespace

    class _Store:
        def days(self) -> list:
            return sorted(days)

        def get_day(self, day: str) -> dict:
            return days[day]

    return SimpleNamespace(evidence_store=_Store())


DECISION_BLOCK_KEYS = (
    "schema",
    "retention_days",
    "min_retention_days",
    "max_bytes",
    "rows_stored",
    "bytes_estimate",
    "read_only",
    "refused_rows",
    "rows",
    "negative_prices",
    "reason",
)


def _decision_coord(count: int) -> Any:
    from datetime import date, timedelta

    from custom_components.alpha_ems_manager.ems.insight.decision_row import (
        build_decision_row,
    )

    start = date(2026, 1, 1)
    rows = [
        build_decision_row((start + timedelta(days=i)).isoformat(), {})
        for i in range(count)
    ]
    store = SimpleNamespace(
        rows=lambda: rows, read_only=False, refused=2, days=lambda: []
    )
    return SimpleNamespace(decision_day_store=store)


def test_diagnostics_decision_days_block_caps_rows_at_90() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _decision_days_block

    block = _decision_days_block(_decision_coord(110))
    assert set(block) == set(DECISION_BLOCK_KEYS)
    assert len(block["rows"]) == 90
    assert block["rows"][-1]["date"] == "2026-04-20"
    assert block["rows_stored"] == 110
    assert block["refused_rows"] == 2
    assert block["bytes_estimate"] > 0
    assert block["reason"] is None


def test_diagnostics_decision_days_block_missing_empty_and_broken_store() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _decision_days_block

    missing = _decision_days_block(SimpleNamespace())
    assert missing["rows"] == [] and missing["reason"]
    assert _decision_days_block(_decision_coord(0))["reason"]

    class _Broken:
        def rows(self) -> list:
            raise RuntimeError("boom")

    broken = _decision_days_block(SimpleNamespace(decision_day_store=_Broken()))
    assert broken["rows"] == [] and broken["reason"]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_decision_days_fields_are_documented(lang: str) -> None:
    from pathlib import Path

    from custom_components.alpha_ems_manager.ems.insight.decision_row import FIELDS

    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    assert "`decision_days`" in text
    missing = [
        n
        for n in (*DECISION_BLOCK_KEYS, *FIELDS)
        if n not in ("date", "schema") and f"`{n}`" not in text
    ]
    # the row fields are listed in prose; each must be named in backticks
    assert not [m for m in missing if m in DECISION_BLOCK_KEYS]
    assert not missing


async def test_diagnostics_report_carries_the_decision_days_block(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The real report builder calls the block builder with the coordinator."""
    coordinator = setup_integration.runtime_data
    coordinator.decision_day_store = _decision_coord(95).decision_day_store
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["decision_days"]
    assert set(block) == set(DECISION_BLOCK_KEYS)
    assert len(block["rows"]) == 90


async def test_diagnostics_report_carries_the_performance_windows(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The real report builder emits the performance windows block."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    today = dt_util.now().date()
    from custom_components.alpha_ems_manager.history_store import DayIndexRow

    history = setup_integration.runtime_data.history
    for age in (1, 2, 3):
        history.days[today - timedelta(days=age)] = DayIndexRow(
            summary={"c": 4, "as": 8.0, "ps": 8.56, "ae": 4.0}
        )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["performance_windows"]
    assert block["7"]["kpis"]["load_bias_pct"]["value"] == 7.0
    assert block["7"]["kpis"]["load_wape_pct"]["value"] == 50.0
    assert set(block) == {"7", "14", "30"}
    for window in block.values():
        assert {
            "days_requested",
            "days_with_data",
            "excluded_days",
            "kpis",
            "settled_holds",
            "hold_settlement",
            "cycles",
            "ev_sessions",
            "exclusion_causes",
            "reason_detail",
        } <= set(window)
        assert set(window["exclusion_causes"]) == {
            "missing_wear_rate_eur_per_dc_kwh",
            "missing_stored_value_rate_eur_kwh",
            "missing_efficiency_source",
            "missing_wear_cpy_known",
            "tuple_mismatch_days",
            "backfilled_days",
            "days_short_of_min",
        }
        assert len(window["kpis"]) == 11
        assert window["kpis"]["plan_execution_deviation"]["reason"] == (
            "not_recorded_per_day"
        )


def test_diagnostics_cycle_settlements_block_caps_and_orders() -> None:
    """Newest first, capped; an unsettled cycle keeps None and its reason."""
    import json
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        CYCLE_SETTLEMENTS_RECENT,
        _cycle_settlements_block,
    )
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        FinanceDay,
        encode_row,
    )

    rows = []
    for n in range(1, 16):
        det = [
            {"start": f"a{n}", "net_yield_eur": 0.5, "net_yield_reason": None},
            {"start": f"b{n}", "net_yield_eur": None, "net_yield_reason": "no_price"},
        ]
        rows.append(
            encode_row(
                FinanceDay(
                    date=f"2026-12-{n:02d}",
                    cycle_count=2,
                    cycle_net_yield_eur=None,
                    cycle_details=det,
                )
            )
        )
    block = _cycle_settlements_block(
        SimpleNamespace(finance_day_store=_FakeFinanceStore(rows))
    )
    json.dumps(block)
    assert block["cycles_stored"] == 30
    assert len(block["cycles"]) == CYCLE_SETTLEMENTS_RECENT
    assert block["cycles"][0]["start"] == "b15"
    assert block["cycles"][0]["date"] == "2026-12-15"
    assert block["cycles"][0]["net_yield_eur"] is None
    assert block["cycles"][0]["net_yield_reason"] == "no_price"
    empty = _cycle_settlements_block(SimpleNamespace(finance_day_store=None))
    assert empty["cycles"] == [] and empty["reason"]
    none = _cycle_settlements_block(
        SimpleNamespace(finance_day_store=_FakeFinanceStore([]))
    )
    assert none["cycles"] == [] and none["reason"] == "no cycles stored yet"


def test_diagnostics_regret_attribution_block() -> None:
    """Last 7 days with an attribution, recurring flags, and safe empty states."""
    from custom_components.alpha_ems_manager.diagnostics import (
        _regret_attribution_block,
    )
    from custom_components.alpha_ems_manager.ems.insight.regret_attribution import (
        CATEGORIES,
        unavailable_attribution,
    )

    def section(price: float) -> dict:
        cats = {c: {"value": 0.0} for c in CATEGORIES}
        cats["price"] = {"value": price}
        return {"split": "computed", "reason": None, "categories": cats, "quarters": {}}

    days = {f"2026-03-{d:02d}": {"attribution": section(1.0)} for d in range(1, 10)}
    days["2026-03-05"] = {"other": {}}
    days["2026-03-08"] = {"attribution": unavailable_attribution("no_prices")}
    block = _regret_attribution_block(_attribution_coord(days))
    assert len(block["days"]) == 7
    assert "2026-03-05" not in [r["date"] for r in block["days"]]
    assert block["days"][-1]["date"] == "2026-03-09"
    assert block["days"][-1]["price_eur"] == 1.0
    unavailable = next(r for r in block["days"] if r["date"] == "2026-03-08")
    assert unavailable["status"] == "unavailable"
    assert unavailable["price_eur"] is None
    assert unavailable["reason"] == "no_prices"
    rec = block["recurring"]
    assert rec["days_unknown"] == 1
    assert rec["categories"][0]["category"] == "price"
    assert rec["categories"][0]["flagged"] is True

    from types import SimpleNamespace

    for coord in (
        SimpleNamespace(),
        SimpleNamespace(evidence_store=None),
        _attribution_coord({}),
        SimpleNamespace(evidence_store=object()),
    ):
        empty = _regret_attribution_block(coord)
        assert empty["days"] == []
        assert empty["recurring"]["categories"] == []
        assert empty["reason"]


def _computed_attribution(price: float) -> dict:
    from custom_components.alpha_ems_manager.ems.insight.regret_attribution import (
        CATEGORIES,
    )

    cats = {c: {"value": 0.0} for c in CATEGORIES}
    cats["price"] = {"value": price}
    return {"split": "computed", "reason": None, "categories": cats, "quarters": {}}


def test_diagnostics_regret_attribution_three_days_newest_last() -> None:
    """With 3 stored days, exactly those 3 are listed and all are in the window."""
    from custom_components.alpha_ems_manager.diagnostics import (
        _regret_attribution_block,
    )

    days = {
        f"2026-03-{d:02d}": {"attribution": _computed_attribution(1.0)}
        for d in (3, 1, 2)
    }
    block = _regret_attribution_block(_attribution_coord(days))
    assert [r["date"] for r in block["days"]] == [
        "2026-03-01",
        "2026-03-02",
        "2026-03-03",
    ]
    assert block["recurring"]["days_in_window"] == 3
    assert block["reason"] is None


@pytest.mark.parametrize(
    "junk",
    [
        "junk",
        42,
        {"split": "computed", "categories": ["x"], "quarters": 3},
        {"split": "computed", "categories": {"price": "NaN?"}, "quarters": {"q": 1}},
        {"split": "computed", "categories": {"price": {"value": "x"}}},
    ],
)
def test_diagnostics_regret_attribution_malformed_section_never_raises(
    junk: object,
) -> None:
    """A malformed stored section gives a row, never an exception."""
    from custom_components.alpha_ems_manager.diagnostics import (
        _regret_attribution_block,
    )

    days = {
        "2026-03-01": {"attribution": _computed_attribution(1.0)},
        "2026-03-02": {"attribution": junk},
    }
    block = _regret_attribution_block(_attribution_coord(days))
    assert [r["date"] for r in block["days"]] == ["2026-03-01", "2026-03-02"]
    assert block["days"][0]["status"] == "computed"
    bad = block["days"][1]
    assert bad["price_eur"] is None or isinstance(bad["price_eur"], float)


async def test_diagnostics_report_builds_with_malformed_attribution(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The whole report builds and carries the block with a malformed section."""
    coordinator = setup_integration.runtime_data
    store = coordinator.evidence_store
    real_days, real_get = store.days, store.get_day
    store.days = lambda: ["2026-03-01"]  # type: ignore[method-assign]
    store.get_day = lambda day: {"attribution": {"split": 5, "categories": []}}  # type: ignore[method-assign]
    try:
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    finally:
        store.days, store.get_day = real_days, real_get  # type: ignore[method-assign]
    block = payload["regret_attribution"]
    assert [r["date"] for r in block["days"]] == ["2026-03-01"]
    assert block["days"][0]["status"] == "unavailable"
    assert block["days"][0]["regret_eur"] is None
    assert "finance_days" in payload


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_regret_attribution_fields_are_documented(lang: str) -> None:
    from pathlib import Path

    names = {
        "regret_attribution",
        "days",
        "regret_attribution.recurring",
        "reason",
        "date",
        "regret_eur",
        "forecast_load_eur",
        "forecast_pv_eur",
        "price_eur",
        "non_executable_eur",
        "execution_eur",
        "model_eur",
        "unknown_eur",
        "unknown_share",
        "status",
        "window_days",
        "min_days",
        "days_in_window",
        "days_unknown",
        "categories",
        "category",
        "days_with_category",
        "total_eur",
        "flagged",
    }
    text = (Path(__file__).parent.parent / "docs" / lang / "diagnostics.md").read_text(
        encoding="utf-8"
    )
    missing = sorted(n for n in names if f"`{n}`" not in text)
    assert not missing, missing


@pytest.mark.parametrize(
    ("readback", "expected"), [(50.0, "hold_by_reserve"), (40.0, None), (None, None)]
)
async def test_diagnostics_quarter_decision_shows_effective_hold(
    hass: HomeAssistant, setup_integration: MockConfigEntry, readback, expected
) -> None:
    """The diagnostics site passes the read-back and SoC to the decision view."""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.const import HOLD_NOT_EXECUTABLE
    from custom_components.alpha_ems_manager.ems.execution.decision import (
        QuarterDecision,
    )

    coordinator = setup_integration.runtime_data
    held = QuarterDecision(
        datetime(2027, 1, 6, 12, 0, tzinfo=UTC),
        "hold",
        0.0,
        "plan_hold",
        None,
        0.0,
        None,
        hold_reason=HOLD_NOT_EXECUTABLE,
    )
    coordinator.current_quarter_decision = lambda: held
    coordinator.read_soc_percent = lambda: 50.0
    coordinator.read_battery_charge_kw = lambda: None
    real = coordinator.backup_reserve
    coordinator.backup_reserve = SimpleNamespace(
        fresh_readback_pct=lambda: readback,
        **{k: getattr(real, k) for k in ()},
    )
    try:
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    finally:
        coordinator.backup_reserve = real
    assert payload["quarter_decision"]["effective_hold"] == expected
    assert payload["quarter_decision"]["action"] == "hold"


async def test_shadow_log_block_shape_in_report(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-5 through the real report: summary keys, empty log, serialisable."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["shadow_log"]
    assert {"entries", "days_covered", "unknown", "retention_days_effective"} <= set(
        block
    )
    assert block["entries"] == 0 and block["unknown"] == {}
    assert block["retention_days_effective"] == 14
    json.dumps(block)

    # an ev_q row keeps the same keys and stays serialisable (#4209)
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.insight.shadow_log import build_row

    coordinator = setup_integration.runtime_data
    coordinator.shadow_log_store.put(
        build_row(datetime(2030, 1, 1, 8, 0, tzinfo=UTC), "ev_q", None, 0.5, 0.2)
    )
    with_row = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "shadow_log"
    ]
    assert set(with_row) == set(block)
    assert with_row["entries"] == 1 and with_row["unknown"] == {"no_plan": 1}
    assert with_row["recent"][-1]["component"] == "ev_q"
    json.dumps(with_row)


def test_diagnostics_finance_days_missing_days() -> None:
    """A calendar day without a row between first and last is listed."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _finance_days_block,
    )
    from custom_components.alpha_ems_manager.ems.insight.finance_gaps import (
        missing_finance_days,
    )

    def block(days):
        rows = [_finance_row(d, "v1", 1.0) for d in days]
        return _finance_days_block(
            SimpleNamespace(finance_day_store=_FakeFinanceStore(rows))
        )

    gap = block(["2026-12-01", "2026-12-02", "2026-12-04"])
    assert gap["missing_days"] == ["2026-12-03"]
    assert gap["seal_gap_days"] == []
    assert block(["2026-12-01", "2026-12-02"])["missing_days"] == []
    assert block(["2026-12-01"])["missing_days"] == []
    empty = block([])
    assert empty["missing_days"] == []
    assert empty["reason"] == "no sealed finance days stored yet"
    assert missing_finance_days([{"date": "bad"}, {}, {"date": "2026-12-01"}]) == []


def test_diagnostics_finance_days_unfigured_days() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _finance_days_block,
    )

    rows = [
        _finance_row("2026-12-19", "v1", 1.0),
        {**_finance_row("2026-12-20", "v1", 1.0), "actual_net_cost_eur": None},
        _finance_row("2026-12-21", "v1", 1.0),
    ]
    block = _finance_days_block(
        SimpleNamespace(finance_day_store=_FakeFinanceStore(rows))
    )
    assert block["unfigured_days"] == ["2026-12-20"]
    assert block["missing_days"] == []
    empty = _finance_days_block(
        SimpleNamespace(finance_day_store=_FakeFinanceStore([]))
    )
    assert empty["unfigured_days"] == []


# --- planned_vs_feasible (#4149) ---------------------------------------------

_PVF_KEYS = {
    "available",
    "basis",
    "day",
    "quarters_observed",
    "quarters_above_ceiling",
    "published_rows_checked",
    "planned_kwh_above_ceiling",
    "planned_kwh_above_ceiling_raw",
    "ceiling_kwh_of_those",
    "excess_kwh",
    "measured_kwh",
    "hold_leak_kwh",
    "hold_leak_kwh_excluded",
    "quarters",
    "hold_skips",
}


def test_planned_vs_feasible_default_has_exact_keys_and_is_safe() -> None:
    for coord in (SimpleNamespace(), SimpleNamespace(backup_reserve=object())):
        block = diagnostics._planned_vs_feasible_block(coord)
        assert set(block) == _PVF_KEYS
        assert block["available"] is False
        assert block["hold_skips"] == {"total": 0, "by_reason": {}, "last": []}
        json.dumps(block)


def test_planned_vs_feasible_plan_above_the_learned_ceiling() -> None:
    from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
        AchievablePowerState,
    )
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        PlanExecutionTrace,
        QuarterTrace,
    )

    now = dt_util.utcnow()
    slot = now.replace(minute=0, second=0, microsecond=0)
    ring = PlanExecutionTrace()
    ring.traces.append(
        QuarterTrace(slot, 2.0, 1.1, 16, soc_start_pct=50.0, planned_action="charge")
    )
    coord = SimpleNamespace(
        ems_shadow=SimpleNamespace(plan_execution=ring),
        config=SimpleNamespace(battery_max_charge_kw=8.0, battery_max_discharge_kw=8.0),
        achievable_power=AchievablePowerState(),
    )
    block = diagnostics._planned_vs_feasible_block(coord)
    day = slot.astimezone(dt_util.get_default_time_zone()).date()
    assert block["day"] == day.isoformat()
    ceiling_kwh = 8.0 * 0.95 * 0.25
    assert block["available"] is True
    assert block["quarters_above_ceiling"] == 1
    assert block["excess_kwh"] == round(2.0 - ceiling_kwh, 3)
    assert block["quarters"][0]["planned_kwh"] == 2.0
    assert block["quarters"][0]["ceiling_kwh"] == round(ceiling_kwh, 3)
    assert block["measured_kwh"] == 1.1
    json.dumps(block)


def test_planned_vs_feasible_passes_twelve_skips_through_and_resets() -> None:
    reasons = [
        "hold_budget_spent",
        "hold_last_slot_reserved",
        "hold_below_min_benefit",
        "hold_too_short",
    ]
    writer = BackupReserveWriter()
    for i in range(12):
        writer.note_hold_skip(reasons[i % 4], f"w{i}", "d0", 0.5 + i)
    block = diagnostics._planned_vs_feasible_block(
        SimpleNamespace(backup_reserve=writer)
    )
    skips = block["hold_skips"]
    assert skips["total"] == 12
    assert skips["by_reason"] == dict.fromkeys(reasons, 3)
    assert [e["window_until"] for e in skips["last"]] == [f"w{i}" for i in range(2, 12)]
    assert skips["last"][0] == {
        "reason": "hold_below_min_benefit",
        "window_until": "w2",
        "estimated_loss_eur": 2.5,
        "estimated_loss_reason": None,
    }
    json.dumps(block)
    writer._real.roll("d1")
    after = diagnostics._planned_vs_feasible_block(
        SimpleNamespace(backup_reserve=writer)
    )["hold_skips"]
    assert after == {"total": 0, "by_reason": {}, "last": []}


def test_planned_vs_feasible_changes_nothing_in_writer_or_learner_state() -> None:
    """AC-5: building the block is read only (no writes, no state change)."""
    from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
        AchievablePowerState,
    )

    writer = BackupReserveWriter()
    writer.note_hold_skip("hold_too_short", "w0", "d0", 1.0)
    before = writer.snapshot()
    state = AchievablePowerState()
    state_before = (dict(state.guards), state.dirty, state.to_dict())
    coord = SimpleNamespace(
        backup_reserve=writer,
        achievable_power=state,
        config=SimpleNamespace(battery_max_charge_kw=8.0, battery_max_discharge_kw=8.0),
    )
    diagnostics._planned_vs_feasible_block(coord)
    assert writer.snapshot() == before
    assert (dict(state.guards), state.dirty, state.to_dict()) == state_before


# --- write_feasibility (#4150) ------------------------------------------------

_WF_KEYS = {
    "available",
    "holds_planned",
    "writes_needed",
    "writes_used_today",
    "feasible",
    "infeasible_total",
    "infeasible_by_reason",
    "infeasible",
    "lost_value_eur_total",
    "lp_constraint",
    "hold_gate_benefit_shadow",
    "lp_shadow",
    "evening_hold_probe",
    "planner_variant_shadow",
}
_LP_KEYS = {"enabled", "solves", "cost_with", "cost_without"}


def test_write_feasibility_default_has_exact_keys_and_is_safe() -> None:
    for coord in (SimpleNamespace(), SimpleNamespace(write_feasibility_shadow=None)):
        block = diagnostics._write_feasibility_block(coord)
        assert set(block) == _WF_KEYS
        assert block["available"] is False
        assert block["feasible"] is True
        assert block["lost_value_eur_total"] == 0.0
        assert set(block["lp_constraint"]) == _LP_KEYS
        assert block["lp_constraint"]["enabled"] is False
        assert block["lp_constraint"]["cost_with"] is None
        assert block["lp_shadow"] is None
        json.dumps(block)


def test_write_feasibility_lp_constraint_reads_the_pre_pass_record() -> None:
    record = {
        "enabled": True,
        "solves": 2,
        "cost_with": 1.5,
        "cost_without": 1.2,
        "extra": "dropped",
    }
    coord = SimpleNamespace(ems_shadow=SimpleNamespace(write_budget=record))
    block = diagnostics._write_feasibility_block(coord)["lp_constraint"]
    assert block == {
        "enabled": True,
        "solves": 2,
        "cost_with": 1.5,
        "cost_without": 1.2,
    }


def test_write_feasibility_passes_the_shadow_through() -> None:
    shadow = {
        "available": True,
        "holds_planned": 5,
        "writes_needed": 3,
        "writes_used_today": 0,
        "feasible": False,
        "infeasible_total": 2,
        "infeasible_by_reason": {"hold_budget_spent": 2},
        "infeasible": [{"start_ts": 1.0, "reason": "hold_budget_spent"}],
        "lost_value_eur_total": 0.42,
        "lp_constraint": {"enabled": True, "solves": 9},
        "extra": "dropped",
    }
    block = diagnostics._write_feasibility_block(
        SimpleNamespace(write_feasibility_shadow=shadow)
    )
    assert set(block) == _WF_KEYS
    assert block["infeasible_by_reason"] == {"hold_budget_spent": 2}
    assert block["lost_value_eur_total"] == 0.42
    # The shadow never supplies the pre-pass record.
    assert block["lp_constraint"]["solves"] == 0


def test_write_feasibility_lp_shadow_has_fixed_keys() -> None:
    record = {
        "solves": 2,
        "forbidden_hold_quarters": 3,
        "cost_without": 1.0,
        "cost_with": 1.25,
        "cost_difference": 0.25,
        "energy_without": {"charge_kwh": 1.0, "discharge_kwh": 2.0},
        "energy_with": {"charge_kwh": 1.5, "discharge_kwh": 2.5},
        "cost_without_excl_penalty": 0.5,
        "cost_with_excl_penalty": 0.7,
        "cost_difference_excl_penalty": 0.2,
        "penalty_without": 0.5,
        "penalty_with": 0.55,
        "extra": "dropped",
    }
    coord = SimpleNamespace(ems_shadow=SimpleNamespace(write_budget_shadow=record))
    block = diagnostics._write_feasibility_block(coord)["lp_shadow"]
    assert set(block) == {
        "solves",
        "forbidden_hold_quarters",
        "cost_without",
        "cost_with",
        "cost_difference",
        "energy_without",
        "energy_with",
        "cost_without_excl_penalty",
        "cost_with_excl_penalty",
        "cost_difference_excl_penalty",
        "penalty_without",
        "penalty_with",
    }
    assert block["cost_difference"] == 0.25
    assert block["cost_difference_excl_penalty"] == 0.2
    assert block["energy_with"]["discharge_kwh"] == 2.5
    # The coordinator's own shadow never supplies it.
    other = SimpleNamespace(write_feasibility_shadow={"lp_shadow": {"solves": 9}})
    assert diagnostics._write_feasibility_block(other)["lp_shadow"] is None


async def test_insight_price_fill_carries_the_estimated_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The whitelisted price_fill block exposes the estimated-price markers."""
    coordinator = setup_integration.runtime_data
    coordinator.ems_shadow.price_fill = {
        "filled_quarters": 4,
        "total_quarters": 10,
        "source": "local_forecast",
        "prices_estimated": True,
        "first_estimated_start": "2027-01-05T10:00:00+00:00",
    }
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["insight"]["price_fill"]
    assert block["prices_estimated"] is True
    assert block["first_estimated_start"] == "2027-01-05T10:00:00+00:00"


def test_diagnostics_forecast_load_eur_by_day_never_raises() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _forecast_load_eur_by_day,
    )

    section = _computed_attribution(1.0)
    section["categories"]["forecast_load"] = {"value": 0.37}
    coord = _attribution_coord(
        {"2026-03-01": {"attribution": section}, "2026-03-02": {}}
    )
    assert _forecast_load_eur_by_day(coord) == {"2026-03-01": 0.37}
    for bad in (
        SimpleNamespace(),
        SimpleNamespace(evidence_store=None),
        SimpleNamespace(evidence_store=object()),
    ):
        assert _forecast_load_eur_by_day(bad) == {}


async def test_flex_bias_shadow_indicative_eur_in_diagnostics(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """promotion.indicative_eur is labelled and renders with and without a store."""
    from unittest.mock import patch

    coordinator = setup_integration.runtime_data
    days = [f"2027-01-{d:02d}" for d in range(1, 8)]
    coordinator.flex_bias_shadow_rows = [
        {
            "day": d,
            "day_type": "weekend" if i >= 5 else "workday",
            "actual_base_kwh": 10.0,
            "bias_raw_pct": 40.0,
            "bias_corrected_pct": 2.0,
            "wape_raw_pct": 45.0,
            "wape_corrected_pct": 20.0,
            "under_corrected_pct": 1.0,
            "lp_base_kwh": 20.0,
            "ratio_shadow_kwh": 14.0,
            "addback_kwh": 0.0,
        }
        for i, d in enumerate(days)
    ]
    options = {const.CONF_DEVICE_ROLES: {"sensor.synthetic_boiler": "boiler"}}
    section = _computed_attribution(1.0)
    section["categories"]["forecast_load"] = {"value": 0.4}
    coordinator.evidence_store.merge_section(days[-1], "attribution", section)
    with patch.object(diagnostics_module, "entry_options", return_value=options):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    ind = payload["flex_bias_shadow"]["promotion"]["indicative_eur"]
    assert ind["label"] == "indicative, apportioned"
    assert [d["day"] for d in ind["days"]] == days
    assert ind["days"][-1]["saving_eur"] == pytest.approx(0.24)
    assert ind["days"][0]["saving_eur"] is None
    assert ind["total_saving_eur"] == pytest.approx(0.24)
    # Price-based figure (no priced day in this fixture): keys are pinned.
    assert ind["price_based_label"] == "indicative, price-weighted"
    assert "total_saving_eur_price_based" in ind
    assert all(
        {"mean_price_eur_per_kwh", "saving_eur_price_based"} <= set(d)
        for d in ind["days"]
    )
    assert "price_based_saving_eur" in payload["flex_bias_shadow"]["promotion"]
    assert "days_without_regret" in payload["flex_bias_shadow"]["promotion"]
    assert payload["flex_bias_shadow"]["applied"] is False
    assert set(payload["flex_bias_shadow"]) == {
        "route",
        "days",
        "applied",
        "gate",
        "promotion",
        "promotion_fast",
        "promotion_intraday",
        "promotion_robust",
        "flagged_days",
        "outlier_rule",
        "live_vs_shadow",
        "attribution",
        "sign_convention",
    }

    coordinator.evidence_store = None
    with patch.object(diagnostics_module, "entry_options", return_value=options):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    ind = payload["flex_bias_shadow"]["promotion"]["indicative_eur"]
    assert len(ind["days"]) == 7
    assert ind["total_saving_eur"] is None


def test_practice_evidence_block_marks_plan_hold_after_restart():
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import practice_evidence_block
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )

    armed = datetime(2026, 1, 10, 8, tzinfo=UTC)

    def trace(slot):
        return QuarterTrace(
            slot_start=slot,
            planned_battery_kwh=0.0,
            measured_battery_kwh=0.0,
            samples=15,
            planned_action="hold",
            command_written=True,
            soc_start_pct=40.4,
            soc_end_pct=40.4,
            reserve_pct=40.0,
            hold_active=True,
            battery_held=True,
        )

    inside, late = armed + timedelta(minutes=15), armed + timedelta(hours=3)

    def build(source):
        coordinator = SimpleNamespace(
            backup_reserve=None,
            ems_shadow=SimpleNamespace(
                non_steerable_source=source,
                plan_execution=SimpleNamespace(traces=[trace(inside), trace(late)]),
            ),
        )
        return practice_evidence_block(coordinator)

    block = build(SimpleNamespace(marker_honoured=True, armed_at=armed))
    holds = [e for e in block["events"] if e["kind"] == "hold_kept_after_restart"]
    assert [e["at"] for e in holds] == [inside.isoformat()]
    assert holds[0]["evidence"]["reason"] == "below_reserve"
    for source in (
        SimpleNamespace(marker_honoured=False, armed_at=armed),
        SimpleNamespace(marker_honoured=True, armed_at=None),
        SimpleNamespace(),
        None,
    ):
        assert not [
            e for e in build(source)["events"] if e["kind"] == "hold_kept_after_restart"
        ]


def _executed_quarter_block(monkeypatch, action, kwh=-1.78, reason=None):
    """Drive one quarter through the real trace path into the diagnostics block."""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import practice_evidence_block
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        PlanExecutionTrace,
    )

    slot = datetime(2026, 12, 27, 18, 0, tzinfo=UTC)
    now = datetime(2026, 12, 27, 18, 30, tzinfo=UTC)
    monkeypatch.setattr(diagnostics.dt_util, "utcnow", lambda: now)
    tracker = PlanExecutionTrace()
    tracker.plan(slot, -2.0, action=action)
    tracker.sample(slot + timedelta(minutes=5), 0.0, 7120.0, soc_pct=60.0)
    closed = tracker.sample(slot + timedelta(minutes=16), 0.0, 7120.0, soc_pct=58.0)
    assert closed is not None and closed.planned_action == action
    tracker.resolve(slot, -7.12, kwh, "meter", reason, 1.0)
    coordinator = SimpleNamespace(
        backup_reserve=None,
        ems_shadow=SimpleNamespace(non_steerable_source=None, plan_execution=tracker),
    )
    return practice_evidence_block(coordinator)


def test_practice_evidence_counts_executed_export_quarter(monkeypatch):
    block = _executed_quarter_block(monkeypatch, "export")
    assert block["counts_today"]["planned_discharge_executed"] == 1
    assert block["counts_today"]["planned_discharge_partial"] == 0
    event = block["events"][0]
    assert event["kind"] == "planned_discharge_executed"
    assert event["evidence"]["planned_action"] == "export"


def test_practice_evidence_books_partial_export_quarter(monkeypatch):
    block = _executed_quarter_block(monkeypatch, "export", kwh=-0.34)
    assert block["counts_today"]["planned_discharge_executed"] == 0
    assert block["counts_today"]["planned_discharge_partial"] == 1
    event = block["events"][0]
    assert event["kind"] == "planned_discharge_partial"
    assert event["evidence"]["ratio"] == 0.17
    assert event["evidence"]["min_ratio"] == 0.5


def test_practice_evidence_still_counts_discharge_and_skips_others(monkeypatch):
    block = _executed_quarter_block(monkeypatch, "discharge")
    assert block["counts_today"]["planned_discharge_executed"] == 1
    assert block["events"][0]["evidence"]["planned_action"] == "discharge"
    for action in ("hold", "charge", "native", "self_consume"):
        block = _executed_quarter_block(monkeypatch, action)
        assert block["counts_today"]["planned_discharge_executed"] == 0
    pending = _executed_quarter_block(monkeypatch, "export", reason="pending")
    assert pending["counts_today"]["planned_discharge_executed"] == 0


def test_practice_evidence_reports_a_discharge_shortfall(monkeypatch):
    # D-0558: the shortfall rides on the released planned_discharge_partial kind.
    block = _executed_quarter_block(monkeypatch, "export", kwh=-0.34)
    assert block["counts_today"]["planned_discharge_executed"] == 0
    assert block["counts_today"]["planned_discharge_partial"] == 1
    event = block["events"][0]
    assert event["kind"] == "planned_discharge_partial"
    assert event["evidence"]["planned_kwh"] == -2.0
    assert event["evidence"]["shortfall_kwh"] == 1.66
    assert event["evidence"]["ratio"] == 0.17
    zero = _executed_quarter_block(monkeypatch, "export", kwh=0.0)
    assert zero["counts_today"]["planned_discharge_partial"] == 1
    evidence = zero["events"][0]["evidence"]
    assert (evidence["ratio"], evidence["shortfall_kwh"]) == (0.0, 2.0)


def test_practice_evidence_discharge_block_reads_export_price_from_history(
    monkeypatch,
):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import practice_evidence_block
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )

    slot = datetime(2026, 12, 27, 18, 0, tzinfo=UTC)
    monkeypatch.setattr(
        diagnostics.dt_util, "utcnow", lambda: datetime(2026, 12, 27, 19, tzinfo=UTC)
    )
    traces = [
        QuarterTrace(
            slot_start=slot + timedelta(minutes=15 * i),
            planned_battery_kwh=-1.0,
            measured_battery_kwh=-0.2,
            samples=15,
            planned_action="export",
            price=5.0,
        )
        for i in range(2)
    ]
    rows = [
        {
            "quarter_start": (slot + timedelta(minutes=15 * i)).isoformat(),
            "export_price_eur_kwh": 0.10,
        }
        for i in range(2)
    ]
    store = SimpleNamespace(recent_quarter_history=lambda limit: rows)
    coordinator = SimpleNamespace(
        backup_reserve=None,
        evidence_store=store,
        ems_shadow=SimpleNamespace(plan_execution=SimpleNamespace(traces=traces)),
    )
    (blk,) = practice_evidence_block(coordinator)["discharge_blocks"]
    assert blk["shortfall_kwh"] == 1.6
    assert blk["shortfall_eur_indicative"] == 0.16
    assert blk["price_basis"] == "export_price_eur_kwh"
    rows[1]["export_price_eur_kwh"] = None
    (blk,) = practice_evidence_block(coordinator)["discharge_blocks"]
    assert blk["shortfall_eur_indicative"] is None
    coordinator.evidence_store = None
    (blk,) = practice_evidence_block(coordinator)["discharge_blocks"]
    assert blk["price_basis"] == "export_price_unknown"


async def test_ev_shadow_block_carries_the_connection_disagreement_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The prolonged-disagreement keys reach the payload (null before a cycle)."""
    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent

    runner = setup_integration.runtime_data.ems_shadow
    from datetime import UTC, datetime

    now = datetime(2026, 12, 26, 3, 0, tzinfo=UTC)
    runner.ev_plan = ems_runner.EvDevicePlan(
        EvIntent(True, 3000.0, 4.3, now), 3.0, 3000.0, None, 1
    )
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "ev_shadow"
    ]
    assert block["connection_disagreement_s"] is None
    assert block["connection_disagreement_flag"] is None
    runner._ev_mismatch_s = 1801.0
    runner._ev_disagreement_flag = True
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "ev_shadow"
    ]
    assert block["connection_disagreement_s"] == 1801.0
    assert block["connection_disagreement_flag"] is True


async def test_flexible_load_lists_the_ev_energy_correction(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-4: the EV block pins its key set and shows the 2.16 correction."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["flexible_load"]
    assert set(block) == {
        "kind",
        "configured",
        "entity",
        "available_now",
        "current_power_w",
        "open_interval_coverage",
        "intervals_without_valid_data",
        "intervals_without_valid_data_by_reason",
        "ev_energy_correction",
        "baseline_rule",
    }
    assert block["ev_energy_correction"] is None
    correction = {
        "entity": "sensor.alphaess_today_s_energy_charge_battery",
        "action": "remapped",
        "replacement": "sensor.easee_sessie_energie",
        "reason": "known_entity",
    }
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "ev_energy_correction": correction},
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["flexible_load"]["ev_energy_correction"] == correction


async def test_boiler_plan_energy_decomposition_is_pinned(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The decomposition is nested under ``boiler_plan``; top-level keys unchanged."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["boiler_plan"]["energy_decomposition"]
    assert set(block) == {"next_24h", "last_settled_day"}
    # No solve and no settled day in this fixture: both are null, not absent.
    assert block["next_24h"] is None
    assert block["last_settled_day"] is None
    assert "energy_decomposition" not in payload
    json.dumps(block)


def test_boiler_energy_decomposition_sub_keys_are_pinned() -> None:
    """A planned report carries every component and the settled-day pair."""
    from types import SimpleNamespace

    parts = {
        "planned_kwh": 2.0,
        "draw_kwh_el": 1.0,
        "losses_kwh_el": 0.5,
        "heat_up_kwh_el": 0.5,
        "legionella_extra_kwh_el": 0.0,
        "legionella_efficiency": 1.0,
        "draw_basis": {"basis": "median"},
    }
    runner = SimpleNamespace(boiler_decomposition_for_day=lambda day: parts)
    coord = SimpleNamespace(
        finance_day_store=SimpleNamespace(
            days=lambda: ["2027-01-04"],
            get_row=lambda iso: {
                "boiler_settlement": {
                    "planned_kwh": 1.9,
                    "measured_kwh": 2.0,
                    "coverage": 1.0,
                }
            },
        )
    )
    out = diagnostics_module._boiler_energy_decomposition(
        coord, runner, {"energy_decomposition": parts}, True
    )
    assert set(out["next_24h"]) == {
        "planned_kwh",
        "draw_kwh_el",
        "losses_kwh_el",
        "heat_up_kwh_el",
        "legionella_extra_kwh_el",
        "legionella_efficiency",
        "draw_basis",
    }
    assert set(out["last_settled_day"]) == {
        "day",
        "planned_kwh",
        "measured_kwh",
        "components",
    }
    assert set(out["last_settled_day"]["components"]) == {
        "planned_kwh",
        "draw_kwh_el",
        "losses_kwh_el",
        "heat_up_kwh_el",
        "legionella_extra_kwh_el",
    }


def test_ev_shadow_joint_block_pins_the_nested_negative_price_keys() -> None:
    """``ev_shadow_joint.negative_price`` has exactly the three counters (#4428)."""
    from custom_components.alpha_ems_manager.ems.insight import shadow_joint as sj
    from custom_components.alpha_ems_manager.ems.insight.shadow_joint_report import (
        shadow_joint_block,
    )

    block = shadow_joint_block(sj.ShadowJointResult(status="ok"))
    assert set(block["negative_price"]) == {
        "negative_bare_quarters",
        "negative_all_in_quarters",
        "exception_quarters_used",
    }
    assert all(v is None for v in block["negative_price"].values())
    json.dumps(block)


async def test_grid_import_guard_block_only_while_a_limit_exists(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-8: the block carries the six keys and is absent without a limit."""
    coordinator = setup_integration.runtime_data
    coordinator._grid_import_guard = None
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert "grid_import_guard" not in payload

    guard = {
        "limit_kw": 15.5,
        "non_battery_import_kw": 12.4,
        "measured_import_kw": 12.4,
        "allowed_charge_kw": 3.1,
        "reduction_kw": 2.9,
        "limited": True,
        "phase_import_kw": [1.0, 1.0, 5.0],
        "binding_phase": 3,
    }
    coordinator._grid_import_guard = guard
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["grid_import_guard"] == guard


def test_ev_shadow_joint_block_pins_the_boiler_ordering_keys() -> None:
    """``ev_shadow_joint`` always carries both ordering keys, null before a run."""
    from custom_components.alpha_ems_manager.ems.insight import shadow_joint as sj
    from custom_components.alpha_ems_manager.ems.insight.shadow_joint_report import (
        shadow_joint_block,
    )

    block = shadow_joint_block(sj.ShadowJointResult(status="ok"))
    assert block["boiler_ordering_extra_eur"] is None
    assert block["boiler_ordering_relaxed"] is None
    filled = shadow_joint_block(
        sj.ShadowJointResult(
            status="ok", boiler_ordering_extra_eur=0.04, boiler_ordering_relaxed=True
        )
    )
    assert filled["boiler_ordering_extra_eur"] == 0.04
    assert filled["boiler_ordering_relaxed"] is True
    json.dumps(filled)


def test_execution_block_publishes_post_stop_peak() -> None:
    """#4678: ``execution.post_stop_peak`` is pinned with the record key set."""
    from types import SimpleNamespace

    entry = {
        "stop_at": "2026-12-28T03:16:05+00:00",
        "reason": "x",
        "scope": "row",
        "applied_kw_before": -1.8,
        "window_s": 30,
        "max_battery_discharge_w": 11000.0,
        "max_grid_export_w": 10000.0,
        "t_max_discharge_s": 3.0,
        "t_max_export_s": 3.0,
        "samples": 30,
        "discharge_wh_over_load": 29.4,
        "export_wh": 27.8,
        "sign_convention": {
            "battery": "negative_is_charge",
            "grid": "positive_is_import",
        },
        "flag": "post_stop_discharge_spike",
    }
    shell = SimpleNamespace(control_report=None, post_stop_peak=[entry])
    block = diagnostics_module._execution_block(shell)
    # A record without ``kind`` is published as a stop record (#4747).
    assert block["post_stop_peak"] == [{"kind": "stop", **entry}]
    assert set(block["post_stop_peak"][0]) == set(entry) | {"kind"}
    assert (
        diagnostics_module._execution_block(SimpleNamespace(control_report=None))[
            "post_stop_peak"
        ]
        == []
    )


def test_execution_block_publishes_stop_hold_gap() -> None:
    """#4693: ``execution.stop_hold_gap`` is pinned with the record key set."""
    from types import SimpleNamespace

    entry = {
        "stop_at": "2026-12-28T05:46:20+00:00",
        "quarter_start": "2026-12-28T05:45:00+00:00",
        "reason": "x",
        "option_on": False,
        "gap_s": 830.0,
        "hold_written": True,
        "discharge_wh_over_load": 95.0,
        "export_wh": 0.0,
        "grid_import_wh": 0.0,
        "price_eur_per_kwh": None,
        "cost_eur": None,
    }
    shell = SimpleNamespace(control_report=None, stop_hold_gap=[entry])
    block = diagnostics_module._execution_block(shell)
    assert block["stop_hold_gap"] == [entry]
    assert set(block["stop_hold_gap"][0]) == set(entry)
    assert (
        diagnostics_module._execution_block(SimpleNamespace(control_report=None))[
            "stop_hold_gap"
        ]
        == []
    )


def test_execution_block_publishes_planner_flaps() -> None:
    """#4668: ``execution.planner_flaps`` is pinned with the entry shape."""
    from types import SimpleNamespace

    entry = {
        "quarter_from": "2026-12-28T03:00:00+00:00",
        "quarter_to": "2026-12-28T03:30:00+00:00",
        "price_from": 0.1311,
        "price_to": 0.12988,
        "advantage_eur_kwh": 0.0012,
        "energy_kwh": 1.2,
        "detected_at": "2026-12-28T01:00:00+00:00",
    }
    shell = SimpleNamespace(control_report=None, planner_flaps=[entry])
    block = diagnostics_module._execution_block(shell)
    assert block["planner_flaps"] == [entry]
    assert set(block["planner_flaps"][0]) == set(entry)
    assert (
        diagnostics_module._execution_block(SimpleNamespace(control_report=None))[
            "planner_flaps"
        ]
        == []
    )


def test_execution_block_publishes_readback_mismatches() -> None:
    """#4859: both read-back keys are pinned, empty by default, with the entry keys."""
    from types import SimpleNamespace

    entry = {
        "at": "2026-12-29T03:02:30+00:00",
        "attempt": 2,
        "fields": ["cutoff"],
        "expected": {"cutoff": 40.0},
        "got": {"cutoff": 45.0},
        "kind": "mismatch",
        "delta": {"cutoff": 5.0},
        "tolerance": {"cutoff": 0.5},
        "retry_landed": False,
    }
    shell = SimpleNamespace(
        control_report=None,
        readback_mismatches=[entry],
        readback_mismatch_counts={"cutoff": 3},
        readback_mismatch_max_abs_delta={"cutoff": 5.0},
        readback_alternation_accepted_count=2,
        readback_alternation_accepted=[{"at": "x", "attempt": 1}],
    )
    block = diagnostics_module._execution_block(shell)
    assert block["readback_mismatches"] == [entry]
    assert set(block["readback_mismatches"][0]) == set(entry)
    assert block["readback_mismatch_counts"] == {"cutoff": 3}
    assert block["readback_mismatch_max_abs_delta"] == {"cutoff": 5.0}
    assert block["readback_alternation_accepted_count"] == 2
    assert block["readback_alternation_accepted"] == [{"at": "x", "attempt": 1}]
    empty = diagnostics_module._execution_block(SimpleNamespace(control_report=None))
    assert empty["readback_mismatches"] == []
    assert empty["readback_mismatch_counts"] == {}
    assert empty["readback_mismatch_max_abs_delta"] == {}
    assert empty["readback_alternation_accepted_count"] == 0
    assert empty["readback_alternation_accepted"] == []


def test_planned_cost_diagnosis_entry_keys_and_missing_input() -> None:
    rows = [
        {"date": "2026-06-01", "planned_net_cost_eur": 1.0, "reasons": {}},
        {
            "date": "2026-06-02",
            "planned_net_cost_eur": None,
            "reasons": {
                "planned_net_cost_eur": "no_input",
                "planned_net_cost_eur_previous": "no_issued_plan",
            },
        },
    ]
    per_day, counts = diagnostics._planned_cost_diagnosis(SimpleNamespace(), rows)
    base = {
        "day",
        "planned_net_cost_eur",
        "planned_cost_reason",
        "issued_plan",
        "issued_filled_quarters",
        "issued_coverage",
        "missing_input",
        "issued_failure_reason",
    }
    assert set(per_day[0]) == base
    assert per_day[0]["missing_input"] is None
    assert set(per_day[1]) == base | {"previous_reason"}
    assert per_day[1]["previous_reason"] == "no_issued_plan"
    assert per_day[1]["missing_input"] == "unknown"
    assert per_day[1]["issued_failure_reason"] is None
    assert counts == {"has_value": 1, "no_input": 1}


def _store_with(regret: dict | None) -> SimpleNamespace:
    day = {} if regret is None else {"regret": regret}
    return SimpleNamespace(get_day=lambda _d: day)


def _diagnose_one(store: Any) -> dict[str, Any]:
    rows = [
        {
            "date": "2026-06-02",
            "planned_net_cost_eur": None,
            "reasons": {"planned_net_cost_eur": "no_input"},
        }
    ]
    coord = SimpleNamespace(evidence_store=store)
    return diagnostics._planned_cost_diagnosis(coord, rows)[0][0]


def test_planned_cost_missing_input_row_not_completed() -> None:
    entry = _diagnose_one(_store_with({"steps": {"issued": {"value": 1.5}}}))
    assert entry["missing_input"] == "row_not_completed"
    assert entry["issued_failure_reason"] is None


def test_planned_cost_missing_input_issued_step_failed_exposes_reason() -> None:
    entry = _diagnose_one(
        _store_with(
            {
                "steps": {"issued": {"value": None}},
                "failure_reasons": {"issued": "no_issued_plan"},
            }
        )
    )
    assert entry["missing_input"] == "issued_step_failed"
    assert entry["issued_failure_reason"] == "no_issued_plan"


def test_planned_cost_missing_input_unknown_only_on_raise_or_no_rule() -> None:
    def boom(_d: str) -> dict:
        raise RuntimeError("store down")

    raised = _diagnose_one(SimpleNamespace(get_day=boom))
    assert raised["missing_input"] == "unknown"
    assert raised["issued_failure_reason"] is None
    no_rule = _diagnose_one(
        _store_with({"steps": {}, "split": "computed", "failure_reasons": {}})
    )
    assert no_rule["missing_input"] == "unknown"


async def test_evening_hold_probe_reaches_the_diagnostics_payload(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A populated probe record is exported (numbers only), None before a run."""
    runner = setup_integration.runtime_data.ems_shadow
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["write_feasibility"]["evening_hold_probe"] is None
    entry = {
        "plan_cost_eur": 1.5,
        "cost_difference_eur": -0.25,
        "evening_hold_kwh": 0.0,
        "end_soc_kwh": 4.0,
    }
    runner.evening_hold_probe = {
        "solves": 4,
        "envelope_already_off": True,
        "terminal_slope_available": True,
        "baseline": {
            "plan_cost_eur": 1.75,
            "evening_hold_kwh": 2.9,
            "end_soc_kwh": 4.0,
        },
        "variants": {"envelope_off": entry, "combined": None},
        "entity_id": "sensor.dropped",
    }
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["write_feasibility"]["evening_hold_probe"]
    assert block["solves"] == 4
    assert block["envelope_already_off"] is True
    assert block["baseline"]["evening_hold_kwh"] == 2.9
    assert block["variants"]["envelope_off"] == entry
    assert block["variants"]["combined"] is None
    assert "entity_id" not in block


def test_decision_row_key_set_pins_the_charged_total() -> None:
    from custom_components.alpha_ems_manager.ems.insight import decision_row as dr

    assert dr.SCHEMA == 7
    assert dr.FIELDS[-6:] == (
        "battery_charged_total_kwh",
        "gap_counts",
        "error_register",
        "load_error_drivers",
        "pv_error_day_parts",
        "pv_error_eur",
    )
    assert len(dr.FIELDS) == len(set(dr.FIELDS)) == 43


def test_start_refused_gap_record_key_set_and_ring_size_are_pinned() -> None:
    """#4806: the new ``start_refused`` kind adds records, never keys or rings."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.const import MAX_CONTROL_EVENTS_REPORTED

    coordinator = _counters_coordinator(_FakeStore())
    coordinator._export_refusals = {}
    coordinator._note_start_refusal(
        datetime(2026, 12, 28, 18, 0, tzinfo=UTC), "deadman_not_short"
    )
    (record,) = coordinator.dispatch_gap_report
    assert set(record) == {"kind", "at", "reason", "explanation", "quarter_start"}
    assert record["kind"] == "start_refused"
    for minute in range(MAX_CONTROL_EVENTS_REPORTED + 5):
        coordinator._note_start_refusal(
            datetime(2026, 12, 29, minute // 4, 15 * (minute % 4), tzinfo=UTC),
            "zero_setpoint",
        )
    assert len(coordinator.dispatch_gap_report) == MAX_CONTROL_EVENTS_REPORTED


def test_execution_block_publishes_margin_fields_and_bins() -> None:
    """#4884: margin fields and ``margin_bins`` pass through unchanged."""
    bins = {
        "lt1": {"seconds": 12.0, "peaks": 1},
        "1to5": {"seconds": 0.0, "peaks": 0},
        "ge5": {"seconds": 3.0, "peaks": 0},
    }
    entry = {"kind": "mid", "margin_pct": 0.4, "reserve_pct": 99.0}
    day = {"day": "2026-12-29", "count": 1, "min_margin_pct": 0.4, "margin_bins": bins}
    shell = SimpleNamespace(
        control_report=None, post_stop_peak=[entry], mid_peak_day=day
    )
    block = diagnostics_module._execution_block(shell)
    assert block["post_stop_peak"][0]["margin_pct"] == 0.4
    assert block["post_stop_peak"][0]["reserve_pct"] == 99.0
    assert block["mid_peak_day"]["margin_bins"] == bins
    assert block["mid_peak_day"]["min_margin_pct"] == 0.4


def test_export_row_trace_block_has_exactly_the_documented_fields() -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _export_row_trace
    from custom_components.alpha_ems_manager.ems_runner import export_row_trace

    now = datetime(2030, 1, 10, 4, 20, tzinfo=UTC)
    record = export_row_trace([], now, commanded_battery_kw=-2.0)
    coordinator = SimpleNamespace(
        ems_shadow=SimpleNamespace(
            non_steerable_source=SimpleNamespace(export_row_trace=record)
        )
    )
    got = _export_row_trace(coordinator)
    assert set(got) == {
        "row_class",
        "not_executable",
        "hold_reason",
        "quarter_decision",
        "commanded_battery_kw",
        "quarter_start",
    }
    assert "present" not in got
    assert got["row_class"] == "absent"
    assert _export_row_trace(SimpleNamespace()) is None


async def test_diagnostics_show_remembered_and_held_floor_side_by_side(
    hass,
    setup_integration,
) -> None:
    """AC-11 through the real diagnostics entry point."""
    from custom_components.alpha_ems_manager.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    coord = setup_integration.runtime_data
    coord._financial_hold_between_charges_view = {
        "at": "2026-12-30T00:16:00+00:00",
        "option": True,
        "slot_protection": False,
        "remembered_floor": 45,
        "held_floor": 59,
        "written_floor": 59,
        "held_applies": True,
    }
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["execution"]["hold_between_charges"]
    assert block["option"] is True
    assert block["slot_protection"] is True  # #5363: the option defaults on
    assert set(block) == {
        "option",
        "slot_protection",
        "keep_adjacent_hold",
        "current",
    }
    assert block["keep_adjacent_hold"] is False
    assert block["current"]["slot_protection"] is False
    assert block["current"]["remembered_floor"] == 45
    assert block["current"]["held_floor"] == 59


@pytest.mark.parametrize(
    ("charge_kw", "expected"),
    [
        (2.27, "charge_tail_running"),
        (0.05, "hold_by_reserve"),
        (None, "hold_by_reserve"),
    ],
)
async def test_diagnostics_quarter_decision_shows_charge_tail(
    hass: HomeAssistant, setup_integration: MockConfigEntry, charge_kw, expected
) -> None:
    """A charge tail beats the reserve label at the diagnostics site."""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.const import HOLD_NOT_EXECUTABLE
    from custom_components.alpha_ems_manager.ems.execution.decision import (
        QuarterDecision,
    )

    coordinator = setup_integration.runtime_data
    held = QuarterDecision(
        datetime(2027, 1, 6, 12, 0, tzinfo=UTC),
        "hold",
        0.0,
        "plan_hold",
        None,
        0.0,
        None,
        hold_reason=HOLD_NOT_EXECUTABLE,
    )
    coordinator.current_quarter_decision = lambda: held
    coordinator.read_soc_percent = lambda: 50.0
    coordinator.read_battery_charge_kw = lambda: charge_kw
    real = coordinator.backup_reserve
    coordinator.backup_reserve = SimpleNamespace(fresh_readback_pct=lambda: 50.0)
    try:
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    finally:
        coordinator.backup_reserve = real
    view = payload["quarter_decision"]
    assert view["effective_hold"] == expected
    assert view["action"] == "hold"


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_grid_charge_below_headroom_reason_is_documented(lang: str) -> None:
    """P-2531: the row reason key, option name and thresholds are in the docs."""
    from pathlib import Path

    from custom_components.alpha_ems_manager.const import GRID_CHARGE_BELOW_HEADROOM

    root = Path(__file__).parent.parent / "docs" / lang
    text = (root / "diagnostics.md").read_text(encoding="utf-8")
    assert f"`{GRID_CHARGE_BELOW_HEADROOM}`" in text
    assert "plan_rows_suppress_charge_near_full" in text
    assert "plan_rows_suppress_charge_near_full" in (
        root / "configuration.md"
    ).read_text(encoding="utf-8")


def test_savings_definitions_self_consumption_describes_the_displayed_value() -> None:
    """#5199: days and window come from the shared ledger saving, not finance rows."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _finance_days_block,
        _savings_definitions_block,
    )

    ledger = SimpleNamespace(sealed_days=lambda: _LEDGER_DAYS, no_soc_source=False)
    rows = [
        {
            "date": d,
            "plain_self_consumption_cost_eur": -1.0,
            "actual_net_cost_eur": -3.0,
        }
        for d in ("2026-12-10", "2026-12-11")
    ]
    coord = SimpleNamespace(
        finance_day_store=_FakeFinanceStore(rows),
        ems_shadow=SimpleNamespace(net_return=ledger, last_plan_view=None),
        lp_plan_view=lambda: None,
    )
    block = _savings_definitions_block(coord, _finance_days_block(coord))
    entry = block["figures"]["sensor_savings_vs_self_consumption"]
    assert entry["days"] == 3
    assert entry["window"] == "2026-11-30/2026-12-02"
    # (1.0 - 0.0) + (5.0 - 1.0) + (2.0 - 1.5) over the three ledger days.
    assert entry["value"] == pytest.approx(5.5)


def test_diagnostics_finance_days_return_levels_use_sealed_ledger_days() -> None:
    """The call site passes the sealed ledger days to ``return_levels``."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    ledger = [
        SimpleNamespace(
            date=r["date"],
            total_eur=2.0,
            realized_eur=2.0,
            self_consumption_total_eur=1.5,
            baseline_meter_basis=None,
        )
        for r in _FINANCE_ROWS
    ]
    coord = SimpleNamespace(
        finance_day_store=_FakeFinanceStore(_FINANCE_ROWS),
        ems_shadow=SimpleNamespace(
            net_return=SimpleNamespace(sealed_days=lambda: ledger)
        ),
    )
    day = _finance_days_block(coord)["return_levels"]["day"]
    assert day["saving_vs_plain_self_consumption_eur"] == 0.5
    assert day["saving_days_used"] == ["2027-01-05"]


def test_practice_evidence_block_passes_the_battery_spec_on(monkeypatch):
    """The diagnostics caller hands the baseline battery spec to the builder."""
    from types import SimpleNamespace
    from unittest.mock import patch

    from custom_components.alpha_ems_manager import diagnostics
    from custom_components.alpha_ems_manager.diagnostics import practice_evidence_block

    sentinel = object()
    coordinator = SimpleNamespace(
        backup_reserve=None,
        ems_shadow=SimpleNamespace(non_steerable_source=None, plan_execution=None),
    )
    with (
        patch.object(diagnostics, "baseline_battery_spec", return_value=sentinel),
        patch.object(diagnostics, "build_practice_evidence", return_value={}) as build,
    ):
        practice_evidence_block(coordinator)
    assert build.call_args.kwargs["battery_spec"] is sentinel


async def test_quarter_history_rows_carry_the_lp_row_fields_in_the_payload(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """#5194: ``lp_row_action`` / ``lp_row_kwh`` reach the diagnostics payload."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        history_entry,
    )
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )

    coordinator = setup_integration.runtime_data
    day = dt_util.now().date().isoformat()
    trace = QuarterTrace(
        slot_start=datetime(2030, 1, 1, 15, 45, tzinfo=UTC),
        planned_battery_kwh=-0.99,
        measured_battery_kwh=-0.99,
        samples=15,
        planned_action="export",
        lp_row_action="self_consume",
        lp_row_kwh=-0.4,
    )
    assert coordinator.evidence_store.merge_section(
        day, "quarter_history", {"quarters": {"15:45": history_entry(trace)}}
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)

    def _find(node: Any) -> dict[str, Any] | None:
        if isinstance(node, dict):
            quarters = node.get("quarters")
            if isinstance(quarters, list) and any(
                isinstance(q, dict) and q.get("lp_row_action") for q in quarters
            ):
                return node
            for value in node.values():
                found = _find(value)
                if found is not None:
                    return found
        return None

    block = _find(payload)
    assert block is not None
    (row,) = [q for q in block["quarters"] if q.get("lp_row_action")]
    assert row["planned_action"] == "export"
    assert row["lp_row_action"] == "self_consume"
    assert row["lp_row_kwh"] == -0.4


async def test_weather_addback_shadow_by_role_and_deferrable_line(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-2/AC-3: new per-role key beside the unchanged combined key."""
    coordinator = setup_integration.runtime_data
    coordinator._ems_weather_addback_shadow = {"2026-12-29": 4.8}
    coordinator._ems_weather_addback_shadow_by_role = {
        "airco": {"2026-12-29": 3.0},
        "deferrable": {"2026-12-29": 1.8},
    }

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["forecast_history"]["provenance"]["load_components"]

    assert block["weather_addback_shadow_kwh_per_day"] == {"2026-12-29": 4.8}
    by_role = block["weather_addback_shadow_by_role_kwh_per_day"]
    assert by_role == {"airco": {"2026-12-29": 3.0}, "deferrable": {"2026-12-29": 1.8}}
    assert sum(r["2026-12-29"] for r in by_role.values()) == pytest.approx(4.8)
    line = block["deferrable_expectation"]
    assert set(line) == {"today_kwh", "tomorrow_kwh", "sample_days"}


async def test_deferrable_expectation_line_carries_values_from_history(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    """AC-3: numeric values from real deferrable history on a fixed clock."""
    from datetime import datetime

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager import diagnostics as diag
    from custom_components.alpha_ems_manager.storage import DayRecord

    tz = dt_util.get_default_time_zone()
    now = datetime(2026, 12, 30, 12, 0, tzinfo=tz)
    days = [
        DayRecord(
            day=now.date() - timedelta(days=n),
            tz_key="Europe/Amsterdam",
            interval_count=96,
            measured=[0.2] * 96,
            ev=[None] * 96,
            ev_expected=[False] * 96,
            role_kwh={"deferrable": [0.1] * 96},
        )
        for n in (1, 2, 3)
    ]
    monkeypatch.setattr(diag.dt_util, "now", lambda *a, **k: now)
    monkeypatch.setattr(
        diag.storage_reader, "learned_days", lambda coordinator, before=None: days
    )

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    line = payload["forecast_history"]["provenance"]["load_components"][
        "deferrable_expectation"
    ]

    # 47 quarters left today (12:15 to midnight), 96 tomorrow, 0.1 kWh each.
    assert line == {"today_kwh": 4.7, "tomorrow_kwh": 9.6, "sample_days": 3}


def test_diagnostics_finance_days_recurring_faults_unmapped_gaps() -> None:
    """Decision-day gap_counts reach recurring_faults through the real block."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    class _Decisions:
        def rows(self):
            return [
                {"date": "2026-12-09", "gap_counts": {"campaign_end": {"r": 3}}},
                {"date": "2026-12-10", "gap_counts": {"early_stop": {"r": 1}}},
            ]

    block = _finance_days_block(
        SimpleNamespace(
            finance_day_store=_FakeFinanceStore(
                [_finance_row("2026-12-09", "v1", 1.0)]
            ),
            decision_day_store=_Decisions(),
        )
    )
    assert block["recurring_faults"]["unmapped_gaps"] == 3
    assert block["recurring_faults"]["fix_register"] == []


async def test_diagnostics_publish_the_load_error_split_by_driver(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """#5127: the real report carries ``quality.error_by_driver`` with values."""
    coordinator = setup_integration.runtime_data

    def row(day: str, err: float, airco: float) -> dict:
        return {
            "date": day,
            "load_error_drivers": {
                "error_kwh": err,
                "actual_kwh": 10.0,
                "airco_kwh": airco,
                "weekday": 1,
                "holiday": False,
                "absent": False,
                "outdoor_mean_c": 20.0,
            },
        }

    rows = [row("2026-03-01", 4.0, 2.0), row("2026-03-02", -1.0, 0.0)]
    coordinator.decision_day_store = SimpleNamespace(rows=lambda: rows)
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["forecast_history"]["quality"]["error_by_driver"]
    assert set(block) == {"7_days", "14_days"}
    airco = block["7_days"]["by_driver"]["airco_active"]
    assert airco["true"] == {"days": 1, "bias_pct": 40.0, "wape_pct": 40.0}
    assert airco["false"]["bias_pct"] == -10.0
    assert block["14_days"]["days"] == 2
    assert "causal" in block["7_days"]["label"]


async def test_flex_bias_shadow_outlier_rule_per_day_with_and_without(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Diagnostics shows outlier, would_adopt and both errors per day (#5128)."""
    from unittest.mock import patch

    coordinator = setup_integration.runtime_data
    coordinator.flex_bias_shadow_rows = [
        {
            "day": f"2027-01-{d:02d}",
            "lp_base_kwh": 10.0,
            "actual_base_kwh": 9.0,
            "outlier": False,
            "change_point": False,
            "would_adopt": True,
            "err_24h_without_rule_kwh": 0.1,
            "err_24h_with_rule_kwh": 0.1,
            "err_7d_without_rule_kwh": 0.2,
            "err_7d_with_rule_kwh": 0.2,
        }
        for d in range(1, 8)
    ] + [
        {
            "day": "2027-01-08",
            "outlier": True,
            "change_point": False,
            "would_adopt": False,
            "err_24h_without_rule_kwh": 3.0,
            "err_24h_with_rule_kwh": 1.0,
            "err_7d_without_rule_kwh": 2.0,
            "err_7d_with_rule_kwh": 0.5,
        }
    ]
    with patch.object(
        diagnostics_module,
        "entry_options",
        return_value={const.CONF_DEVICE_ROLES: {"sensor.synthetic_boiler": "boiler"}},
    ):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    rule = payload["flex_bias_shadow"]["outlier_rule"]
    assert rule["outlier_days"] == 1
    assert rule["evaluated_days"] == 7
    assert rule["mean_err_7d_without_rule_kwh"] == 0.2
    flagged = rule["days"][-1]
    assert flagged["outlier"] is True and flagged["would_adopt"] is False
    assert flagged["err_7d_without_rule_kwh"] == 2.0
    assert flagged["err_7d_with_rule_kwh"] == 0.5


def _issued_state(days: dict[str, Any] | None, day: str, *, store: bool = True):
    from custom_components.alpha_ems_manager.diagnostics import _issued_plan_state

    class _Store:
        def get_day(self, key: str) -> Any:
            return days.get(key)

    coordinator = SimpleNamespace(evidence_store=_Store() if store else None)
    return _issued_plan_state(coordinator, day)


def _plan_quarters(count: int) -> dict[str, Any]:
    quarters = {
        f"q{i:03d}": {"planned_battery_kwh": {"value": 0.0}} for i in range(count)
    }
    return {"plans": {"quarters": quarters}}


def test_issued_plan_state_reports_expected_and_missing_quarters() -> None:
    state = _issued_state({"2026-06-01": _plan_quarters(90)}, "2026-06-01")
    assert state["state"] == "present"
    assert (state["quarters"], state["quarters_expected"]) == (90, 96)
    assert state["quarters_missing"] == 6


def test_issued_plan_state_expected_follows_the_clock_change_days() -> None:
    spring = _issued_state({"2026-03-29": _plan_quarters(92)}, "2026-03-29")
    assert (spring["quarters_expected"], spring["quarters_missing"]) == (92, 0)
    autumn = _issued_state({"2026-10-25": _plan_quarters(96)}, "2026-10-25")
    assert (autumn["quarters_expected"], autumn["quarters_missing"]) == (100, 4)


def test_issued_plan_state_empty_plans_miss_every_quarter() -> None:
    state = _issued_state({"2026-06-01": {"plans": {"quarters": {}}}}, "2026-06-01")
    assert state["state"] == "no_quarters"
    assert (state["quarters_expected"], state["quarters_missing"]) == (96, 96)


def test_issued_plan_state_error_states_give_none_not_zero() -> None:
    for state in (
        _issued_state({}, "2026-06-01", store=False),
        _issued_state({}, "2026-06-01"),
        _issued_state({"2026-06-01": {}}, "2026-06-01"),
    ):
        assert state["quarters"] is None
        assert state["quarters_expected"] is None
        assert state["quarters_missing"] is None
    assert [
        _issued_state({}, "2026-06-01", store=False)["state"],
        _issued_state({}, "2026-06-01")["state"],
        _issued_state({"2026-06-01": {}}, "2026-06-01")["state"],
    ] == ["evidence_store_unavailable", "no_evidence_day", "no_plans_section"]


async def test_diagnostics_savings_reconciliation_status_reason(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """status_reason explains an unavailable status and is None for ok."""
    coordinator = setup_integration.runtime_data

    async def block():
        return (await async_get_config_entry_diagnostics(hass, setup_integration))[
            "savings_reconciliation"
        ]

    coordinator._savings_reconciliation = None
    coordinator._savings_reconciliation_skip = None
    b = await block()
    assert b["status"] == "unavailable"
    assert b["status_reason"] == "runtime_check_not_run"
    coordinator._savings_reconciliation_skip = "no_finance_day_rows"
    assert (await block())["status_reason"] == "no_finance_day_rows"
    coordinator._savings_reconciliation_skip = "check_failed:ValueError"
    assert (await block())["status_reason"] == "check_failed:ValueError"
    coordinator._savings_reconciliation_skip = None
    coordinator._savings_reconciliation = {"status": "ok", "reason": "within"}
    b = await block()
    assert b["status"] == "ok" and b["status_reason"] is None
    coordinator._savings_reconciliation = {"status": "unavailable", "reason": "no day"}
    assert (await block())["status_reason"] == "no day"
    coordinator._savings_reconciliation = None
    b = await block()
    assert b["excluded_dates"] == [] and b["excluded_count"] == 0
    coordinator._savings_reconciliation = {
        "status": "ok",
        "excluded_dates": ["2026-12-20", "2026-12-21"],
        "excluded_count": 2,
    }
    b = await block()
    assert b["excluded_dates"] == ["2026-12-20", "2026-12-21"]
    assert b["excluded_count"] == 2
    coordinator._savings_reconciliation = None


async def test_insight_price_fill_estimated_cap_shadow_is_scalar_and_serialisable(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The shadow block passes through price_fill and stays JSON-serialisable."""
    import json

    coordinator = setup_integration.runtime_data
    shadow = {
        "estimated_quarters": 96,
        "estimated_mean_eur_kwh": 0.3285,
        "capped_mean_eur_kwh": 0.2732,
        "reference_mean_eur_kwh": 0.2732,
        "quarters_lowered": 96,
    }
    coordinator.ems_shadow.price_fill = {
        "filled_quarters": 96,
        "estimated_cap_shadow": shadow,
    }
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["insight"]["price_fill"]["estimated_cap_shadow"] == shadow
    assert len(json.dumps(payload["insight"]["price_fill"])) < 1000
    json.dumps(payload)
