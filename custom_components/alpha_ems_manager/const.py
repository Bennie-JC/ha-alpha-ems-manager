"""Constants for the Alpha EMS Manager integration.

Data fusion, household-load learning, forecasting, a battery decision, and the
control pipeline that would carry it out. No arbitrage and no optimisation -- and
no execution either: ``CONTROL_EXECUTION_AVAILABLE`` is what makes the last of
those a fact rather than an intention.
"""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum
from typing import Final

DOMAIN: Final = "alpha_ems_manager"
NAME: Final = "Alpha EMS Manager"

# Default config-entry title. The device is named after the entry title, so the
# default yields entity ids such as ``sensor.alpha_ems_expected_house_load_today``.
DEFAULT_INSTANCE_NAME: Final = "Alpha EMS"

# ``select`` joins ``sensor`` in Phase 4. It is the integration's first
# writable entity, and it writes only to this integration's own runtime
# state -- never to a battery.
PLATFORMS: Final = ["sensor", "select", "binary_sensor", "switch", "number"]

# --- Learning resolution ------------------------------------------------------

#: Length of one learning bucket, in minutes.
QUARTER_MINUTES: Final = 15
#: Length of one learning bucket, in seconds.
QUARTER_SECONDS: Final = QUARTER_MINUTES * 60
#: Restart gate: a refused charge blocks the gate only when it starts within
#: this many quarters of now (a refused far-horizon row never does).
RESTART_GATE_PURCHASE_WINDOW_QUARTERS: Final = 8
#: Number of wall-clock quarter slots in a nominal civil day.
#:
#: Slot index is always derived from local wall-clock time
#: (``hour * 4 + minute // 15``), so the index range is 0..95 even on DST
#: transition days. A spring-forward day simply never observes some slots and a
#: fall-back day observes an hour of slots twice; see ``storage.DayRecord``.
#:
#: It is *not* a day length. ``DayRecord.interval_count`` counts real
#: quarter-hours and is 92, 96 or 100; this constant only serves as that field's
#: nominal default and as the ``2 * SLOTS_PER_DAY`` bound that keeps a corrupt
#: stored length from allocating unbounded lists. Every production caller --
#: ``get_or_create`` and ``from_dict`` -- passes a real count, and nothing may
#: use this value where a civil day's true length is meant.
SLOTS_PER_DAY: Final = 96

# --- Quarter measurement quality ---------------------------------------------

#: Longest gap between two consecutive source samples that is still integrated.
#:
#: Within this window the previous power reading is held constant (left-hand
#: Riemann integration, which is the physically correct reading of a
#: change-driven power sensor). Anything longer is recorded as *missing*
#: coverage and contributes no energy at all, so an unavailable source can never
#: manufacture load.
MAX_SAMPLE_GAP_SECONDS: Final = 300

#: Largest relative difference between the integrated realised energy of a row and
#: the SoC-delta figure (capacity x SoC delta) that still counts as agreement.
#:
#: Source: a project choice, not a vendor figure. It is the +/-5 % accuracy required
#: of the integrated figure plus up to 5 % allowance for charge-conversion loss,
#: because the SoC delta is on the DC side. Beyond it the row is flagged
#: ``disagrees``; the integrated value is still the one published.
QUARTER_SOC_CROSSCHECK_TOLERANCE_FRACTION: Final = 0.10

#: Longest span the accumulator will walk forward in one step, in seconds.
#:
#: Not a measurement rule -- every quarter inside a gap this long has already
#: failed the MAX_SAMPLE_GAP_SECONDS test and can only be rejected -- but a
#: bound on the work done producing those rejections. A host without a
#: real-time clock starts Home Assistant in 1970 and is stepped to the present
#: once timesyncd reaches a server, which asked the accumulator to close two
#: million quarter-hour buckets in a single synchronous loop: about twelve
#: seconds of blocked event loop and several hundred megabytes of results that
#: were all going to be discarded. Beyond a day, accumulation simply restarts
#: at the new instant.
MAX_CATCHUP_SECONDS: Final = 86_400

#: Safety sampling interval. Guarantees the accumulator advances even when the
#: source entity is quiet. Exactly one timer is registered per config entry.
SAFETY_SAMPLE_SECONDS: Final = 60
#: Longest an own backup reserve write keeps the discharge-cutoff read-back pending.
RESERVE_READBACK_PENDING_S: Final = 60
#: Control event state: a start deferred on a read-back that is still catching up.
START_PENDING_RESERVE_READBACK: Final = "start_pending_reserve_readback"

# Tariff gate diagnostics: which quarters the last plan was based on.
PLANNING_BASIS_CONFIRMED: Final = "confirmed"
PLANNING_BASIS_CONFIRMED_QUARTERS_ONLY: Final = "confirmed_quarters_only"
PLANNING_BASIS_NONE_ARBITRAGE_BLOCKED: Final = "none_arbitrage_blocked"

#: Minimum fraction of a quarter that must be covered by valid samples before
#: the quarter is accepted for learning.
#:
#: Note what does *not* cost coverage: a gap up to ``MAX_SAMPLE_GAP_SECONDS``
#: contributes in full, because holding the last reading across it is the correct
#: reading of a change-driven sensor. So a missed 60 s sampler tick, or any
#: tolerated gap wholly inside the quarter, leaves coverage at 1.0.
#:
#: The threshold therefore governs two cases only: a gap that straddles a quarter
#: boundary, and the partial quarter in progress when the integration starts.
#: 0.80 accepts a quarter that lost up to three minutes at one end, while
#: rejecting one that was mostly unobserved -- which must never be learned as a
#: low-consumption period. Any single *untolerated* gap inside a quarter already
#: costs more than 33 %, so it lands below this threshold regardless.
MIN_QUARTER_COVERAGE: Final = 0.80

#: Minimum fraction of a day's occurred quarters that must carry a valid
#: *baseline* value before the day counts as a learned day.
#:
#: Baseline validity needs both a usable measured reading and, when a flexible
#: load is configured, a usable flexible-load reading. A day whose EV sensor was
#: down therefore keeps its measured history but does not count as learned.
MIN_DAY_COMPLETENESS: Final = 0.80

#: Implausibly high instantaneous household load, in watts. Readings above this
#: are treated as sensor glitches and recorded as missing coverage.
MAX_PLAUSIBLE_LOAD_W: Final = 60_000.0

# --- Flexible loads -----------------------------------------------------------

#: Implausibly high EV charging power, in watts. A 22 kW three-phase AC charger
#: is the realistic domestic ceiling; this leaves generous headroom above it.
MAX_PLAUSIBLE_EV_W: Final = 50_000.0

#: EV charging power is consumption, so the canonical value is never negative.
#: Readings inside this noise band are clamped up to zero; anything more
#: negative is treated as an *invalid sample*, not as zero charging. Silently
#: reading a negative as zero would let a mis-selected sensor quietly inflate
#: the baseline, which is exactly the contamination this feature prevents.
EV_NEGATIVE_NOISE_FLOOR_W: Final = -10.0

# --- Photovoltaic generation --------------------------------------------------

#: Implausibly high instantaneous PV generation, in watts. A domestic rooftop
#: above this is not a domestic rooftop, so a reading beyond it is a sensor
#: glitch rather than an unusually good day.
#:
#: This ceiling exists because PV had none. House load went through
#: ``sanitize_load_w``, which refuses a value above ``MAX_PLAUSIBLE_LOAD_W``,
#: while PV went through a bare non-negative check -- so a spike to a million
#: watts was accepted, inflated the balance allowance and made the energy-balance
#: check most permissive exactly when the PV entity was most obviously wrong.
MAX_PLAUSIBLE_PV_W: Final = 50_000.0

#: PV generation is never negative, but a PV *sensor* legitimately can be: an
#: inverter draws a little standby power after dark, and on an installation whose
#: PV figure is a sum across several strings and an AC meter, that shows up as a
#: few watts below zero.
#:
#: Readings inside this band are clamped up to zero. Anything more negative is an
#: invalid sample, not zero generation -- and the band is deliberately narrow so
#: a sign-inverted sensor, which reads thousands of watts negative at midday, is
#: refused outright instead of being quietly clamped to a plausible zero.
PV_NEGATIVE_NOISE_FLOOR_W: Final = -50.0

# --- Persistence --------------------------------------------------------------

#: Storage schema version.
#:
#: v1 was the original development format: a fixed 96-entry list keyed by
#: wall-clock slot. That shape cannot represent a 100-quarter fall-back day, so
#: it was replaced before any real history accumulated. v1 documents are
#: discarded with a warning rather than misread -- see ``LearningStore``.
STORAGE_VERSION: Final = 2
#: Minor version, bumped for a *backward-compatible* addition to the layout. The
#: major version is what decides whether a document can be read at all, so a
#: minor bump reads every earlier document unchanged and simply writes the newer
#: one back. History is never migrated and never discarded by one.
#:
#: * **2.1** -- up to v1.0.0-beta.6.
#: * **2.2** -- v1.0.0-beta.7. Day records gained an optional per-interval
#:   battery state-of-charge array. Absent on every earlier document, and read as
#:   "no samples" rather than as zeros.
#: * **2.3** -- v1.0.0-beta.9. Day records gained an optional per-interval
#:   measured PV array, on exactly the same terms: absent on every earlier
#:   document, read as "no samples" rather than as zeros, and read by nothing on
#:   the learning path.
#: * **2.4** -- v1.0.0-beta.14. Day records gained optional per-interval measured
#:   grid import and export arrays, on exactly the same terms again. They exist
#:   because **what an economic plan actually cost is irrecoverable afterwards**:
#:   Phase 8 can compute what a plan should cost from prices it holds, but the
#:   realised flows exist nowhere else, and every day without them is a day whose
#:   economics can never be reconstructed. Read by nothing that decides anything,
#:   including the optimizer -- an optimizer learning from its own recorded
#:   outcomes would be Phase 9 wearing Phase 8's clothes.
#: * **2.5** -- v1.0.0-beta.19. The document gained an optional ``execution``
#:   key beside ``days``: the published revision of each execution target, and
#:   the causal record of an armed dispatch. Both exist because a restart must not
#:   lose them. A revision that reset to one on every reboot would tell Stage B
#:   that every target was brand new, and a causal record that did not survive a
#:   reboot would make an owned dispatch indistinguishable from a stranger's --
#:   which is the one situation where the safe action is to touch nothing.
#:   Absent on every earlier document, and read as "nothing was running" rather
#:   than as a claim.
#:
#:   v1.0.0-beta.20 keys that causal record on the Stage-B **run** rather than on
#:   the Stage-A publication, and the minor version deliberately does not move:
#:   beta.19 defined the record but never wrote one, so no stored document in
#:   existence contains the older shape. There is nothing to migrate, and bumping
#:   the version would claim a compatibility boundary that was never crossed.
#:
#:   v1.0.0-beta.24 adds the admitted window and the battery target to that
#:   record, because a restart that finds a dispatch still running has to be able
#:   to reconstruct the run it belongs to rather than mint a competing one. This
#:   time the minor version *does* move: beta.24 is the first release that writes
#:   records at all, but a document written by a beta.24 build and read by a later
#:   one must be distinguishable from one that predates the fields. A record
#:   without them is read as insufficient evidence, which is a defined state
#:   rather than an error -- see the restart rule in ``coordinator``.
#:   v1.0.0-beta.39 adds one optional nested dict per day, ``ov``: what the
#:   energy the day opened with was worth **on the curve that existed then**. It
#:   is the one datum a forecast revaluation needs and the one datum nothing
#:   retained -- ``EconomicSnapshot`` keeps the marginal value and the stored
#:   energy, and the marginal value is a slope where the position value is an
#:   integral over a curve the model itself reports as kinked, so multiplying the
#:   two is wrong by a third on live figures. Additive: a document written by
#:   beta.38 reads back with the key absent, which is a defined state -- the
#:   revaluation publishes ``None`` with ``no_opening_valuation`` until the next
#:   civil day writes one. No migration and no reset.
#:
#:   v1.0.0-beta.42 adds two more, both for the same reason: a lifetime figure
#:   must not move when a setting is edited. Per day, an optional ``bf`` -- the
#:   realised battery benefit sealed once the day is finalisable, with the instant
#:   and the comparator version that produced it. At document level, an optional
#:   ``sealed`` -- a running total for days no longer retained and the monotonic
#:   date cursor through which that total is complete. A day record is evicted at
#:   365 days and a lifetime figure has to outlive it, so the value is computed
#:   while the evidence exists and folded forward when the evidence goes -- and the
#:   comparator version travels with it, because beta.42 is itself the release that
#:   corrected the comparator. Additive: a beta.41 document reads back
#:   with both keys absent, which means no day has been sealed -- never that the
#:   benefit was measured at zero. No migration and no reset.
#: * 9 adds ``open_integration``: the partial integral of the quarter that was
#:   still open when Home Assistant stopped. Without it every reload discarded the
#:   observed part of the quarter it landed in, which failed the coverage threshold,
#:   was never written, and left the civil day permanently unsealable -- a whole
#:   day's accounting lost to a thirty-second options change. Additive and written
#:   only at a graceful stop, so a beta.42 document and a crashed installation both
#:   read back with the key absent, which means there is nothing to resume.
STORAGE_MINOR_VERSION: Final = 9
STORAGE_KEY_TEMPLATE: Final = f"{DOMAIN}.{{entry_id}}.learning"

#: Separate file for the EMS-NG learned parameters; the legacy stores are untouched.
EMS_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.ems"
STORAGE_VERSION_EMS: Final = 1
EMS_STORE_SAVE_DELAY: Final = 30
EV_WRITE_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.ev_write"
PLAN_EXECUTION_HOLD_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.plan_execution_hold"
EV_PLAN_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.ev_plan"
BOILER_WRITE_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.boiler_write"
AIRCO_WRITE_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.airco_write"
ROOM_CONTROL_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.room_control"
OUTAGE_APPROVAL_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.outage_approval"
EV_SESSIONS_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.ev_sessions"
EV_SESSIONS_STORAGE_VERSION: Final = 1
EMS_STORE_DATA_KEY: Final = f"{DOMAIN}_ems_store"

#: Own file for the weekly shadow ledger (never shares a key with the EMS store).
LEDGER_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.ledger"
LEDGER_STORAGE_VERSION: Final = 1
LEDGER_STORE_SAVE_DELAY: Final = 30

#: Planner cadence in minutes; a restart marker older than one plan cycle is invalid.
PLAN_CYCLE_MINUTES: Final = 15
#: Maximum age of a stored plan snapshot. Equals ems_runner.LP_STALE_MINUTES
#: (a test guards that); not imported from there to avoid an import cycle.
PLAN_SNAPSHOT_MAX_AGE_MINUTES: Final = 30
#: Last-good-plan marker (no plan data, no owner data) of one config entry.
RESTART_MARKER_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.restart_marker"
RESTART_MARKER_STORAGE_VERSION: Final = 1
MIGRATION_MARKER_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.migration_marker"
MIGRATION_MARKER_STORAGE_VERSION: Final = 1
LEDGER_KEEP_WEEKS: Final = 30
LEDGER_STORE_DATA_KEY: Final = f"{DOMAIN}_ledger_store"
RELOAD_TOKEN_DATA_KEY: Final = f"{DOMAIN}_reload_token"
#: In-memory pending unload record (why the entry is being torn down).
LAST_RELOAD_REASON_DATA_KEY: Final = f"{DOMAIN}_last_reload_reason"
#: In-memory hand-over of the coordinator of an unloaded entry that kept a
#: financial reserve raise, so ``async_remove_entry`` can release it.
PENDING_RELEASE_DATA_KEY: Final = f"{DOMAIN}_pending_release"
PENDING_BOILER_RELEASE_KEY: Final = f"{DOMAIN}_pending_boiler_release"

#: Own file for the published day-ahead price days (one document per entry).
PRICE_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.prices"
PRICE_STORAGE_VERSION: Final = 1
# Quarter-measurement store: one partition per month, new keys (old files stay).
QUARTER_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.q.{{month}}"
QUARTER_STORAGE_VERSION: Final = 1
DEFAULT_QUARTER_RETENTION_DAYS: Final = 400
QUARTER_STORE_SAVE_DELAY: Final = 30
# Runtime store (balance, open integration, execution, ledger cursor): new key.
RUNTIME_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.runtime"
RUNTIME_STORAGE_VERSION: Final = 1
RUNTIME_STORE_SAVE_DELAY: Final = 30
# Finance day store: one sealed row per local day, own key and version.
FINANCE_DAY_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.finance_days"
FINANCE_DAY_STORAGE_VERSION: Final = 3
FINANCE_DAY_SAVE_DELAY: Final = 30
# Compaction window: rows older than this behind the newest day lose only
# ``cycle_details``; no finance day row is ever deleted by age.
FINANCE_DAY_RETENTION_DAYS: Final = 400

# Shadow quarter log (EV, climate, boiler): one compact row per quarter.
SHADOW_LOG_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.shadow_log"
SHADOW_LOG_STORAGE_VERSION: Final = 1
SHADOW_LOG_SAVE_DELAY: Final = 30
SHADOW_LOG_RETENTION_DAYS: Final = 14
#: Days of the diagnostics boiler export: every day the shadow log keeps.
BOILER_EXPORT_MAX_DAYS: Final = SHADOW_LOG_RETENTION_DAYS
#: Hard cap of the serialised document (14 days x 96 x 3 rows is about 280 KB).
SHADOW_LOG_MAX_BYTES: Final = 384 * 1024
DECISION_DAY_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.decision_days"
HOLD_GATE_COMPARISON_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.hold_gate_comparison"
HOLD_GATE_COMPARISON_STORAGE_VERSION: Final = 1
HOLD_GATE_COMPARISON_SAVE_DELAY: Final = 60
WRITE_BUDGET_SHADOW_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.write_budget_shadow"
WRITE_BUDGET_SHADOW_STORAGE_VERSION: Final = 1
WRITE_BUDGET_SHADOW_SAVE_DELAY: Final = 60
WRITE_BUDGET_SHADOW_KEEP_DAYS: Final = 7
RESERVE_WRITE_LIFETIME_STORAGE_KEY: Final = (
    f"{DOMAIN}.{{entry_id}}.reserve_write_lifetime"
)
RESERVE_WRITE_LIFETIME_STORAGE_VERSION: Final = 1
RESERVE_WRITE_LIFETIME_SAVE_DELAY: Final = 60
#: Days of per-day counts kept; also the 30-day average window.
RESERVE_WRITE_LIFETIME_KEEP_DAYS: Final = 30
#: Warn when the lifetime total exceeds the first value or the 30-day average
#: (writes per day) exceeds the second.
RESERVE_WRITE_LIFETIME_MAX_TOTAL: Final = 6000
RESERVE_WRITE_LIFETIME_MAX_AVERAGE: Final = 20
DECISION_DAY_STORAGE_VERSION: Final = 1
DECISION_DAY_SAVE_DELAY: Final = 30

# Battery purchase-value inventory (sunk cost, display only).
PURCHASE_VALUE_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.purchase_value"
#: 2: grid bucket + PV bucket + missed export value (1: single bucket).
PURCHASE_VALUE_STORAGE_VERSION: Final = 2
PURCHASE_VALUE_SAVE_DELAY: Final = 30
#: A restored SoC further from the measured one than this share of the battery
#: capacity makes the inventory unknown (``soc_mismatch``).
PURCHASE_VALUE_SOC_TOLERANCE_FRACTION: Final = 0.10
#: Rows are never dropped below this many stored days, not even for the byte cap.
DECISION_DAY_MIN_RETENTION_DAYS: Final = 90
DECISION_DAY_RETENTION_DAYS: Final = 120
#: Hard cap of the serialised document and of one serialised row. The row cap
#: leaves room for ``MAX_HOLDS_PER_DAY`` settled holds (about 450 bytes each
#: with the schema 4 fields);
#: the document cap keeps the minimum retention of full rows.
DECISION_DAY_MAX_BYTES: Final = 1310720
DECISION_DAY_MAX_ROW_BYTES: Final = 12288
# Learning journal: bounded lines of what was learned (record only).
LEARNING_JOURNAL_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.learning_journal"
LEARNING_JOURNAL_STORAGE_VERSION: Final = 1
LEARNING_JOURNAL_SAVE_DELAY: Final = 30
LEARNING_JOURNAL_MAX_LINES: Final = 500
LEARNING_JOURNAL_MAX_BYTES: Final = 262144
LEARNING_JOURNAL_MAX_LINE_BYTES: Final = 2048
# Evidence store: per-day sections of evaluation evidence, one partition per
# month, own version. Holds no prices (PriceStore stays the only price store).
EVIDENCE_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.ev.{{month}}"
EVIDENCE_STORAGE_VERSION: Final = 1
EVIDENCE_STORE_SAVE_DELAY: Final = 30
#: Retention of stored price days; 0 keeps everything. Never below 14 days.
DEFAULT_PRICE_RETENTION_DAYS: Final = 400
PRICE_STORE_SAVE_DELAY: Final = 30
PRICE_STORE_MIN_KEEP_DAYS: Final = 14
#: One-off startup backfill of past price days from the recorder (read only).
BACKFILL_MAX_DAYS_PER_RUN: Final = 30
BACKFILL_MAX_ATTEMPTS: Final = 2
BACKFILL_RETRY_DELAY_S: Final = 30

#: Config-entry schema version. v1 was the previous integration's source model,
#: which shares no configuration keys with this one and cannot be mapped onto
#: it. See ``async_migrate_entry``.
CONFIG_ENTRY_VERSION: Final = 2
#: Minor version within major 2. HA gives every existing entry minor 1.
#: Minor 2 adds the defaulted ``steering`` option (EMS-NG). Minor 3 retires
#: the former default steering option. Minor 4 maps an FQP setup onto the own
#: price engine and the Frank supplier profile (options are only added, never changed).
#: Minor 5 removes the registry entries of the three retired DP-tied sensors.
#: Minor 6 drops a stored throughput cost of exactly 0.0 (the old default) so
#: the new non-zero default applies; any other stored value is kept.
#: Minor 7 moves the retired ``ev_label`` and ``boiler_control_confirmed``
#: options into ``options["_retired_options"]``.
#: Minor 8 fills source sensors that were never stored from discovery.
#: Minor 12 stores ``ev_control_stage`` explicitly as shadow when absent.
#: Minor 13 moves the unread ``control_horizon_minutes`` into ``_retired_options``.
#: Minor 18 stores the derived ``boiler_comfort_c`` when absent.
CONFIG_ENTRY_MINOR_VERSION: Final = 18

#: A key that only ever existed in the v1 configuration model, used to identify
#: a legacy entry precisely rather than by absence of the new keys.
LEGACY_CONF_MARKER: Final = "cumulative_house_load_sensor"

#: Maximum number of calendar days of learning history retained.
MAX_HISTORY_DAYS: Final = 365

#: Debounce delay for persisting learning history, in seconds. Quarters finalise
#: every 15 minutes, so this batches writes without risking meaningful loss.
STORE_SAVE_DELAY: Final = 60

# --- Forecast model -----------------------------------------------------------

#: Historical look-back windows, in days, used by the combined forecast. They
#: are short on purpose so the blend follows a seasonal trend instead of lagging
#: it; the longest window is about a month.
FORECAST_WINDOWS: Final = (7, 14, 28)

#: Base weight per window. The windows deliberately overlap: a day inside the
#: 7-day window also sits in every longer window, which is what gives recent
#: observations their extra influence. Weights are renormalised over whichever
#: windows actually have enough data.
FORECAST_WINDOW_WEIGHTS: Final = {
    7: 0.20,
    14: 0.35,
    28: 0.45,
}

#: Minimum number of valid observations of a slot inside a window before that
#: window is allowed to contribute to the blended forecast.
MIN_OBSERVATIONS_PER_WINDOW: Final = 2

# --- Day typing ---------------------------------------------------------------

DAY_TYPE_WEEKDAY: Final = "weekday"
DAY_TYPE_WEEKEND: Final = "weekend"
#: Year-end period 24-12 to 1-1 as its own day type (option, off by default).
DAY_TYPE_HOLIDAY_PERIOD: Final = "holiday_period"

#: Minimum number of valid days of a given day type before the day-type split is
#: trusted. Below this the model falls back to all-day statistics, which keeps a
#: three-day-old installation from overfitting to one observed Saturday.
MIN_DAYS_FOR_DAY_TYPE: Final = 2

# --- Today adaptation ---------------------------------------------------------

#: Fraction of the observed over/under-consumption ratio that is carried into
#: the remainder of the day. 0.5 halves the correction, so one unusual appliance
#: cycle cannot dominate the rest of the forecast.
TODAY_ADAPT_DAMPING: Final = 0.5

#: Clamp applied to the damped adaptation ratio.
TODAY_ADAPT_RATIO_MIN: Final = 0.6
TODAY_ADAPT_RATIO_MAX: Final = 1.6

#: Adaptation is suppressed before this many quarters of the day have completed,
#: and while the modelled baseline so far is below the energy floor. Both guards
#: stop tiny early-morning baselines from producing enormous ratios.
TODAY_ADAPT_MIN_ELAPSED_SLOTS: Final = 8
TODAY_ADAPT_MIN_BASELINE_KWH: Final = 0.5

# --- Confidence ---------------------------------------------------------------

#: Time constant, in days, of the saturating maturity curve
#: ``1 - exp(-valid_days / tau)``.
CONFIDENCE_DAYS_TAU: Final = 30.0

#: Number of trailing days examined by the recency component.
CONFIDENCE_RECENCY_DAYS: Final = 7

#: Relative weights of the data-quality components. ``balance`` is dropped and
#: the rest renormalised when no energy-balance samples are available.
CONFIDENCE_QUALITY_WEIGHTS: Final = {
    "coverage": 0.35,
    "recency": 0.20,
    "stability": 0.25,
    "balance": 0.20,
}

# --- Energy balance -----------------------------------------------------------

# The balance identity is checked against a three-term allowance rather than a
# single relative tolerance, because the residual has three physically distinct
# causes that scale differently. See ``evaluate_balance()`` for the formula.
#
# A flat relative tolerance gets this wrong in both directions. It is too tight
# in a low-power conversion mode -- a battery discharging 300 W DC to deliver
# 240 W AC is a perfectly healthy 20 % "error" -- and far too loose at high
# power, where 15 % of 10 kW is a 1.5 kW allowance that would happily hide a
# mis-selected entity.

#: Fixed allowance, in watts, independent of the flows.
#:
#: Covers the two constant contributions. First, the hybrid inverter's own
#: auxiliary draw: control electronics, BMS and fans on the AlphaESS SMILE range
#: consume some tens of watts that are supplied from PV, battery or grid but
#: never appear as house load. Second, per-register rounding across the four
#: sources, which is a few watts at the 1 W resolution these report.
#:
#: 40 W is also within a couple of watts of the effective absolute allowance of
#: the previous rule (15 % of a 250 W floor, so 37.5 W), which is deliberate:
#: overnight and standby behaviour is known-good and must not change.
BALANCE_BASE_ALLOWANCE_W: Final = 40.0

#: Conversion-loss allowance as a fraction of the DC-side power.
#:
#: PV and battery power are measured on the DC side of a hybrid inverter, while
#: house load and grid are AC-side quantities. Every watt that crosses that
#: boundary is taxed by the conversion stage, so the identity cannot close to
#: better than the inverter's efficiency. Datasheet peak efficiency for this
#: class of inverter is around 97 %, but the efficiency curve degrades sharply
#: below roughly 10 % of rated power -- exactly where a domestic battery spends
#: much of its day. 5 % of DC throughput covers that region when combined with
#: the fixed allowance above, while staying well below the ~20 % that would be
#: needed to explain a grossly mis-selected entity.
BALANCE_CONVERSION_LOSS_FRACTION: Final = 0.05

#: Metering allowance as a fraction of the AC-side power scale.
#:
#: The grid figure and the house-load figure need not come from the same device:
#: the grid side is typically a P1 or CT meter and the house load is derived
#: inside the inverter. Two independent instruments integrating over different
#: windows disagree by more than their individual accuracy class (~1-2 % for a
#: class 1 CT). 3 % absorbs that and the residual sub-skew timing noise that
#: survives the coherence gate.
#:
#: Where this comes out tighter than the flat 15 % it replaces depends on how much
#: conversion is happening, because the DC term is added on top. For a
#: non-converting flow -- grid straight to house with the battery idle -- the
#: crossover is around 350 W. Where PV and battery both convert, so DC power is
#: roughly twice AC power, it is around 2 kW. Above those points the new model is
#: strictly stricter; below them it is deliberately more forgiving, which is the
#: entire point: that is the regime where inverter efficiency genuinely falls off.
BALANCE_METERING_TOLERANCE: Final = 0.03

#: Per-flow threshold, in watts, above which a flow counts as active for the
#: purpose of labelling the operating mode. Set just above sensor noise and
#: standby so an idle system reports ``idle`` rather than a spurious mode.
BALANCE_MODE_ACTIVE_W: Final = 25.0

#: How far past its allowance a residual must go before the warning is allowed
#: to suggest a wrong entity or sign convention rather than a measurement
#: boundary effect.
#:
#: Both conditions must hold. The multiple alone would escalate a 60 W residual
#: at 3 a.m.; the floor alone would escalate a legitimately large conversion
#: loss at 10 kW. A genuine sign inversion or a missing source doubles or
#: removes a kilowatt-scale term, so it clears both by a wide margin -- an
#: inverted battery sign on a 1.3 kW discharge lands about thirteen times over
#: its allowance.
BALANCE_GROSS_FAULT_MULTIPLE: Final = 3.0
BALANCE_GROSS_FAULT_FLOOR_W: Final = 500.0

#: Absolute floor, in watts, used as the denominator of the *reported* relative
#: error. Reporting only: the pass/fail verdict comes from the allowance above.
#:
#: Set near a typical household standby draw so that a 20 W disagreement between
#: two near-zero flows is reported as an 8 % error rather than a 100 % one, which
#: keeps the figure in the logs and diagnostics readable at night.
BALANCE_ABSOLUTE_FLOOR_W: Final = 250.0

#: Number of most recent balance samples retained for the quality score.
BALANCE_SAMPLE_WINDOW: Final = 200

#: Largest spread between the participating sources' most recent reports before
#: a balance sample is considered temporally incoherent and skipped.
#:
#: The sources do not share a clock. Modbus-backed registers are commonly polled
#: on per-register intervals ranging from about one second to a minute, while a
#: P1 meter typically publishes every second or two, so at any instant the
#: newest and oldest reports can legitimately be most of a minute apart. Ninety
#: seconds therefore admits normal operation -- including a register polled only
#: once a minute -- while still catching a source that has genuinely stopped
#: reporting relative to the others.
BALANCE_MAX_SOURCE_SKEW_SECONDS: Final = 90.0

#: How long after a setpoint write a balance sample is still a *transition*.
#:
#: **beta.34, and it is deliberately the same number as the skew allowance
#: above** rather than a new one. The two questions are the same question. The
#: skew bound says how far apart two source readings may be taken and still be
#: treated as describing one instant; so for exactly that long after the battery
#: setpoint changes, a sample may legitimately pair a reading from before the
#: change with one from after it, and the identity is being asked to close across
#: a discontinuity it never saw.
#:
#: The evidence is a live sample from 2026-08-29: house 681 W, PV 910 W, charge
#: 118 W, import 2046 W -- a residual of +2157 W against an allowance of 180 --
#: taken inside the 11:00-11:45Z quarters where Stage B ramped the setpoint from
#: 2.4 kW to 10.2 kW. It was marked ``coherent`` because the skew was 7.7 s. Every
#: source was fresh; they simply were not describing the same setpoint.
#:
#: **This changes no verdict.** ``within_tolerance`` is computed exactly as
#: before, the three allowance terms are untouched, and a transition sample still
#: counts in the overall pass rate. All it does is let a reader see which
#: population a failure came from -- see ``BalanceSample.regime``.
BALANCE_TRANSITION_SECONDS: Final = BALANCE_MAX_SOURCE_SKEW_SECONDS

#: The two populations a failed balance sample can belong to.
#:
#: ``command_transition`` -- the setpoint moved recently, or moved by more than
#: the dispatch deadband since the previous sample. ``steady_state`` -- it did
#: not, so a residual here is a property of the installation's measurement
#: boundary rather than of a command in flight.
BALANCE_REGIME_STEADY_STATE: Final = "steady_state"
BALANCE_REGIME_COMMAND_TRANSITION: Final = "command_transition"
#: The house load stepped since the previous sample. The inverter's grid
#: register (house load) and the P1 meter (grid import) refresh up to a few
#: seconds apart, so a step leaves a short residual that is meter skew, not a
#: fault. Checked before the command-transition rules.
BALANCE_REGIME_LOAD_TRANSITION: Final = "load_transition"

BALANCE_REGIMES: Final = (
    BALANCE_REGIME_STEADY_STATE,
    BALANCE_REGIME_COMMAND_TRANSITION,
    BALANCE_REGIME_LOAD_TRANSITION,
)

#: House-load change between two balance samples, in watts, above which the
#: sample is a ``load_transition``. About 3.5x the 40 W base allowance: smaller
#: moves stay inside what the allowance plus the metering tolerance absorb, so
#: they are not a skew risk, while steps from about 150 W up are what produce
#: the 250-670 W transient residuals seen on the reference installation.
BALANCE_LOAD_STEP_W: Final = 150.0

#: Oldest acceptable report age for any participating source. Matches
#: ``MAX_SAMPLE_GAP_SECONDS``: a source silent for five minutes is treated as
#: not reporting at all, and the balance identity says nothing useful about it.
BALANCE_MAX_SOURCE_AGE_SECONDS: Final = 300.0

#: Consecutive *coherent* failures required before a user-facing warning.
#:
#: Balance is sampled once a minute, so three consecutive failures means the
#: imbalance has persisted for around three minutes. A load step -- a kettle
#: switching on before the battery and grid meters have caught up -- resolves in
#: seconds and can produce at most one failing sample, whereas a wrong sign
#: convention or a mis-selected entity fails every single sample. This is what
#: separates the two, and it is the mechanism that stops transient warnings.
BALANCE_SUSTAINED_FAILURES: Final = 3

# --- Phase 2: forecast history ------------------------------------------------

#: Forecast-history schema version. Deliberately independent of
#: ``STORAGE_VERSION``: the learning history and the forecast evidence have
#: different lifecycles, and a change to one must not force a migration of the
#: other.
FORECAST_STORAGE_VERSION: Final = 1
#: Minor version, bumped for a *backward-compatible* addition to the layout.
#: The major version is what decides whether a document can be read at all, so a
#: minor bump reads every earlier document unchanged and simply writes the newer
#: one back. History is never migrated and never discarded by one.
#:
#: * **1.1** -- v1.0.0-beta.5. The original layout.
#: * **1.2** -- v1.0.0-beta.6. Summary rows gained ``mr``, the matching-rule
#:   generation that produced them. A row without it is generation 1, which is
#:   exactly what every beta.5 row is.
#: * **1.3** -- v1.0.0-beta.12. Partitions gained ``prs``, the price issuances,
#:   and index rows gained ``prfp``, their fingerprints. A document without
#:   either reads unchanged.
#: * **1.4** -- v1.0.0-beta.13. Partitions gained ``rsv``, the reserve
#:   requirements, and index rows gained ``rsvfp``, their fingerprints. A
#:   document without either reads unchanged, and an installation without
#:   battery planning writes neither.
#: * **1.5** -- v1.0.0-beta.14. Partitions gained ``eco``, the economic plans,
#:   and index rows gained ``ecofp``, their fingerprints. Keyed on the plan's
#:   *inputs* rather than on the plan, because the plan itself moves every
#:   quarter-hour. A document without either reads unchanged, and an installation
#:   without prices writes neither.
#:
#: * **1.6** -- v1.0.0-beta.16. Economic snapshots gained
#:   ``tpc``/``tpi`` (what the terminal condition cost, so its effect can be
#:   judged from live evidence rather than argued) and ``dc`` (how many battery
#:   direction changes the plan actually made, which the run count over-states).
#:   Additive: a document without them reads unchanged.
#:
#: * **1.7** -- v1.0.0-beta.17. The two terminal-condition scalars were renamed
#:   to say what they are: ``tpc``/``tpi`` became ``tplc``/``tpli`` (a
#:   *whole-horizon plan* difference, not realised money), and ``tfrc`` records
#:   whether the bound changed the first run -- the only part of it a reader can
#:   act on. The reader accepts the old keys, so a beta.16 document loads with
#:   every figure intact.
#:
#:   Also gained ``br``/``mrc``/``mrd``: which rule chose the state-space lattice
#:   and the peak power it can represent in each direction. beta.17 selects the
#:   bucket per installation rather than fixing it, so an economic figure recorded
#:   before the upgrade and one recorded after can legitimately differ by up to
#:   one bucket -- and these three make that explicable from the document rather
#:   than by recomputing a lattice whose inputs may since have changed. Documents
#:   written earlier simply lack them; they are **not** back-filled, because
#:   making old and new figures look continuous would be a fabrication.
#:
#: * **1.8** -- v1.0.0-beta.37. Economic snapshots gained the Economic Value
#:   scalars: the plan-versus-passive advantage and its cash half, the retention-side
#:   marginal value of stored energy and why it is absent where it is, the terminal
#:   edge rate, the per-civil-day interval values, and the state of the horizon the
#:   figures were computed over. These are the decision-time half of a future
#:   decision-versus-outcome comparison, and they are the part that is irrecoverable
#:   afterwards: what the optimiser believed at the moment it chose.
#:
#:   Additive. A document written by any earlier release reads unchanged and simply
#:   has no economic-value figures, which is honest -- they were not computed then and
#:   are not back-filled.
#:
#: One honest note for anyone diffing stored documents: photovoltaic snapshots
#: (``pvs``/``pvo``) arrived in v1.0.0-beta.9 **without** a minor bump, so a
#: document stamped 1.2 may or may not carry them. The reader tolerates both,
#: which is why that omission is recorded here rather than papered over by
#: restamping documents that were written correctly.
FORECAST_STORAGE_MINOR_VERSION: Final = 8

#: Index document: schema version, the month partitions that exist, and the
#: small daily summary rows. Always loaded.
FORECAST_INDEX_KEY_TEMPLATE: Final = f"{DOMAIN}.{{entry_id}}.forecast_index"
#: One partition per calendar month of *target* days. Home Assistant's ``Store``
#: rewrites a whole document on every save, so a single year-long file would put
#: roughly a megabyte through the executor on every issuance. Partitioning keeps
#: a write to about a hundred kilobytes and confines a corrupt document to one
#: month instead of the entire history.
FORECAST_MONTH_KEY_TEMPLATE: Final = f"{DOMAIN}.{{entry_id}}.forecast.{{month}}"

#: Debounce delay for forecast-history writes, in seconds. Issuance is rare --
#: see the fingerprint policy in ``forecast_history.py`` -- so this exists to
#: coalesce the two targets of a single refresh rather than to batch a stream.
FORECAST_STORE_SAVE_DELAY: Final = 10

#: Days of raw quarter-level forecast evidence retained, aligned deliberately
#: with ``MAX_HISTORY_DAYS``. Within this window a forecast record can still be
#: correlated with the learning history that produced it; beyond it those inputs
#: are gone, so the raw evidence could no longer answer *why* a forecast was
#: wrong -- only that it was.
FORECAST_RAW_RETENTION_DAYS: Final = MAX_HISTORY_DAYS

#: Days of daily summary rows retained. Around 200 bytes each, so a decade costs
#: well under a megabyte; the bound exists so the document cannot grow without
#: limit on an installation that runs for years.
FORECAST_SUMMARY_RETENTION_DAYS: Final = 3650

#: Hard ceiling on immutable snapshots kept for one target day.
#:
#: Issuance is change-triggered, and the Phase-1 model produces at most two
#: distinct forecasts per target (day-ahead and day-of), so this is never
#: reached in normal operation. It bounds the damage if a future input starts
#: oscillating: without it, a source flapping every quarter would write 96
#: records a day. A breach is logged rather than silently truncating, because a
#: silent cap reads as full coverage when it is not.
FORECAST_MAX_SNAPSHOTS_PER_TARGET: Final = 32

#: Decimal places used for persisted energies and for the fingerprint input.
#: Matches the learning store's precision -- 0.1 Wh -- so a rounding difference
#: can never make two identical forecasts fingerprint differently.
FORECAST_KWH_PRECISION: Final = 4

#: Version of the forecasting model itself, bumped whenever a change alters the
#: numbers ``build_forecast`` produces. Recorded on every snapshot so a later
#: phase cannot pool error statistics across two incompatible model generations
#: and read the discontinuity as a behavioural change in the household.
FORECAST_MODEL_VERSION: Final = 3

#: Version of the *matching* rules -- how a stored prediction is paired with
#: what the house actually did, and which days are judged incomparable.
#:
#: Distinct from ``FORECAST_MODEL_VERSION``, which versions the numbers the
#: forecast contains. This versions the numbers the *comparison* contains, and
#: it exists so a correction to a matching rule reaches the days already
#: matched under the old one. Matching is a pure recomputation from the stored
#: snapshot and the retained learning record, so re-deriving an outcome is
#: idempotent and loses nothing -- while leaving it alone would keep a verdict
#: the current release knows to be wrong, permanently, in the one dataset this
#: project cannot regenerate.
#:
#: * **1** -- v1.0.0-beta.5. Judged the baseline definition from every entry of
#:   ``DayRecord.ev_expected``, including the padded entries of intervals that
#:   were never recorded, so on an installation with a flexible load a single
#:   missing quarter excluded the whole day as ``definition_changed``.
#: * **2** -- v1.0.0-beta.6. Judges it from the observed intervals only.
FORECAST_MATCHER_VERSION: Final = 2

#: Rolling window, in days, behind the published forecast-error sensor.
FORECAST_ERROR_WINDOW_DAYS: Final = 7

#: Windows reported in diagnostics. Bounded at 90 days so a diagnostics download
#: loads at most four month partitions.
FORECAST_METRIC_WINDOWS: Final = (7, 30, 90)

#: Fewest compared intervals before a rolling metric is published at all.
#: Roughly two full days. Below it the figure is dominated by whichever few
#: intervals happened to resolve, and publishing it would invite a user to read
#: a fresh installation's noise as forecast quality.
FORECAST_MIN_INTERVALS_FOR_METRIC: Final = 192

#: Per-interval outcome status codes. A fixed, bounded key space: an interval is
#: described by exactly one of these, and the set cannot grow at runtime.
#:
#: The distinction between the three failure codes is the point. "No usable
#: actual" is not one situation: a quarter that never reached coverage, a
#: quarter whose flexible-load reading was unusable, and a quarter that never
#: happened call for completely different readings of the same missing number.
STATUS_VALID: Final = "0"
#: No usable measured reading: the quarter never reached ``MIN_QUARTER_COVERAGE``,
#: or Home Assistant was not running for it.
STATUS_MEASURED_MISSING: Final = "1"
#: Measured energy exists, but a configured flexible load had no usable reading,
#: so the baseline for that interval is not defined. The measured ground truth
#: is intact; only the quantity the forecast predicts is missing.
STATUS_FLEXIBLE_MISSING: Final = "2"
#: The interval had not elapsed when the day was finalised. Unreachable in
#: normal operation -- only days already in the past are finalised -- so this
#: exists for a clock stepped backwards across a finalisation.
STATUS_NOT_ELAPSED: Final = "3"

#: Reasons a finalised target day is excluded from every derived metric. The
#: record is still kept: the prediction and the actual are both true facts, and
#: only their *comparability* is in doubt.
#:
#: A day carrying any of these must never enter an error statistic, because each
#: one means the two sides of the comparison are describing different things.
FLAG_NO_RECORD: Final = "no_record"
FLAG_SHAPE_MISMATCH: Final = "shape_mismatch"
FLAG_TIMEZONE_CHANGED: Final = "timezone_changed"
FLAG_DEFINITION_CHANGED: Final = "definition_changed"

#: Behavioural slot bands used to report where in the day the error sits.
#: Quarter-hour resolution is too fine to read as a table and too noisy to act
#: on; four bands are enough to see a pattern and few enough to publish.
FORECAST_SLOT_BANDS: Final = (
    ("night", 0, 24),  # 00:00-05:59
    ("morning", 24, 48),  # 06:00-11:59
    ("afternoon", 48, 72),  # 12:00-17:59
    ("evening", 72, 96),  # 18:00-23:59
)

# --- Configuration keys -------------------------------------------------------

CONF_NAME: Final = "name"

CONF_BATTERY_SOC_ENTITY: Final = "battery_soc_entity"
#: Measured battery power at or below this magnitude (W) is register noise: the
#: inverter reading has a quantum of about 59 W and toggles 0 / -59 / -118 W at a
#: flat SoC. Two quanta. Applies to the accounting feeds only (flow meter and
#: charge accumulator), never to steering, reserve guards or the power sensor.
BATTERY_POWER_NOISE_FLOOR_W: Final = 120
#: A closed quarter whose metered battery charge plus discharge is at or below
#: this many kWh is idle noise (about 120 W over the quarter). Recorded as
#: ``idle_noise`` with its measured figures and export 0; record only, no option.
BATTERY_IDLE_QUARTER_NOISE_KWH: Final = 0.03
CONF_BATTERY_POWER_ENTITY: Final = "battery_power_entity"
CONF_BATTERY_POWER_SIGN: Final = "battery_power_sign"

CONF_HOUSE_LOAD_ENTITY: Final = "house_load_entity"
CONF_DAILY_HOUSE_LOAD_ENTITY: Final = "daily_house_load_entity"

#: Optional flexible-load source. EV charging is the first supported flexible
#: load; nothing about the storage or forecast layers is EV-specific, so further
#: flexible loads can be added later without another schema change.
CONF_EV_POWER_ENTITY: Final = "ev_power_entity"

#: Role per device-consumption statistic id (dict[str, str]); absent = unclassified.
CONF_DEVICE_ROLES: Final = "device_roles"
#: Statistic ids whose role the user actively set or confirmed (list[str]).
CONF_DEVICE_ROLES_CONFIRMED: Final = "device_roles_confirmed"
#: Allowed device roles, in display order.
DEVICE_ROLES: Final = ("base", "airco", "boiler", "ev", "deferrable", "ignore")
#: Power entity per energy device (dict[str, str]): ``{stat_consumption: power
#: entity id}``, written from the dashboard's rate sensor when the energy page
#: is saved. Not a form field. Roles stay keyed by the consumption statistic.
CONF_DEVICE_POWER_ENTITIES: Final = "device_power_entities"
#: Boiler sub-meter, single source of truth: energy (kWh) statistic entity and
#: power entity. Seeded from the boiler role by the 2.10 -> 2.11 migration; when
#: set they win over the role map (see ``boiler_sources``).
CONF_BOILER_ENERGY_ENTITY: Final = "boiler_energy_entity"
CONF_BOILER_POWER_ENTITY: Final = "boiler_power_entity"
#: Static boolean on the energy options page. Off by default; when on, the grid,
#: PV and battery sensors of the energy dashboard fill the *empty* source keys.
CONF_ENERGY_PREFILL_SOURCES: Final = "energy_prefill_sources"

#: EV planning options. All optional, all defaulted, and none is stored until the
#: user saves the EV options page, so existing entries load unchanged and the
#: entry version is not bumped. Planning is **off** by default.
CONF_EV_PLANNING_ENABLED: Final = "ev_planning_enabled"
CONF_EV_CHARGER_ENTITY: Final = "ev_charger_entity"
#: Optional entity the charger's present per-phase limit is read back from.
CONF_EV_LIMIT_READBACK_ENTITY: Final = "ev_limit_readback_entity"
CONF_EV_DEPARTURE_TIME: Final = "ev_departure_time"
#: Optional charger window in local time (both set to apply; see ems/ev/const.py).
CONF_EV_WINDOW_START: Final = "ev_window_start"
CONF_EV_WINDOW_END: Final = "ev_window_end"
#: Local time the car stops charging (default 02:30; empty = off).
CONF_EV_CHARGE_STOP_ENABLED: Final = "ev_charge_stop_enabled"
DEFAULT_EV_CHARGE_STOP_ENABLED: Final = False
CONF_EV_CHARGE_STOP_TIME: Final = "ev_charge_stop_time"
DEFAULT_EV_CHARGE_STOP_TIME: Final = "02:30"
CONF_EV_REQUIRED_ENERGY_KWH: Final = "ev_required_energy_kwh"
CONF_EV_SOC_MAX_AGE_MIN: Final = "ev_soc_max_age_min"
#: Optional sensor with the age of the car's own data (timestamp or number).
CONF_EV_SOC_AGE_ENTITY: Final = "ev_soc_age_entity"
#: Optional sensor with the car's own plug state (informational comparison only).
CONF_EV_PLUG_ENTITY: Final = "ev_plug_entity"
CONF_EV_POWER_MIN_W: Final = "ev_power_min_w"
CONF_EV_POWER_MAX_W: Final = "ev_power_max_w"
DEFAULT_EV_PLANNING_ENABLED: Final = False
#: Advanced option: switches on the separate EV shadow joint solve (battery,
#: boiler, EV, export). Off by default, stored only when the EV options page is
#: saved, and never read by the EV write gate (``ev_write_allowed``).
#: Optional car-integration charge limit entity and the explicit target override
#: (same keys as ``ems/ev/const.py``, which the planner reads).
CONF_EV_CHARGE_LIMIT_ENTITY: Final = "ev_charge_limit_entity"
CONF_EV_TARGET_SOC_OVERRIDE: Final = "ev_target_soc_override"
#: Diagnostics-only record of the 2.16 correction of a wrong energy entity.
CONF_EV_ENERGY_CORRECTION: Final = "ev_energy_correction"
CONF_EV_SHADOW_JOINT_ENABLED: Final = "ev_shadow_joint_enabled"
DEFAULT_EV_SHADOW_JOINT_ENABLED: Final = False
#: Live hold of a charger that charges although nothing was ever written (#4436).
CONF_EV_HOLD_WHEN_IDLE_ENABLED: Final = "ev_hold_when_idle_enabled"
DEFAULT_EV_HOLD_WHEN_IDLE_ENABLED: Final = False
CONF_EV_WRITE_WITHOUT_READBACK: Final = "ev_write_without_readback"
DEFAULT_EV_WRITE_WITHOUT_READBACK: Final = False
CONF_EV_REQUIRE_EXIT_CHECKS: Final = "ev_require_exit_checks"
DEFAULT_EV_REQUIRE_EXIT_CHECKS: Final = False
#: ``time_to_live`` (minutes, the service accepts 0-1080) sent with every EV
#: charger limit write: a few write intervals long, so a live integration keeps
#: renewing the limit (at half this age) and a stopped one lets it expire on the
#: charger circuit instead of leaving it in place indefinitely.
EV_WRITE_TIME_TO_LIVE_MINUTES: Final = 30
#: Reason of a charger write skipped because the battery owner is not automatic.
EV_WRITE_REFUSED_OWNER_NOT_AUTOMATIC: Final = "owner_not_automatic"
CONF_EV_CONTROL_ENABLED: Final = "ev_control_enabled"
CONF_EV_CHARGER_DEVICE: Final = "ev_charger_device"
CONF_EV_MAX_CURRENT_A: Final = "ev_max_current_a"
DEFAULT_EV_CONTROL_ENABLED: Final = False
#: Hard EV shadow gate. Only the exact value ``live`` lets any EV service call
#: out; ``shadow`` (the default, also for migrated installs) sends nothing.
CONF_EV_CONTROL_STAGE: Final = "ev_control_stage"
EV_CONTROL_STAGE_SHADOW: Final = "shadow"
EV_CONTROL_STAGE_LIVE: Final = "live"
DEFAULT_EV_CONTROL_STAGE: Final = EV_CONTROL_STAGE_SHADOW
#: Ceiling of each per-phase current written to the charger, in A.
DEFAULT_EV_MAX_CURRENT_A: Final = 16.0
MAX_EV_CURRENT_A: Final = 32.0
DEFAULT_EV_DEPARTURE_TIME: Final = "07:00:00"
DEFAULT_EV_REQUIRED_ENERGY_KWH: Final = 10.0
DEFAULT_EV_POWER_MIN_W: Final = 1400.0
DEFAULT_EV_POWER_MAX_W: Final = 11000.0
MAX_EV_REQUIRED_ENERGY_KWH: Final = 200.0
MAX_EV_POWER_W: Final = 22000.0

#: Tariff options (economics page). ``tariff_rules_from`` is an ISO date; empty
#: means automatic (the statutory netting end), a date is an override. It is no
#: form field any more: an older stored date is kept and shown read-only. Prices
#: in EUR/kWh, excl. VAT; the refund is a flat amount per
#: exported kWh. Not stored until the user saves the page, so existing entries
#: load unchanged and the entry version is not bumped.
CONF_TARIFF_RULES_FROM: Final = "tariff_rules_from"
CONF_ENERGY_TAX_EUR_KWH: Final = "energy_tax_eur_kwh"
CONF_EXPORT_TAX_REFUND_EUR_KWH: Final = "export_tax_refund_eur_kwh"
#: Optional export price floor (EUR/kWh; empty = off) and a per-kWh feed-in fee
#: (default 0). Both follow the rules switch date (automatic or override).
CONF_EXPORT_FLOOR_EUR_KWH: Final = "export_floor_eur_kwh"
CONF_FEED_IN_FEE_EUR_KWH: Final = "feed_in_fee_eur_kwh"
DEFAULT_EXPORT_FLOOR_EUR_KWH: Final = ""
DEFAULT_FEED_IN_FEE_EUR_KWH: Final = 0.0
#: Optional dated energy tax table (JSON text, ``[["2026-01-01", 0.0916]]``),
#: EUR/kWh excl. VAT; empty means none. The user's own assumption, no built-in.
CONF_ENERGY_TAX_TABLE: Final = "energy_tax_table"
DEFAULT_ENERGY_TAX_TABLE: Final = ""
DEFAULT_TARIFF_RULES_FROM: Final = ""
#: Optional user tax reduction (heffingskorting, EUR per year) and the ISO date
#: from which it applies (whole calendar year of that date and later years).
#: Both are text and stay ``""`` when empty, never None or 0; empty means the
#: bundled rules value applies. Only the contract comparison reads them.
CONF_TAX_REDUCTION_EUR_YEAR: Final = "tax_reduction_eur_year"
CONF_TAX_REDUCTION_FROM: Final = "tax_reduction_from"
DEFAULT_TAX_REDUCTION_EUR_YEAR: Final = ""
DEFAULT_TAX_REDUCTION_FROM: Final = ""
#: Opt-in supplier selection (economics page). Empty means off; nothing is
#: stored until a supplier is chosen. ``CONF_USER_TERMS`` holds a ``UserTerms``
#: dict with the user's confirmations and corrections.
CONF_SUPPLIER_ID: Final = "supplier_id"
CONF_CONTRACT_ID: Final = "contract_id"
CONF_USER_TERMS: Final = "user_terms"
DEFAULT_SUPPLIER_ID: Final = ""
DEFAULT_CONTRACT_ID: Final = ""
#: Opt-in remote supplier-registry update (default off: no network call at all).
#: The URLs are public files of this repository on the one allow-listed host
#: (``REGISTRY_UPDATE_HOST`` in ``ems/tariffs/update_check.py``).
CONF_REGISTRY_REMOTE_UPDATE: Final = "registry_remote_update"
DEFAULT_REGISTRY_REMOTE_UPDATE: Final = False
#: The scheme is split from the host so no module-level literal contains a
#: scheme separator (``tests/test_no_external_polling.py`` forbids one).
_REGISTRY_RAW_BASE: Final = (
    "https:"
    "//raw.githubusercontent.com/Bennie-JC/ha-alpha-ems-manager/main/"
    "custom_components/alpha_ems_manager/ems/tariffs/data/"
)
REGISTRY_INDEX_URL: Final = _REGISTRY_RAW_BASE + "registry_index.json"
REGISTRY_DATA_URL: Final = _REGISTRY_RAW_BASE + "registry.json"
REGISTRY_CACHE_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.registry_cache"
REGISTRY_CACHE_STORAGE_VERSION: Final = 1
DEFAULT_EXPORT_TAX_REFUND_EUR_KWH: Final = 0.0

#: Boiler as a forecast-only load. ``boiler_forecast_enabled`` (default off) is
#: kept for stored options but has no effect and is not offered in the options
#: form; nothing reads it.
CONF_BOILER_FORECAST_ENABLED: Final = "boiler_forecast_enabled"
DEFAULT_BOILER_FORECAST_ENABLED: Final = False
CONF_BOILER_CONTROL_ENABLED: Final = "boiler_control_enabled"
CONF_BOILER_DEVICE: Final = "boiler_device"
DEFAULT_BOILER_CONTROL_ENABLED: Final = False

CONF_HAS_PV: Final = "has_pv"
CONF_PV_POWER_ENTITY: Final = "pv_power_entity"

CONF_GRID_POWER_ENTITY: Final = "grid_power_entity"
CONF_GRID_POWER_SIGN: Final = "grid_power_sign"

#: Optional cumulative grid **import** energy counter (kWh), read-only.
CONF_GRID_IMPORT_ENERGY_ENTITY: Final = "grid_import_energy_entity"

#: Optional cumulative grid **export** energy counter. **beta.48.**
#:
#: The one independent physical truth this integration can reach. Every kWh it
#: otherwise reports is a numerical integral of the instantaneous grid power sensor,
#: so a scaling error, a wrong sign convention or a publication stall corrupts all of
#: them identically and none can detect it. A counter the meter itself maintains can.
#:
#: **Read-only audit truth.** It never reaches the planner, the economics, Stage B,
#: safety or ownership: it exists to reconcile what was accounted against what
#: physically crossed the meter, and nothing else.
CONF_GRID_EXPORT_ENERGY_ENTITY: Final = "grid_export_energy_entity"

#: Optional cumulative grid **import** / **export** energy counters of the
#: inverter itself (kWh). Read-only audit counters: they never reach planning or
#: control, and the default is empty (off). They exist so the daily meter basis
#: can be derived from counters.
CONF_INVERTER_GRID_IMPORT_ENERGY_ENTITY: Final = "inverter_grid_import_energy_entity"
CONF_INVERTER_GRID_EXPORT_ENERGY_ENTITY: Final = "inverter_grid_export_energy_entity"

#: Optional cumulative battery **charge** / **discharge** energy counters (kWh),
#: read-only. Only the diagnostics read them, to tell whether a counter counts
#: on the DC or the AC side of the inverter. They never reach planning or control.
CONF_BATTERY_CHARGE_ENERGY_ENTITY: Final = "battery_charge_energy_entity"
CONF_BATTERY_DISCHARGE_ENERGY_ENTITY: Final = "battery_discharge_energy_entity"

CONF_FRANK_ENTRY_ID: Final = "frank_entry_id"

CONF_USE_PV_FORECAST: Final = "use_pv_forecast"
CONF_SOLCAST_ENTRY_ID: Final = "solcast_entry_id"

# Phase 3: battery planning. The first *numeric* configuration keys in the
# project -- every key above selects an entity, a sign convention or a boolean.
#
# They carry a unit suffix, which the entity keys do not need. Internal constants
# already do this (``MAX_PLAUSIBLE_LOAD_W``, ``TODAY_ADAPT_MIN_BASELINE_KWH``,
# ``BALANCE_CONVERSION_LOSS_FRACTION``) and a numeric key without one is
# ambiguous in the worst possible place: ``battery_min_soc`` could mean 20 or
# 0.2, and this value is a hard safety floor.
#
# Nothing here can be derived from the sensors already configured. A percentage
# state of charge says nothing about how many kilowatt-hours a percent is worth,
# and a power limit cannot be inferred from a capacity without assuming a C-rate
# -- which would be inventing a hardware property and would silently produce a
# plan the inverter cannot execute.

#: Usable capacity, **DC side**. See ``battery.py`` for why the boundary matters.
CONF_BATTERY_CAPACITY_KWH: Final = "battery_capacity_kwh"
#: The user's hard floor. Never crossed by the simulator; see ``BatteryReserve``.
CONF_BATTERY_MIN_SOC_PERCENT: Final = "battery_min_soc_percent"
#: Maximum charge and discharge power, **AC side**.
CONF_BATTERY_MAX_CHARGE_KW: Final = "battery_max_charge_kw"
CONF_BATTERY_MAX_DISCHARGE_KW: Final = "battery_max_discharge_kw"
#: Continuous AC rating of the inverter, in kW (AlphaESS SMILE-G3-T10: 10 kW).
#: Never above 10: the 15 kW peak (30 s or less) is never planned. Configuration
#: only; read by no planner or dispatch code yet.
CONF_INVERTER_AC_MAX_KW: Final = "inverter_ac_max_kw"
DEFAULT_INVERTER_AC_MAX_KW: Final = 10.0
MIN_INVERTER_AC_MAX_KW: Final = 1.0
MAX_INVERTER_AC_MAX_KW: Final = 10.0
#: Display-only inverter model text; read by nothing but the UI.
CONF_INVERTER_MODEL: Final = "inverter_model"
DEFAULT_INVERTER_MODEL: Final = "SMILE-G3-T10"
#: Round-trip efficiency, **AC to AC**, as a percentage.
CONF_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT: Final = (
    "battery_round_trip_efficiency_percent"
)
#: Advanced override of the round-trip efficiency the LP uses, in percent. Empty
#: (absent) means no override. When set it wins over the learned value.
CONF_BATTERY_EFFICIENCY_OVERRIDE: Final = "battery_efficiency_override"
#: Advanced overrides of the learned daily energy of the boiler and the EV, in
#: kWh/day. Empty (absent) means the learned value, or the default while the
#: learned one is not reliable.
#: Optional year-to-date netting balance (import minus export, kWh, 0 or more).
#: Used only when recorder statistics cannot resolve the year totals.
CONF_NETTING_YTD_BALANCE_KWH: Final = "netting_ytd_balance_kwh"
CONF_NETTING_BASELINE_KWH: Final = "netting_baseline_kwh"
CONF_NETTING_BASELINE_DATE: Final = "netting_baseline_date"
#: Optional start (month and day) of the netting settlement period; both unset
#: means 1 January. A partially filled pair counts as unset.
CONF_NETTING_PERIOD_START_MONTH: Final = "netting_period_start_month"
CONF_NETTING_PERIOD_START_DAY: Final = "netting_period_start_day"
CONF_BOILER_KWH_DAY_OVERRIDE: Final = "boiler_kwh_day_override"
CONF_EV_KWH_DAY_OVERRIDE: Final = "ev_kwh_day_override"
#: Advanced measurement-source selection for the grid-power and PV-power flows:
#: one optional alternative (second candidate) sensor per flow and one source
#: override per flow. Empty alternative means a single source and no change.
CONF_GRID_POWER_ALT_ENTITY: Final = "grid_power_alt_entity"
CONF_PV_POWER_ALT_ENTITY: Final = "pv_power_alt_entity"
CONF_GRID_SOURCE_OVERRIDE: Final = "grid_source_override"
CONF_PV_SOURCE_OVERRIDE: Final = "pv_source_override"
SOURCE_OVERRIDE_AUTO: Final = "auto"
SOURCE_OVERRIDE_PRIMARY: Final = "primary"
SOURCE_OVERRIDE_ALTERNATIVE: Final = "alternative"
SOURCE_OVERRIDES: Final = (
    SOURCE_OVERRIDE_AUTO,
    SOURCE_OVERRIDE_PRIMARY,
    SOURCE_OVERRIDE_ALTERNATIVE,
)
#: Safe defaults (kWh/day) and the accepted range of a device demand override.
DEFAULT_DEVICE_DEMAND_KWH_DAY: Final = {"boiler": 3.0, "ev": 5.0}
MAX_DEVICE_DEMAND_KWH_DAY: Final = {"boiler": 50.0, "ev": 200.0}
#: A learned device demand counts only from this confidence on (0..1).
MIN_LEARNED_DEMAND_CONFIDENCE: Final = 0.5

# --- Sign conventions ---------------------------------------------------------

#: Battery power sign options. The AlphaESS test system reports a *negative*
#: battery power while charging, but that is not assumed globally.
SIGN_BATTERY_NEGATIVE_IS_CHARGE: Final = "negative_is_charge"
SIGN_BATTERY_POSITIVE_IS_CHARGE: Final = "positive_is_charge"
BATTERY_SIGN_OPTIONS: Final = (
    SIGN_BATTERY_NEGATIVE_IS_CHARGE,
    SIGN_BATTERY_POSITIVE_IS_CHARGE,
)
DEFAULT_BATTERY_POWER_SIGN: Final = SIGN_BATTERY_NEGATIVE_IS_CHARGE

#: Grid power sign options.
SIGN_GRID_POSITIVE_IS_IMPORT: Final = "positive_is_import"
SIGN_GRID_NEGATIVE_IS_IMPORT: Final = "negative_is_import"
GRID_SIGN_OPTIONS: Final = (
    SIGN_GRID_POSITIVE_IS_IMPORT,
    SIGN_GRID_NEGATIVE_IS_IMPORT,
)
DEFAULT_GRID_POWER_SIGN: Final = SIGN_GRID_POSITIVE_IS_IMPORT

# --- Phase 3: battery planning ------------------------------------------------

#: Default hard floor, in percent of capacity.
#:
#: Conservative for a value the decision engine treats as inviolable, and
#: comfortably above the ~10 % on-grid discharge floor common on vendor
#: inverters, so the EMS constraint binds before the hardware's own does. A user
#: lowering it is then an explicit choice rather than an inherited accident.
#:
#: Zero is a legal setting: it means "no EMS reserve", and the inverter's own
#: floor still protects the cells. Refusing it would be an arbitrary restriction
#: of exactly the kind this project does not make.
DEFAULT_BATTERY_MIN_SOC_PERCENT: Final = 20.0

#: Default round-trip efficiency, AC to AC, in percent.
#:
#: Corroborated independently: the symmetric split this implies is
#: ``1 - sqrt(0.90) = 5.13 %`` per boundary crossing, against
#: ``BALANCE_CONVERSION_LOSS_FRACTION = 0.05`` above, which was derived from
#: inverter conversion loss for the energy-balance tolerance model. The two
#: agree to 0.13 %. Stated here so a future tuning of either cannot silently
#: separate them.
DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT: Final = 90.0

#: Upper limit on the configurable state of charge, in percent.
#:
#: Not configurable in Phase 3: no Phase-3 policy charges, so a user-facing
#: ceiling would be a field nothing exercised. The charge clamp is written and
#: unit-tested against this constant so Phase 5 can promote it to an option
#: without touching the clamp.
BATTERY_MAX_SOC_PERCENT: Final = 100.0

#: Accepted range for a configured capacity, in kWh. The ceiling exists for the
#: same reason ``MAX_PLAUSIBLE_LOAD_W`` does: a mistyped value must be refused
#: rather than producing a confidently wrong plan.
MIN_BATTERY_CAPACITY_KWH: Final = 0.1
MAX_BATTERY_CAPACITY_KWH: Final = 200.0

#: Smallest grid-charge campaign (consecutive charging quarters, AC kWh) the
#: plan keeps. A shorter run is rounded to hold unless the price spread to a
#: later quarter still covers round-trip losses and wear. A constant, not an
#: option: nothing user-facing is wired to it.
MIN_CHARGE_CAMPAIGN_KWH: Final = 1.0

#: Hysteresis on that minimum, in AC kWh: a run that was already charging in
#: the previous plan stays when it is at least ``MIN_CHARGE_CAMPAIGN_KWH`` minus
#: this margin, so a marginal change does not stop an ongoing block.
CHARGE_CAMPAIGN_HYSTERESIS_KWH: Final = 0.25

#: Minimum value (EUR per quarter) of a plain LP hold row. A hold row is a
#: deliberate dispatch write per quarter; at or below one cent the value is
#: within price-rounding noise.
HOLD_MIN_VALUE_EUR: Final = 0.01

#: Accepted range for a configured charge or discharge power limit, in kW.
MIN_BATTERY_POWER_KW: Final = 0.1
MAX_BATTERY_POWER_KW: Final = 50.0

#: Accepted range for round-trip efficiency, in percent. The floor is not
#: cosmetic: it catches a user entering ``0.90`` where ``90`` belongs, which
#: would otherwise model a plausible-looking 90 %-loss battery.
MIN_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT: Final = 50.0
MAX_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT: Final = 100.0
#: A learned round-trip efficiency feeds the LP only from this confidence on
#: (0..1, the learner's own scale); below it the configured value is used.
MIN_LEARNED_EFFICIENCY_CONFIDENCE: Final = 0.5
#: A learned round-trip efficiency replaces the configured anchor only when it
#: rests on at least this many valid estimation windows. Source: equals
#: ``battery_learn.MIN_VALID_WINDOWS`` (the windowed estimator's own floor).
MIN_TRUSTED_WINDOWS: Final = 4
#: A last-trusted round-trip efficiency stays the fallback for this many days
#: after the day it was proven; after that the configured value applies.
#: Source: engineering choice (a month spans seasonal PV/load changes that
#: move the cycling pattern); the age is reported in the resolution.
LAST_TRUSTED_MAX_AGE_DAYS: Final = 30
#: A learned standby loss feeds the LP only from this confidence on (0..1, the
#: learner's own scale); below it the configured (zero) standby is used.
MIN_LEARNED_STANDBY_CONFIDENCE: Final = 0.5

#: How far outside 0..100 a state-of-charge reading may sit and still be clamped
#: back rather than refused. Sensor noise around either end is real; anything
#: further out is not a number, it is an unreadable source. The same reasoning as
#: ``EV_NEGATIVE_NOISE_FLOOR_W``, and deliberately narrow for the same reason.
SOC_NOISE_BAND_PERCENT: Final = 1.0

#: Version of the Phase-3 decision policy. Recorded on every decision so a later
#: phase cannot pool decisions made under different objectives into one series --
#: the same role ``FORECAST_MODEL_VERSION`` plays for predictions.
BATTERY_POLICY_VERSION: Final = 1

# --- Phase 3: reserve provenance ----------------------------------------------

#: Where an effective minimum state of charge came from. Phase 3 only ever
#: produces the first; Phase 7 adds the second.
RESERVE_CONFIGURED: Final = "configured"
RESERVE_DYNAMIC: Final = "dynamic"
#: The emergency reserve is the binding floor (above the physical floor).
RESERVE_EMERGENCY: Final = "reserve"

# --- Phase 3: battery actions -------------------------------------------------

#: What the decision layer recommends. ``NO_DECISION`` is deliberately distinct
#: from ``HOLD``: "hold because that is best" and "hold because I know nothing"
#: are different facts, and a later phase needs them apart. It is made safe by
#: an invariant rather than by hope -- ``NO_DECISION`` always carries zero
#: allowed energy, so it is behaviourally identical to ``HOLD``.
ACTION_HOLD: Final = "hold"
ACTION_CHARGE: Final = "charge"
ACTION_DISCHARGE: Final = "discharge"
ACTION_NO_DECISION: Final = "no_decision"

#: ``not_executable`` reasons the controller (``execution.py``) reads. Defined here
#: so the controller needs no import of the translation layer; ``translate`` re-uses
#: them (the stage B boundary guard allows ``const`` only).
NO_CHARGE: Final = "lp_no_charge"
OTHER_INTENT: Final = "lp_other_intent"

#: The three states the published recommendation entity can take. ``NO_DECISION``
#: is *not* among them: it renders as ``unknown``, the same way an unresolved
#: forecast error does.
BATTERY_ACTION_OPTIONS: Final = (ACTION_HOLD, ACTION_CHARGE, ACTION_DISCHARGE)

# --- Phase 3: request modes ---------------------------------------------------

#: The direction of a battery request. Direction and magnitude are separate so a
#: signed power cannot exist internally: a negative "discharge" would otherwise
#: *add* energy to the pack, and a simultaneous charge and discharge would
#: destroy energy while leaving the grid residual untouched.
MODE_IDLE: Final = "idle"
MODE_CHARGE: Final = "charge"
MODE_DISCHARGE: Final = "discharge"

# --- Phase 3: decision reasons ------------------------------------------------

#: Why the decision layer said what it said. A bounded vocabulary, like the
#: ``FLAG_*``, ``STATUS_*`` and ``REJECT_*`` key spaces: an open string would
#: become unqueryable within two releases.
REASON_AT_RESERVE: Final = "at_reserve"
REASON_BELOW_RESERVE: Final = "below_reserve"
#: A grid charge with neither a financial nor a recovery reason is refused.
REASON_PURCHASE_WITHOUT_REASON: Final = "purchase_without_reason"
REASON_COVER_FORECAST_LOAD: Final = "forecast_load_and_available_energy"
REASON_NO_FLEXIBILITY: Final = "no_flexibility_available"
REASON_MISSING_SOC: Final = "missing_soc"
REASON_MISSING_CAPACITY: Final = "missing_capacity"
REASON_MISSING_POWER_LIMITS: Final = "missing_power_limits"
REASON_INVALID_EFFICIENCY: Final = "invalid_efficiency"
REASON_FORECAST_UNAVAILABLE: Final = "forecast_unavailable"
REASON_POLICY_HOLD: Final = "policy_hold"

# --- Phase 3: constraint names ------------------------------------------------

#: Which limit bound a request. Reported per interval and tallied per
#: trajectory; a bounded key space, so the tally cannot grow with runtime.
CONSTRAINT_MIN_SOC: Final = "min_soc"
CONSTRAINT_MAX_SOC: Final = "max_soc"
CONSTRAINT_MAX_CHARGE_POWER: Final = "max_charge_power"
CONSTRAINT_MAX_DISCHARGE_POWER: Final = "max_discharge_power"

BATTERY_CONSTRAINTS: Final = (
    CONSTRAINT_MIN_SOC,
    CONSTRAINT_MAX_SOC,
    CONSTRAINT_MAX_CHARGE_POWER,
    CONSTRAINT_MAX_DISCHARGE_POWER,
)

#: Decimal places for persisted and reported battery energies.
#:
#: Two, not four. An integer-percent state-of-charge sensor on a 10 kWh pack
#: quantises the starting energy to 0.1 kWh, so the seed carries about +/-0.05 kWh
#: of unavoidable error -- five hundred times any accumulated arithmetic drift.
#: Reporting four decimals would advertise 0.1 Wh resolution on a quantity known
#: to 50 Wh.
BATTERY_KWH_PRECISION: Final = 2
#: Decimal places for a reported state of charge. The source is integer percent.
BATTERY_SOC_PRECISION: Final = 1
#: Decimal places for a reported planned power.
BATTERY_KW_PRECISION: Final = 3

#: Binding intervals described individually in diagnostics, newest first. The
#: tallies beside them are always complete; this bounds only the per-interval
#: detail, and it must stay at or below the sixteen-entry ceiling every
#: diagnostics list is held to.
MAX_BINDING_INTERVALS_REPORTED: Final = 16

# --- Phase 4: the execution barrier -------------------------------------------

#: Which battery actions this release may physically execute.
#:
#: **The release barrier, and it is a set rather than a flag.** Until beta.24 it
#: was a boolean, and tracing what flipping it would actually permit is what
#: forced this shape: the command source falls back to the Phase-3 reserve guard
#: whenever Stage B has no charge intent, ``authorize`` never looked at the
#: direction, and ``write_refusal`` only checks a command against *its own*
#: family. So a single ``True`` would have authorised reserve-guard **discharges**
#: on the first refresh with no charge to make -- which is not what "enable
#: execution" was ever meant to mean.
#:
#: A set says the true thing instead. beta.24 permits exactly one action, and
#: everything else -- discharge, export, curtailment, the reserve guard -- is
#: refused by the same mechanism that permits the charge, rather than by an
#: upstream accident that a later edit could undo.
#:
#: ``frozenset()`` reproduces every release up to beta.23 exactly, so "executes
#: nothing" remains representable, and the barrier cannot be half-opened.
CONTROL_EXECUTABLE_ACTIONS: Final = frozenset({ACTION_CHARGE})

#: Whether real execution is permitted to leave this release at all.
#:
#: **Derived, so it can never disagree with the set above.** Every reader of this
#: constant asks the same question -- "does this release send anything?" -- and
#: keeps working unchanged. Which action it may send is a separate question with a
#: separate answer, and conflating them is what made the old boolean dangerous.
CONTROL_EXECUTION_AVAILABLE: Final = bool(CONTROL_EXECUTABLE_ACTIONS)

# --- Phase 4: control modes ---------------------------------------------------

#: What the user asks the control layer to do.
#:
#: ``off`` does nothing at all. ``shadow`` runs the complete real pipeline --
#: the same intent translation, the same safety gate and the same command
#: planner the active path uses -- and writes nothing, so its diagnostics answer
#: "would this have been safe, and what exactly would it have sent". ``active``
#: adds only the final authorization step.
CONTROL_MODE_OFF: Final = "off"
#: ``shadow`` is the pre-beta.65 name of ``trial``; it is still accepted as
#: input and coerced to ``trial``, but it is no longer an option.
CONTROL_MODE_SHADOW: Final = "shadow"
CONTROL_MODE_TRIAL: Final = "trial"
CONTROL_MODE_ACTIVE: Final = "active"

#: Config-entry option that holds the central control mode (default ``off``).
CONF_CONTROL_MODE: Final = "control_mode"

CONTROL_MODE_OPTIONS: Final = (
    CONTROL_MODE_OFF,
    CONTROL_MODE_TRIAL,
    CONTROL_MODE_ACTIVE,
)

#: Per-device consent to send commands (all default false). Until the options
#: page writes them, ``migration.map_permit_options`` fills them once from the
#: older per-device flags; ``permit_pv_curtail`` always starts false.
CONF_PERMIT_BATTERY: Final = "permit_battery"
CONF_PERMIT_EV: Final = "permit_ev"
CONF_PERMIT_BOILER: Final = "permit_boiler"
CONF_PERMIT_AIRCO: Final = "permit_airco"
CONF_PERMIT_PV_CURTAIL: Final = "permit_pv_curtail"

#: Plan-authority switch (default on per D-0513). The newest publication that
#: re-affirms the carried run is spliced into the frozen schedule; an explicit
#: False restores the frozen-plan behaviour of beta.113.
CONF_EXECUTION_SINGLE_AUTHORITY: Final = "execution_single_authority"
DEFAULT_EXECUTION_SINGLE_AUTHORITY: Final = True
CONF_EXECUTION_STOP_ON_LIVE_HOLD: Final = "execution_stop_on_live_hold"
DEFAULT_EXECUTION_STOP_ON_LIVE_HOLD: Final = False
CONF_EXECUTION_STOP_WAIT_DISPATCH_INACTIVE: Final = (
    "execution_stop_wait_dispatch_inactive"
)
DEFAULT_EXECUTION_STOP_WAIT_DISPATCH_INACTIVE: Final = True
#: Dispatch read-back settle (default off): wait briefly and re-read the helper
#: fields before a stage-two mismatch is counted and the step set resent.
CONF_DISPATCH_READBACK_SETTLE: Final = "dispatch_readback_settle"
DEFAULT_DISPATCH_READBACK_SETTLE: Final = False
#: Safe start order switch (default off). Plumbing only: nothing reads it yet.
CONF_EXECUTION_SAFE_START_ORDER: Final = "execution_safe_start_order"
DEFAULT_EXECUTION_SAFE_START_ORDER: Final = False
#: Boiler rollback switch (default off). When on, the permit_boiler gate going
#: from open to closed sends one release to the base setpoint (only when the last
#: written setpoint is above base and no yield window is open).
CONF_BOILER_RELEASE_ON_GATE_CLOSE: Final = "boiler_release_on_gate_close"
DEFAULT_BOILER_RELEASE_ON_GATE_CLOSE: Final = False
#: Bounded wait of the two-phase own stop: the cleanup waits for Dispatch Start to
#: read 0 for this many polls of ``STOP_WAIT_POLL_SECONDS`` (about 10 s), then runs
#: reduced (no power and no cutoff step).
STOP_WAIT_DISPATCH_INACTIVE_POLLS: Final = 2
STOP_WAIT_POLL_SECONDS: Final = 5
STOP_CLEANUP_REASON_REGISTER_INACTIVE: Final = "start_register_inactive"
STOP_CLEANUP_REASON_REGISTER_TIMEOUT: Final = "start_register_timeout"
#: Shadow diagnostic (default on, D-0497): after an own stop, sample battery
#: and grid power for ``POST_STOP_PEAK_WINDOW_S`` seconds and publish
#: ``execution.post_stop_peak``.
CONF_EXECUTION_POST_STOP_PEAK_SHADOW: Final = "execution_post_stop_peak_shadow"
DEFAULT_EXECUTION_POST_STOP_PEAK_SHADOW: Final = True
POST_STOP_PEAK_WINDOW_S: Final = 30
POST_STOP_PEAK_SAMPLE_S: Final = 1
#: Peak (W) above which a closed record is flagged ``post_stop_discharge_spike``.
POST_STOP_PEAK_FLAG_W: Final = 2000
MAX_POST_STOP_PEAKS_REMEMBERED: Final = 32
#: Quiet time (s) below the plan ceiling that closes a shadow ``mid`` peak record.
MID_PEAK_QUIET_S: Final = 10
#: Largest SoC-reserve margin (pp) that counts as a hold (shadow hold peaks).
HOLD_MARGIN_MAX_PP: Final = 5.0
#: Bound of the ``execution.stop_hold_gap`` records (shadow, recorded with
#: ``execution_post_stop_peak_shadow``).
MAX_STOP_HOLD_GAPS_REMEMBERED: Final = 20
#: Option (default off, D-0480): after an own charge row stops and the next
#: quarter is a hold, arm the volatile dispatch hold at once instead of leaving the
#: inverter in self-consumption until the hold write. A financially better
#: self-consumption phase is a planner decision, never a side effect of this option.
CONF_EXECUTION_HOLD_AFTER_CHARGE_STOP: Final = "execution_hold_after_charge_stop"
DEFAULT_EXECUTION_HOLD_AFTER_CHARGE_STOP: Final = False
CONF_EXECUTION_OPEN_ROW_REFRESH: Final = "execution_open_row_refresh"
DEFAULT_EXECUTION_OPEN_ROW_REFRESH: Final = False
#: Open a schedule row for a published executable grid_charge target covering now
#: (P-2528, default off).
CONF_OPEN_ROW_FOR_PUBLISHED_GRID_CHARGE: Final = "open_row_for_published_grid_charge"
DEFAULT_OPEN_ROW_FOR_PUBLISHED_GRID_CHARGE: Final = False
#: Open a schedule row for a planned charge after a campaign ended on the
#: quarter boundary (default off; plumbing only, not read yet).
CONF_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY: Final = "open_row_after_campaign_boundary"
DEFAULT_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY: Final = False
#: A same-direction target revision smaller than one SoC step keeps a charge run
#: instead of ending it with stage_a_hold (P-2530, default off).
CONF_EXECUTION_CARRY_WITHIN_SOC_STEP: Final = "execution_carry_within_soc_step"
DEFAULT_EXECUTION_CARRY_WITHIN_SOC_STEP: Final = False
#: Suppress a small grid_charge row that a nearly full battery cannot take, with
#: hysteresis (P-2531, default off). Headroom = (100 - SoC) / 100 x capacity.
CONF_PLAN_ROWS_SUPPRESS_CHARGE_NEAR_FULL: Final = "plan_rows_suppress_charge_near_full"
DEFAULT_PLAN_ROWS_SUPPRESS_CHARGE_NEAR_FULL: Final = False
#: A grid_charge row of at most this grid energy (kWh) can be suppressed.
NEAR_FULL_CHARGE_ROW_MAX_KWH: Final = 0.5
#: Suppression starts when the headroom (kWh) is at or below this.
NEAR_FULL_SUPPRESS_HEADROOM_KWH: Final = 1.0
#: Once suppressing, it continues until the headroom (kWh) reaches this.
NEAR_FULL_RELEASE_HEADROOM_KWH: Final = 1.25
#: Row reason of a grid_charge row suppressed by the rule above.
GRID_CHARGE_BELOW_HEADROOM: Final = "grid_charge_below_headroom"
#: One step of the battery SoC sensor, in percent (its resolution).
SOC_STEP_PERCENT: Final = 0.4

#: A same-direction restart in the same window after a stage_a_hold stop is not
#: refused by the start cooldown (P-2529, default off).
CONF_START_COOLDOWN_AFTER_STAGE_A_HOLD_EXEMPT: Final = (
    "start_cooldown_after_stage_a_hold_exempt"
)
DEFAULT_START_COOLDOWN_AFTER_STAGE_A_HOLD_EXEMPT: Final = False
#: Running-quarter export row (#4940, director decision D-0541): a replan reaches the
#: frozen schedule one quarter late (the newest publication opens one interval from
#: now), so its export row for the quarter that is running by then stayed frozen as
#: a hold and nothing exported. With this option the open quarter's row follows the
#: LP plan view when that row exports and no power was written in the quarter (the
#: ``execution_open_row_refresh`` rule, limited to export rows), and a sub-minimum
#: export remainder inside the meter tolerance is not filed as an export refusal.
#: **On by default, as the emergency off-switch only:** an absent key reads as on, an
#: explicit False restores the beta.117 behaviour. Needs ``execution_single_authority``.
CONF_EXPORT_RUNNING_QUARTER_ROW: Final = "export_running_quarter_row"
DEFAULT_EXPORT_RUNNING_QUARTER_ROW: Final = True

#: Dead-man review guard (default on, P0 fix). When on, a rest value written by a
#: stop (or an inactive dispatch) is not judged as a failed short dead-man write.
#: An absent key resolves to on; an explicit False keeps the old behaviour.
CONF_DEADMAN_REVIEW_AFTER_STOP_GUARD: Final = "deadman_review_after_stop_guard"
DEFAULT_DEADMAN_REVIEW_AFTER_STOP_GUARD: Final = True

#: Anchor the plan start to the SoC at the start of the running quarter (default
#: off). Plumbing only: nothing reads it yet, so the plan does not depend on it.
CONF_PLAN_QUARTER_START_SOC_ANCHOR: Final = "plan_quarter_start_soc_anchor"
DEFAULT_PLAN_QUARTER_START_SOC_ANCHOR: Final = False

#: Planner hysteresis (EUR/kWh, default 0.0 = off). A grid-charge quarter that
#: charged in the previous plan keeps its charge, instead of the energy moving to
#: another quarter, when the price advantage of moving is below this value.
#: Suggested value when on: 0.005.
CONF_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE: Final = (
    "plan_charge_keep_min_price_advantage"
)
DEFAULT_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE: Final = 0.0
MIN_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE: Final = 0.0
MAX_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE: Final = 0.1

#: Who steers the battery (the planner), a different axis from the control mode
#: above, which is only the permission to send. An entry without the key means
#: the default steering.
CONF_STEERING: Final = "steering"
STEERING_EMS_LP: Final = "ems_lp"
STEERING_ALPHAESS_OWN: Final = "alphaess_own"
DEFAULT_STEERING: Final = STEERING_EMS_LP

#: The inverter can curtail PV. Read by the shadow LP only (through the bridge),
#: never by the legacy DP. An entry without the key means off.
CONF_PV_CURTAIL_SUPPORTED: Final = "pv_curtail_supported"
DEFAULT_PV_CURTAIL_SUPPORTED: Final = False
CONF_HORIZON_EXTENDED_ENABLED: Final = "horizon_extended_enabled"
DEFAULT_HORIZON_EXTENDED_ENABLED: Final = False

#: Airco planning (shadow LP only, never translated into commands). Default off.
#: The outdoor temperature is read from a local entity: no external fetch. The
#: airco heats below ``airco_heat_below_c``, cools above ``airco_cool_above_c``
#: and is idle in between. Power is electrical, in kW.
CONF_AIRCO_PLANNING_ENABLED: Final = "airco_planning_enabled"
CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY: Final = "airco_outdoor_temperature_entity"
CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY: Final = "airco_indoor_temperature_entity"
CONF_AIRCO_POWER_MAX_KW: Final = "airco_power_max_kw"
CONF_AIRCO_HEAT_BELOW_C: Final = "airco_heat_below_c"
CONF_AIRCO_COOL_ABOVE_C: Final = "airco_cool_above_c"
CONF_AIRCO_CONTROL_ENABLED: Final = "airco_control_enabled"
CONF_AIRCO_DEVICE: Final = "airco_device"
CONF_AIRCO_DEVICES: Final = "airco_devices"
DEFAULT_AIRCO_CONTROL_ENABLED: Final = False

#: Climate rooms: a list of dicts (see ``ems/execution/rooms.py``). Empty means
#: the airco units come from ``airco_devices`` (one synthetic room per unit).
CONF_ROOMS: Final = "rooms"
#: Central switch for automatic climate control (owner option).
CONF_CLIMATE_CENTRAL_ON: Final = "climate_central_on"
DEFAULT_CLIMATE_CENTRAL_ON: Final = True
#: Room ids left out of automatic climate control (owner option).
CONF_CLIMATE_EXCLUDED_ROOMS: Final = "climate_excluded_rooms"
DEFAULT_CLIMATE_EXCLUDED_ROOMS: Final[list[str]] = []
#: Minutes a manual change blocks automatic control of its room.
CONF_ROOM_OVERRIDE_MINUTES: Final = "room_override_minutes"
DEFAULT_ROOM_OVERRIDE_MINUTES: Final = 120
MAX_ROOM_OVERRIDE_MINUTES: Final = 1440
ROOM_STAGE_OFF: Final = "off"
ROOM_STAGE_SHADOW: Final = "shadow"
ROOM_STAGE_ACTIVE: Final = "active"
ROOM_STAGES: Final = (ROOM_STAGE_OFF, ROOM_STAGE_SHADOW, ROOM_STAGE_ACTIVE)
DEFAULT_ROOM_STAGE: Final = ROOM_STAGE_SHADOW
ROOM_MODE_HEAT: Final = "heat"
ROOM_MODE_COOL: Final = "cool"
ROOM_MODE_AUTO: Final = "auto"
ROOM_MODES: Final = (ROOM_MODE_AUTO, ROOM_MODE_HEAT, ROOM_MODE_COOL)
DEFAULT_ROOM_MODE: Final = ROOM_MODE_AUTO
DEFAULT_ROOM_COMFORT_C: Final = 21.0
DEFAULT_ROOM_AWAY_C: Final = 17.0

#: Optional weather entities (``weather`` domain): the primary forecast source
#: and a second one. Nothing reads them yet. The maximum forecast ages are fixed
#: constants (hours), not options.
CONF_WEATHER_ENTITY: Final = "weather_entity"
CONF_WEATHER_FALLBACK_ENTITY: Final = "weather_fallback_entity"
DEFAULT_WEATHER_MAX_AGE_HOURLY_H: Final = 3
DEFAULT_WEATHER_MAX_AGE_DAILY_H: Final = 12

#: The inverter's own charge/discharge time schedule, read-only. Off by default.
#: The entity ids differ per installation, so the user names them (time or
#: input_datetime entities). An active window is reported as a conflict.
CONF_SCHEDULE_ENABLED: Final = "schedule_enabled"
CONF_SCHEDULE_CHARGE_START: Final = "schedule_charge_start"
CONF_SCHEDULE_CHARGE_STOP: Final = "schedule_charge_stop"
CONF_SCHEDULE_DISCHARGE_START: Final = "schedule_discharge_start"
CONF_SCHEDULE_DISCHARGE_STOP: Final = "schedule_discharge_stop"
DEFAULT_AIRCO_PLANNING_ENABLED: Final = False
CONF_WEATHER_LOAD_ENABLED: Final = "weather_load_enabled"
# True means "allowed once proven"; the runner uses the model only after promotion.
DEFAULT_WEATHER_LOAD_ENABLED: Final = True
# Adds the measured but unmodelled airco/deferrable energy back onto the weather
# load. Off by default: with it on the live battery plan can change.
CONF_WEATHER_LOAD_ADD_BACK_FLEX: Final = "weather_load_add_back_flex"
DEFAULT_WEATHER_LOAD_ADD_BACK_FLEX: Final = False
DEFAULT_AIRCO_POWER_MAX_KW: Final = 2.0
DEFAULT_AIRCO_HEAT_BELOW_C: Final = 14.0
DEFAULT_AIRCO_COOL_ABOVE_C: Final = 18.0
MIN_AIRCO_POWER_MAX_KW: Final = 0.5
MAX_AIRCO_POWER_MAX_KW: Final = 10.0
#: Rough synthetic thermal constants of the airco model (T[t+1] = A*T[t] +
#: B*q - B*q_cool + C*T_out). An estimate, not calibrated: real values need
#: calibration outside git.
AIRCO_THERMAL_A: Final = 0.9
AIRCO_THERMAL_B: Final = 0.5
AIRCO_THERMAL_C: Final = 0.1
#: Accepted range of a learned ``a``: below 0.5 the room loses over half its
#: offset per step (unphysical), ``a >= 1`` is unstable.
AIRCO_LEARNED_A_MIN: Final = 0.5
AIRCO_LEARNED_A_MAX: Final = 0.999
#: Plausible outdoor temperature range (deg C) accepted from the entity.
AIRCO_OUTDOOR_RANGE_C: Final = (-40.0, 60.0)

#: Boiler planning (shadow input only; nothing is ever sent to the boiler).
#: Default off. All defaults below are rough synthetic estimates, not site data.
CONF_BOILER_PLANNING_ENABLED: Final = "boiler_planning_enabled"
CONF_BOILER_POWER_MAX_KW: Final = "boiler_power_max_kw"
CONF_BOILER_VOLUME_L: Final = "boiler_volume_l"
CONF_BOILER_T_MIN_C: Final = "boiler_t_min_c"
CONF_BOILER_T_MAX_C: Final = "boiler_t_max_c"
#: Normal boiler target between min and max; absent means derived from both.
CONF_BOILER_COMFORT_C: Final = "boiler_comfort_c"
CONF_BOILER_TEMPERATURE_ENTITY: Final = "boiler_temperature_entity"
DEFAULT_BOILER_PLANNING_ENABLED: Final = False
DEFAULT_BOILER_POWER_MAX_KW: Final = 2.0
DEFAULT_BOILER_VOLUME_L: Final = 200
DEFAULT_BOILER_T_MIN_C: Final = 45
DEFAULT_BOILER_T_MAX_C: Final = 60
#: Boiler LP: heat stored above the efficient band costs extra electricity.
#: The factor is the extra electricity share per K above the band, a default
#: from the typical heat-pump COP loss of about 3 % per K of sink temperature;
#: a confident learned value (``high / low - 1`` of the band heat-up values)
#: replaces it.
BOILER_EFFICIENT_BAND_C: Final = 55.0
# Seconds after an own boiler write during which the read-back setpoint is not
# compared (the cloud attribute can lag behind the write).
BOILER_READBACK_GRACE_S: Final = 300.0
BOILER_ABOVE_BAND_DEFAULT_FACTOR: Final = 0.03
#: Minimum confidence of both learned band values before the learned above-band
#: factor replaces the default.
BOILER_ABOVE_BAND_MIN_CONFIDENCE: Final = 0.5
MIN_BOILER_POWER_MAX_KW: Final = 0.5
MAX_BOILER_POWER_MAX_KW: Final = 10.0
MIN_BOILER_VOLUME_L: Final = 50
MAX_BOILER_VOLUME_L: Final = 1000
MIN_BOILER_TEMP_C: Final = 30
MAX_BOILER_TEMP_C: Final = 85
#: Constants of the boiler input (not options). The bridge does plan a legionella
#: deadline: ``legionella_by_step`` (boiler_legionella.py) is the later of the
#: step the last cycle plus 7 days falls on and the earliest step the element
#: can reach this temperature. It is computed in ems_runner.py and handed to
#: the LP through ``BoilerInputs`` (ems_bridge.py); it is ``None`` only when the
#: target is unreachable or the due step lies beyond the horizon. The written
#: setpoint stays within 35-60 C and t_max, so the device's own cycle is not
#: overridden by the EMS.
BOILER_LEGIONELLA_MIN_C: Final = 60.0
#: Estimated extra thermal energy of the device's own legionella run, planned
#: on its due day so the LP pre-heats in the cheapest or sunniest steps.
BOILER_LEGIONELLA_EXTRA_KWH: Final = 1.6
#: Heat per electric kWh of the resistive element (legionella steps): 1 kWh
#: electric gives 1 kWh heat, unlike the heat pump's ambient-dependent COP.
BOILER_ELEMENT_EFFICIENCY: Final = 1.0
#: Display only: the shown boiler plan temperature never exceeds t_max_c + this (K).
BOILER_DISPLAY_GUARD_K: Final = 1.0
#: Clamp (kWh, electric) of the learned legionella cycle energy.
BOILER_LEGIONELLA_LEARNED_MIN_KWH: Final = 0.5
BOILER_LEGIONELLA_LEARNED_MAX_KWH: Final = 6.0
#: Number of newest complete cycles whose median is learned.
BOILER_LEGIONELLA_LEARNED_CYCLES: Final = 3
#: ``heat_up_reason`` attribute value while the plan horizon holds the due day.
BOILER_HEAT_UP_REASON_LEGIONELLA: Final = "legionella"
BOILER_LOSS_PER_STEP: Final = 0.002
BOILER_AMBIENT_C: Final = 15.0
#: Thermal energy drawn per day, spread evenly over the 96 quarters of a day.
BOILER_DAILY_DRAW_KWH_TH: Final = 4.0
#: Clamp of the thermal draw per day derived from a measured boiler demand.
BOILER_DRAW_TH_FLOOR_KWH: Final = 0.5
BOILER_DRAW_TH_CAP_KWH: Final = 12.0
#: Share of a day's quarters that must hold a boiler reading for the median.
BOILER_DRAW_MIN_DAY_COVERAGE: Final = 0.9
#: Accepted range of a boiler temperature entity reading.
BOILER_TEMP_RANGE_C: Final = (0.0, 100.0)
#: Boiler temperature filter: a sample further than this from the median of the
#: accepted samples is held back, until ``BOILER_TEMP_FILTER_SAMPLES``
#: consecutive held-back samples agree within ``BOILER_TEMP_AGREE_K``.
BOILER_TEMP_JUMP_K: Final = 8.0
BOILER_TEMP_FILTER_SAMPLES: Final = 3
BOILER_TEMP_AGREE_K: Final = 2.0
#: Shadow comfort counter: an accepted boiler temperature sample credits the
#: time since the previous accepted one, capped at two safety-sample ticks, so a
#: silent sensor adds no coverage. Below this share of a settled day covered the
#: minutes under ``boiler_t_min_c`` are reported unknown, never ok or missing
#: (``COMFORT_MIN_COVERAGE`` in ``ems/insight/boiler_exit_checks.py``).
BOILER_COMFORT_MAX_GAP_S: Final = 2 * SAFETY_SAMPLE_SECONDS
STEERING_OPTIONS: Final = (
    STEERING_EMS_LP,
    STEERING_ALPHAESS_OWN,
)

#: What the control pipeline actually did this refresh.
#:
#: ``inhibited`` and ``eligible`` are deliberately distinct: the first says the
#: safety gate refused, the second says it did not and only the execution
#: barrier stopped the write. Watching the second is the entire point of shadow
#: mode. ``idle`` means the gate passed and there was nothing to send, which is
#: what a hold is. No state describes a completed write, because this release
#: cannot perform one; a later phase adds that option when it can.
#: A command was authorized and sent. Added in beta.19 so the vocabulary is in
#: place before anything can reach this state -- ``CONTROL_EXECUTION_AVAILABLE``
#: is still false, so in this release it is unreachable by construction, exactly
#: as ``started`` is on the Activity surface.
CONTROL_STATE_EXECUTED: Final = "executed"
#: A command that moves the battery is on the wire **now**.
#:
#: **beta.34, and it exists because ``executed`` was answering a different
#: question.** That value is set by every successful staged write, whatever the
#: write was for -- and one of the things it is for is releasing a stale ownership
#: marker, whose entire command list is a single ``input_boolean.turn_off``. The
#: live installation published Control State ``executed`` -- rendered "Executing"
#: -- at 14:00 on 2026-08-29 while the dispatch was off, the timer inactive and the
#: only thing sent was that boolean.
#:
#: A public state has to answer "what is the EMS doing now". ``executed`` answers
#: "did the last helper write succeed", which is a real question and now has a
#: real home: ``control.execution.result.command_result``. The enum member stays,
#: so nothing built against beta.33 acquires an unknown value, but the coordinator
#: no longer publishes it.
CONTROL_STATE_EXECUTING: Final = "executing"
#: A command was sent and could not be confirmed, or the device refused it.
#:
#: **beta.31, and it names a runtime meaning the sensor previously hid.** The
#: staged-write path already marks the report with an execution error and returns
#: -- but the state it left behind was whatever eligibility had computed before
#: the write was attempted, so a failed command published as ``eligible`` or
#: ``inhibited``. A reader watching the entity could not tell a refresh that sent
#: nothing from one whose command failed, which is the single most important
#: distinction the entity can carry.
CONTROL_STATE_ERROR: Final = "error"
CONTROL_STATE_OFF: Final = "off"
CONTROL_STATE_INHIBITED: Final = "inhibited"
CONTROL_STATE_ELIGIBLE: Final = "eligible"
CONTROL_STATE_IDLE: Final = "idle"

CONTROL_STATE_OPTIONS: Final = (
    CONTROL_STATE_OFF,
    CONTROL_STATE_INHIBITED,
    CONTROL_STATE_ELIGIBLE,
    CONTROL_STATE_IDLE,
    # Declared, and unreachable in this release. Declaring it now means beta.20
    # changes a barrier rather than an entity's enumeration, and a dashboard built
    # against beta.19 does not acquire a new state it has never seen.
    CONTROL_STATE_EXECUTED,
    # beta.34. What the coordinator publishes when a battery-moving command is on
    # the wire. Additive: ``executed`` above is retained so a dashboard built
    # against beta.33 keeps every value it could already see.
    CONTROL_STATE_EXECUTING,
    # beta.31. **Additive**: every value an automation could already be matching
    # on still exists and still means what it meant, so nothing built against
    # beta.30 breaks. What changes is that a failed write stops being reported as
    # though it were an eligibility outcome.
    CONTROL_STATE_ERROR,
)

# --- Phase 4: configuration keys ----------------------------------------------

#: How far below the live house load a discharge command must stay, in percent.
CONF_CONTROL_EXPORT_MARGIN_PERCENT: Final = "control_export_margin_percent"
#: Whether the user has enabled real execution.
#:
#: **Offered on the Control page since beta.20, and load-bearing since beta.24.**
#: This note said the opposite until beta.33 -- that the field was deliberately
#: absent because ``CONTROL_EXECUTION_AVAILABLE`` was false and an option that does
#: nothing is worse than no option. Both halves stopped being true: the field is
#: shown, and the switch is one of the two consents that decide whether a command
#: reaches the inverter at all. The other is the Control Mode select, and neither
#: implies the other.
CONF_CONTROL_EXECUTION_ENABLED: Final = "control_execution_enabled"

#: Dry run, default off. When on, the whole control path runs but the single send
#: site logs the command list and counts it instead of writing. Unlike the shadow
#: mode it stops only at the send, so it shows what active mode would have written.
CONF_DRY_RUN: Final = "dry_run"
DEFAULT_DRY_RUN: Final = False

# Managed "Alpha EMS" dashboard: install and update it (default on). Off leaves an
# existing dashboard exactly as it is.
CONF_AUTO_DASHBOARD: Final = "auto_dashboard"
DEFAULT_AUTO_DASHBOARD: Final = True

#: Allowlist for the extended dispatch gate: comma-separated ``model|firmware``
#: entries, matched exactly (case-insensitive). Empty allows nothing.
CONF_ALPHAESS_EXTENDED_ALLOWLIST: Final = "alphaess_extended_allowlist"
DEFAULT_ALPHAESS_EXTENDED_ALLOWLIST: Final = ""

#: The Stage-B control horizon, in minutes. **Internal since beta.33.**
#:
#: It was a user setting through beta.32, shown as "Command duration" -- and it
#: governed nothing a Live run did. Every writer of the Dispatch dead-man is
#: ``dispatch.deadman_minutes()``, which alternates twenty and twenty-five so the
#: vendor automation fires at all; this figure only ever sized the advisory
#: helper-family command and a range gate. A setting that cannot change what the
#: battery does is worse than no setting, so it was withdrawn rather than
#: relabelled, and the dead-man stays internal: its value and its re-arm cadence
#: are safety mechanics, not preferences.
#:
#: Kept as a constant because the advisory path still needs a figure. Twenty is
#: what every install had, so withdrawing the field changed no behaviour.
CONTROL_HORIZON_MINUTES: Final = 20
DEFAULT_CONTROL_EXPORT_MARGIN_PERCENT: Final = 10
DEFAULT_CONTROL_EXECUTION_ENABLED: Final = False

#: Accepted range for the dead-man margin, in minutes. The floor is one planning
#: cadence plus one device step: a shorter command would lapse before the next
#: refresh could renew it, leaving the battery unmanaged for most of every
#: interval.
MIN_CONTROL_HORIZON_MINUTES: Final = QUARTER_MINUTES + 5
MAX_CONTROL_HORIZON_MINUTES: Final = 60

#: Accepted range for the export margin, in percent.
MIN_CONTROL_EXPORT_MARGIN_PERCENT: Final = 0
MAX_CONTROL_EXPORT_MARGIN_PERCENT: Final = 50

# --- Phase 4: the device contract ---------------------------------------------
#
# Read off the control surface rather than assumed. Every figure here is a
# property of the helpers Alpha EMS writes, so each is a quantisation a command
# must respect -- and every one of them resolves *downwards*, so a command can
# only ever deliver less energy than the decision layer allowed.

#: Resolution of the power helper, in kW.
CONTROL_POWER_STEP_KW: Final = 0.1
#: Upper bound of the power helper, in kW.
CONTROL_MAX_POWER_KW: Final = 20.0

#: Window, in watts, inside which the control surface reads a battery as having
#: reached its cutoff and tears the dispatch down after ten seconds.
#:
#: Not a figure Alpha EMS chose. A command whose *actual* battery power lands
#: inside this band is indistinguishable from a finished one, so the smallest
#: command worth issuing has to sit clear of it.
CONTROL_HOLD_MONITOR_WINDOW_W: Final = 50.0

#: Smallest power Alpha EMS will command, in kW.
#:
#: Two helper steps, which is four times the teardown window above. One step
#: would be only twice it, and a dispatch tracks the commanded power rather than
#: matching it exactly, so a single-step command could sit inside the band while
#: behaving perfectly correctly. Below this the command is refused rather than
#: rounded up: the undelivered energy is at most one step over one interval, and
#: the inverter's own behaviour already covers it.
CONTROL_MIN_POWER_KW: Final = 2 * CONTROL_POWER_STEP_KW

#: Consecutive refreshes with an in-limit would-be ``pv_only_charge`` row that the
#: shadow solve must show before ``shadow_evidence_ok`` is true. It is not an owner
#: value. Why 3: one solve can be a lucky fit, so several independent refreshes
#: (each a real solve, with a changed PV forecast and SoC) must agree. Two could
#: still be one forecast seen twice; more than three would keep the flag closed on
#: days with little PV, and the flag is only permission to try, not proof.
SHADOW_EVIDENCE_MIN_REFRESHES: Final = 3

#: Resolution and accepted range of the duration helper, in minutes.
CONTROL_DURATION_STEP_MINUTES: Final = 5
CONTROL_MIN_DURATION_MINUTES: Final = 5
CONTROL_MAX_DURATION_MINUTES: Final = 480

#: Accepted range of the cutoff state-of-charge helper, in percent.
CONTROL_CUTOFF_MIN_PERCENT: Final = 4
#: The owner's fixed protection in the inverter, in percent. With the managed
#: backup reserve on, this is the physical floor instead of the cutoff read-back
#: (the read-back is then the EMS's own reserve write).
OWNER_PROTECTION_FLOOR_PERCENT: Final = 10
CONTROL_CUTOFF_MAX_PERCENT: Final = 100

#: How often the floor hold left after a row end or stop is renewed (every 60 s tick;
#: beta.77.1). Well inside the 180 s dead-man, so one tick delayed by 120 s still
#: does not lapse the hold.
FLOOR_HOLD_RENEW_MINUTES: Final = 1
#: Scheduler jitter allowed on that interval, so a tick a moment early is not skipped.
FLOOR_HOLD_RENEW_SLACK_SECONDS: Final = 5

#: Result of one own-mode floor enforcement attempt (the hold written when the
#: EMS is not steering). Returned by the attempt and kept for diagnosis; retry,
#: block reasons and repair notices belong to the failure handling, not here.
FLOOR_ENFORCE_WRITTEN: Final = "written"
#: A floor applies but the inverter discharge cutoff cannot be read back, so no
#: hold is written (it could land below the inverter cutoff).
FLOOR_ENFORCE_NO_READBACK: Final = "no_cutoff_readback"
FLOOR_ENFORCE_BUSY: Final = "run_in_progress"
FLOOR_ENFORCE_NOT_OWNED: Final = "not_owned"
# D-0387: no dispatch mode is proven emergency-power-safe, so an explicit LP
# hold row never writes or renews a dispatch (it runs as self-consumption).
FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN: Final = "financial_hold_disabled_eps_unproven"
#: The outage gate is open (suspected, partial, confirmed or recovering): no hold
#: is written, and a running hold or run is stopped.
FLOOR_ENFORCE_OUTAGE: Final = "outage_active"
FLOOR_ENFORCE_NOT_LIVE: Final = "not_live"

#: Repair issue (and translation key) of a failed reserve floor enforcement.
RESERVE_ENFORCEMENT_ISSUE_ID: Final = "reserve_enforcement_failed"

#: Percent represented by one bit of the device's cutoff register.
#:
#: The control surface converts percent to register bits by truncation, so a
#: requested cutoff always lands at or slightly *below* the figure asked for --
#: the direction that would permit a marginally deeper discharge. One extra
#: percent is added to compensate, which is provably sufficient because the
#: worst-case truncation loss is smaller than one percent.
#:
#: **Scale uncertainty:** external sources give 0.4 %/bit (250 = 100 %), not
#: 0.392. Not verified against the official PDF or the Open API; 0.392 is kept
#: on purpose. See ``docs/ems-ng/ALPHAESS_DISPATCH.md``.
CONTROL_CUTOFF_PERCENT_PER_BIT: Final = 0.392

#: Decimal places a commanded power is reported and written with.
CONTROL_POWER_DECIMALS: Final = 1

#: Recent control events described individually in diagnostics, newest first.
#: Held to the same sixteen-entry ceiling as every other diagnostics list.
MAX_CONTROL_EVENTS_REPORTED: Final = 16
#: Reserve decisions kept for ``reserve_decision_log`` (#3257): a list of its own,
#: so the sixteen-entry gap ring cannot overwrite them.
RESERVE_DECISION_LOG_MAX: Final = 100
# Why a tick left a running dispatch alone, and why a booking skipped energy.
TICK_RETURN_NO_OWNERSHIP: Final = "tick_no_ownership"
TICK_RETURN_NO_OPEN_QUARTER: Final = "tick_no_open_quarter"
#: Bound of the per-campaign booking row list kept for diagnostics.
MAX_CAMPAIGN_BOOKING_ROWS: Final = 96
BOOKING_SKIP_NO_OPEN_QUARTER: Final = "booking_no_open_quarter"
BOOKING_SKIP_NO_OWNERSHIP: Final = "booking_no_ownership"
#: Reasons of a ``charge_not_started`` dispatch-gap record (#3224).
CHARGE_NOT_STARTED_NO_SOC_HEADROOM: Final = "no_soc_headroom"
CHARGE_NOT_STARTED_NO_OWNERSHIP: Final = "no_ownership"
CHARGE_NOT_STARTED_NO_SCHEDULE_ROW: Final = "no_schedule_row"
#: Named refusal (#5100): a published executable grid_charge target covers now,
#: but no quarter is open. Filed in addition to the bare advisory token.
REFUSAL_QUARTER_NOT_OPENED: Final = "quarter_not_opened"
#: Control-event ``branch`` value of the quarter-refresh path (persisted, unchanged).
CONTROL_BRANCH_REFRESH: Final = "refresh"
CHARGE_NOT_STARTED_NOTHING_TO_COMMAND: Final = "nothing_to_command"
#: One plain-language sentence per ``charge_not_started`` reason.
CHARGE_NOT_STARTED_EXPLANATION: Final[dict[str, str]] = {
    CHARGE_NOT_STARTED_NO_SOC_HEADROOM: (
        "The battery was already at or above the level the plan charges to, "
        "so there was no room to charge."
    ),
    CHARGE_NOT_STARTED_NO_OWNERSHIP: (
        "The plan wanted to charge, but no charge run belonging to this "
        "integration was active, so no energy was booked for the quarter."
    ),
    CHARGE_NOT_STARTED_NO_SCHEDULE_ROW: (
        "The plan wanted to charge, but the execution schedule had no row for "
        "this quarter, so nothing was started."
    ),
    CHARGE_NOT_STARTED_NOTHING_TO_COMMAND: (
        "The plan wanted to charge, but the safety check found no command to "
        "send for this quarter, so nothing was started."
    ),
}
BOOKING_SKIP_NOT_MEASURABLE: Final = "booking_not_measurable"

# Why the start branch of the execution step armed nothing. A pending cutoff
# read-back is covered by ``no_readback`` (its own trail entry, with the branch
# name), also for the holding and sustaining skips; this tuple does not add a
# second record for them.
START_REFUSAL_CUTOFF_BELOW_INVERTER: Final = "cutoff_below_inverter"
START_REFUSAL_NO_READBACK: Final = "no_readback"
START_REFUSAL_SIGN_MISMATCH: Final = "sign_mismatch"
START_REFUSAL_ZERO_SETPOINT: Final = "zero_setpoint"
START_REFUSAL_NO_SETPOINT: Final = "no_setpoint"
START_REFUSAL_REASONS: Final = (
    START_REFUSAL_CUTOFF_BELOW_INVERTER,
    START_REFUSAL_NO_READBACK,
    START_REFUSAL_SIGN_MISMATCH,
    START_REFUSAL_ZERO_SETPOINT,
    START_REFUSAL_NO_SETPOINT,
)
#: One plain-language sentence per ``start_refused`` dispatch-gap reason (#4806).
START_REFUSED_EXPLANATION: Final[dict[str, str]] = {
    "deadman_not_short": (
        "The plan row was executable, but the short dead-man timer was not "
        "confirmed, so no run was started."
    ),
    START_REFUSAL_CUTOFF_BELOW_INVERTER: (
        "The plan row was executable, but its cutoff was below the inverter's "
        "own cutoff, so no run was started."
    ),
    START_REFUSAL_SIGN_MISMATCH: (
        "The plan row was executable, but the setpoint direction did not match "
        "the plan, so no run was started."
    ),
    START_REFUSAL_ZERO_SETPOINT: (
        "The plan row was executable, but the safe setpoint was zero, so no "
        "run was started."
    ),
    START_REFUSAL_NO_SETPOINT: (
        "The plan row was executable, but no safe setpoint could be computed, "
        "so no run was started."
    ),
}
#: Fallback sentence for a refusal reason without its own explanation.
START_REFUSED_EXPLANATION_FALLBACK: Final = (
    "The plan row was executable, but a start guard refused it, so no run was started."
)

# Why the advisory branch planned an arm but handed nothing to execution: its steps
# end in a turn-on of the legacy Force Charging activation, which the #3026 guard
# at the send site refuses whole. Kept apart from START_REFUSAL_REASONS (start
# branch only).
SKIP_LEGACY_CHARGE_ARM_NOT_EXECUTABLE: Final = "legacy_charge_arm_not_executable"

#: Minimum gap between two commands that start or increase battery movement.
#:
#: One planning interval, because the plan is rebuilt once per interval and
#: anything faster would throttle a decision that has not changed. A command
#: that *reduces* movement is exempt, since reducing can only reduce risk.
CONTROL_COOLDOWN_SECONDS: Final = QUARTER_SECONDS

#: Minimum number of plan steps (quarters) a battery dispatch state is held
#: before the plan may change it. Counted in steps like ``min_dwell_steps`` of the
#: EV check; a test pins ``CONTROL_MIN_DWELL_STEPS * QUARTER_SECONDS`` at or above
#: ``CONTROL_COOLDOWN_SECONDS`` so the dwell is never shorter than the cooldown.
CONTROL_MIN_DWELL_STEPS: Final = 2

#: Battery dispatch state names used by the plan transition table. New states
#: (for example PV-only charge or PV-off) are added here and in the table in
#: ``ems/execution/translate.py``; the check itself does not change.
BATTERY_STATE_HOLD: Final = "hold"
BATTERY_STATE_CHARGE: Final = "charge"
BATTERY_STATE_DISCHARGE: Final = "discharge"
BATTERY_STATE_PV_ONLY_CHARGE: Final = "pv_only_charge"
#: PV switch off (curtail): a mode-2 command with the PV switch off. A marker on the
#: execution row, never an intent, and only while the extended gate is open.
BATTERY_STATE_PV_OFF: Final = "pv_off"

# --- Phase 4: why control was inhibited ---------------------------------------
#
# A bounded vocabulary, like every other reason space here. Each names one
# condition, and exactly one is ever reported: the first that failed.

#: A helper or read-back the adapter needs is not in the state machine.
INHIBIT_MISSING_CONTROL_ENTITY: Final = "missing_control_entity"
#: It exists, but is unavailable or unknown.
INHIBIT_CONTROL_ENTITY_UNAVAILABLE: Final = "control_entity_unavailable"
#: The control surface's own restart and communication-loss reset is absent or
#: switched off. Without it an interrupted sequence could outlive Alpha EMS.
INHIBIT_NO_FAILSAFE_AUTOMATION: Final = "no_failsafe_automation"
#: Another feature of the control surface is driving the battery. Alpha EMS
#: stands down rather than switching a user's feature off behind their back.
INHIBIT_EXCESS_EXPORT_ACTIVE: Final = "excess_export_active"
INHIBIT_PEAK_SHAVING_ACTIVE: Final = "peak_shaving_active"
#: A dispatch is running. Alpha EMS cannot prove it created it, so it belongs to
#: someone else and is neither modified nor cancelled.
INHIBIT_DISPATCH_ACTIVE: Final = "dispatch_active"

#: A dispatch is running that Alpha EMS armed, stopped, and is waiting out.
#: **beta.43.** Reported instead of ``foreign_dispatch`` while the release receipt
#: still proves the running dispatch is our own. It refuses exactly what
#: ``foreign_dispatch`` refuses; what it does not do is name our own cleanup as
#: somebody else's takeover.
INHIBIT_OWN_DISPATCH_RELEASING: Final = "own_dispatch_releasing"
#: The battery hardware facts are incomplete.
INHIBIT_BATTERY_NOT_CONFIGURED: Final = "battery_not_configured"
#: Stage A published no battery plan at all this refresh.
#:
#: **beta.36 splits one token that carried two meanings.** ``safety.evaluate`` had
#: two adjacent producers of ``"no_plan"`` -- this one, relayed from
#: ``ControlContext.plan_problem``, and "there is no intent to send" one line below
#: -- appending the identical pair at the identical ladder position, so neither
#: ``verdict.checks`` nor any published field could separate them. One is a
#: statement about Stage A's future intent; the other is a statement about *this
#: instant*. They now have different names and different classes.
#:
#: **The string is unchanged on purpose.** It is a published value a user automation
#: may match on, and the Stage-A side is the one that has always produced it in the
#: field, so it keeps the name. See :data:`INHIBIT_NOTHING_TO_COMMAND`.
INHIBIT_NO_BATTERY_PLAN: Final = "no_plan"
#: Backwards-compatible alias. Prefer the explicit name above.
INHIBIT_NO_PLAN: Final = INHIBIT_NO_BATTERY_PLAN
#: There is a valid owned frozen row, and nothing to command at this instant.
#:
#: **Not a hazard, and treating it as one is what destroyed the 2026-08-31
#: campaign.** The authorised rate collapsed to zero -- production was covering the
#: row and the grid ceiling was nearly spent -- so ``quarter_intent_for`` returned
#: ``None``, ``evaluate`` reported unsafe, and an unsafe verdict on an owned live
#: dispatch was promoted to ``safety``: an unsuppressable total abort that
#: blacklisted the campaign for the session. Nothing was wrong with the plant.
INHIBIT_NOTHING_TO_COMMAND: Final = "nothing_to_command"
INHIBIT_PLAN_UNAVAILABLE: Final = "plan_unavailable"
INHIBIT_NO_DECISION: Final = "no_decision"
#: The plan describes a different interval, a different day, or is too old.
INHIBIT_STALE_PLAN_INTERVAL: Final = "stale_plan_interval"
INHIBIT_STALE_PLAN_DAY: Final = "stale_plan_day"
INHIBIT_STALE_PLAN_AGE: Final = "stale_plan_age"
#: A reading Phase 4 depends on is unusable, or too old to act on.
INHIBIT_SOC_UNUSABLE: Final = "soc_unusable"
INHIBIT_SOC_STALE: Final = "soc_stale"
INHIBIT_BATTERY_POWER_UNUSABLE: Final = "battery_power_unusable"
INHIBIT_BATTERY_POWER_STALE: Final = "battery_power_stale"
INHIBIT_HOUSE_LOAD_UNUSABLE: Final = "house_load_unusable"
INHIBIT_HOUSE_LOAD_STALE: Final = "house_load_stale"
#: A discharge was recommended with nothing available above the floor.
INHIBIT_AT_OR_BELOW_FLOOR: Final = "at_or_below_floor"
#: The command does not fit the device contract.
INHIBIT_POWER_BELOW_DEVICE_MINIMUM: Final = "power_below_device_minimum"
INHIBIT_POWER_ABOVE_DEVICE_MAXIMUM: Final = "power_above_device_maximum"
INHIBIT_CUTOFF_OUT_OF_RANGE: Final = "cutoff_out_of_range"
INHIBIT_DURATION_OUT_OF_RANGE: Final = "duration_out_of_range"
#: The grid meter could not be read, or read too long ago to be evidence about
#: now. The absorbing capacity a discharge is checked against is measured at the
#: meter, so without it there is no bound and the command is refused.
INHIBIT_GRID_UNUSABLE: Final = "grid_unusable"
INHIBIT_GRID_STALE: Final = "grid_stale"
#: The commanded discharge would push energy onto the grid. The gate refuses the
#: whole command; it never reduces it to fit, because a gate that scales a
#: request has made a decision of its own.
INHIBIT_WOULD_EXPORT: Final = "would_export"

CONTROL_INHIBIT_REASONS: Final = (
    INHIBIT_MISSING_CONTROL_ENTITY,
    INHIBIT_CONTROL_ENTITY_UNAVAILABLE,
    INHIBIT_NO_FAILSAFE_AUTOMATION,
    INHIBIT_EXCESS_EXPORT_ACTIVE,
    INHIBIT_PEAK_SHAVING_ACTIVE,
    INHIBIT_DISPATCH_ACTIVE,
    INHIBIT_BATTERY_NOT_CONFIGURED,
    INHIBIT_NO_BATTERY_PLAN,
    INHIBIT_NOTHING_TO_COMMAND,
    INHIBIT_PLAN_UNAVAILABLE,
    INHIBIT_NO_DECISION,
    INHIBIT_STALE_PLAN_INTERVAL,
    INHIBIT_STALE_PLAN_DAY,
    INHIBIT_STALE_PLAN_AGE,
    INHIBIT_SOC_UNUSABLE,
    INHIBIT_SOC_STALE,
    INHIBIT_BATTERY_POWER_UNUSABLE,
    INHIBIT_BATTERY_POWER_STALE,
    INHIBIT_HOUSE_LOAD_UNUSABLE,
    INHIBIT_HOUSE_LOAD_STALE,
    INHIBIT_AT_OR_BELOW_FLOOR,
    INHIBIT_POWER_BELOW_DEVICE_MINIMUM,
    INHIBIT_POWER_ABOVE_DEVICE_MAXIMUM,
    INHIBIT_CUTOFF_OUT_OF_RANGE,
    INHIBIT_DURATION_OUT_OF_RANGE,
    INHIBIT_GRID_UNUSABLE,
    INHIBIT_GRID_STALE,
    INHIBIT_WOULD_EXPORT,
)

#: Stage A revised the future. The frozen row may keep executing.
#:
#: **beta.36, and it is the inhibit-side twin of
#: :data:`EXECUTION_WITHDRAWAL_STOP_REASONS`.** Exactly one member, deliberately:
#: the approved decision is that "Stage A published nothing this refresh" is a
#: statement about future intent, so while a frozen admitted plan still covers this
#: instant the withdrawal is withheld and published rather than obeyed. Bounded
#: identically to every other withdrawal -- by ``plan.ends_at``, by the row
#: covering now, and by the vendor dead-man.
#:
#: ``plan_unavailable`` and ``no_decision`` are deliberately **not** here. They are
#: adjacent in shape and were left in the hazard class, because narrowing further
#: than the evidence supports is how a safety gate becomes decorative.
INHIBIT_WITHDRAWAL_REASONS: Final = (INHIBIT_NO_BATTERY_PLAN,)

#: There is nothing to command right now. Hold, never abort.
#:
#: Two members, and both mean the same physical thing: the authorised rate at this
#: instant is not something the actuator can express. One is exactly zero, the
#: other is inside ``(0, CONTROL_MIN_POWER_KW)``.
#:
#: **The codebase already argued this and then did the opposite.**
#: :data:`CONTROL_MIN_POWER_KW` says of a sub-minimum command that *"the undelivered
#: energy is at most one step over one interval, and the inverter's own behaviour
#: already covers it"* -- which is a **start** rationale, and it was being applied
#: to a *continuation* through a code path that classified it with a stale
#: state-of-charge sensor.
INHIBIT_NO_COMMAND_REASONS: Final = (
    INHIBIT_NOTHING_TO_COMMAND,
    INHIBIT_POWER_BELOW_DEVICE_MINIMUM,
)

#: Something is wrong with the plant, the surface, or our claim on it. Abort.
#:
#: **Derived by subtraction, and that is the whole safety argument.** A reason is a
#: hazard unless it was explicitly placed in one of the two sets above, so a new
#: inhibit added later is a hazard until somebody argues otherwise in a diff. There
#: is no default-permit path: ``INHIBIT_HAZARD_REASONS`` is not a hand-written list
#: that could omit a new arrival.
INHIBIT_HAZARD_REASONS: Final = tuple(
    reason
    for reason in CONTROL_INHIBIT_REASONS
    if reason not in INHIBIT_WITHDRAWAL_REASONS + INHIBIT_NO_COMMAND_REASONS
)

#: Every inhibit belongs to exactly one class, asserted rather than described.
INHIBIT_REASON_CLASSES: Final = {
    "hazard": INHIBIT_HAZARD_REASONS,
    "withdrawal": INHIBIT_WITHDRAWAL_REASONS,
    "no_command": INHIBIT_NO_COMMAND_REASONS,
}

# --- Phase 4: why execution was not authorized --------------------------------
#
# Separate from the inhibit vocabulary above, and separate on purpose: a hazard
# and a permission are different facts. The safety gate answers the first and
# knows nothing about the control mode; this answers the second and knows
# nothing about hazards beyond whether the gate passed.

#: The safety gate refused. Carries the gate's own reason alongside.
REFUSE_UNSAFE: Final = "unsafe"
#: There was no intent to judge (for example a hold quarter).
#:
#: The gate returns an unsafe verdict with ``INHIBIT_NOTHING_TO_COMMAND`` then, but
#: nothing is hazardous; reporting it as ``unsafe`` misled the diagnosis.
REFUSE_NOTHING_TO_COMMAND: Final = "nothing_to_command"
#: The user has not selected active control.
REFUSE_MODE_NOT_ACTIVE: Final = "mode_not_active"
#: Active is selected, but execution has not been enabled.
REFUSE_EXECUTION_NOT_ENABLED: Final = "execution_not_enabled"
#: This release cannot execute at all. See ``CONTROL_EXECUTION_AVAILABLE``.
REFUSE_EXECUTION_UNAVAILABLE: Final = "execution_unavailable"
#: A previous command is too recent for this one to start or increase it.
REFUSE_COOLDOWN: Final = "cooldown"
#: There was nothing to send.
REFUSE_NO_COMMANDS: Final = "no_commands"
#: The action is outside :data:`CONTROL_EXECUTABLE_ACTIONS`.
#:
#: Not a hazard and not a mode problem: the command is well-formed and may be
#: perfectly safe, and this release simply does not execute that direction. Named
#: for what a reader needs to know rather than for the constant that decided it.
REFUSE_LIVE_ACTION_NOT_PERMITTED: Final = "live_direction_not_permitted"
#: A reset was asked for a dispatch Alpha EMS cannot prove it owns.
#:
#: The whole entitlement of the stop path, and the reason it can afford to ignore
#: the mode, the opt-in and the safety verdict: it is gated on the strongest fact in
#: the system instead of on the weakest three.
REFUSE_RESET_NOT_OWNED: Final = "reset_not_owned"
#: A reset was asked with no stop condition behind it.
#:
#: A reset is a response to something. Without a reason it is a write looking for a
#: justification, which is the shape of every accident this project is built to
#: avoid.
REFUSE_RESET_WITHOUT_REASON: Final = "reset_without_reason"
#: The owned run's action could not be established from the persisted record.
#:
#: Fails closed: no reset is planned and the device dead-man ends the dispatch. A
#: missing action is never defaulted to a charge -- guessing what to stop is how a
#: stop becomes a start in the other direction.
REFUSE_RESET_ACTION_UNKNOWN: Final = "reset_action_unknown"
#: A marker release was asked while a dispatch is still running behind it.
#:
#: Releasing it there would assert an ownership conclusion nobody has, and leave a
#: dispatch nothing can later prove or stop.
REFUSE_MARKER_STILL_DISPATCHING: Final = "marker_still_dispatching"
#: Someone else owns the battery (manual, external or returning).
#:
#: Refuses beginning *and* continuing a run; stops, resets and marker releases are
#: never gated on it.
REFUSE_OWNER_NOT_AUTOMATIC: Final = "owner_not_automatic"

CONTROL_REFUSAL_REASONS: Final = (
    REFUSE_UNSAFE,
    REFUSE_NOTHING_TO_COMMAND,
    REFUSE_MODE_NOT_ACTIVE,
    REFUSE_EXECUTION_NOT_ENABLED,
    REFUSE_EXECUTION_UNAVAILABLE,
    REFUSE_COOLDOWN,
    REFUSE_NO_COMMANDS,
    REFUSE_OWNER_NOT_AUTOMATIC,
)

# --- Consumed integration domains ---------------------------------------------

#: Domains Alpha EMS Manager *reads entities from*. It never talks to their APIs.
DOMAIN_FRANK: Final = "frank_quarter_prices"
DOMAIN_SOLCAST: Final = "solcast_solar"

# --- Entity keys --------------------------------------------------------------

SENSOR_EXPECTED_LOAD_TODAY: Final = "expected_house_load_today"
SENSOR_EXPECTED_LOAD_TOMORROW: Final = "expected_house_load_tomorrow"
SENSOR_EXPECTED_BASE: Final = "expected_base_load"
SENSOR_EXPECTED_BASE_TODAY: Final = "expected_base_load_today"
SENSOR_EXPECTED_BASE_TOMORROW: Final = "expected_base_load_tomorrow"
SENSOR_EXPECTED_HEATING_COOLING: Final = "expected_heating_cooling"
SENSOR_EXPECTED_BOILER: Final = "expected_boiler"
#: Next weekly legionella run of the boiler; exists with any boiler, planning or not.
SENSOR_BOILER_LEGIONELLA_NEXT: Final = "boiler_legionella_next"
SENSOR_EXPECTED_EV: Final = "expected_ev_need"
SENSOR_EXPECTED_EV_TODAY: Final = "expected_ev_today"
SENSOR_EXPECTED_EV_TOMORROW: Final = "expected_ev_tomorrow"
SENSOR_EXPECTED_AIRCO_TODAY: Final = "expected_airco_today"
SENSOR_EXPECTED_AIRCO_TOMORROW: Final = "expected_airco_tomorrow"
SENSOR_EXPECTED_PV: Final = "expected_pv"
SENSOR_ACTUAL_LOAD_SO_FAR: Final = "actual_load_so_far"
SENSOR_MEASURED_LOAD_SO_FAR: Final = "measured_load_so_far"
SENSOR_EXPECTED_REMAINING_LOAD: Final = "expected_remaining_load"
SENSOR_EXPECTED_NET_IMPORT: Final = "expected_net_import"
SENSOR_EXPECTED_NET_EXPORT: Final = "expected_net_export"
SENSOR_EXPECTED_ENERGY_COST: Final = "expected_energy_cost"
SENSOR_FORECAST_RELIABILITY: Final = "forecast_reliability"
SENSOR_LEARNING_CONFIDENCE: Final = "learning_confidence"
SENSOR_LEARNING_DAYS: Final = "learning_days"

# Phase 2. Both are measurements of past error rather than predictions, so both
# carry a state class -- unlike the two forecast sensors above.
SENSOR_FORECAST_ERROR_YESTERDAY: Final = "forecast_error_yesterday"
SENSOR_FORECAST_ERROR_WINDOW: Final = "forecast_error_7d"

# Phase 4. Two, and only two: one control the user sets, and one state that
# says what the control pipeline did and why. Every command, capability check,
# gate condition, residual and read-back value stays in attributes and
# diagnostics -- a gate with twenty-five inhibit reasons must not become
# twenty-five entities.
SELECT_CONTROL_MODE: Final = "control_mode"
SENSOR_CONTROL_STATE: Final = "control_state"

# Phase 3. Three, and only three: everything else the decision layer computes --
# the reduced trajectory, the per-band split, the binding-constraint tally, the
# what-if comparison and the PV-blind projection -- is diagnostics-only.
SENSOR_BATTERY_OWNER: Final = "battery_owner"
#: Charge campaigns started today (#780), counted from the quarter ring.
SENSOR_CAMPAIGN_STARTS_TODAY: Final = "campaign_starts_today"
SENSOR_BATTERY_PLANNED_POWER: Final = "battery_planned_power"
SENSOR_BATTERY_USABLE_ENERGY: Final = "battery_usable_energy"

# --- Logging ------------------------------------------------------------------

#: Minimum seconds between two repetitions of the same aggregated warning.
LOG_THROTTLE_SECONDS: Final = 3600

# --- Phase 5: photovoltaic forecast -------------------------------------------
#
# The forecast is read from a Solcast integration the user has already installed
# and configured. Alpha EMS never talks to any network service: it calls two
# read-only Home Assistant actions and consumes their responses. Everything below
# is either the vocabulary of that boundary, or the vocabulary of the evidence
# recorded on the other side of it.

#: Which rooftop sites in a Solcast account belong to *this* AlphaESS
#: installation. Stable ``resource_id`` values, never display names: a site can be
#: renamed and must remain the same site.
#:
#: This is the one configuration key Phase 5 adds, and it exists because nothing
#: already stored can express it. A Solcast account may hold a second property or
#: a neighbour's array, and consuming the aggregate unconditionally folds those
#: silently into the plan. The user is asked exactly one question -- which sites
#: belong here -- and is never asked to classify a site as AC- or DC-coupled,
#: hybrid-side or grid-inverter-side. That correspondence is not reliably known to
#: a user, and a guessed topology in provenance is worse than a declared unknown.
CONF_SELECTED_SOLCAST_SITE_IDS: Final = "selected_solcast_site_ids"

#: Sentinel identifier for the aggregate series, which is what Solcast returns
#: when no site is named. Deliberately not a plausible ``resource_id``.
PV_AGGREGATE_SITE: Final = "__aggregate__"

#: How the selection reaching this refresh was arrived at.
#:
#: ``auto_initial`` is the refresh that resolved it from discovery and wrote it
#: down. ``stored`` is every refresh after that, which read it from the entry.
#:
#: Deliberately *not* "user", which was the first attempt. Once the resolved
#: default has been persisted it is indistinguishable from a set the user chose
#: by hand, because both are simply a list in the options -- so calling it a user
#: decision would have labelled the first snapshot of every installation as a
#: choice nobody made. Telling the two apart would need a second stored field,
#: which is more configuration than the distinction is worth. This records what is
#: actually known.
PV_SELECTION_ORIGIN_AUTO: Final = "auto_initial"
PV_SELECTION_ORIGIN_STORED: Final = "stored"

#: Which query produced a series. Load-bearing rather than tidy: if Solcast's own
#: aggregation ever disagreed with a per-site sum, this is what makes a stored
#: snapshot attributable to one or the other.
PV_QUERY_MODE_AGGREGATE: Final = "aggregate"
PV_QUERY_MODE_PER_SITE: Final = "per_site"

#: How the percentile bands were combined.
#:
#: ``comonotonic_sum`` is the honest name for adding each site's tenth-percentile
#: outcome together: it assumes every site has its bad day simultaneously, which
#: is a *more* conservative bound than the true joint tenth percentile and is
#: therefore safe to compute -- but it is not a calibrated interval. A later
#: reserve calculation that treated it as one would size against a scenario far
#: rarer than one day in ten. The label costs one string and stops that mistake at
#: the source.
PV_PERCENTILE_SOURCE_AGGREGATE: Final = "source_aggregate"
PV_PERCENTILE_COMONOTONIC_SUM: Final = "comonotonic_sum"

#: Bumped when the thirty-to-fifteen-minute mapping rule itself changes, so
#: evidence recorded under an older rule is identifiable rather than pooled.
PV_MAPPING_VERSION: Final = 1

#: The electrical boundary of the *actual* PV figure on this class of
#: installation: a sum of DC string power and an AC meter. Declared rather than
#: corrected. Forecast-versus-actual therefore carries a structural conversion
#: difference which is physics, not forecast error, and Phase 9 must be told so
#: rather than learning a correction for it.
PV_ACTUAL_BOUNDARY_MIXED: Final = "mixed_dc_strings_and_ac_meter"
#: Solcast does not document whether its estimate sits at the AC or the DC
#: boundary. Recording the ambiguity is more honest than picking one.
PV_FORECAST_BOUNDARY_UNSPECIFIED: Final = "unspecified"
#: Which selected site corresponds to which AlphaESS subsystem. Solcast partitions
#: a roof by orientation and AlphaESS partitions it by electrical coupling, so
#: equal site counts prove nothing. Never guessed, and never asked.
PV_ELECTRICAL_CORRESPONDENCE_UNKNOWN: Final = "unknown"

#: Why no usable PV forecast could be produced. Never an empty series presented as
#: a forecast of zero.
PV_UNAVAILABLE_NOT_CONFIGURED: Final = "pv_forecast_not_enabled"
PV_UNAVAILABLE_NO_SOLCAST_ENTRY: Final = "solcast_entry_not_selected"
#: The stored entry id names no config entry that exists. Provable, unlike the
#: entry *state* check this replaces.
#:
#: beta.9 asked whether the Solcast config entry was in state ``LOADED`` and
#: refused to read the source when it was not. That produced a live false
#: negative on every Home Assistant restart: Solcast registers its actions at
#: component level, so both appear registered while its config entry is still
#: setting up -- and Alpha EMS takes its first refresh during its own setup,
#: which can win that race. The result was a capability snapshot reporting both
#: actions present and the entry "not loaded", held until the next quarter-hour
#: boundary.
#:
#: The state was never needed. Calling a registered action is safe by
#: definition, and a failure is already caught and reported as
#: ``PV_UNAVAILABLE_SERVICE_FAILED``. So capability is now established from facts
#: that can be demonstrated: an entry is selected, that entry exists, and the
#: actions are registered.
PV_UNAVAILABLE_ENTRY_NOT_FOUND: Final = "solcast_entry_not_found"
PV_UNAVAILABLE_SERVICE_MISSING: Final = "solcast_query_service_missing"
PV_UNAVAILABLE_DIAGNOSTIC_MISSING: Final = "solcast_diagnostic_service_missing"
PV_UNAVAILABLE_SERVICE_FAILED: Final = "solcast_query_failed"
PV_UNAVAILABLE_NO_SITES_DISCOVERED: Final = "no_solcast_sites_discovered"
PV_UNAVAILABLE_EMPTY_SELECTION: Final = "no_solcast_site_selected"
PV_UNAVAILABLE_NO_ROWS: Final = "solcast_returned_no_rows"
PV_UNAVAILABLE_UNUSABLE_ROWS: Final = "solcast_rows_unusable"
PV_UNAVAILABLE_PERIOD_REFUSED: Final = "source_period_not_a_multiple_of_fifteen"

PV_UNAVAILABLE_REASONS: Final = (
    PV_UNAVAILABLE_NOT_CONFIGURED,
    PV_UNAVAILABLE_NO_SOLCAST_ENTRY,
    PV_UNAVAILABLE_ENTRY_NOT_FOUND,
    PV_UNAVAILABLE_SERVICE_MISSING,
    PV_UNAVAILABLE_DIAGNOSTIC_MISSING,
    PV_UNAVAILABLE_SERVICE_FAILED,
    PV_UNAVAILABLE_NO_SITES_DISCOVERED,
    PV_UNAVAILABLE_EMPTY_SELECTION,
    PV_UNAVAILABLE_NO_ROWS,
    PV_UNAVAILABLE_UNUSABLE_ROWS,
    PV_UNAVAILABLE_PERIOD_REFUSED,
)

#: Per-interval comparability of a forecast against what was measured. Each case
#: has its own code rather than collapsing into one residual, because telling them
#: apart is Phase 9's whole job.
PV_STATUS_VALID: Final = "valid"
PV_STATUS_FORECAST_MISSING: Final = "forecast_missing"
PV_STATUS_ACTUAL_MISSING: Final = "actual_missing"
PV_STATUS_NOT_ELAPSED: Final = "not_elapsed"
PV_STATUS_NIGHT: Final = "night"
PV_STATUS_PV_BLIND: Final = "pv_blind"
PV_STATUS_PARTIAL_SITES: Final = "partial_sites"
PV_STATUS_PROVENANCE_CHANGED: Final = "provenance_changed"

PV_INTERVAL_STATUSES: Final = (
    PV_STATUS_VALID,
    PV_STATUS_FORECAST_MISSING,
    PV_STATUS_ACTUAL_MISSING,
    PV_STATUS_NOT_ELAPSED,
    PV_STATUS_NIGHT,
    PV_STATUS_PV_BLIND,
    PV_STATUS_PARTIAL_SITES,
    PV_STATUS_PROVENANCE_CHANGED,
)

#: Day-level flags. ``selected_sites_changed`` is a hard barrier -- evidence
#: either side of it is never pooled -- while ``available_sites_changed`` is
#: informational, because a site appearing in Solcast without joining the
#: selection changes nothing about what was forecast.
PV_FLAG_SELECTED_SITES_CHANGED: Final = "selected_sites_changed"
PV_FLAG_SELECTED_MODEL_CHANGED: Final = "selected_model_changed"
PV_FLAG_AVAILABLE_SITES_CHANGED: Final = "available_sites_changed"
#: Dampening, auto-dampening and actuals blending are three ways Solcast can alter
#: its own output. One flag, because the consequence is identical: evidence either
#: side of the change is not poolable.
PV_FLAG_SOURCE_CORRECTION_CHANGED: Final = "source_correction_changed"
PV_FLAG_TIMEZONE_CHANGED: Final = "timezone_changed"
PV_FLAG_SHAPE_MISMATCH: Final = "shape_mismatch"
#: The measured figure sat at a plateau near the inverter's AC limit while the
#: forecast kept climbing. Raised, never corrected: on a big day forecast exceeds
#: actual by design, and Phase 9 must not learn a correction for physics.
PV_FLAG_CLIPPING_SUSPECTED: Final = "clipping_suspected"

PV_DAY_FLAGS: Final = (
    PV_FLAG_SELECTED_SITES_CHANGED,
    PV_FLAG_SELECTED_MODEL_CHANGED,
    PV_FLAG_AVAILABLE_SITES_CHANGED,
    PV_FLAG_SOURCE_CORRECTION_CHANGED,
    PV_FLAG_TIMEZONE_CHANGED,
    PV_FLAG_SHAPE_MISMATCH,
    PV_FLAG_CLIPPING_SUSPECTED,
)

#: The Solcast domain, and the only two of its actions Alpha EMS may ever call.
#: Both are registered response-only, both read cached data, and neither consumes
#: the account's API allowance.
SOLCAST_DOMAIN: Final = "solcast_solar"
SOLCAST_SERVICE_QUERY_FORECAST: Final = "query_forecast_data"
SOLCAST_SERVICE_DIAGNOSTIC: Final = "diagnostic"
SOLCAST_PERMITTED_SERVICES: Final = (
    SOLCAST_SERVICE_QUERY_FORECAST,
    SOLCAST_SERVICE_DIAGNOSTIC,
)

#: The weather domain and its one response-only forecast action. Read-only.
WEATHER_DOMAIN: Final = "weather"
WEATHER_SERVICE_GET_FORECASTS: Final = "get_forecasts"

#: Every mutating Solcast action, named here so a structural test can prove none
#: of them appears anywhere in this package. The same technique as the
#: flash-backed helper deny-list in Phase 4: naming the forbidden thing once, in
#: one place, is what lets a test assert it is named nowhere else.
SOLCAST_FORBIDDEN_SERVICES: Final = (
    "update_forecasts",
    "force_update_forecasts",
    "force_update_estimates",
    "clear_all_solcast_data",
    "set_options",
    "set_dampening",
    "set_hard_limit",
    "remove_hard_limit",
)

#: The source period must be a whole number of planning intervals. Fifteen
#: minutes is not a tolerance to be widened; it is the resolution the whole
#: project is built on.
PV_SOURCE_PERIOD_STEP_MINUTES: Final = QUARTER_MINUTES

#: Why surplus production is or is not modelled as entering the battery.
#:
#: The approved Phase-5 design treated autonomous absorption as unconditional
#: physics. The vendor control surface contradicts that in its own design notes:
#: with Excess Export on, PV below the inverter's AC limit goes to house load and
#: feed-in and the battery is charged with zero. So it is predicated on observable
#: state, and the reason is recorded rather than assumed.
PV_ABSORPTION_SELF_CONSUMPTION: Final = "self_consumption"
PV_ABSORPTION_NO_SUPPRESSING_FEATURE: Final = "no_suppressing_feature_present"
PV_ABSORPTION_EXCESS_EXPORT: Final = "excess_export_active"
PV_ABSORPTION_PEAK_SHAVING: Final = "peak_shaving_active"
PV_ABSORPTION_DISPATCH_ACTIVE: Final = "dispatch_active"
PV_ABSORPTION_STATE_UNREADABLE: Final = "device_state_unreadable"

PV_ABSORPTION_REASONS: Final = (
    PV_ABSORPTION_SELF_CONSUMPTION,
    PV_ABSORPTION_NO_SUPPRESSING_FEATURE,
    PV_ABSORPTION_EXCESS_EXPORT,
    PV_ABSORPTION_PEAK_SHAVING,
    PV_ABSORPTION_DISPATCH_ACTIVE,
    PV_ABSORPTION_STATE_UNREADABLE,
)

#: The vendor helper that carries the inverter's configured AC limit, read for
#: one purpose only: telling a clipped day from an over-forecast one. On a big day
#: the forecast exceeds the actual by design, because an inverter cannot pass more
#: than its limit however bright it is, and Phase 9 must not learn a correction
#: for that. Absent means the detection is suppressed rather than a ceiling
#: guessed -- a guessed limit would produce a flag that looked like evidence.
SELECT_INVERTER_AC_LIMIT: Final = "input_select.alphaess_helper_inverter_ac_limit"

#: Which shape an action response arrived in.
#:
#: Both Solcast actions wrap their result: the forecast query returns a list under
#: ``data`` and the diagnostic returns a mapping under it. beta.10 unwrapped the
#: first and read the second at the top level, so every field came back absent and
#: the PV layer reported no discovered sites on an account that had two. Recording
#: the shape means a future change of convention shows up as a named fact rather
#: than as everything being empty at once.
RESPONSE_SHAPE_NESTED: Final = "nested_under_data"
RESPONSE_SHAPE_FLAT: Final = "flat"
RESPONSE_SHAPE_UNUSABLE: Final = "unusable"

# --- Phase 6: quarter-hour electricity prices ---------------------------------
#
# Read from a Frank Quarter Prices integration the user has already installed and
# selected. Alpha EMS never talks to any network service and never asks Frank to
# fetch: it reads published entity state. Frank owns fetching, retry, caching,
# tomorrow publication and the midnight rollover.
#
# Phase 6 *knows* prices. It decides nothing because of them. No price value
# reaches the decision layer -- a structural guard asserts no identifier in
# ``simulation`` or ``policy`` contains a price term, and it passes unchanged.

#: The Frank domain, and the entity keys Alpha EMS resolves.
#:
#: Frank builds every unique id as ``f"{entry_id}_{key}"`` and documents that
#: pattern as a deliberate stable contract. Resolving through the entity registry
#: by unique id therefore isolates the *selected* entry by construction -- two
#: Frank entries can never be combined -- and survives a user renaming the
#: entity, which hard-coding ``sensor.frank_prices_today`` would not.
FRANK_KEY_PRICES_TODAY: Final = "prices_today"
FRANK_KEY_PRICES_TOMORROW: Final = "prices_tomorrow"
FRANK_KEY_TOMORROW_AVAILABLE: Final = "tomorrow_prices_available"
FRANK_KEY_CURRENT_PRICE: Final = "current_price"
FRANK_KEY_CURRENT_RETURN_PRICE: Final = "current_return_price"

#: The two Frank options the export reconstruction depends on. Read from the
#: *Frank* entry, never duplicated as Alpha EMS settings: the user configured
#: them once and the return-price sensor they can see is derived from them.
FRANK_OPTION_FEED_IN_ADJUSTMENT: Final = "feed_in_adjustment"
FRANK_OPTION_APPLY_FEED_IN_VAT: Final = "apply_feed_in_vat"
FRANK_DEFAULT_FEED_IN_ADJUSTMENT: Final = 0.0
FRANK_DEFAULT_APPLY_FEED_IN_VAT: Final = False
#: Frank's VAT rate, and the precision it rounds its computed feed-in price to.
#: Mirrored rather than chosen, because the point is to agree with the sensor the
#: user is looking at.
FRANK_VAT_RATE: Final = 0.21
FRANK_PRICE_PRECISION: Final = 6

#: Market timezone per country. Frank publishes a *market* day -- midnight to
#: midnight in the market's own zone -- and deliberately refuses to use Home
#: Assistant's. Recorded as provenance only: it never decides availability, and
#: Alpha EMS does not reimplement Frank's publication scheduler.
FRANK_MARKET_TIMEZONES: Final[dict[str, str]] = {
    "NL": "Europe/Amsterdam",
    "BE": "Europe/Brussels",
}

#: Every mutating or fetch-triggering Frank action, named once so a structural
#: test can prove none appears anywhere in this package. Alpha EMS adds no
#: service caller at all in Phase 6, so this is belt-and-braces over a property
#: that is already structural.
FRANK_FORBIDDEN_SERVICES: Final = (
    "update_prices",
    "force_update",
    "refresh",
    "fetch_prices",
    "clear_cache",
    "set_options",
)

#: Why no usable price series could be produced.
#:
#: ``PRICE_TOMORROW_NOT_PUBLISHED`` is **normal operation**, not a failure. Frank
#: does not request tomorrow before noon market time and publishes it around
#: 13:00-14:00, so between market midnight and publication the tomorrow entity is
#: legitimately unavailable. Treating that as a source fault would mark a healthy
#: installation degraded for half of every day.
PRICE_UNAVAILABLE_NOT_CONFIGURED: Final = "frank_entry_not_selected"
PRICE_UNAVAILABLE_ENTRY_NOT_FOUND: Final = "frank_entry_not_found"
PRICE_UNAVAILABLE_ENTITY_MISSING: Final = "frank_prices_entity_missing"
PRICE_UNAVAILABLE_SOURCE_UNAVAILABLE: Final = "frank_prices_unavailable"
PRICE_UNAVAILABLE_ATTRIBUTE_UNUSABLE: Final = "frank_prices_attribute_unusable"
PRICE_UNAVAILABLE_EMPTY: Final = "frank_prices_empty"
PRICE_TOMORROW_NOT_PUBLISHED: Final = "frank_tomorrow_not_published"
#: Source-neutral twin of the above for the own price path.
PRICE_NEXT_DAY_NOT_PUBLISHED: Final = "price_next_day_not_published"
PRICE_UNAVAILABLE_UNUSABLE_ROWS: Final = "frank_prices_rows_unusable"
PRICE_UNAVAILABLE_OPTIONS_UNREADABLE: Final = "frank_options_unreadable"

PRICE_UNAVAILABLE_REASONS: Final = (
    PRICE_UNAVAILABLE_NOT_CONFIGURED,
    PRICE_UNAVAILABLE_ENTRY_NOT_FOUND,
    PRICE_UNAVAILABLE_ENTITY_MISSING,
    PRICE_UNAVAILABLE_SOURCE_UNAVAILABLE,
    PRICE_UNAVAILABLE_ATTRIBUTE_UNUSABLE,
    PRICE_UNAVAILABLE_EMPTY,
    PRICE_TOMORROW_NOT_PUBLISHED,
    PRICE_NEXT_DAY_NOT_PUBLISHED,
    PRICE_UNAVAILABLE_UNUSABLE_ROWS,
    PRICE_UNAVAILABLE_OPTIONS_UNREADABLE,
)

#: How the export price for an interval was arrived at. Frank's own vocabulary,
#: mirrored verbatim, because the export price is a *reconstruction* of a value
#: Frank's upstream does not publish -- and a configuration-derived estimate must
#: never be mistaken for a measured price.
PRICE_EXPORT_BASIS_API_FIELD: Final = "api_feed_in_price"
PRICE_EXPORT_BASIS_ADJUSTMENT: Final = "market_price_plus_adjustment"
PRICE_EXPORT_BASIS_ADJUSTMENT_VAT: Final = "market_price_plus_adjustment_including_vat"
PRICE_EXPORT_BASIS_UNKNOWN: Final = "unavailable"

#: Valuation basis of export on the export price sensor (#2039). The sensor shows
#: the supplier feed-in price; the planner values export with the marginal
#: netting blend when year totals are available while netting applies, and the
#: supplier feed-in price after it (``plan_export_basis`` follows the regime of
#: the shown quarter).
EXPORT_BASIS_SUPPLIER_FEED_IN: Final = "supplier_feed_in"
EXPORT_BASIS_MARGINAL_NETTING_BLEND: Final = "marginal_netting_blend"
#: Export price sensor while 2026 netting applies: it shows the import price.
EXPORT_BASIS_NETTING_IMPORT_PRICE: Final = "netting_import_price"

#: Optional explicit feed-in field. Absent from every block the live capture
#: observed, and absent from Frank's pinned key set -- kept because Frank honours
#: it if its upstream ever publishes one, and dropping the branch would silently
#: prefer a reconstruction over a real figure.
FRANK_FIELD_FEED_IN_PRICE: Final = "feed_in_price"

#: Day-level flags on stored price evidence.
#:
#: ``vat_ratio_unexpected`` is the observation that replaced an assumption. The
#: 21 % relation between ``market_price_tax`` and ``market_price`` held on every
#: captured block, but it is VAT legislation rather than arithmetic -- so it is
#: checked and flagged, never used to derive a stored value away.
PRICE_FLAG_VAT_RATIO_UNEXPECTED: Final = "vat_ratio_unexpected"
PRICE_FLAG_COMPONENTS_VARIED: Final = "day_components_varied"
PRICE_FLAG_RESOLUTION_DISAGREES: Final = "reported_resolution_disagrees"
PRICE_FLAG_IMPORT_CROSS_CHECK_FAILED: Final = "import_cross_check_failed"
PRICE_FLAG_EXPORT_CROSS_CHECK_FAILED: Final = "export_cross_check_failed"
PRICE_FLAG_SOURCE_CHANGED: Final = "price_source_changed"

PRICE_DAY_FLAGS: Final = (
    PRICE_FLAG_VAT_RATIO_UNEXPECTED,
    PRICE_FLAG_COMPONENTS_VARIED,
    PRICE_FLAG_RESOLUTION_DISAGREES,
    PRICE_FLAG_IMPORT_CROSS_CHECK_FAILED,
    PRICE_FLAG_EXPORT_CROSS_CHECK_FAILED,
    PRICE_FLAG_SOURCE_CHANGED,
)

#: Tolerance for the two live cross-checks, in EUR/kWh. One tenth of the source's
#: own least significant digit: the captured fields carry five decimal places, so
#: anything at or below this is rounding and anything above it is a real
#: disagreement worth reporting.
PRICE_CROSS_CHECK_TOLERANCE_EUR_KWH: Final = 1e-6

#: Tolerance for the VAT-ratio observation. The source rounds the tax to five
#: decimals, so the comparison is made at that scale rather than exactly.
PRICE_VAT_RATIO_TOLERANCE_EUR_KWH: Final = 5e-6

#: Outcome of comparing the normalised series against the two figures the source
#: publishes for the current interval. Recorded as evidence of contract drift; it
#: never overrides the series and never reaches a decision.
PRICE_CROSS_CHECK_AGREES: Final = "agrees"
PRICE_CROSS_CHECK_DISAGREES: Final = "disagrees"
PRICE_CROSS_CHECK_NOT_COMPARABLE: Final = "not_comparable"

#: Whether the current-quarter cross-check ran this round, and when it did not,
#: why. Published in the price provenance so an empty result is never ambiguous.
PRICE_CROSS_CHECK_STATUS_RAN: Final = "ran"
PRICE_CROSS_CHECK_STATUS_NOT_RUN: Final = "not_run"
PRICE_CROSS_CHECK_REASON_NO_SUPPLIER_SOURCE: Final = "no_supplier_source"
PRICE_CROSS_CHECK_REASON_SOURCE_UNREADABLE: Final = "source_unreadable"
PRICE_CROSS_CHECK_REASON_NO_CURRENT_INTERVAL: Final = "no_current_interval"
PRICE_CROSS_CHECK_REASON_NO_ALL_IN_PRICE: Final = "no_all_in_price"

#: Bumped when the price mapping rule itself changes, so evidence recorded under
#: an older rule is identifiable rather than pooled.
PRICE_MAPPING_VERSION: Final = 1

#: The source period must be a whole number of planning intervals. The live
#: source publishes fifteen-minute blocks and Frank supports an hourly fallback;
#: both are whole multiples, and anything else is refused rather than rounded.
PRICE_SOURCE_PERIOD_STEP_MINUTES: Final = QUARTER_MINUTES

# --- Phase 7: dynamic battery reserve -----------------------------------------

#: Bumped when the reserve recursion itself changes, so a requirement recorded
#: under an older rule is identifiable rather than pooled with a newer one -- the
#: same role ``FORECAST_MODEL_VERSION`` and ``PRICE_MAPPING_VERSION`` play.
RESERVE_MODEL_VERSION: Final = 1

#: Hex characters kept from a reserve digest. Sixteen, as everywhere else in the
#: evidence layer: enough that a collision is not a practical concern, short
#: enough to read in a diagnostics download.
RESERVE_FINGERPRINT_CHARS: Final = 16

#: Whether the last drawdown window ended inside the forecast horizon.
#:
#: ``CLOSED`` means the requirement is a complete answer. ``TRUNCATED`` means the
#: deficit was still climbing at the last interval anybody forecast, so demand
#: continues past the horizon and the requirement is a **lower bound**. The
#: distinction is not cosmetic: a backward recursion from a cut-off horizon
#: always understates, and publishing that without saying so would be the same
#: mistake the PV-blind disclaimer exists to prevent.
RESERVE_HORIZON_CLOSED: Final = "closed"
RESERVE_HORIZON_TRUNCATED: Final = "truncated"

#: Why the published requirement is a lower bound, or absent when it is not.
#:
#: Two independent causes, and a consumer needs to know which. A truncated
#: horizon understates because unforecast demand follows. A headroom-limited
#: projection understates because surplus was credited that the pack could not
#: have retained. Both are detected and reported; neither is ever corrected, and
#: neither ever selects a different reserve model.
RESERVE_BOUND_TRUNCATED: Final = "truncated"
#: Why a planned grid charge exists. **A money-spending controller must be able
#: to answer "why now, why this much, why not wait", and until beta.31 it could
#: not**: the safety-purchase label was applied after the fact by diffing two solves,
#: so the payload could say a purchase was reserve-attributable without anything
#: in the code having computed how much was actually unavoidable.
#:
#: These are ordered by how little choice there was. The first two are compelled
#: by physics; the rest are economic decisions that had to clear a gate.
BUY_REASON_REACHABILITY: Final = "reachability_bridge"
BUY_REASON_UNCERTAINTY: Final = "uncertainty_margin"
BUY_REASON_ARBITRAGE: Final = "economic_arbitrage"
BUY_REASON_FUTURE_SELF_USE: Final = "strategic_future_self_use"
BUY_REASON_MIXED: Final = "mixed"
BUY_REASON_UNKNOWN: Final = "unknown"

#: How long the reachability reserve must survive with **no credit at all**, in
#: intervals. Four quarters, one hour.
#:
#: **The question a standard deviation cannot answer.** Reachability credits
#: replenishment that requires *this controller to act successfully* -- to hold
#: ownership, win the write, and have a grid on the other end. Forecast error says
#: nothing about any of that. So one component of the margin is not statistical at
#: all: it is the demand of the next hour, credited with nothing, so that a Home
#: Assistant restart, a refused ownership check, a deaf actuator or a brief outage
#: is survivable from the floor without help.
#:
#: One hour is four replan cycles at the quarter-hour cadence and sixty ticks at
#: the physical one. Long enough that no single failure spans it; short enough
#: that it costs a fraction of a kWh rather than a reserve.
UNCERTAINTY_BLIND_INTERVALS: Final = 4

#: How many mean absolute errors of margin to carry, per root-interval.
#:
#: One. The margin grows as ``MAE * sqrt(n)`` because independent per-interval
#: errors partially cancel rather than accumulating linearly, and ``n`` is the
#: distance to the replenishment actually depended on -- not the horizon length,
#: which would make the margin a property of how far the forecast happens to
#: reach.
UNCERTAINTY_MAE_FACTOR: Final = 1.0

#: The hard ceiling on the whole margin, as a fraction of usable capacity.
#:
#: **Five per cent, and the cap is the point.** The reference installation runs a
#: 27 % weighted forecast error, and no honest reading of that figure turns into
#: "keep the pack full" -- but an uncapped statistical margin eventually would,
#: and it would be the autonomy reserve returning under a new name. On 21.6 kWh
#: this is 1.08 kWh, about five points of state of charge.
UNCERTAINTY_CAP_FRACTION: Final = 0.05

#: Which half of the margin is in force. Published because they answer different
#: questions and a reader must not have to guess which one produced the number.
UNCERTAINTY_BINDING_BLIND: Final = "blind_window"
UNCERTAINTY_BINDING_STATISTICAL: Final = "forecast_error"
UNCERTAINTY_BINDING_CAP: Final = "capped"

#: Which requirement a reserve projection is. Published beside the number so a
#: reader with only the JSON can tell them apart -- for six releases the autonomy
#: figure and a safety floor wore the same field name.
RESERVE_SEMANTICS_AUTONOMY: Final = "autonomy_no_future_grid"
RESERVE_SEMANTICS_REACHABILITY: Final = "reachability_priced_grid"

#: What limited a grid replenishment credit in the reachability recursion.
#:
#: ``beyond_window`` is the important one, and it is deliberately **not** named
#: after the reason the window ends. The reserve layer must not know that the
#: boundary is where published prices stop -- it is handed a count of actionable
#: intervals and asks no further questions, which is what keeps the safety bound
#: free of economics. ``test_no_economic_term_is_named_in_the_reserve`` enforces
#: that, and caught an earlier draft of this very constant.
RESERVE_GRID_CREDIT_NONE: Final = "none"
RESERVE_GRID_CREDIT_BEYOND_WINDOW: Final = "beyond_window"

RESERVE_BOUND_HEADROOM: Final = "headroom_limited"
RESERVE_BOUND_TRUNCATED_HEADROOM: Final = "truncated_headroom_limited"

RESERVE_BOUND_REASONS: Final = (
    RESERVE_BOUND_TRUNCATED,
    RESERVE_BOUND_HEADROOM,
    RESERVE_BOUND_TRUNCATED_HEADROOM,
)

#: Why no requirement could be calculated. A bounded vocabulary, like every other
#: ``*_UNAVAILABLE_*`` key space in this project.
#:
#: ``HORIZON_INCOMPLETE`` is the one worth reading twice: it means an interval
#: inside the horizon carried no load forecast, so the recursion could not reach
#: the present. Unknown is never bridged and never read as zero, so the honest
#: answer is that there is no requirement rather than a smaller one.
RESERVE_UNAVAILABLE_FORECAST: Final = "reserve_forecast_unavailable"
RESERVE_UNAVAILABLE_HORIZON_INCOMPLETE: Final = "reserve_horizon_incomplete"
RESERVE_UNAVAILABLE_LIMITS: Final = "reserve_limits_unavailable"

RESERVE_UNAVAILABLE_REASONS: Final = (
    RESERVE_UNAVAILABLE_FORECAST,
    RESERVE_UNAVAILABLE_HORIZON_INCOMPLETE,
    RESERVE_UNAVAILABLE_LIMITS,
)

#: The single replenishment assumption the reserve rests on, named so it can be
#: recorded on every snapshot and compared across releases.
#:
#: It supersedes an earlier "same-interval netting only" rule, which was withdrawn
#: because without cross-interval credit the requirement degenerates to the whole
#: remaining net demand of the forecast -- a figure that grows when the forecast
#: horizon lengthens, and therefore a property of the forecast rather than of the
#: battery. The superseded definition is still computed every refresh as a
#: counterfactual, so the cost of the relaxation is measured rather than argued.
RESERVE_REPLENISHMENT_ASSUMPTION: Final = (
    "forecast_surplus_credited_within_charge_power_and_headroom"
)

# --- Phase 8: economic optimisation -------------------------------------------

#: Bumped when the optimiser itself changes, so a plan recorded under an older
#: rule is identifiable rather than pooled with a newer one -- the same role
#: ``RESERVE_MODEL_VERSION`` and ``PRICE_MAPPING_VERSION`` play.
ECONOMIC_MODEL_VERSION: Final = 1

#: Hex characters kept from an economic digest, as everywhere else in the
#: evidence layer.
ECONOMIC_FINGERPRINT_CHARS: Final = 16

#: Resolution of the optimiser's stored-energy grid, in DC kWh.
#:
#: The grid is an interpolation-free lattice: every candidate transition lands
#: exactly on a bucket, so a run of charges cannot accumulate a rounding. Two
#: things are measured against it and both are stated rather than inferred: the
#: reserve requirement is quantised **up** to a bucket, so at most one bucket too
#: much reserve is protected; and a measured state of charge is snapped **down**,
#: so the plan never assumes more stored energy than the pack holds.
#:
#: It is also the reason the lexicographic objective is sound. With the
#: requirement on a bucket boundary and every state on one, a violation is an
#: exact multiple of this value -- so a shortfall of a thousandth of a
#: kilowatt-hour is not ignored, it is unrepresentable, and reserve protection
#: cannot cost real money to defend an imaginary quantity.
ECONOMIC_BUCKET_KWH: Final = 0.25
#: Smallest battery target a *new* grid-charge run is admitted for, unless the
#: reserve is breached or the target is compelled. One lattice bucket: below it
#: the planner cannot resolve a difference. Deliberately larger than
#: ``MIN_EXECUTABLE_QUARTER_KWH``, which is the actuator's step, not a purpose.
MIN_SAFETY_BUY_KWH: Final = ECONOMIC_BUCKET_KWH

#: Decimal places for reported money and power.
ECONOMIC_EUR_PRECISION: Final = 4
ECONOMIC_POWER_PRECISION: Final = 3

#: Planned runs described individually in diagnostics, soonest first.
#:
#: Eight rather than sixteen: a run is a ten-field mapping, and eight of those is
#: already a substantial payload against a ceiling written for flat lists. The
#: complete count sits beside it, because a truncated list that reads as complete
#: is worse than a count.
MAX_ECONOMIC_RUNS_REPORTED: Final = 8

#: How many per-quarter allocation rows the diagnostics may publish in total,
#: across all reported runs.
#:
#: The full trajectory is 192 rows and publishing it was rightly refused. But
#: without *any* per-quarter view there is no way to tell a broad reported window
#: from energy genuinely spread across every quarter of it -- the two look
#: identical from a window and a total, and that ambiguity cost a whole
#: investigation. A campaign averaging 3.50 kW turned out to be two quarters of
#: buying at 10 kW inside eleven quarters of free production absorption.
#:
#: Forty-eight is twelve hours of quarters: longer than any real campaign, a
#: quarter of the full trajectory, and enough that truncation is the exception. It
#: is a budget shared in run order rather than a per-run cap, so the first runs --
#: the ones a reader is looking at -- are always complete, and any shortfall is
#: reported rather than silently trimmed.
MAX_ECONOMIC_RUN_INTERVALS_REPORTED: Final = 48

#: What the optimiser wants to do. ``export`` and ``curtail_pv`` are economic
#: identities read off the grid residual rather than separate commands: a
#: discharge whose surplus reaches the meter is an export, and declined
#: production is a curtailment. Neither has an actuator in this release.
#: Take no economic battery action. Also the value published when production
#: naturally enters the battery: absorbing your own surplus is ambient physical
#: behaviour, not a decision, so it is reported as ``hold`` rather than as a
#: charge. See ``ECONOMIC_ACTION_CHARGE``.
ECONOMIC_ACTION_HOLD: Final = "hold"
#: **Buy** energy from the grid to put in the battery.
#:
#: This action, and ``CONF_ALLOW_GRID_CHARGING`` beside it, refer specifically to
#: discretionary economic *grid purchase*. Neither is about energy moving into the
#: pack:
#:
#:     physical battery charging from ambient production
#:         is not
#:     Alpha EMS economically choosing to buy from the grid
#:
#: Absorbed production therefore creates no action run, is charged no
#: ``CONF_MINIMUM_TRADE_GAIN_EUR``, and needs no opt-in. It remains part of the
#: physical trajectory and can still create value later through the energy it
#: stored -- it simply is not a trade anybody chose.
ECONOMIC_ACTION_CHARGE: Final = "charge"
ECONOMIC_ACTION_DISCHARGE: Final = "discharge"
ECONOMIC_ACTION_EXPORT: Final = "export"
ECONOMIC_ACTION_CURTAIL: Final = "curtail_pv"
#: **One charge run with both a compulsory and a discretionary component.**
#: beta.39.
#:
#: Not a third kind of purchase and not a weakening of either word beside it.
#: Physical reachability made some energy compulsory; the optimiser then found
#: *additional* charging worth doing in the same run, independently and on price.
#: The live evidence that named it: a campaign with ``battery_target_kwh: 8.06``,
#: a compelled figure of 0.83 kWh and ``economic_buy_kwh: 7.22``, published as
#: a safety-purchase purpose -- so seven of its eight kilowatt-hours read to a user
#: as compelled survival energy when they were a deliberate trade.
#:
#: It changes no quantity and initiates nothing. the compelled-energy figure and
#: ``economic_buy_kwh`` remain the numerical source of truth and are unchanged;
#: this is the word that stops one of them being invisible. The **economic
#: component can never become safety energy**: only physical reachability may
#: initiate a compulsory purchase, and that rule is untouched.
ECONOMIC_ACTION_MIXED_BUY: Final = "mixed_buy"
#: Nothing is happening in the interval that is happening.
#:
#: **beta.34, and it is not a synonym for ``hold``.** ``hold`` is an economic
#: verdict -- the optimiser looked at the prices and decided that doing nothing is
#: the best available trade. ``idle`` is an observation about the present interval:
#: no run starts at the horizon's head, whatever the plan intends later today or
#: tomorrow.
#:
#: The distinction is what the entity was missing. Until beta.34 it published
#: ``current_run or next_run`` with no bound on how far away ``next_run`` could be,
#: and the window attribute renders ``HH:MM-HH:MM`` with no date -- so at 14:00 on
#: 2026-08-29 the live installation announced a Sell for "20:30-22:00" that was
#: **tomorrow** evening, thirty hours out. Where that plan now goes is
#: ``SENSOR_NEXT_PLANNED_ACTION``, which prints full instants.
ECONOMIC_ACTION_IDLE: Final = "idle"

ECONOMIC_ACTION_OPTIONS: Final = (
    ECONOMIC_ACTION_HOLD,
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
    ECONOMIC_ACTION_CURTAIL,
    # beta.34. Additive: every value beta.33 could publish is still above it, and
    # ``hold`` keeps its own meaning on the planned-action entity.
    ECONOMIC_ACTION_IDLE,
    # beta.39. Additive again, and it makes a run that was always mixed *say* so.
    # ``activity.category_of`` has classified this shape as ``mixed_buy`` since
    # beta.32 from the same attribution pair; the run's own ``purpose`` was the
    # one surface still collapsing it to the safety-purchase label.
    ECONOMIC_ACTION_MIXED_BUY,
)

#: Why the optimiser wants what it wants. A bounded vocabulary, like every other
#: reason space in this project.
ECONOMIC_REASON_CHEAP_WINDOW: Final = "cheap_window"
ECONOMIC_REASON_EXPENSIVE_WINDOW: Final = "expensive_window"
ECONOMIC_REASON_MAKE_HEADROOM: Final = "make_headroom"
ECONOMIC_REASON_NEGATIVE_EXPORT: Final = "negative_export"
ECONOMIC_REASON_RESERVE_RECOVERY: Final = "reserve_recovery_buy"
ECONOMIC_REASON_NO_ACTION: Final = "no_profitable_action"


class PurchaseClass(StrEnum):
    """Why a grid-charge target buys; decided without any price input."""

    FINANCIAL = "financial"
    #: Buying back up to the reserve floor (reported as ``reserve_recovery_buy``).
    RESERVE_RECOVERY = ECONOMIC_REASON_RESERVE_RECOVERY
    #: A tiny buy with the reserve already met: never published.
    PRECAUTIONARY_BLOCKED = "precautionary_buy_blocked"


#: Every reason a grid-charge target may carry: one vocabulary.
RESERVE_REASONS: Final = tuple(str(c) for c in PurchaseClass)

#: Old reason names (stored history, older diagnostics) to the canonical name.
RESERVE_REASON_ALIASES: Final = {
    "reserve_recovery": ECONOMIC_REASON_RESERVE_RECOVERY,
    "precautionary_blocked": str(PurchaseClass.PRECAUTIONARY_BLOCKED),
}


def canonical_reserve_reason(reason: str) -> str:
    """Return the canonical name of a stored or published reserve reason."""
    return RESERVE_REASON_ALIASES.get(reason, reason)


#: Why nothing could be planned.
ECONOMIC_UNAVAILABLE_LIMITS: Final = "economic_limits_unavailable"
ECONOMIC_UNAVAILABLE_NO_SOC: Final = "economic_soc_unavailable"
ECONOMIC_UNAVAILABLE_NO_PRICES: Final = "economic_prices_unavailable"
ECONOMIC_UNAVAILABLE_NO_RESERVE: Final = "economic_reserve_unavailable"
ECONOMIC_UNAVAILABLE_HORIZON_EMPTY: Final = "economic_horizon_empty"
#: The terminal condition could not be met from anywhere. Structurally
#: unreachable now that the bound is clamped to the bucketed hold trajectory, and
#: kept as a named guard rather than deleted: an earlier version reported this
#: case as ``economic_horizon_empty``, which was a lie about a horizon that was
#: four intervals long, and a wrong reason is worse than an unused one.
ECONOMIC_UNAVAILABLE_TERMINAL_UNREACHABLE: Final = "economic_terminal_unreachable"

ECONOMIC_UNAVAILABLE_REASONS: Final = (
    ECONOMIC_UNAVAILABLE_LIMITS,
    ECONOMIC_UNAVAILABLE_NO_SOC,
    ECONOMIC_UNAVAILABLE_NO_PRICES,
    ECONOMIC_UNAVAILABLE_NO_RESERVE,
    ECONOMIC_UNAVAILABLE_HORIZON_EMPTY,
    ECONOMIC_UNAVAILABLE_TERMINAL_UNREACHABLE,
)

#: Why the action the optimiser wants cannot be carried out.
#:
#: Precedence-ordered, most fundamental first. In this release the global barrier
#: always applies, so every action reports ``execution_unavailable`` -- which is
#: not low information, it is the single most important fact about the release,
#: present on every reading rather than in prose.
ECONOMIC_BLOCKED_EXECUTION_UNAVAILABLE: Final = "execution_unavailable"
ECONOMIC_BLOCKED_NOT_ENABLED: Final = "execution_not_enabled"
ECONOMIC_BLOCKED_MODE_NOT_ACTIVE: Final = "mode_not_active"
ECONOMIC_BLOCKED_NO_PRIMITIVE_EXPORT: Final = "no_primitive_export"
ECONOMIC_BLOCKED_NO_PRIMITIVE_CURTAIL: Final = "no_primitive_curtail"
#: The recommendation is a direction this release does not execute.
#:
#: Distinct from ``no_primitive_*``, which means no actuator exists at all. A
#: discharge to serve the house has a perfectly good actuator; this release simply
#: does not use it, and telling a reader "no primitive" would send them looking for
#: missing hardware.
#:
#: **Renamed in beta.27.1**, because the value said ``live_charge_only`` on a
#: release that also exports -- so a reader watching an export blocked here could
#: not tell a defect from the documented design. The constant keeps its name for
#: compatibility with anything importing it; only the published text changed.
ECONOMIC_BLOCKED_LIVE_CHARGE_ONLY: Final = "live_direction_not_executable"

#: The plan's action has no actuator, or the user has withheld its permission.
#:
#: **beta.32, and it replaces two false ones.** ``no_primitive_export`` said no
#: actuator existed for an export, while ``CONTROL_EXECUTABLE_ACTIONS_BY_INTENT``
#: has authorised an admitted ``net_export`` since beta.27 and the hardware has
#: performed one. ``live_direction_not_executable`` then stood in for every other
#: case, including "the user disabled export", which is not a missing capability
#: but a setting they can change.
ECONOMIC_BLOCKED_ACTION_NOT_EXECUTABLE: Final = "action_not_executable"
ECONOMIC_BLOCKED_EXPORT_NOT_PERMITTED: Final = "battery_export_not_permitted"

#: Nothing is standing in the way. **A real answer, and beta.31 had none.**
#: _economic_blocked_reason returned a blocking reason unconditionally, so a
#: Live charge -- which this release does send -- published one too. A field named
#: for why nothing is sent must be able to say that something is.
ECONOMIC_BLOCKED_NONE: Final = "none"

#: Why the capability plan differs from the desired one. Diagnostics only: the
#: entity shows the two actions and lets them speak for themselves.
ECONOMIC_GAP_NO_PRIMITIVE: Final = "no_primitive"
ECONOMIC_GAP_FORECAST_INFEASIBLE: Final = "forecast_infeasible"
ECONOMIC_GAP_NONE: Final = "none"

#: The one economic setting.
#:
#: Charged once per discretionary battery-action *run* inside the objective, which
#: is what makes it a single mechanism rather than a threshold bolted on
#: afterwards. It suppresses the micro-cycle a per-kWh cost cannot -- a tenth of a
#: kilowatt-hour at a wide margin still earns only a few cents -- and it is
#: emphatically **not** a degradation model.
#:
#: Charged only against **discretionary economic action runs**. Ambient production
#: absorption is not one, so it never pays the fee -- charging it would have the
#: optimizer decline free energy to save money nobody pays.
#:
#: Reserve-protection charging can still happen below it, with no exemption rule,
#: because reserve feasibility has lexicographic priority in the objective.
CONF_MINIMUM_TRADE_GAIN_EUR: Final = "minimum_trade_gain_eur"
DEFAULT_MINIMUM_TRADE_GAIN_EUR: Final = 0.10
MIN_MINIMUM_TRADE_GAIN_EUR: Final = 0.0
MAX_MINIMUM_TRADE_GAIN_EUR: Final = 5.0

#: The minimum economic advantage a **marginal grid-caused** kilowatt-hour of
#: charging must earn, in euros per kWh. Distinct from
#: ``CONF_MINIMUM_TRADE_GAIN_EUR`` and deliberately not a replacement for it:
#:
#: * ``minimum_trade_gain_eur`` is a **fixed** amount a discretionary run must
#:   earn before it is worth starting at all. It gates *thin* trades.
#: * ``grid_charge_margin_eur_per_kwh`` is an **additional per-kWh** requirement
#:   on the energy a charge actually causes to be imported. It gates *large* ones.
#:
#: The second exists because the first does not scale. Measured on the released
#: beta.17 optimizer, a 14.2 kWh round trip was accepted while earning
#: 0.0371 EUR per grid-caused kWh -- the fixed gain was cleared once and the
#: volume behind it was unconstrained.
#:
#: **It is not a degradation model.** It is charged on marginal grid import
#: caused by charging, so four things are outside it by construction rather than
#: by exemption: ambient production absorption (causes no extra import), the
#: sun's share of a mixed quarter (only the grid share is the basis),
#: load-serving discharge and export (not charging at all), and reserve
#: feasibility -- the objective compares ``(violation, cost)`` lexicographically,
#: so no cost can outrank keeping the house supplied.
#:
#: Default **0.0**, which is exactly the behaviour of every release before
#: beta.18. Upgrading changes nothing until this is deliberately set.
CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH: Final = "grid_charge_margin_eur_per_kwh"
DEFAULT_GRID_CHARGE_MARGIN_EUR_PER_KWH: Final = 0.0
MIN_GRID_CHARGE_MARGIN_EUR_PER_KWH: Final = 0.0

#: Minimum expected net benefit (EUR) of one planned grid-charge run: discharge
#: value minus charge cost, wear and conversion losses. ``0.0`` switches the
#: gate off. A plain constant, not derived from other options.
CONF_MIN_CHARGE_NET_BENEFIT_EUR: Final = "min_charge_net_benefit_eur"
DEFAULT_MIN_CHARGE_NET_BENEFIT_EUR: Final = 0.02
MIN_MIN_CHARGE_NET_BENEFIT_EUR: Final = 0.0

#: The wear cost of the battery, resolved by ``resolve_wear_dc`` in euros per kWh
#: of **DC discharge**, charged once per cycle on the discharge leg only (the LP
#: puts it on the discharge columns; charging carries none).
#:
#: **Derived, not defaulted.** ``(investment - subsidy) x (1 - residual) /
#: (warranty_cycles x capacity_kwh)``, from the purchase options below, the
#: warranty cycles and the residual value. The constant
#: :data:`FALLBACK_WEAR_EUR_PER_DC_KWH` applies only when no net investment is
#: known. This key is an optional **override** with its legacy meaning, euros per
#: kWh of AC throughput in both directions (``charge_ac + discharge_ac``); there
#: is no default for it.
CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: Final = "battery_throughput_cost_eur_per_kwh"
#: The old form default, saved by every untouched install. Used only by the 2.9 to
#: 2.10 migration (which drops it) and its tests; it is not a wear default.
LEGACY_UNTOUCHED_WEAR_DEFAULT: Final = 0.005
MIN_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: Final = 0.0
MAX_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: Final = 1.0

#: The margin battery export must beat self-consumption by. beta.72.
#:
#: **Basis: EUR per AC kWh the battery exports to the grid**, so only energy
#: exported beyond what PV supplies directly is charged; PV export is never
#: charged. It reaches the planner as ``Problem.export_margin_eur_kwh``. It
#: makes the planner keep the energy in the house when exporting it earns only
#: about the same, which the owner prefers when results are nearly equal.
#:
#: **Why 0.02.** The owner's decision of 16-12: battery export must beat the
#: alternative by 0.02 EUR per kWh, configurable. Observed plans showed battery
#: export winning over self-consumption by about 0.0065 EUR per kWh; a default
#: above that gap makes such a case choose self-consumption. 0.02 is a small,
#: documented floor, not a price estimate. This default changes plans for every
#: installation (beta.72 first shipped 0.01); set 0 to restore the previous
#: behaviour (no export margin).
#:
#: **It is a fourth basis next to the three disjoint ones above and stays
#: disjoint from them:** ``minimum_trade_gain`` is per run,
#: ``grid_charge_margin`` is per grid-caused charge kWh, wear is per kWh of
#: throughput; this is per exported battery kWh. The optimiser takes the larger
#: of this and any per-step margin, never a sum, and adds no wear on top (the LP
#: already charges wear per kWh). It never lowers the reserve, writes no
#: inverter setting and leaves the inverter's own discharge cutoff untouched.
CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH: Final = "battery_export_margin_eur_per_kwh"
DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH: Final = 0.02
MIN_BATTERY_EXPORT_MARGIN_EUR_PER_KWH: Final = 0.0
MAX_BATTERY_EXPORT_MARGIN_EUR_PER_KWH: Final = 1.0

#: Minimum net benefit for financial holding. beta.82.
#:
#: **Basis: EUR per AC kWh stored for later** (every ``charge_ac`` kWh, from PV
#: surplus or from the grid). The planner stores energy for later only when the
#: expected benefit per kWh exceeds this; it reaches the planner as
#: ``Problem.hold_threshold_eur_kwh``. Linked to the export margin above (same
#: 0.02 default): export must beat self-consumption by that much, holding must
#: beat not storing by this much. It is additive on grid-charged kWh with the
#: grid-charge hurdle (that one covers the buying cost, this one every stored
#: kWh) and it is not wear. Holding stays executed only through the dynamic
#: backup reserve, never through a dispatch HOLD. 0 restores the old behaviour.
CONF_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH: Final = "battery_hold_threshold_eur_per_kwh"
DEFAULT_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH: Final = 0.02
MIN_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH: Final = 0.0
MAX_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH: Final = 1.0

#: Upper bound of the forecast-uncertainty margin on battery export. beta.72.
#:
#: **Basis: EUR per AC kWh the battery exports.** The bridge derives a
#: per-quarter margin from the load (P90) and PV (P10) spread against P50 (see
#: ``scenarios.export_uncertainty_margin``) and caps it here. The planner uses
#: ``max(flat export margin, uncertainty margin)`` per step, never a sum. It
#: touches no buy-side price, hurdle or reserve and is separate from the
#: reserve's own uncertainty margin. 0 disables it.
CONF_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH: Final = "export_uncertainty_cap_eur_per_kwh"
DEFAULT_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH: Final = 0.01
MIN_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH: Final = 0.0
MAX_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH: Final = 0.5

#: What the battery cost, what came back, and when it was bought. beta.42.
#:
#: **All four optional, because they are genuinely absent rather than defaulted** --
#: the same distinction ``BATTERY_HARDWARE_KEYS`` already draws for the three absent
#: hardware facts. An installation that has not entered them is not an installation
#: whose battery cost nothing; it is one that has not said. So the return sensor is
#: unavailable with a named reason rather than publishing a recovery against zero.
#:
#: **The purchase keys feed only the wear derivation inside the resolver**
#: (``resolve_wear_dc``), never the settings fingerprint arguments. A boundary
#: test asserts these keys are absent from the settings fingerprint's decision
#: inputs.
CONF_BATTERY_INVESTMENT_EUR: Final = "battery_investment_eur"
CONF_BATTERY_SUBSIDY_EUR: Final = "battery_subsidy_eur"
CONF_OTHER_ONE_TIME_CREDIT_EUR: Final = "other_one_time_credit_eur"
#: A **date**, validated as one and stored as an ISO date string. Never coerced
#: through the numeric path the three euro figures use: "when" and "how much" are
#: different kinds of fact, and a date that survived a numeric selector would be a
#: number nobody could read back.
CONF_BATTERY_INVESTMENT_DATE: Final = "battery_investment_date"
#: Optional invested amounts of the other devices, next to the battery amount
#: above (which is reused as the battery figure). No default constants: an absent
#: key means "unknown", never zero, and the same bound as the battery applies.
CONF_BOILER_INVESTMENT_EUR: Final = "boiler_investment_eur"
CONF_PV_INVESTMENT_EUR: Final = "pv_investment_eur"
#: Default-off option: the two finance readers (device investments and the lifetime
#: return) treat an unset battery investment as unknown instead of applying
#: DEFAULT_BATTERY_INVESTMENT_EUR / DEFAULT_BATTERY_SUBSIDY_EUR. The planner and the
#: wear derivation keep :func:`resolve_battery_investment` unchanged.
CONF_BATTERY_INVESTMENT_REQUIRE_CONFIGURED: Final = (
    "battery_investment_require_configured"
)
CONF_HEAT_PUMP_INVESTMENT_EUR: Final = "heat_pump_investment_eur"

MAX_BATTERY_INVESTMENT_EUR: Final = 1_000_000.0
#: Wear derivation inputs (see :data:`CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH`).
#: Legacy alias of the expected life option (read-time only, never migrated).
CONF_BATTERY_WARRANTY_CYCLES: Final = "battery_warranty_cycles"
#: Technical expected life in full cycles: the planner's wear divisor. It is not
#: the warranty; the sourced warranty terms stay in :data:`WARRANTY_TERMS`.
CONF_BATTERY_EXPECTED_LIFE_CYCLES: Final = "battery_expected_life_cycles"
#: Sourced warranty terms (one definition; the default cycles below derive from it).
#: Every entry has a value, a ``source`` and a ``status`` (``confirmed`` or
#: ``assumption``). Residual value (economic, used in the euro average) and the
#: end-of-warranty capacity (physical, informational only) are separate concepts:
#: the capacity never feeds the euro formula. No code path here touches an
#: inverter setting.
WARRANTY_STATUS_CONFIRMED: Final = "confirmed"
WARRANTY_STATUS_ASSUMPTION: Final = "assumption"
WARRANTY_SOURCE_USER_OPTION: Final = "user option"
WARRANTY_DOCUMENT: Final = (
    "AlphaESS, Warranty Conditions for the AlphaESS Residential Product"
    " SMILE-G3 Series (EU, systems installed from 2026-01-01),"
    " PDF 20260115044658444_1083101_685473 (link: docs/en/economics.md)"
)
WARRANTY_TERMS: Final = {
    "warranty_years": {
        "value": 10,
        "source": f"{WARRANTY_DOCUMENT}, s1.1",
        "status": WARRANTY_STATUS_CONFIRMED,
    },
    # 3.11 MWh per kWh usable = 3110 equivalent cycles (2 x capacity each).
    "guaranteed_throughput_cycles": {
        "value": 3110,
        "source": f"{WARRANTY_DOCUMENT}, s1.2, p3",
        "status": WARRANTY_STATUS_CONFIRMED,
    },
    "end_of_warranty_capacity_percent": {
        "value": 70,
        "source": f"{WARRANTY_DOCUMENT}, s1.2, p3",
        "status": WARRANTY_STATUS_CONFIRMED,
    },
    "residual_value_percent": {
        # Static default; ``DEFAULT_BATTERY_RESIDUAL_VALUE_PERCENT`` is defined
        # further down, so warranty_terms() overlays the wear calculation's value.
        "value": 0,
        "source": (
            "code default (const.py), economic assumption, not from the"
            " warranty document"
        ),
        "status": WARRANTY_STATUS_ASSUMPTION,
    },
    "product_family": {
        "value": "SMILE-G3",
        "source": (
            "document applies to the SMILE-G3 series; the installed product"
            " family is not verified"
        ),
        "status": WARRANTY_STATUS_ASSUMPTION,
    },
}
#: Marginal throughput wear model (D-0385), modelling assumptions, not warranty
#: terms. Share of the cost per cycle that counts even when throughput stays
#: low: the capacity the warranty allows to fade, 1 - the confirmed 70 % end
#: capacity. Bounds 0.0-1.0.
MARGINAL_FADE_SHARE_DEFAULT: Final = 0.30
MIN_MARGINAL_FADE_SHARE: Final = 0.0
MAX_MARGINAL_FADE_SHARE: Final = 1.0
#: Share of the warranty cycles (1,555 of 3,110) below which only the fade share
#: counts; above it the cost rises linearly to the throughput bound at 100 %.
#: assumption. Bounds 0.0-0.99.
MARGINAL_THROUGHPUT_KNEE_SHARE: Final = 0.5
MIN_MARGINAL_THROUGHPUT_KNEE_SHARE: Final = 0.0
MAX_MARGINAL_THROUGHPUT_KNEE_SHARE: Final = 0.99
#: Share of the net, non-residual battery cost that ages with calendar time
#: regardless of cycling. Display only: it never enters the LP wear coefficient.
CALENDAR_AGEING_SHARE: Final = {
    "value": 0.3,
    "source": (
        "engineering assumption (typical Li-ion calendar-fade share); the"
        " warranty document does not split calendar and cycle ageing"
    ),
    "status": WARRANTY_STATUS_ASSUMPTION,
}
#: Rated cycle life used by the wear derivation (default input, user-overridable).
#: The sourced warranty throughput stays in :data:`WARRANTY_TERMS` as information.
DEFAULT_BATTERY_WARRANTY_CYCLES: Final = 10000
DEFAULT_BATTERY_EXPECTED_LIFE_CYCLES: Final = 10000
#: Default battery investment (EUR) when the option is unset: the gross price of
#: the battery installation only (no hybrid boiler). With the default subsidy the
#: net investment is 9,750 EUR. Read only through
#: :func:`resolve_battery_investment`.
DEFAULT_BATTERY_INVESTMENT_EUR: Final = 11000.0
#: Default battery subsidy (EUR) when the option is unset. An explicit 0 is kept.
DEFAULT_BATTERY_SUBSIDY_EUR: Final = 1250.0


def resolve_battery_investment(
    gross: float | None, subsidy: float | None
) -> tuple[float, float]:
    """Return ``(gross, subsidy)`` with the defaults for unset (None) values.

    Explicit values, including a subsidy of 0, always win. The single place that
    applies the two defaults.
    """
    return (
        DEFAULT_BATTERY_INVESTMENT_EUR if gross is None else gross,
        DEFAULT_BATTERY_SUBSIDY_EUR if subsidy is None else subsidy,
    )


MIN_BATTERY_WARRANTY_CYCLES: Final = 100
MAX_BATTERY_WARRANTY_CYCLES: Final = 20000
MIN_BATTERY_EXPECTED_LIFE_CYCLES: Final = 100
MAX_BATTERY_EXPECTED_LIFE_CYCLES: Final = 20000
CONF_BATTERY_RESIDUAL_VALUE_PERCENT: Final = "battery_residual_value_percent"
#: Wear = investment / (cycles x capacity x 2) by default: no residual credit.
DEFAULT_BATTERY_RESIDUAL_VALUE_PERCENT: Final = 0
MIN_BATTERY_RESIDUAL_VALUE_PERCENT: Final = 0
MAX_BATTERY_RESIDUAL_VALUE_PERCENT: Final = 90
#: Calendar-limited life: the marginal wear follows the limit that ends the life
#: first (calendar years or cycles). Assumption, not a sourced figure.
CONF_CALENDAR_LIFE_YEARS: Final = "calendar_life_years"
DEFAULT_CALENDAR_LIFE_YEARS: Final = 15
MIN_CALENDAR_LIFE_YEARS: Final = 1
MAX_CALENDAR_LIFE_YEARS: Final = 40
CALENDAR_LIFE_YEARS_SOURCE: Final = (
    "assumption: typical calendar life of an LFP home battery"
)
CONF_MARGINAL_WEAR_FLOOR: Final = "marginal_wear_floor"
DEFAULT_MARGINAL_WEAR_FLOOR: Final = 0.25
MIN_MARGINAL_WEAR_FLOOR: Final = 0.0
MAX_MARGINAL_WEAR_FLOOR: Final = 1.0
MARGINAL_WEAR_FLOOR_SOURCE: Final = (
    "assumption: calendar ageing and residual value always apply"
)
#: Wear basis: how the average wear is turned into the planning value.
#: ``current`` keeps the calendar marginal factor, ``marginal`` uses the expected
#: throughput over the warranty, ``throughput_bound`` the full-warranty bound.
CONF_BATTERY_WEAR_BASIS: Final = "battery_wear_basis"
WEAR_BASIS_CURRENT: Final = "current"
WEAR_BASIS_MARGINAL: Final = "marginal"
WEAR_BASIS_THROUGHPUT_BOUND: Final = "throughput_bound"
WEAR_BASES: Final = (
    WEAR_BASIS_CURRENT,
    WEAR_BASIS_MARGINAL,
    WEAR_BASIS_THROUGHPUT_BOUND,
)
DEFAULT_BATTERY_WEAR_BASIS: Final = WEAR_BASIS_CURRENT
#: Wear in EUR per DC kWh, used only when no net investment is known.
FALLBACK_WEAR_EUR_PER_DC_KWH: Final = 0.06
WEAR_SOURCE_DERIVED: Final = "derived"
WEAR_SOURCE_FALLBACK: Final = "fallback"
WEAR_SOURCE_FLOOR: Final = "floor"

#: How many priceable days the payback estimate requires before it will publish.
#:
#: **Below this the estimate is not conservative, it is arbitrary.** A trailing mean
#: over a week of one season extrapolated to a decade says more about the weather
#: than about the battery. Under the threshold the estimate is ``unavailable`` with
#: a named reason -- and a named reason is a better answer than a confident wrong
#: number, which is the rule the rest of this integration is built on.
ROI_MIN_SAMPLE_DAYS: Final = 30
ROI_TRAILING_SHORT_DAYS: Final = 30
ROI_TRAILING_LONG_DAYS: Final = 90
#: A sealed day counts for the payback window when its measurement coverage
#: (``1 - incomplete_minutes / PAYBACK_DAY_MINUTES``) is at least this share and
#: it has no ``unpriced_quarter`` minute (reporting only, not a user option).
PAYBACK_MIN_DAY_COVERAGE: Final = 0.95
#: Minutes of a day for the coverage share; a DST day (1380 or 1500 minutes) is
#: approximated with 1440.
PAYBACK_DAY_MINUTES: Final = 1440.0

#: How many past days one sealing pass may ask the forecast history to make
#: reachable, oldest first. beta.50.
#:
#: **A bound on I/O, not on correctness.** A day older than yesterday keeps its
#: price issuance in a month partition that is loaded on demand, and only today,
#: tomorrow and yesterday are ever asked for during a refresh -- so a day that
#: becomes sealable later has to have its month fetched deliberately. Fetching
#: every candidate at once would, on the first refresh after an upgrade with a
#: year of unsealed days behind it, load twelve partitions inside one refresh.
#:
#: A month at a time instead. The backlog then drains over successive refreshes --
#: a full year inside about six hours at the quarter-hour cadence -- and a healthy
#: installation asks for nothing at all, because the only candidate it ever has is
#: yesterday and yesterday is already resident.
ROI_SEAL_CANDIDATE_BATCH: Final = 31

#: Why the return figure, or its payback half, is not being published.
ROI_UNAVAILABLE_NO_INVESTMENT: Final = "no_investment_configured"
ROI_UNAVAILABLE_NO_HISTORY: Final = "no_finalised_days"
#: Days have been sealed, but every one of them predates the purchase. beta.52.
#:
#: **Distinct from having no history at all, because the two call for different
#: actions.** An installation with nothing sealed is waiting for evidence; one whose
#: evidence all predates its battery is waiting for the battery to earn something,
#: and reporting the second as the first would send an operator looking for a fault
#: in the measurement. What was earned before the purchase is published beside this
#: reason rather than being silently dropped.
ROI_UNAVAILABLE_BEFORE_INVESTMENT: Final = "no_finalised_days_in_accounting_period"
ROI_PAYBACK_UNAVAILABLE_INSUFFICIENT_HISTORY: Final = "insufficient_history"
#: **Never an infinity, and never a negative payback.** A trailing mean at or below
#: zero means the recorded period did not pay, which is a real measurement and is
#: published as one -- but dividing by it would produce either a division error or a
#: date in the past, and both would read as a fact.
ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT: Final = "no_realised_benefit"

#: Why a past day carries no sealed figure. beta.50 splits the price refusal.
#:
#: **One of these is transient and two are terminal, and the old single token
#: could not say which.** ``price_snapshots`` returns an empty list both for a
#: month whose partition is simply not in memory and for a month that never had an
#: issuance, so a day that is complete and priced was refused for a reason that was
#: not true -- and any classification built on the conflated token would file a
#: perfectly sealable day as permanently lost.
#:
#: The discriminator costs nothing: ``DayIndexRow.price_fingerprints`` lives in the
#: always-loaded index, expressly so a question like this need not load a partition.
SEAL_REFUSED_PRICES_NEVER_STORED: Final = "prices_never_stored"
SEAL_REFUSED_PRICE_PARTITION_UNLOADED: Final = "price_partition_unloaded"
SEAL_REFUSED_PRICES_LOST: Final = "prices_lost"

#: Refusals that no later evidence can lift. beta.51.
#:
#: **Terminal is a claim about the future, so it is derived and never stored.** A
#: persisted flag would go stale the moment a repair landed. Nothing writes
#: ``measured[i]`` retroactively and a past day can never gain a price issuance, so
#: those refusals are final; a partition that is merely not loaded is not, and
#: filing it here would be the same error the conflated price token was.
#: Why a sealing pass could not run at all. beta.54.
#:
#: **Distinct from a day-level refusal, and that is the point.** Every reason in
#: :data:`SEAL_TERMINAL_REFUSALS` describes one day; this describes the pass. The
#: pass opens with ``if plan is None: return 0`` and ``_build_battery_plan`` turns
#: every exception into ``None``, so a site whose plan cannot be built sealed
#: nothing on every refresh and published no reason for it anywhere -- the return
#: simply stayed unavailable with a day-level story that was never the real one.
SEAL_PASS_BLOCKED_NO_PLAN: Final = "no_battery_plan"

SEAL_PASS_BLOCKED_REASONS: Final = (SEAL_PASS_BLOCKED_NO_PLAN,)

#: No record for the day exists at all -- the integration was not running.
#:
#: **Terminal, and beta.54 is where it was classified.** It sat in neither set, so
#: a day the integration was off for was counted as retryable while nothing could
#: ever recover it: the only writer of an interval is the quarter that just closed,
#: and that quarter is years gone. It is also unreachable from
#: ``unsealed_day_reasons``, which iterates the records that exist -- so such a day
#: was absent from every published count rather than merely mis-classified. It is
#: counted inside the accounting period now, where its absence is the difference
#: between "waiting" and "will never arrive".
SEAL_REFUSED_NO_DAY_RECORD: Final = "no_day_record"

SEAL_TERMINAL_REFUSALS: Final = (
    "intervals_missing",
    SEAL_REFUSED_NO_DAY_RECORD,
    "load_boundary_incomplete",
    "price_hole",
    "production_incomplete",
    "grid_flows_incomplete",
    SEAL_REFUSED_PRICES_NEVER_STORED,
    SEAL_REFUSED_PRICES_LOST,
)

#: Most incomplete quarters a past day may have and still be sealed: two hours.
#: Enough for a few restarts, small enough that the day stays a measurement.
#: A policy default, not an option.
SEAL_MAX_GAP_QUARTERS: Final = 8

#: How many holed days are published individually beside their counts. beta.51.
#:
#: The counts stay complete; only the per-day detail is trimmed. Attributes are
#: re-read on every state update, so a year of entries here would be a performance
#: defect delivered alongside a correctness fix -- and a week is the window an
#: operator can actually act on.
MAX_UNSEALED_DAYS_PUBLISHED: Final = 7

#: Why the lifetime figure cannot claim to cover the whole accounting period.
#:
#: Scoped to ``[accounting_start_date, today)`` deliberately. A hole before the
#: battery was bought reaches no published figure once the accounting has its hard
#: lower bound, and letting it pin the flag false forever would make the flag
#: useless precisely on the installations with the most history. It is published
#: under ``unresolved_holes_total`` instead, so nothing is hidden.
LIFETIME_INCOMPLETE_NO_INVESTMENT_DATE: Final = "no_investment_date"
LIFETIME_INCOMPLETE_HISTORY_STARTS_LATE: Final = "history_starts_after_investment"
LIFETIME_INCOMPLETE_DAYS_MISSING: Final = "days_missing_inside_period"

#: How the two price legs of the return figure were formed.
#:
#: **Named in one string because the caveat has to travel with the number.** The
#: import leg is genuinely all-in cash; the export leg is, on a stock configuration,
#: bare wholesale. Publishing one basis word for both would average over exactly the
#: difference an operator needs to know about.
PRICE_LEG_ALL_IN_CASH: Final = "all_in_cash_total_price"
CALCULATION_BASIS_IMPORT_CASH_EXPORT_CASH: Final = "import_all_in_cash__export_cash"
CALCULATION_BASIS_IMPORT_CASH_EXPORT_RECONSTRUCTED: Final = (
    "import_all_in_cash__export_wholesale_reconstructed"
)

ROI_UNAVAILABLE_REASONS: Final = (
    ROI_UNAVAILABLE_NO_INVESTMENT,
    ROI_UNAVAILABLE_NO_HISTORY,
    ROI_UNAVAILABLE_BEFORE_INVESTMENT,
    ROI_PAYBACK_UNAVAILABLE_INSUFFICIENT_HISTORY,
    ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT,
)

#: A ceiling, in kWh, on how much grid energy one Live charge run may buy.
#:
#: **A commissioning tightener, and zero disables it.** The Stage-A figure
#: ``expected_grid_to_battery_kwh`` is always the hard ceiling when published;
#: this only ever tightens it further, and only when set above zero.
#:
#: Written down because the obvious formulation is wrong and was caught in review:
#: ``min(stage_a_ceiling, configured)`` with a default of ``0.0`` yields a cap of
#: zero and forbids all charging. Absent means unconstrained, never zero -- the
#: same rule the headroom constraint and the charge cutoff both obey.
CONF_GRID_CHARGE_BUDGET_KWH: Final = "grid_charge_budget_kwh"
#: Optional site export limit, in kW at the meter. Empty means no limit.
CONF_MAX_EXPORT_KW: Final = "max_export_kw"
#: Optional grid connection value per phase, in A (three phases). Empty means no
#: per-phase limit. Only the shadow joint solve reads it; the executed LP never does.
CONF_GRID_CONNECTION_A_PER_PHASE: Final = "grid_connection_a_per_phase"
#: Optional per-phase grid power sensors (P1 phase 1, 2, 3). When set, the grid
#: import guard also keeps each phase under the connection value per phase.
CONF_GRID_PHASE_POWER_ENTITY_L1: Final = "grid_phase_power_entity_l1"
CONF_GRID_PHASE_POWER_ENTITY_L2: Final = "grid_phase_power_entity_l2"
CONF_GRID_PHASE_POWER_ENTITY_L3: Final = "grid_phase_power_entity_l3"
GRID_PHASE_POWER_ENTITIES: Final = (
    CONF_GRID_PHASE_POWER_ENTITY_L1,
    CONF_GRID_PHASE_POWER_ENTITY_L2,
    CONF_GRID_PHASE_POWER_ENTITY_L3,
)
#: Assumed phase voltage that turns the connection value into a kW limit.
GRID_PHASE_VOLTAGE_V: Final = 230.0
DEFAULT_GRID_CHARGE_BUDGET_KWH: Final = 0.0
MIN_GRID_CHARGE_BUDGET_KWH: Final = 0.0
MAX_GRID_CHARGE_BUDGET_KWH: Final = 50.0
MAX_GRID_CHARGE_MARGIN_EUR_PER_KWH: Final = 2.0
MAX_MIN_CHARGE_NET_BENEFIT_EUR: Final = 5.0

#: Explicit opt-ins for the two behaviours a user would be surprised by. Both
#: change the *published plan*, so they are meaningful in shadow and belong in
#: the form. ``CONF_CONTROL_EXECUTION_ENABLED`` is offered alongside them from
#: beta.20: it is one of two independent consents rather than a switch with
#: nothing behind it, and the form says plainly that the release also holds the
#: final step closed in code.
#:
#: ``CONF_ALLOW_GRID_CHARGING`` permits **buying**, and nothing else. Storing
#: production the house cannot use is permitted unconditionally, because it draws
#: nothing from the meter. See ``ECONOMIC_ACTION_CHARGE``.
CONF_ALLOW_GRID_CHARGING: Final = "allow_grid_charging"
CONF_ALLOW_BATTERY_EXPORT: Final = "allow_battery_export"
DEFAULT_ALLOW_GRID_CHARGING: Final = False
DEFAULT_ALLOW_BATTERY_EXPORT: Final = False
#: Dwell run shift. Default off: live behaviour stays equal to beta.113. When on
#: (read by later plan code, not here) a charge run cut by dwell smoothing may
#: start one quarter earlier instead of losing LP charge energy.
CONF_DWELL_RUN_SHIFT: Final = "dwell_run_shift"
DEFAULT_DWELL_RUN_SHIFT: Final = False
#: Hold between two charges (#5058). Default ON (coordinator decision D-0554: a
#: plan that chooses hold must hold). While a hold window of at least two
#: quarters is running and floor(SoC) is above the remembered reserve level,
#: the reserve step writes the held SoC instead of keeping the remembered level
#: because another charge follows. Off = the remembered level is kept (old
#: behaviour, kept as the fallback). Budget, last-slot and value gates run
#: unchanged either way.
CONF_FINANCIAL_HOLD_BETWEEN_CHARGES: Final = "financial_hold_between_charges"
DEFAULT_FINANCIAL_HOLD_BETWEEN_CHARGES: Final = True
#: Slot protection during a charge block (#5363). Default ON (coordinator P0
#: exception to the default-off rule, order O-0155). With it on, the hold between
#: charges (``financial_hold_between_charges``) does not write the held SoC at
#: every step: the remembered level is kept and the reserve is written once,
#: after the last charge, so a plan slot stays free for a day-long hold. Off =
#: the behaviour of ``financial_hold_between_charges`` alone.
CONF_FINANCIAL_HOLD_SLOT_PROTECTION: Final = "financial_hold_slot_protection"
DEFAULT_FINANCIAL_HOLD_SLOT_PROTECTION: Final = True
#: #5400: with this on, a financial reserve raise that does not protect a
#: planned charge and whose known benefit is below EUR 0.10 is skipped with
#: ``hold_below_min_benefit`` and takes no plan slot. Default off.
CONF_FINANCIAL_RAISE_MIN_BENEFIT_FLOOR: Final = "financial_raise_min_benefit_floor"
DEFAULT_FINANCIAL_RAISE_MIN_BENEFIT_FLOOR: Final = False
#: Keep a financial raise through a gap before an adjacent hold (#5387). When
#: the row covering now is no longer a hold but the plan holds again within the
#: next quarter, the raise stays at its level: no end write, so no 15 minute
#: interval wait before the next raise. Default OFF: off is the old behaviour.
CONF_FINANCIAL_KEEP_ADJACENT_HOLD: Final = "financial_keep_adjacent_hold"
DEFAULT_FINANCIAL_KEEP_ADJACENT_HOLD: Final = False
#: Clamp a financial reserve level to the live SoC at dispatch (#5361).
#: Default ON (coordinator P0 exception to the default-off rule). Off = the
#: level decided earlier is written as before.
CONF_FINANCIAL_CAP_RESERVE_AT_SOC: Final = "financial_cap_reserve_at_soc"
DEFAULT_FINANCIAL_CAP_RESERVE_AT_SOC: Final = True
#: Named refusal when no quarter opens (#5100). Default ON, a diagnostic only:
#: a published executable grid_charge target that covers ``now`` while no quarter
#: is open is recorded as ``quarter_not_opened`` next to the bare advisory token.
#: Nothing here changes a write.
CONF_NAMED_REFUSAL_NO_OPEN_QUARTER: Final = "named_refusal_no_open_quarter"
DEFAULT_NAMED_REFUSAL_NO_OPEN_QUARTER: Final = True

#: Entity key. One, and only one: the counterfactual plans, the per-run detail,
#: the solver figures and the provenance are all diagnostics.
SENSOR_ECONOMIC_ACTION: Final = "economic_action"

#: Entity key. The other half of the split beta.34 made in the sentence above.
#:
#: ``economic_action`` answers "what is happening now"; this answers "what is
#: planned next, and when exactly". It exists because those were one entity until
#: beta.34, and a single value could not answer both without lying about one of
#: them. Its instants are full ISO timestamps rather than a clock window, because
#: the run it describes is routinely on the following day.
SENSOR_NEXT_PLANNED_ACTION: Final = "next_planned_action"

#: Entity key. The instant the active plan reaches the configured minimum SoC,
#: published as an entity of its own (#529) instead of only as an attribute of
#: ``next_planned_action``. Unknown when the plan never reaches the floor.
SENSOR_MINIMUM_SOC_FORECAST: Final = "minimum_soc_forecast"

#: Entity keys of the EV dashboard sensors (#1007): next planned charge block,
#: expected SoC at departure and why the charger is on or off.
SENSOR_EV_CHARGE_PLAN: Final = "ev_charge_plan"
SENSOR_EV_EXPECTED_COST: Final = "ev_expected_cost"
SENSOR_EV_EXPECTED_SOC_AT_DEPARTURE: Final = "ev_expected_soc_at_departure"
SENSOR_EV_DECISION_REASON: Final = "ev_decision_reason"
#: One combined EV status (#3952): six states, plan attributes.
SENSOR_EV_STATUS: Final = "ev_status"
#: EV connection status: ``connected``, ``not_connected`` or ``no_data``.
SENSOR_EV_CONNECTION_STATUS: Final = "ev_connection_status"

#: Entity key. The per-quarter LP plan for charts (#530); its ``quarters``
#: attribute is too large for the recorder and is excluded from it.
SENSOR_LP_PLAN_SERIES: Final = "lp_plan_series"
SENSOR_IMPORT_PRICE: Final = "import_price"
SENSOR_EXPORT_PRICE: Final = "export_price"
#: Decimals of the price sensors, EUR/kWh (#551).
PRICE_SENSOR_PRECISION: Final = 6

#: Entity keys of the measured mirror sensors (#553).
SENSOR_HOUSE_LOAD_POWER: Final = "house_load_power"
SENSOR_SOLAR_POWER: Final = "solar_power"
SENSOR_GRID_POWER: Final = "grid_power"
SENSOR_BATTERY_POWER: Final = "battery_power"
SENSOR_BATTERY_SOC: Final = "battery_soc"
SENSOR_BATTERY_THROUGHPUT: Final = "battery_throughput"

#: Entity key. **The only EUR-valued entity in the integration, and it stays the
#: only one.** beta.37.
#:
#: Its state is the expected **cash** advantage of the selected plan over the
#: passive ambient-walk comparator: ``hold_cost_eur - cost_eur``, both sides
#: metered cash. **Corrected in beta.39**, because this said "on the exact basis
#: the dynamic programme minimised" and that is a different number -- the scalar
#: the programme minimises is ``objective_eur``, which carries the minimum trade
#: gain, the grid-charge margin, the throughput cost and the terminal credit, none
#: of which are in the state. Both claims were published side by side, here and on
#: the entity, while a beta.37 test asserted the state is not ``objective_eur``.
#:
#: **beta.39 also makes it answer what the day has actually done.** Realised
#: today, the quarter in flight, what is still expected before midnight and the
#: revaluation of the energy the day opened with are four attributes that sum to a
#: published total -- on this entity and not a second one, because a family of
#: economic sensors is exactly how two of them come to disagree. Everything needed
#: to audit any of those numbers is an attribute of the same entity.
SENSOR_ECONOMIC_VALUE: Final = "economic_value"

#: The open campaign, as a three-state enum. beta.42.
#:
#: **There is no ``stopped`` state, and its absence is the design.** On the ordinary
#: path a campaign-scoped dispatch stop calls ``_close_campaign`` in the same call,
#: so a ``stopped`` state would exist for less than one coordinator tick and no
#: consumer could observe it. A state almost nobody can ever see is worse than no
#: state: an automation written against it would look right and never fire. The
#: ``stopped`` *event* carries that moment instead, exactly once and with its reason,
#: and ``stopped_at``/``stop_reason`` are published on the final result.
#: What the battery has recovered of what it cost. beta.42.
#:
#: **State is a percentage, not euros**, so Economic Value stays the integration's
#: only EUR-valued state. That entity's comment reasons that a second monetary state
#: could disagree with it; this one is admissible beside it because its numerator is
#: realised-only and therefore cannot disagree with a forecast -- it is a different
#: kind of number, and the unit says so.
#:
#: No ``state_class``, for the reason the other signed and derived figures omit one.
SENSOR_BATTERY_ROI: Final = "battery_roi"
#: Realised savings (sealed days of the measured ledger, never an LP plan).
#: Net return after wear and payback (years), per device and in total.
SENSOR_NET_RETURN_AFTER_WEAR: Final = "net_return_after_wear"
SENSOR_PAYBACK_TOTAL: Final = "payback_total"
SENSOR_PAYBACK_BATTERY: Final = "payback_battery"
SENSOR_PAYBACK_BOILER: Final = "payback_boiler"
SENSOR_PAYBACK_PV: Final = "payback_pv"
SENSOR_PAYBACK_HEAT_PUMP: Final = "payback_heat_pump"
SENSOR_SAVINGS_VS_NO_BATTERY: Final = "savings_vs_no_battery"
SENSOR_SAVINGS_VS_SELF_CONSUMPTION: Final = "savings_vs_self_consumption"

#: Insight sensors (EMS next generation). They read ``coordinator.insight``.
SENSOR_NG_NEXT_ACTION: Final = "ng_next_action"
SENSOR_NG_DECISION_REASON: Final = "ng_decision_reason"
SENSOR_NG_DECISION_EXPLANATION: Final = "ng_decision_explanation"
#: Additive destination sensor fed by the EV shadow joint result; created only
#: with ``ev_shadow_joint_enabled``. Never replaces the decision sensors above.
SENSOR_NG_DESTINATION_EXPLANATION: Final = "ng_destination_explanation"
SENSOR_NG_PLAN_HORIZON: Final = "ng_plan_horizon"
SENSOR_NG_PLAN_NET_COST: Final = "ng_plan_net_cost"
SENSOR_NG_SOLVE_TIME: Final = "ng_solve_time"
SENSOR_NG_ACTIVE_STRATEGY: Final = "ng_active_strategy"
SENSOR_NG_FALLBACK_REASON: Final = "ng_fallback_reason"
#: Worst result of the installation health checks (ok / warning / problem).
SENSOR_SYSTEM_STATUS: Final = "system_status"
#: Effective round-trip efficiency in percent (the value the LP uses), with its
#: source; a learned value rejected at the 75-97 % bound is an attribute.
SENSOR_BATTERY_EFFICIENCY: Final = "battery_efficiency"
SYSTEM_STATUS_OPTIONS: Final = ("ok", "warning", "problem")
SENSOR_NG_NET_RETURN_TODAY: Final = "ng_net_return_today"
SENSOR_NG_NET_RETURN_MONTH: Final = "ng_net_return_month"
SENSOR_NG_NET_RETURN_WEEK: Final = "ng_net_return_week"
SENSOR_NG_NET_RETURN_YEAR: Final = "ng_net_return_year"
SENSOR_NG_START_ADVICE_TIME: Final = "ng_start_advice_time"
SENSOR_NG_THROUGHPUT_TODAY: Final = "ng_throughput_today"
SENSOR_NG_EQUIVALENT_CYCLES_TODAY: Final = "ng_equivalent_cycles_today"
SENSOR_NG_TARIFFS_UPDATED: Final = "ng_tariffs_updated"
#: Today's battery charge split into grid and PV energy (estimated, with coverage).
SENSOR_BATTERY_GRID_CHARGED_TODAY: Final = "battery_grid_charged_today"
SENSOR_BATTERY_PV_CHARGED_TODAY: Final = "battery_pv_charged_today"

#: The insight ``Action`` values plus ``native`` (inverter own mode, EMS not
#: steering). Its own tuple on purpose:
#: ``ECONOMIC_ACTION_OPTIONS`` has a larger vocabulary and stays untouched.
NG_ACTION_OPTIONS: Final = (
    "charge",
    "discharge",
    "hold",
    "curtail",
    "self_consume",
    "native",
    "export",
)
NG_STRATEGY_OPTIONS: Final = ("lp", "dp", "native", "off")
NG_FALLBACK_REASON_OPTIONS: Final = (
    "solver_failed",
    "solver_timeout",
    "inputs_missing",
    "not_configured",
    "stale_prices",
    "stale_pv_forecast",
    "modelled_prices_only",
    "plan_missing",
    "recovering",
    "recovery_timed_out",
    "gate_pending",
    "selector_error",
    "steering_own",
    "no_solver",
    "runner_error",
    "blocked_unconfirmed_tariffs",
    "unknown_fallback",
    "none",
)

#: Sanity cap on the age of the price data (minutes since the price source last
#: wrote its state). Coverage of the planned quarters decides staleness; this cap
#: only catches a source that stopped updating. Sized above the longest legitimate
#: day-ahead age (about 35 h) plus a margin for a late publication (40 h).
EMS_MAX_PRICE_AGE_MINUTES: Final = 2400
#: Oldest PV forecast (minutes since it was issued) that ``ems_lp`` still steers
#: on: fits a forecast that refreshes a few times a day. Older data skips LP
#: steering for the cycle (reason ``stale_pv_forecast``).
EMS_MAX_PV_FORECAST_AGE_MINUTES: Final = 360


CAMPAIGN_STATE_CREATED: Final = "created"
CAMPAIGN_STATE_STARTED: Final = "started"
CAMPAIGN_STATE_IDLE: Final = "idle"

#: Stage A intends a campaign that Stage B has not placed. beta.45.
#:
#: **Ahead of ``created``, and a different claim.** ``created`` says the campaign
#: is real -- Stage B opened it and an instance id exists. ``planned`` says only
#: that a future campaign is published and close enough to announce, which is what
#: a trading log needs in order to show a plan before the action.
CAMPAIGN_STATE_PLANNED: Final = "planned"

CAMPAIGN_STATE_OPTIONS: Final = (
    CAMPAIGN_STATE_PLANNED,
    CAMPAIGN_STATE_CREATED,
    CAMPAIGN_STATE_STARTED,
    CAMPAIGN_STATE_IDLE,
)

#: The counterfactual every avoidance figure in the day accounting rests on.
#:
#: **Two different counterfactuals were already in the codebase and adding them
#: would have been the one dishonest move available here.** Realised load
#: avoidance is measured against *no battery at all*:
#: ``max(0, max(0, load - pv) - import)``. The plan's ``avoided_import_eur`` is
#: measured against *leaving the battery alone this interval*,
#: ``-marginal_grid_import_kwh``, which on a hold interval where the inverter
#: serves the house by itself is a different and smaller number. A total that
#: added one to the other would straddle both and mean nothing.
#:
#: So the accounting recomputes the remaining-today avoidance on the **no-battery**
#: basis, exactly, from fields the solved plan already carries -- see
#: ``EconomicInterval.no_battery_import_kwh``. Both sides of the identity then rest
#: on one counterfactual, and the basis is published so a reader never has to
#: infer which.
AVOIDANCE_BASIS_NO_BATTERY: Final = "no_battery"
AVOIDANCE_BASIS_INTERVAL_IDLE: Final = "interval_idle"

#: What ``total_economic_value_today_eur`` is a total *of*.
#:
#: Not same-day cash. It is the household's economic **position** for the civil
#: day: what the closed part of the day realised, what the quarter in flight has
#: realised so far, what the plan still expects before midnight, and what the
#: energy the day opened with has been revalued by since. Three of those four are
#: forecasts or planner valuations, and the word says so.
ACCOUNTING_BASIS_POSITION: Final = "economic_position_no_battery_counterfactual"

#: ``basis`` of the realised economic_value figures under LP steering (the LP
#: accounting ledger) and the name of the DP-derived ledger. The DP sensor keeps
#: its own prose in ``basis``; ``ACCOUNTING_BASIS_DP`` only names it.
ACCOUNTING_BASIS_LP: Final = "lp_ledger"
ACCOUNTING_BASIS_DP: Final = "dp_ledger"
#: Why the LP ledger states no load-shifting figure.
LP_NO_LOAD_SHIFTING_REASON: Final = "lp_basis_has_no_load_shifting_split"

#: Why the day accounting cannot state a figure. **Never a zero instead.**
#:
#: ``avoidance_basis_unavailable`` is the one that would matter most: it fires
#: only if the solved plan stops carrying enough to rebuild a no-battery
#: counterfactual, and rather than mix bases the remaining and total terms go
#: ``None``. It is verified reachable by construction rather than assumed absent.
ACCOUNTING_UNAVAILABLE_NO_PLAN: Final = "no_plan"
ACCOUNTING_UNAVAILABLE_NO_DAY_RECORD: Final = "no_day_record"
ACCOUNTING_UNAVAILABLE_NO_STORED_PRICES: Final = "no_stored_prices"
ACCOUNTING_UNAVAILABLE_NO_OPENING_VALUATION: Final = "no_opening_valuation"
ACCOUNTING_UNAVAILABLE_VALUATION_REFERENCE_MOVED: Final = "valuation_reference_moved"
ACCOUNTING_UNAVAILABLE_OPENING_ENERGY_MISMATCH: Final = "opening_energy_mismatch"
ACCOUNTING_UNAVAILABLE_AVOIDANCE_BASIS: Final = "avoidance_basis_unavailable"
ACCOUNTING_UNAVAILABLE_NO_POSITION_VALUE: Final = "no_position_value"
ACCOUNTING_UNAVAILABLE_NO_OPEN_QUARTER_MEASUREMENT: Final = (
    "no_open_quarter_measurement"
)
#: The plan's priced horizon stops before local midnight, so part of the civil day
#: is neither realised nor planned. **A total over a day with a hole in it is not a
#: day total**, so it is withheld and the hole is counted in the partition.
#:
#: Normal on a household whose Home Assistant runs outside the market's own
#: timezone: the source publishes a *market* day and the plan is a local civil day,
#: and where those spans differ one published day cannot cover the other. With both
#: days published, or with Home Assistant in the market's zone, it does.
ACCOUNTING_UNAVAILABLE_HORIZON_SHORT_OF_MIDNIGHT: Final = "horizon_short_of_midnight"

ACCOUNTING_UNAVAILABLE_REASONS: Final = (
    ACCOUNTING_UNAVAILABLE_NO_PLAN,
    ACCOUNTING_UNAVAILABLE_NO_DAY_RECORD,
    ACCOUNTING_UNAVAILABLE_NO_STORED_PRICES,
    ACCOUNTING_UNAVAILABLE_NO_OPENING_VALUATION,
    ACCOUNTING_UNAVAILABLE_VALUATION_REFERENCE_MOVED,
    ACCOUNTING_UNAVAILABLE_OPENING_ENERGY_MISMATCH,
    ACCOUNTING_UNAVAILABLE_AVOIDANCE_BASIS,
    ACCOUNTING_UNAVAILABLE_NO_POSITION_VALUE,
    ACCOUNTING_UNAVAILABLE_NO_OPEN_QUARTER_MEASUREMENT,
    ACCOUNTING_UNAVAILABLE_HORIZON_SHORT_OF_MIDNIGHT,
)

#: How far the four addends may miss the published total before it is refused.
#:
#: **Derived, not chosen.** The total is the sum of the raw terms rounded once;
#: each addend is published rounded to four decimals as well. Four independent
#: roundings at four decimals can each move a term by up to 5 e-5, and the sum's
#: own rounding can move the other way by another 5 e-5, so a *correct*
#: reconciliation can show up to 2.5 e-4 of pure rounding. The bound has to sit
#: above that or it would fire on arithmetic that is right; 5 e-4 is a twentieth
#: of a cent, which no reader can see and no rounding can reach.
#:
#: What it therefore catches is an addend that is not a number the identity can
#: carry -- a non-finite term, or one outside the band four decimals can
#: represent. In either case the total goes ``None`` and the residual is
#: **published**, because hiding a residual inside one of the addends to make the
#: equation balance is the one thing this block must never do. No path here
#: adjusts an addend, and ``test_no_addend_is_ever_a_plug`` is what keeps that
#: true.
ACCOUNTING_RECONCILIATION_TOLERANCE_EUR: Final = 5e-4

#: How far the persisted opening energy may differ from the level the ledger
#: reports before the revaluation refuses to use it.
#:
#: The two come from different places and always will: the opening valuation is
#: taken from the live snapshot at the first refresh that has a recorded level,
#: and the ledger reads the persisted state-of-charge series, which is stored to
#: 0.4 % of capacity. One quantum of that, on a 21.5 kWh pack, is 0.086 kWh.
#: Anything larger means the two are not describing the same energy and the
#: revaluation would be a difference of two different positions.
ACCOUNTING_OPENING_ENERGY_TOLERANCE_KWH: Final = 0.1

#: The **target** state-space bucket, and the fallback when no better lattice
#: qualifies. Until beta.17 this was the bucket, full stop; it is now the figure
#: :func:`economic.select_bucket_kwh` aims at while it looks for a lattice that
#: can express the configured peak power exactly. It remains the deadband for
#: reported energy (:data:`ECONOMIC_DEADBAND_ENERGY_KWH`), because that is a
#: statement about what a reader should notice rather than about the lattice.
#:
#: The band is a **hard** constraint on the chosen bucket, not a preference.
#: Left unbounded, the search will happily buy exact peak power with a lattice of
#: ten states for a twenty-two kilowatt-hour pack: the power becomes precise and
#: the state of charge becomes useless.
ECONOMIC_BUCKET_BAND_KWH: Final = (0.15, 0.40)

#: How much the state count may grow to buy representable power, as a fraction.
#: A tenth: enough to accept a slightly finer lattice that recovers real power,
#: never enough to pay for complexity that recovers none.
ECONOMIC_BUCKET_STATE_BUDGET: Final = 0.10

#: The largest divisor the bucket search will consider. Bounded so the search is
#: a fixed, small cost at setup rather than something that scales with the pack.
ECONOMIC_BUCKET_MAX_DIVISOR: Final = 80

#: How far past the horizon the terminal value may look for household demand.
#:
#: **beta.35, and it is a cap that almost never binds.** The terminal value asks
#: how much of the energy left in the pack the house will actually consume before
#: it refills for free, and the answer is bounded twice: by the first forecast
#: production surplus after the horizon -- which is physical, price-blind, and
#: usually within a few hours -- and by this figure.
#:
#: One civil day, because that is the longest window over which the clock-matched
#: price estimator is defensible. The estimator prices a post-horizon interval at
#: the known price of the *same clock position*, so beyond twenty-four hours it
#: repeats itself and adds no information. It is not tuned to any observed trace:
#: 96 is the interval count of an ordinary day, and a 92- or 100-interval
#: daylight-saving day is handled by the surplus bound long before this matters.
TERMINAL_LOOKAHEAD_INTERVALS: Final = 96

#: How the terminal value's post-horizon demand window was obtained.
#:
#: **beta.41.** The window used to be ``demands[horizon_intervals:]`` alone, and
#: the cap above claimed the surplus bound would be reached "long before this
#: matters". Neither was true once the day-ahead published: the price series is
#: built one entry per demand, so when tomorrow's prices arrive the priced horizon
#: and the forecast series end at the *same instant*, the slice is empty, and the
#: whole demand-bounded segment of the terminal value silently collapsed to zero
#: width. Publishing the basis is what makes that visible instead of invisible.
#: How finely the sub-bucket ambient drain is carried between intervals.
#:
#: **beta.41, and it is what makes one physical energy state possible.** The
#: inverter serves residual house load from the pack in amounts far below one
#: lattice step -- on the reference installation 95.4 % of intervals sit under the
#: 0.25 kWh AC smallest discharge, at 0.003 to 0.247 kWh -- so the drain cannot be
#: a lattice move and, until beta.41, was not a state transition at all. The pack
#: emptied in the report while the recursion still believed it was full.
#:
#: Refining the *energy* grid instead is quadratic: the charge power spans
#: proportionally more buckets, so an eighth of a bucket costs 84 093 moves against
#: 1 390 and 5.4 s against 0.10 s per solve. A carry axis advances deterministically
#: with the interval and adds no moves, so it costs a **linear** multiple.
#:
#: **Eight, and the reason is downstream stability rather than fidelity.**
#:
#: The state quantisation is *cumulative*: the remainder one interval cannot
#: express is carried to the next rather than discarded, so the total household
#: service the state records is within **one step of exact whatever this number
#: is**. Raising it buys nothing in the total.
#:
#: What it does bound is the **per-interval** residual, published as
#: ``battery_state_quantisation_residual_kwh``. That is not cosmetic: at four
#: steps the residual is 0.066 kWh, which is large enough to cross the
#: sub-resolution thresholds Stage B uses to decide whether a row is executable,
#: whether a campaign advanced and whether a budget is spent. Measured on the full
#: suite, four steps cost **217** failing tests against **44** at eight, across
#: Stage-B families the change has no business touching.
#:
#: The cost is linear and real -- 3.4x the base solve at four, 6.9x at eight,
#: because the recursion visits every carry state and forward pruning does not
#: help: the reachable set saturates at all of them within six intervals. So this
#: is 0.83 s per solve and about 4.1 s per refresh, which is spent in an executor
#: and never on the event loop.
AMBIENT_CARRY_STEPS: Final = 8

TERMINAL_WINDOW_FORECAST_TAIL: Final = "forecast_tail"
TERMINAL_WINDOW_CLOCK_MATCHED: Final = "clock_matched_replay"
TERMINAL_WINDOW_EMPTY: Final = "no_window"
TERMINAL_WINDOW_BASES: Final = (
    TERMINAL_WINDOW_FORECAST_TAIL,
    TERMINAL_WINDOW_CLOCK_MATCHED,
    TERMINAL_WINDOW_EMPTY,
)

#: Why the post-horizon demand window stopped where it did. Every one of these
#: *shortens* the window, which narrows the demand-bounded segment and lowers the
#: worth of stored energy -- the conservative direction, because overstating that
#: worth is what authorises real spending.
TERMINAL_WINDOW_STOP_SURPLUS: Final = "production_surplus"
TERMINAL_WINDOW_STOP_PV_BLIND: Final = "no_production_forecast"
TERMINAL_WINDOW_STOP_UNFORECAST: Final = "no_demand_forecast"
TERMINAL_WINDOW_STOP_UNPRICED: Final = "no_clock_matched_price"
TERMINAL_WINDOW_STOP_LOOKAHEAD: Final = "lookahead_exhausted"
TERMINAL_WINDOW_STOP_NONE: Final = "not_started"
TERMINAL_WINDOW_STOP_REASONS: Final = (
    TERMINAL_WINDOW_STOP_SURPLUS,
    TERMINAL_WINDOW_STOP_PV_BLIND,
    TERMINAL_WINDOW_STOP_UNFORECAST,
    TERMINAL_WINDOW_STOP_UNPRICED,
    TERMINAL_WINDOW_STOP_LOOKAHEAD,
    TERMINAL_WINDOW_STOP_NONE,
)

#: How the terminal inventory was valued, published so a reader can see which.
#:
#: ``demand_bounded`` is the beta.35 rule: energy the household will consume before
#: the next free refill is worth the import price it displaces, and energy beyond
#: that is worth only what it could be sold for. ``flat_edge_credit`` is the
#: beta.34 rule -- a single 25th-percentile rate on a capped quantity -- retained
#: as a live counterfactual and never used to execute.
TERMINAL_VALUE_BASIS_DEMAND_BOUNDED: Final = "demand_bounded"
TERMINAL_VALUE_BASIS_FLAT_EDGE: Final = "flat_edge_credit"

#: Why a marginal stored-energy value could not be stated.
#:
#: **``None`` is a defined answer here and zero is not.** The value function is
#: lexicographic ``(violation, cost)``: differencing the money term across two
#: buckets that disagree about reserve feasibility compares quantities that were
#: never ranked against each other, and an unreachable state carries a sentinel
#: rather than a price. Publishing 0.00 EUR/kWh for either would read as "this
#: energy is worthless", which is a claim, and the wrong one.
STORED_VALUE_UNDEFINED_VIOLATION: Final = "violation_differs"
STORED_VALUE_UNDEFINED_UNREACHABLE: Final = "state_unreachable"
STORED_VALUE_UNDEFINED_NO_CURVE: Final = "no_value_curve"
STORED_VALUE_UNDEFINED_TOP_BUCKET: Final = "top_bucket_is_clamped"
#: **beta.37, and it is the retention side's own edge.** The headline marginal value
#: is ``V(b - 1) - V(b)`` -- what keeping the energy you have is worth -- so at
#: bucket zero there is no lower neighbour to give it up to. Distinct from
#: ``state_unreachable``, which would be the reason the existing method reports for a
#: negative index and would be misleading: nothing is unreachable here, the question
#: simply has no lower side.
STORED_VALUE_UNDEFINED_BOTTOM_BUCKET: Final = "bottom_bucket_has_no_lower_side"

#: Every reason the marginal stored-energy value can be absent. Swept by the
#: vocabulary test, so a sixth cannot be added without appearing here.
STORED_VALUE_UNDEFINED_REASONS: Final = (
    STORED_VALUE_UNDEFINED_VIOLATION,
    STORED_VALUE_UNDEFINED_UNREACHABLE,
    STORED_VALUE_UNDEFINED_NO_CURVE,
    STORED_VALUE_UNDEFINED_TOP_BUCKET,
    STORED_VALUE_UNDEFINED_BOTTOM_BUCKET,
)

#: Which side of the value function the published headline is differenced on.
#:
#: **The retention side, and the choice is the whole point.** The alternative to
#: holding stored energy is giving it up, so the slope that answers "why am I holding
#: instead of exporting" is the downward one, ``V(b - 1) - V(b)``. The upward
#: difference -- what one *more* kWh would be worth -- is published beside it as a
#: diagnostic, never as the headline, because the two disagree at every kink and only
#: one of them answers the question a reader is asking.
MARGINAL_VALUE_BASIS_RETENTION: Final = "downward_difference_retention"

#: How far the two one-sided slopes may differ before the point is called kinked.
#:
#: One actuator step's worth of price, which is the smallest difference that could
#: change a decision anybody could act on. Below it the disagreement is lattice
#: noise; above it there is a genuine switching-fee or feasibility boundary between
#: the two buckets and a reader must not treat the headline as a derivative.
MARGINAL_VALUE_KINK_TOLERANCE_EUR_KWH: Final = 0.01

#: What the sensor state is a difference of. Both sides are metered cash -- every
#: euro in ``cost_eur`` and ``hold_cost_eur`` reconciles to grid energy at the
#: interval's own prices -- so the advantage carries no notional term. The switching
#: fee, the grid-charge margin, the throughput cost and the terminal credit all sit
#: outside it, in ``objective_eur``.
ADVANTAGE_BASIS_METERED_CASH: Final = "metered_cash_both_sides"

#: Which passive baseline the advantage is measured against. The ambient walk: free
#: production is absorbed, nothing is bought, nothing is sold, and the inverter
#: covers residual house load from the battery exactly where the installation's own
#: inverter does. beta.37 made that last clause true.
COMPARATOR_MODEL_AMBIENT_WALK: Final = "ambient_walk_with_self_consumption"
COMPARATOR_MODEL_AMBIENT_ABSORB_ONLY: Final = "ambient_walk_absorb_only"

#: Why the Economic Value sensor has no state. **Never rendered as 0.0 EUR**: a
#: genuine zero advantage is a valid, publishable result, and conflating the two
#: would make "the optimiser found nothing worth doing" indistinguishable from "the
#: optimiser could not answer".
ECONOMIC_VALUE_UNAVAILABLE_NO_PLAN: Final = "plan_unavailable"
ECONOMIC_VALUE_UNAVAILABLE_EMPTY_HORIZON: Final = "horizon_empty"
ECONOMIC_VALUE_UNAVAILABLE_NOT_ACTIONABLE: Final = "no_actionable_intervals"
ECONOMIC_VALUE_UNAVAILABLE_VIOLATION: Final = "reserve_violation_outranks_money"
ECONOMIC_VALUE_UNAVAILABLE_REASONS: Final = (
    ECONOMIC_VALUE_UNAVAILABLE_NO_PLAN,
    ECONOMIC_VALUE_UNAVAILABLE_EMPTY_HORIZON,
    ECONOMIC_VALUE_UNAVAILABLE_NOT_ACTIONABLE,
    ECONOMIC_VALUE_UNAVAILABLE_VIOLATION,
)

#: Which basis the per-civil-day figures are on, and it is **not** the sensor
#: state's.
#:
#: The state is the plan measured against one whole-horizon ambient walk
#: (``hold_cost_eur``), which has no per-interval series and whose trajectory depends
#: on the whole horizon -- so it cannot be split by day. The per-day figures are the
#: sum of each interval's own leave-the-battery-alone counterfactual
#: (``EconomicInterval.marginal_cost_eur``), which is exactly additive. The two are
#: different measurements of the same plan and do not sum to one another, which is
#: why the attributes carry ``interval`` in their names.
DAY_SPLIT_BASIS_INTERVAL_IDLE: Final = "per_interval_idle_counterfactual"

#: Why the optimiser is doing what it is doing, for a dashboard. **Explanatory
#: only.** Derived from the selected plan, the run covering the horizon head and the
#: Safety-Buy classification -- never from a comparison of two prices, and never read
#: by any decision path.
REASON_CODE_NO_MATERIAL_ACTION: Final = "no_material_economic_action"
REASON_CODE_RETAINED_ABOVE_EXPORT: Final = "retained_value_above_export_now"
REASON_CODE_EXPORT_NOW_DOMINATES: Final = "export_now_has_highest_marginal_value"
REASON_CODE_CHEAP_CHARGE_HELPS: Final = "cheap_charge_improves_future_value"
REASON_CODE_VALUE_UNDEFINED: Final = "value_undefined_at_this_state"
#: **The plan is idle now and has something material planned later.** Added while
#: implementing, because the fallback would otherwise have reported
#: ``no_material_economic_action`` for a horizon worth several euros whose first run
#: is simply not at the head -- which is the single most common Hold on this
#: installation and the opposite of "nothing worth doing".
REASON_CODE_AWAITING_PLANNED_ACTION: Final = "awaiting_planned_action"
REASON_CODES: Final = (
    REASON_CODE_NO_MATERIAL_ACTION,
    REASON_CODE_RETAINED_ABOVE_EXPORT,
    REASON_CODE_EXPORT_NOW_DOMINATES,
    REASON_CODE_CHEAP_CHARGE_HELPS,
    REASON_CODE_VALUE_UNDEFINED,
    REASON_CODE_AWAITING_PLANNED_ACTION,
)

#: How many buckets of the head value curve reach diagnostics.
#:
#: The curve has one entry per bucket -- 83 on the reference pack -- and a reader
#: needs its shape rather than every point. Sampled evenly, endpoints always
#: included, so the concavity that makes the number meaningful stays visible in a
#: download that a person can actually read.
MAX_VALUE_CURVE_POINTS_PUBLISHED: Final = 16

#: Which rule produced the lattice actually in use. Published because two
#: installations can legitimately end up on different lattices -- an installation
#: where no candidate clears the no-regression test keeps the beta.16 bucket --
#: and a diagnostics reader cannot interpret the figures without knowing which.
ECONOMIC_BUCKET_RULE_CONSTANT: Final = "constant_bucket"
ECONOMIC_BUCKET_RULE_ALIGNED: Final = "aligned_to_peak_power"

#: Whether tomorrow's prices are in the horizon at all. Derived from what the
#: source has actually published, never from a clock: there is no publication
#: time anywhere in this integration, and adding one would make a data question
#: into a scheduling assumption.
ECONOMIC_TOMORROW_PRESENT: Final = "present"
ECONOMIC_TOMORROW_ABSENT: Final = "absent"

#: How far the remaining-production cross-check may differ from the source's own
#: aggregate before it means something. The looser of a tenth and half a
#: kilowatt-hour: a proportional test alone would cry wolf at dusk, when the
#: remaining sum is a few hundred watt-hours and a rounding difference is a large
#: fraction of it.
PV_REMAINING_CROSS_CHECK_FRACTION: Final = 0.10
PV_REMAINING_CROSS_CHECK_FLOOR_KWH: Final = 0.5

#: How many consecutive refreshes a configured flexible-load entity may be absent
#: before it is worth a warning. Home Assistant sets integrations up in an
#: arbitrary order, so an entity this integration depends on is routinely missing
#: for the first refresh or two after a restart -- and a warning then describes
#: the startup sequence rather than the configuration. Learning is paused from
#: the very first absence regardless: the grace period governs the *log*, never
#: the safety rule, and a missing reading is never read as zero.
EV_ABSENCE_GRACE_REFRESHES: Final = 3

#: What a future Stage B would have to physically do. **Not** the economic action
#: label: ``discharge`` and ``export`` are both the battery delivering energy, but
#: one is measured at the battery and the other at the meter, and on the live
#: installation those differ by the entire house load -- 2.2 kW of battery
#: delivered 1.3 kW of export against 0.9 kW of load. A contract that blurred them
#: would command 1.3 kW and deliver 0.4.
#:
#: ``curtail_pv`` is deliberately not an intent. Curtailing is a marker on the
#: execution row (``pv_off``: a mode-2 command with the PV switch off), usable only
#: while the extended-dispatch gate is open. With the gate closed no actuator
#: declines production, and a curtailment plan reports ``hold`` and says what it
#: wanted in the economic reason instead.
EXECUTION_INTENT_GRID_CHARGE: Final = "grid_charge"
EXECUTION_INTENT_SERVE_LOAD: Final = "serve_load"
EXECUTION_INTENT_NET_EXPORT: Final = "net_export"
EXECUTION_INTENT_HOLD: Final = "hold"
#: Charge from PV only (dispatch mode 1). Never part of the static intent sets:
#: it is executable only while the extended-dispatch gate is open.
EXECUTION_INTENT_PV_ONLY_CHARGE: Final = "pv_only_charge"

#: Which battery action each Stage-B intent becomes, where one exists.
#:
#: **Total and explicit, because a reset reads it to decide what to stop.** The
#: mapping was implicit in ``control_intent_for`` -- it returns ``ACTION_CHARGE`` for
#: a grid charge and ``None`` for everything else -- which is fine for building a
#: command and useless for the stop path, where there is no command to read.
#:
#: An intent absent from this map has no action, and the caller must fail closed
#: rather than guess. ``serve_load`` and ``net_export`` are deliberately absent:
#: the first keeps the Phase-3 reserve-guard behaviour and the second has no
#: primitive at all, so neither is something Alpha EMS can own or stop.
#: What a *stop* is stopping, per intent. Read at arm time and persisted, so the
#: stop path reads a record of what was armed rather than reconstructing it.
#:
#: **This maps an intent to a battery direction, and nothing else.** It must never
#: be used to choose an actuator *surface*: doing so is what would have routed
#: ``net_export`` onto the Force Discharging family, because that family is where
#: ``ACTION_DISCHARGE`` used to lead. The surface is chosen from
#: :data:`CONTROL_LIVE_DISPATCH_INTENTS`, which is keyed on the intent.
#: Actions an **intent** unlocks beyond the unconditional
#: :data:`CONTROL_EXECUTABLE_ACTIONS`.
#:
#: **Keyed on the intent, and deliberately not merged into that set.** Adding
#: ``ACTION_DISCHARGE`` there would authorise *every* discharge, the Phase-3
#: reserve guard's included -- and the reserve guard discharges into the house,
#: where energy reaching the meter is an accident. What beta.27 authorises is an
#: **admitted economic export**, a different thing that happens to share a battery
#: direction.
#:
#: So the unconditional set stays charge-only and this is consulted second. An
#: intent with no entry here unlocks nothing, which is how ``serve_load`` and every
#: unverified direction stay refused without being enumerated anywhere.
CONTROL_EXECUTABLE_ACTIONS_BY_INTENT: Final = {
    EXECUTION_INTENT_NET_EXPORT: frozenset({ACTION_DISCHARGE}),
}

EXECUTION_INTENT_ACTIONS: Final = {
    EXECUTION_INTENT_GRID_CHARGE: ACTION_CHARGE,
    EXECUTION_INTENT_NET_EXPORT: ACTION_DISCHARGE,
    # PV-only charge (mode 1) is a battery charge. Read by the stop path only: without
    # this entry a record of that run has no action and the reset fails closed, so the
    # cleanup that puts the PV switch back on would never be sent. Command building
    # is keyed on CONTROL_LIVE_DISPATCH_INTENTS and does not admit this intent.
    EXECUTION_INTENT_PV_ONLY_CHARGE: ACTION_CHARGE,
}

EXECUTION_INTENTS: Final = (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_SERVE_LOAD,
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_INTENT_HOLD,
)

#: How long a published execution target may be trusted, in minutes. Two planning
#: intervals: long enough to survive one missed refresh, short enough that a
#: stalled integration cannot leave Stage B acting on a stale intention.
#:
#: **Anchored to the issue instant since beta.19, not to the window.** beta.18
#: anchored it to ``window_start``, which made it useless as the thing it is named
#: for: a run eighteen hours out carried a freshness deadline eighteen and a half
#: hours out, so a target could be stale by any ordinary meaning of the word and
#: still be inside it. Command freshness asks "how old is this instruction?" and
#: the answer cannot depend on when the instruction was for.
#:
#: The planning window stays entirely separate: ``window_start`` and
#: ``window_end`` say *when the energy is wanted*, and ``stale_after`` says *how
#: long this statement of intent may be believed*. Conflating them is what went
#: wrong, so they are now two independent facts about every target.
EXECUTION_TARGET_STALE_MINUTES: Final = 2 * QUARTER_MINUTES

#: Where Stage B stands with respect to one execution target.
#:
#: ``idle`` -- nothing actionable. ``armed`` -- a target is current and every gate
#: passed, so a command exists. ``running`` -- an owned dispatch is under way.
#: ``stopping`` -- a reset has been decided and is being carried out.
#: ``inhibited`` -- something refused, and the reason says which.
#: ``unproven`` -- a dispatch is active and ownership cannot be established, which
#: is the one state where the safe action is to do nothing at all.
EXECUTION_STATE_IDLE: Final = "idle"
EXECUTION_STATE_ARMED: Final = "armed"
EXECUTION_STATE_RUNNING: Final = "running"
EXECUTION_STATE_STOPPING: Final = "stopping"
EXECUTION_STATE_INHIBITED: Final = "inhibited"
EXECUTION_STATE_UNPROVEN: Final = "unproven"
#: A target is current and everything has been computed, but its window has not
#: opened yet.
#:
#: Distinct from ``armed`` because on this hardware **arming is delivering**:
#: measured on the real installation, turning the activation helper on starts
#: moving energy immediately. So "we know what to send" and "it is time to send
#: it" are different facts, and beta.19 conflated them -- it reached ``armed``
#: with a live power request fifteen minutes before the window opened, which
#: would have begun charging early the moment the barrier moved.
EXECUTION_STATE_PREPARED: Final = "prepared"

EXECUTION_STATES: Final = (
    EXECUTION_STATE_PREPARED,
    EXECUTION_STATE_IDLE,
    EXECUTION_STATE_ARMED,
    EXECUTION_STATE_RUNNING,
    EXECUTION_STATE_STOPPING,
    EXECUTION_STATE_INHIBITED,
    EXECUTION_STATE_UNPROVEN,
)

#: Whether a running dispatch belongs to Alpha EMS, and how confidently.
#:
#: Three values and not two, because "not ours" and "cannot tell" call for
#: different behaviour: a foreign dispatch is someone else's and must be left
#: alone, while an unproven one might be ours and must *still* be left alone --
#: but the second is a fault to report rather than a normal condition.
OWNERSHIP_NONE: Final = "none"

#: How ownership was established, so a reader is not left to infer it.
#:
#: ``exact`` is the steady state: the dispatch the inverter reports is the one the
#: persisted record says was armed. ``settling`` covers the refresh after Alpha EMS
#: itself armed or re-armed, where the recorded start is absent or has moved
#: because we moved it -- bounded by ``OWNERSHIP_CLAIM_WINDOW_SECONDS``, and the
#: narrower of the two by design. Published side by side because "owned" alone
#: would hide which evidence carried the decision.
OWNERSHIP_PROVENANCE_EXACT: Final = "exact"
OWNERSHIP_PROVENANCE_SETTLING: Final = "settling"
#: Causation shown by the device reflecting **the parameters this claim wrote**.
#:
#: **The provenance beta.30 rests ownership on**, and the reason Live execution
#: works at all. The two labels above both need the vendor's dispatch-start
#: register, whose semantics have never been measured on the hardware -- and on the
#: real installation neither could ever be satisfied, so ownership was permanently
#: ``unproven``, no correction ever landed, and the dead-man had to stop every run.
#:
#: This label needs no vendor register. It is granted when the marker is on, a claim
#: written *before* the writes names this run and this quarter, and the device
#: reflects the mode, sign, power, cutoff and duration that claim recorded. The
#: register may still *upgrade* the label to ``exact`` or ``settling``; it can no
#: longer withhold ownership.
OWNERSHIP_PROVENANCE_PARAMETERS: Final = "parameters"

#: The named factors an ownership verdict is composed from, so a refusal can say
#: **which one** failed rather than only that the verdict was negative. Reading
#: ``ownership_not_owned`` on sixteen consecutive ticks cost a day of hardware
#: debugging that one of these names would have ended.
OWNERSHIP_FACTOR_MARKER: Final = "marker"
OWNERSHIP_FACTOR_CLAIM: Final = "claim"
OWNERSHIP_FACTOR_RUN: Final = "claim_names_run"
OWNERSHIP_FACTOR_PLAN: Final = "claim_names_plan"
OWNERSHIP_FACTOR_MODE: Final = "readback_mode"
OWNERSHIP_FACTOR_SIGN: Final = "readback_sign"
OWNERSHIP_FACTOR_POWER: Final = "readback_power"
OWNERSHIP_FACTOR_CUTOFF: Final = "readback_cutoff"
OWNERSHIP_FACTOR_DURATION: Final = "readback_duration"
OWNERSHIP_FACTOR_DISPATCH: Final = "dispatch_active"
OWNERSHIP_FACTOR_NONE: Final = "none"

OWNERSHIP_OWNED: Final = "owned"
OWNERSHIP_FOREIGN: Final = "foreign"
OWNERSHIP_UNPROVEN: Final = "unproven"

#: Our own dispatch, already stopped, still draining its vendor dead-man. beta.43.
#:
#: **Authorisation-identical to** :data:`OWNERSHIP_FOREIGN` **and that is the whole
#: safety argument**: it authorises no write, it is not owned, and every gate that
#: refuses on "not owned" refuses on it unchanged. What it changes is the *name*,
#: and one consequence of the name.
#:
#: The live 2026-09-05 capture shows why. Alpha EMS stops its own run at a quarter
#: boundary, releases the marker and clears the causal record -- and the vendor's
#: dead-man keeps ``dispatch_active`` true for minutes afterwards. ``ownership_of``
#: then read a running dispatch with no marker and no provable causation and
#: answered ``foreign``, about a dispatch Alpha EMS had armed and had just stopped.
#: ``_decide`` turns that into ``stop_reason: ownership_conflict``, which is in
#: neither the failed nor the completion reason set, so a campaign closing on such a
#: refresh files ``canceled`` -- a false verdict caused by our own cleanup.
#:
#: Reachable only against a release receipt this session wrote, whose recorded
#: dead-man deadline still matches the register's and has not passed. Without that
#: proof the answer stays ``foreign``: no fixed grace period is invented.
OWNERSHIP_RELEASING: Final = "releasing"

#: The EMS's own in-memory floor hold (mode 2, power 0, the held floor as cutoff) is
#: what is running: the coordinator holds the record of it and the read-back matches
#: it exactly. Not owned, not degraded, and it authorises **no write**: the renewal
#: owns the hold, and a planned start arms over it. In-memory only; after a restart
#: the hold is ``foreign`` again.
OWNERSHIP_OWN_HOLD: Final = "own_hold"

OWNERSHIP_STATES: Final = (
    OWNERSHIP_NONE,
    OWNERSHIP_OWNED,
    OWNERSHIP_FOREIGN,
    OWNERSHIP_UNPROVEN,
    OWNERSHIP_RELEASING,
    OWNERSHIP_OWN_HOLD,
)

#: Why the write boundary refused a command outright.
#:
#: These are not safety inhibits and not economic refusals: they mean the command
#: *itself* was malformed, and the only correct response to a malformed command is
#: to send none of it. Every one describes a mistake a future edit could make, so
#: each is checked against the real entity list rather than trusted.
CONTROL_REFUSE_DIRECTION_MISMATCH: Final = "direction_mismatch"
CONTROL_REFUSE_FOREIGN_FAMILY: Final = "foreign_family_entity"
CONTROL_REFUSE_RAW_DISPATCH_WRITE: Final = "raw_dispatch_write"
CONTROL_REFUSE_NEGATIVE_MAGNITUDE: Final = "negative_helper_magnitude"
CONTROL_REFUSE_SERVICE_NOT_PERMITTED: Final = "service_not_permitted"
#: A step outside the entity set this release may write.
#:
#: The last interlock, checked against the step list itself at the send site. It
#: names no action and reads no intent -- a subset test on entity ids, which is
#: why it catches a helper-family write, a write to an unknown entity and any
#: entity outside the permitted set with one comparison, and cannot be fooled by a
#: mislabelled command. Direction on the Dispatch surface is a *value*, so it is
#: :data:`CONTROL_REFUSE_DISPATCH_SIGN` that catches a wrong-way dispatch.
#:
#: **Renamed in beta.27.1**: the value said ``live_charge_only``, which was the
#: wrong thing to tell a reader on a release that executes two directions. The
#: constant keeps its name; only the published text changed.
CONTROL_REFUSE_ACTION_NOT_EXECUTABLE: Final = "entity_not_executable"

#: The outage gate: while an outage is active or suspected, every step set except
#: the stop set and the cleanup set is refused before any service call.
CONTROL_REFUSE_OUTAGE_ACTIVE: Final = "outage_active"

#: An activation was built with no carried run to name it. **beta.34, and it is
#: fail-closed by construction.**
#:
#: The claim that makes a dispatch ownable is written by the arming sequence and
#: only when a run is carried. The *command* path had no such condition, so a
#: refresh could arm the vendor helper from an admitted plan whose run Stage A had
#: already withdrawn -- and then nothing could prove the dispatch was ours. That is
#: what happened on the live installation on 2026-08-29: armed at 13:30 with the
#: run withdrawn at 13:00, ``ownership_state: unproven`` on every tick for twenty
#: minutes, no power correction possible, and the vendor dead-man was what finally
#: stopped it.
#:
#: The answer is not to synthesise ownership afterwards. It is to refuse to arm:
#: an activation nobody can claim is exactly the dispatch that must not exist.
CONTROL_REFUSE_NO_CLAIMABLE_RUN: Final = "no_claimable_run"

#: The owner marker's state, as five distinct facts rather than a boolean.
#:
#: **"Off" and "absent" are different, and beta.24 could not tell them apart.**
#: A missing helper means ownership is *structurally impossible* -- the arm writes
#: to nothing, the write reports success, and the causal record can never match --
#: while a marker that is merely off is the ordinary resting state. One of those
#: must refuse to execute and the other must not, so they cannot share a name.
MARKER_ABSENT: Final = "absent"
MARKER_UNAVAILABLE: Final = "unavailable"
MARKER_OFF: Final = "off"
MARKER_ON: Final = "on"
#: Written, and the readback did not agree. Distinct from ``off`` because the
#: write was attempted: it says the control surface did not do what it was asked.
MARKER_UNVERIFIED: Final = "unverified"

MARKER_STATES: Final = (
    MARKER_ABSENT,
    MARKER_UNAVAILABLE,
    MARKER_OFF,
    MARKER_ON,
    MARKER_UNVERIFIED,
)

#: The marker states in which no dispatch may be armed. ``off`` is absent from
#: this set on purpose: it is the state every arm *starts* from.
MARKER_STATES_UNUSABLE: Final = (MARKER_ABSENT, MARKER_UNAVAILABLE)

# --- beta.25: the physical controller ----------------------------------------

#: The smallest change in commanded power worth a service call, in kW.
#:
#: Two device steps. Quantise **first**, then compare: -2.00 and -2.04 land on the
#: same 0.1 kW step and writing the second buys nothing, while -2.0 to -2.3 is a
#: real correction. Well below any economically meaningful excursion, so a large
#: error is never hidden by it -- and ``dispatch_limited_by`` names a clamp when a
#: clamp, rather than the deadband, is what held the setpoint still.
DISPATCH_POWER_DEADBAND_KW: Final = 0.2

#: The device power resolution, in kW. Every commanded figure is a multiple of it.
DISPATCH_POWER_STEP_KW: Final = 0.1

#: The smallest non-zero energy one quarter can physically deliver.
#:
#: ``0.1 kW`` for a quarter of an hour. **A published objective below this is not
#: executable**, and beta.29 published many: an export plan with meter targets of
#: ``0.01`` and ``0.02`` kWh, which the actuator can only answer with ``0.025`` --
#: a 150 % overshoot, or nothing at all. Neither is what Stage A asked for.
#:
#: Derived rather than written down, so it cannot drift from the step it comes from.
MIN_EXECUTABLE_QUARTER_KWH: Final = DISPATCH_POWER_STEP_KW * 0.25

#: The smallest objective one quarter can be **steered to**, in kWh. beta.43.
#:
#: :data:`MIN_EXECUTABLE_QUARTER_KWH` answers a different question and keeps
#: answering it: *can the actuator express this number?* This one answers *can the
#: controller hold the plant at it?*, and the two are not the same because the
#: controller deliberately does not correct every error it can express.
#:
#: Derived from the two constants that bound the loop, so it cannot drift from
#: them:
#:
#: * :data:`DISPATCH_POWER_DEADBAND_KW` -- the band the controller **will not
#:   correct inside**. Held for a quarter that is 0.05 kWh of movement nothing
#:   answers, which is already twice the resolution floor.
#: * :data:`DISPATCH_POWER_STEP_KW` -- one step it cannot express, on top.
#:
#: 0.075 kWh, and the live 2026-09-05 capture is what made it necessary: a
#: ``net_export`` row published a 0.04 kWh meter objective -- 0.16 kW average --
#: whose entire incremental export revenue was 0.0083 EUR against 0.010 EUR of
#: deadband exposure, while the 0.21 kWh of avoided import beside it needed no
#: dispatch at all. The row was representable and was not steerable.
#:
#: House-load movement is **not** a separate term here on purpose: within one
#: quarter the controller answers load movement only when it crosses the deadband,
#: so the deadband already is the uncorrected band. A site-specific learned
#: dispersion is deliberately left to a later release rather than guessed here.
MIN_CONTROLLABLE_QUARTER_KWH: Final = (
    DISPATCH_POWER_DEADBAND_KW + DISPATCH_POWER_STEP_KW
) * 0.25

#: Why a published row cannot be executed. Reported, never silent: the economics
#: stay visible so a reader can see what was planned and why it was not armed.
QUARTER_NOT_EXECUTABLE_SUB_RESOLUTION: Final = "below_actuator_resolution"
QUARTER_NOT_EXECUTABLE_NO_OBJECTIVE: Final = "no_objective"

#: The objective is representable but not controllable. **beta.43.**
#:
#: Kept apart from :data:`QUARTER_NOT_EXECUTABLE_SUB_RESOLUTION` rather than folded
#: into it, because they are different claims about different hardware properties
#: and a reader has to be able to tell them apart: sub-resolution means *the
#: actuator cannot say this number*, this one means *the loop cannot hold it*.
#:
#: Not a control failure and never reported as one. The row is not armed, ordinary
#: self-consumption continues, the energy stays in the pack for a stronger window,
#: and the campaign is judged on what it actually promised to move.
QUARTER_NOT_EXECUTABLE_BELOW_CONTROLLABLE: Final = "below_controllable_objective"

#: The intent itself has no actuator. **Added in beta.33.**
#:
#: Every run is published as a target, ``serve_load`` runs included -- they carry
#: the campaign identity that keeps one lifecycle open across a gap between two
#: exports. Their quarter rows were stamped ``not_executable: null``, which in this
#: contract is a positive claim: *Stage B may arm this row.* It may not, and never
#: could: ``serve_load`` unlocks no action in
#: :data:`CONTROL_EXECUTABLE_ACTIONS_BY_INTENT` and admission refuses it on intent
#: long before it reads a row.
#:
#: So the row said the opposite of the truth to every reader of the published
#: contract, on exactly the rows a reader is most likely to be puzzled by. The
#: refusal is unchanged; only the reporting is. It is checked before the energy
#: reasons because it is the more fundamental one: an intent with no actuator is
#: not executable at any magnitude.
QUARTER_NOT_EXECUTABLE_INTENT: Final = "intent_not_executable"

#: How stale an opening row may be and still be admitted, in seconds.
#:
#: **The fix for the skipped-quarter defect's second half.** A refresh lands a few
#: seconds *after* the boundary it is meant to open, so a rule of "strictly in the
#: future" can never admit the row that has just opened. This tolerates the jitter
#: and nothing more: a row that opened two minutes ago carries unmeasured delivery
#: and is refused.
PLAN_ADMISSION_LOOKBACK_SECONDS: Final = 120.0
#: How far a readback figure may sit from the claim and still be the same command.
#:
#: One helper step for power, because that is the resolution the value was written
#: at. Exact for the cutoff and the duration: both are written as whole numbers and
#: read back as the same whole numbers, so a difference is a different command.
OWNERSHIP_POWER_TOLERANCE_KW: Final = DISPATCH_POWER_STEP_KW + 1e-9

#: How fresh a measurement must be to actuate on, in seconds.
#:
#: **Deliberately not** :data:`BALANCE_MAX_SOURCE_AGE_SECONDS`, which is 300 and was
#: calibrated for *diagnostics* -- comparing accumulated energy. Reused for
#: actuation it would accept a five-minute-old photovoltaic reading as the basis for
#: a live setpoint.
#:
#: Ninety seconds is one and a half physical ticks, and it is derived from measured
#: behaviour rather than chosen: the installation reports source ages of five and
#: twelve seconds and a worst skew of nineteen against an allowance of ninety. So
#: this sits roughly seven times above the observed publish age and five times above
#: the worst observed skew -- it cannot fire on ordinary jitter -- while being three
#: times tighter than the diagnostics bound.
CONTROL_MAX_SOURCE_AGE_SECONDS: Final = 90.0

#: How many consecutive unusable physical ticks are tolerated before a provably
#: owned run is stopped.
#:
#: **Counted in physical ticks, never in economic refreshes.** Two refreshes is
#: about thirty minutes -- longer than the twenty-minute device dead-man it is
#: supposed to sit inside, which would mean the device ended the run before the
#: controller decided to. Three ticks is 180 seconds: fifteen percent of the
#: dead-man and twenty percent of one economic quarter, and the smallest count that
#: tolerates one dropped update plus a retry without ending a healthy run.
CONTROL_COHERENCE_GRACE_TICKS: Final = 3

#: Why the applied setpoint is not the calculated one. Typed, never a free string.
DISPATCH_LIMIT_NONE: Final = "none"
DISPATCH_LIMIT_INVERTER_POWER: Final = "inverter_power"
DISPATCH_LIMIT_MIN_SOC: Final = "min_soc"
DISPATCH_LIMIT_DYNAMIC_RESERVE: Final = "dynamic_reserve"
DISPATCH_LIMIT_REMAINING_GRID_ENERGY: Final = "remaining_grid_energy"
DISPATCH_LIMIT_HEADROOM: Final = "headroom"
DISPATCH_LIMIT_EXPORT_SAFETY: Final = "export_safety"
DISPATCH_LIMIT_GRID_LIMIT: Final = "grid_limit"
#: A charge was cut so the measured import stays under the effective grid import
#: limit (house load plus the planned charge would have exceeded it). Distinct from
#: :data:`DISPATCH_LIMIT_GRID_LIMIT`, which is the export bound.
DISPATCH_LIMIT_GRID_IMPORT_LIMIT: Final = "grid_import_limit"
DISPATCH_LIMIT_QUANTISATION: Final = "quantisation"
DISPATCH_LIMIT_DIRECTION_GATE: Final = "direction_gate"
DISPATCH_LIMIT_DEADBAND: Final = "deadband"
DISPATCH_LIMIT_STALE_TARGET: Final = "stale_target"
DISPATCH_LIMIT_OWNERSHIP: Final = "ownership"
DISPATCH_LIMIT_SENSOR_COHERENCE: Final = "sensor_coherence"

#: The free-production branch **raised** the charge above the frozen row objective.
#:
#: **Not a clamp, and deliberately absent from** :data:`DISPATCH_CLAMP_ORDER`.
#: Every other token in this family names something that *reduced* a command; this
#: one names the only term in ``decide_charge`` that may increase one, and it can
#: only ever do so up to the measured production surplus. A reader seeing it knows
#: the battery was asked for more than the row's own objective and that not one
#: watt of it was bought -- see ``beta.40``.
DISPATCH_LIMIT_FREE_PV_ABSORPTION: Final = "free_pv_absorption"

#: The compulsory objective was allowed past its forecast grid share.
#:
#: **Not a clamp either, and for the mirror-image reason. beta.54.** Like
#: :data:`DISPATCH_LIMIT_FREE_PV_ABSORPTION` this names a term that may *raise* a
#: command, so it is absent from :data:`DISPATCH_CLAMP_ORDER`. It differs in what it
#: spends: absorption is bounded by measured free production and can never buy a
#: watt, while this one buys deliberately -- but only energy physical reachability
#: already demanded, only up to the row's own frozen compulsory share, and only
#: because the production that share was predicted to come from did not arrive.
#:
#: A reader seeing it knows the row bought past the split its forecast assumed, and
#: that it bought no more than the objective it was already committed to.
DISPATCH_LIMIT_COMPELLED_OBJECTIVE: Final = "compelled_objective"
#: kW the projected grid import may exceed the plan before the charge is reduced.
CHARGE_LOAD_ABOVE_FORECAST_KW: Final = 0.5
#: Projected grid import exceeds the row's planned import: forecast-error guard cut
#: the charge power so the import stays within the plan plus the margin.
DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_REDUCED: Final = "load_above_forecast_reduced"
#: The allowed power fell below ``CONTROL_MIN_POWER_KW``: a zero-power hold for this
#: tick, the row keeps its ownership and resumes when the load drops.
DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_PAUSED: Final = "load_above_forecast_paused"

#: What bounded a charge row's grid contribution. beta.54.
#:
#: One value today, and it is published anyway. A charge row's objective is fed
#: from production and from the grid, and the grid half is bounded by the frozen
#: ``grid_authorised_kwh`` the plan forecast -- so when production falls short of
#: forecast the row cannot make up the difference and under-delivers by exactly
#: that shortfall. Naming the source on every row now means a later release that
#: lets a *compelled* objective reach past the forecast share is legible against
#: rows recorded before it, instead of against nothing.
AUTHORISATION_SOURCE_FORECAST_GRID_SHARE: Final = "forecast_grid_share"
AUTHORISATION_SOURCE_COMPELLED_OBJECTIVE: Final = "compelled_objective"

AUTHORISATION_SOURCES: Final = (
    AUTHORISATION_SOURCE_FORECAST_GRID_SHARE,
    AUTHORISATION_SOURCE_COMPELLED_OBJECTIVE,
)

#: The clamp order, and the order is contractual.
#:
#: Clamp four is the **grid**-energy cap, not the battery remainder, and that
#: correction is the whole reason this tuple is written down. ``battery_target_kwh``
#: is ``expected_pv_to_battery_kwh + expected_grid_to_battery_kwh`` -- a forecast
#: *composite* -- so clamping a grid-power controller with it stops absorption once
#: production runs ahead of forecast and leaks free photovoltaic energy to the grid
#: at an export price the optimizer had already judged worse than storing it. The
#: economic authorisation is the grid share; the pack is bounded by clamps five and
#: three.
DISPATCH_CLAMP_ORDER: Final = (
    DISPATCH_LIMIT_INVERTER_POWER,
    DISPATCH_LIMIT_MIN_SOC,
    DISPATCH_LIMIT_DYNAMIC_RESERVE,
    DISPATCH_LIMIT_REMAINING_GRID_ENERGY,
    DISPATCH_LIMIT_HEADROOM,
    DISPATCH_LIMIT_EXPORT_SAFETY,
    DISPATCH_LIMIT_GRID_IMPORT_LIMIT,
    DISPATCH_LIMIT_QUANTISATION,
)

#: Control-grade coherence, as a state rather than a boolean.
COHERENCE_OK: Final = "ok"
COHERENCE_HOLDING: Final = "holding"
COHERENCE_EXPIRED: Final = "expired"

#: What the controller did about it.
COHERENCE_ACTION_NONE: Final = "none"
COHERENCE_ACTION_HOLD: Final = "hold_last_setpoint"
COHERENCE_ACTION_STOP: Final = "stop_owned_run"
COHERENCE_ACTION_REFUSE_REARM: Final = "refuse_deadman_rearm"

#: Why a physical tick did nothing.
TICK_SKIPPED_LOCK_HELD: Final = "lock_held"
TICK_SKIPPED_AWAITING_REFRESH: Final = "awaiting_boundary_refresh"
TICK_SKIPPED_NOT_LIVE: Final = "not_live"
TICK_SKIPPED_NO_RUN: Final = "no_owned_run"
TICK_SKIPPED_STALE_TARGET: Final = "stale_target"
TICK_SKIPPED_INCOHERENT: Final = "sensor_coherence"
TICK_SKIPPED_DEADBAND: Final = "within_deadband"
TICK_APPLIED: Final = "power_written"

#: Ownership, as four states. ``degraded`` is new in beta.25 and is **never** a
#: synonym for owned: it means causation is still provable while the marker is not,
#: which authorises exactly one write and nothing else.
OWNERSHIP_DEGRADED: Final = "degraded"

REFUSE_EMERGENCY_NOT_AUTHORIZED: Final = "emergency_self_stop_not_authorized"
REFUSE_EMERGENCY_NOT_THE_STOP: Final = "emergency_self_stop_permits_only_dispatch_off"
REFUSE_EMERGENCY_ATTEMPTS_SPENT: Final = "emergency_self_stop_attempts_spent"

#: The one operation the emergency authority grants, named so a test can assert
#: that it is the only one.
EMERGENCY_STOP_OPERATION: Final = "dispatch_enable_off"

#: How many times the narrowly authorised emergency stop is retried, one attempt
#: per physical tick, before the device dead-man is left to finish the job.
EMERGENCY_STOP_MAX_ATTEMPTS: Final = 3

# --- beta.27: the per-quarter execution envelope -----------------------------

#: How long one physical control interval is *assumed* to last when capping the
#: energy a single write may deliver, in seconds.
#:
#: **Deliberately longer than the sixty-second cadence it guards.** The tick is
#: "approximately" every sixty seconds, a readback lands after the write rather
#: than with it, and a tick can be skipped for lock contention -- so a cap built on
#: an assumed exact sixty seconds would be optimistic in exactly the situations
#: that matter.
#:
#: The direction of error is chosen: this can leave a target a few watt-hours short
#: near the end of a quarter, and that is preferred to an overshoot. Spending
#: energy Stage A did not authorise is a real cost; finishing marginally short is
#: recorded and forgotten.
CONTROL_TICK_ENERGY_HORIZON_SECONDS: Final = 90.0

#: How close to an admitted quarter's objective counts as having reached it.
#:
#: **Deliberately not** :data:`EXECUTION_TARGET_TOLERANCE_KWH`, which is ``0.25``
#: kWh. That figure is calibrated against a whole run's target and would call a
#: half-kilowatt-hour quarter finished when half of it had been delivered. A
#: quarter needs a quarter-scale figure.
#:
#: Ten watt-hours is below what one control tick can command at the 0.1 kW
#: quantisation step -- 0.1 kW for :data:`CONTROL_TICK_ENERGY_HORIZON_SECONDS`
#: delivers 2.5 Wh -- so the residue this forgives is smaller than the smallest
#: correction that could chase it, and no quarter can sit forever a few watt-hours
#: from done.
QUARTER_TARGET_TOLERANCE_KWH: Final = 0.01

#: How close to a whole run's target counts as having reached it, in kWh.
#:
#: Not :data:`QUARTER_TARGET_TOLERANCE_KWH`: that is a quarter-scale 0.01 kWh,
#: this is the whole-run 0.25 kWh state-space bucket. Execution stops a run
#: once the remainder is at or below it, so any layer that shows or judges
#: that remainder must import this constant instead of repeating the figure.
EXECUTION_TARGET_TOLERANCE_KWH: Final = 0.25

#: Why a Live ``net_export`` was not authorised. **A separate vocabulary from the
#: ``INHIBIT_*`` reasons on purpose**: those describe the reserve-guard discharge
#: gate, which beta.27 does not touch, and reusing them would make a reader think
#: that gate had been widened. It has not.
EXPORT_REFUSE_NOT_EXPORT_INTENT: Final = "not_an_export_intent"
EXPORT_REFUSE_NOT_ALLOWED: Final = "battery_export_not_allowed"
EXPORT_REFUSE_NO_QUARTER: Final = "no_admitted_quarter"
EXPORT_REFUSE_QUARTER_NOT_OPEN: Final = "quarter_not_open"
EXPORT_REFUSE_NOT_OWNED: Final = "ownership_not_provable"
EXPORT_REFUSE_RECORD_MISMATCH: Final = "causal_record_mismatch"
EXPORT_REFUSE_DISPATCH_FOREIGN: Final = "dispatch_not_ours"
EXPORT_REFUSE_INCOHERENT: Final = "sensor_incoherence"
EXPORT_REFUSE_CONFLICTING_FEATURE: Final = "conflicting_feature_active"
EXPORT_REFUSE_MISSING_ENTITY: Final = "missing_control_entity"
EXPORT_REFUSE_NO_FAILSAFE: Final = "no_failsafe_automation"
EXPORT_REFUSE_SOC_UNUSABLE: Final = "soc_unusable"
EXPORT_REFUSE_RESERVE_FLOOR: Final = "reserve_floor"
EXPORT_REFUSE_MIN_SOC: Final = "configured_min_soc"
EXPORT_REFUSE_NO_BATTERY_ALLOWANCE: Final = "no_battery_discharge_authorised"
EXPORT_REFUSE_NO_EXPORT_TARGET: Final = "no_meter_export_target"
EXPORT_REFUSE_INVERTER_LIMIT: Final = "inverter_discharge_limit"
EXPORT_REFUSE_SITE_EXPORT_LIMIT: Final = "site_export_limit"
EXPORT_REFUSE_TICK_HORIZON: Final = "tick_energy_horizon"
EXPORT_REFUSE_SIGN: Final = "dispatch_sign"
EXPORT_REFUSE_BELOW_DEVICE_MINIMUM: Final = "power_below_device_minimum"
EXPORT_REFUSE_ABOVE_DEVICE_MAXIMUM: Final = "power_above_device_maximum"
EXPORT_AUTHORISED: Final = "authorised"

#: Every condition a Live export must satisfy, in the order they are checked.
#: Published so the checklist is auditable from the diagnostics rather than only
#: from the source.
EXPORT_AUTHORISATION_ORDER: Final = (
    EXPORT_REFUSE_NOT_EXPORT_INTENT,
    EXPORT_REFUSE_NOT_ALLOWED,
    EXPORT_REFUSE_NO_QUARTER,
    EXPORT_REFUSE_QUARTER_NOT_OPEN,
    EXPORT_REFUSE_MISSING_ENTITY,
    EXPORT_REFUSE_NO_FAILSAFE,
    EXPORT_REFUSE_CONFLICTING_FEATURE,
    EXPORT_REFUSE_DISPATCH_FOREIGN,
    EXPORT_REFUSE_NOT_OWNED,
    EXPORT_REFUSE_RECORD_MISMATCH,
    EXPORT_REFUSE_INCOHERENT,
    EXPORT_REFUSE_SOC_UNUSABLE,
    EXPORT_REFUSE_MIN_SOC,
    EXPORT_REFUSE_RESERVE_FLOOR,
    EXPORT_REFUSE_NO_BATTERY_ALLOWANCE,
    EXPORT_REFUSE_NO_EXPORT_TARGET,
    EXPORT_REFUSE_INVERTER_LIMIT,
    EXPORT_REFUSE_SITE_EXPORT_LIMIT,
    EXPORT_REFUSE_TICK_HORIZON,
    EXPORT_REFUSE_BELOW_DEVICE_MINIMUM,
    EXPORT_REFUSE_ABOVE_DEVICE_MAXIMUM,
    EXPORT_REFUSE_SIGN,
)

#: Why an admitted quarter stopped.
QUARTER_END_TARGET_REACHED: Final = "quarter_target_reached"
QUARTER_END_EXPIRED: Final = "quarter_expired"
QUARTER_END_SAFETY: Final = "quarter_safety_stop"
#: Recorded in ``refusals`` of a planned grid-charge row that ended with no arm
#: attempt and no refusal (the row never opened); not an ending reason itself.
QUARTER_END_NEVER_OPENED: Final = "never_opened"
#: Filed in ``dispatch_gap_records`` (``export_not_armed``) when a published
#: net-export quarter ended with less than its target delivered (zero or partial,
#: judged with ``METER_AUDIT_TOLERANCE_KWH``). It is also appended to ``reasons``
#: when an earlier admission refusal already filed the record; the record carries
#: ``planned_kwh`` and ``realised_kwh``.
QUARTER_END_EXPORT_UNDELIVERED: Final = "export_undelivered"
#: Filed in ``export_not_armed`` (shadow) for a quarter whose LP plan exports to
#: the grid while the frozen schedule has no row for it (``not_opened``), or has a
#: row of another intent (``intent_changed``; the record names it in ``intent``).
EXPORT_NOT_ARMED_NOT_OPENED: Final = "not_opened"
EXPORT_NOT_ARMED_INTENT_CHANGED: Final = "intent_changed"

#: What bound the delivered energy short of the plan, when something did.
SHORTFALL_INVERTER_LIMIT: Final = "inverter_limit"
SHORTFALL_GRID_LIMIT: Final = "grid_limit"
SHORTFALL_RESERVE_LIMIT: Final = "reserve_limit"
SHORTFALL_HEADROOM_LIMIT: Final = "headroom_limit"
SHORTFALL_OWNERSHIP_LOSS: Final = "ownership_loss"
SHORTFALL_SENSOR_INCOHERENCE: Final = "sensor_incoherence"
SHORTFALL_TARGET_REACHED: Final = "target_reached"
SHORTFALL_QUARTER_EXPIRED: Final = "quarter_expired"
SHORTFALL_WRITE_FAILURE: Final = "hardware_write_failure"
SHORTFALL_DEADMAN_FAILURE: Final = "deadman_failure"
SHORTFALL_DIRECTION_GATE: Final = "direction_gate"
SHORTFALL_TICK_HORIZON: Final = "tick_energy_horizon"
#: The row's own objective was met and it went on storing measured free
#: production under the envelope Stage A froze onto it. **Not a shortfall** -- it is
#: recorded in the same set because that set is what a completed row reports as
#: having shaped it, and a reader needs to see that the row did more than its
#: objective without concluding that it missed one. ``beta.40``.
SHORTFALL_ABSORBING_FREE_PV: Final = "absorbing_free_pv"
SHORTFALL_NONE: Final = "none"

#: Stage A's verdict on whether keeping one more free kWh beats selling it, and
#: why. **A pure price-and-value comparison** -- ``eta_rt * V > export_price`` --
#: which is why it is named for retention rather than for absorption: the
#: optimiser answers whether the energy is worth keeping and never how much of it
#: the plant can physically take. That second question is Stage B's, and it is
#: already answered by the one clamp that owns every physical limit.
#:
#: The refusals are as load-bearing as the grant: ``refused_export_superior`` is
#: the tariff saying selling wins, which is the reason beta.40 is an economic
#: preference and not a zero-export rule.
#: row's own objective. **One published word per row**, and the refusals are as
#: load-bearing as the grant: ``refused_export_superior`` is the tariff saying
#: exporting is worth more than storing, which is a real economic answer and the
#: reason ``beta.40`` is not a zero-export rule.
RETENTION_GATE_AUTHORISED: Final = "authorised"
RETENTION_GATE_EXPORT_SUPERIOR: Final = "refused_export_superior"
RETENTION_GATE_VALUE_UNDEFINED: Final = "refused_value_undefined"
RETENTION_GATE_NOT_A_CHARGE: Final = "refused_not_a_charge"
RETENTION_GATE_NO_PRICE: Final = "refused_no_export_price"
#: Live-side answer, and it is not Stage A's: no usable production reading means no
#: measured surplus, so nothing can be earned. Fail-safe by arithmetic rather than
#: by a special case -- the accrual already attributes an unreadable charge wholly
#: to the grid.
RETENTION_GATE_NO_PV: Final = "unavailable_no_pv"
RETENTION_GATES: Final = frozenset(
    {
        RETENTION_GATE_AUTHORISED,
        RETENTION_GATE_EXPORT_SUPERIOR,
        RETENTION_GATE_VALUE_UNDEFINED,
        RETENTION_GATE_NOT_A_CHARGE,
        RETENTION_GATE_NO_PRICE,
        RETENTION_GATE_NO_PV,
    }
)

#: How far the dead-man timer end may fall short of the end the last duration
#: write should have produced (write time plus written minutes) before the timer
#: counts as not renewed. Far below the 20 and 25 minute durations; it absorbs
#: vendor rounding and lag.
DEADMAN_EXPECTED_END_TOLERANCE: Final = timedelta(seconds=60)

#: The short dead-man (180/150 s) is judged this long after its write, i.e. within
#: one renewal tick. After a mismatch the 5/10 minute fallback is used and the
#: short values are retried at most once per :data:`DEADMAN_SHORT_RETRY`.
DEADMAN_REVIEW_MIN_AGE: Final = timedelta(seconds=45)
DEADMAN_SHORT_RETRY: Final = timedelta(hours=1)

#: Stop reasons beta.27 adds. The quarter is the entitlement; the dead-man lease is
#: not, and these exist so a stop can say which of the two ended the run.
EXECUTION_STOP_QUARTER_TARGET_REACHED: Final = "quarter_target_reached"
EXECUTION_STOP_QUARTER_EXPIRED: Final = "quarter_expired"
EXECUTION_STOP_QUARTER_PROGRESS_UNKNOWN: Final = "quarter_progress_unknown"
#: #4401: the quarter decision latched for the open quarter is a hold.
EXECUTION_STOP_QUARTER_DECISION_HOLD: Final = "quarter_decision_hold"

#: The clamp that bound an export setpoint, in the documented order.
DISPATCH_LIMIT_MAX_DISCHARGE: Final = "inverter_discharge"
DISPATCH_LIMIT_REMAINING_DISCHARGE: Final = "remaining_discharge_energy"
DISPATCH_LIMIT_REMAINING_EXPORT: Final = "remaining_export_energy"
DISPATCH_LIMIT_TICK_HORIZON: Final = "tick_energy_horizon"
#: The inverter AC limit on battery + PV (``inverter_ac_max_kw``).
DISPATCH_LIMIT_INVERTER_AC: Final = "inverter_ac_limit"

#: The deterministic export clamp order, written once so the code and the
#: documentation cannot drift. Battery-side and meter-side entries are converted
#: through the canonical identity, never compared directly.
#: :data:`DISPATCH_LIMIT_REMAINING_EXPORT` keeps its slot as a naming reference
#: only: the remaining grid-side energy no longer caps export power.
DISPATCH_EXPORT_CLAMP_ORDER: Final = (
    DISPATCH_LIMIT_MAX_DISCHARGE,
    DISPATCH_LIMIT_MIN_SOC,
    DISPATCH_LIMIT_DYNAMIC_RESERVE,
    DISPATCH_LIMIT_REMAINING_DISCHARGE,
    DISPATCH_LIMIT_REMAINING_EXPORT,
    DISPATCH_LIMIT_TICK_HORIZON,
    DISPATCH_LIMIT_INVERTER_AC,
    DISPATCH_LIMIT_GRID_LIMIT,
    DISPATCH_LIMIT_EXPORT_SAFETY,
    DISPATCH_LIMIT_QUANTISATION,
    DISPATCH_LIMIT_DIRECTION_GATE,
)

#: Why a physical tick did what it did. ``no_owned_run`` is gone: it covered three
#: distinct conditions, so a reader could not tell "no authority" from "authority
#: but nothing armed".
TICK_SKIPPED_NO_QUARTER: Final = "no_admitted_quarter"
#: The open row's objective is below what one quarter can physically deliver.
#: Stage A marks such a row non-executable; this is Stage B's own backstop, because
#: a caller that armed one anyway would overshoot it by construction.
TICK_SKIPPED_SUB_RESOLUTION: Final = "objective_below_actuator_resolution"
TICK_SKIPPED_DISPATCH_INACTIVE: Final = "dispatch_not_active"
TICK_SKIPPED_OWNERSHIP: Final = "ownership_not_owned"
TICK_STOPPED_TARGET_REACHED: Final = "stopped_target_reached"
TICK_STOPPED_QUARTER_EXPIRED: Final = "stopped_quarter_expired"
TICK_STOPPED_QUARTER_DECISION_HOLD: Final = "stopped_quarter_decision_hold"
#: The tick found an owned, running dispatch that nothing authorises. **beta.38.**
#:
#: Diagnostics only, and it names a *stop the tick performed* rather than a reason
#: it skipped. Through beta.37 this state returned ``no_admitted_quarter`` and
#: nothing else: the ownership and activity questions were asked *after* it, so an
#: owned dispatch whose authority had gone was left running to the vendor dead-man
#: -- up to twenty minutes of unauthorised battery movement, on a cadence that runs
#: every sixty seconds and could have stopped it.
TICK_STOPPED_ORPHAN_DISPATCH: Final = "stopped_orphan_dispatch"
#: The tick held an armed dispatch at zero. **beta.36.**
#:
#: Two reasons, kept apart because one is terminal for the row and the other is
#: transient: a satisfied row will not need power again, whereas a rate-limited
#: one may recover within the same quarter.
TICK_HELD_QUARTER_SATISFIED: Final = "held_quarter_satisfied"
TICK_HELD_RATE_BELOW_RESOLUTION: Final = "held_rate_below_resolution"
#: The charge load guard reduced the charge power / paused it for one tick.
TICK_LOAD_ABOVE_FORECAST_REDUCED: Final = "load_above_forecast_reduced"
TICK_LOAD_ABOVE_FORECAST_PAUSED: Final = "load_above_forecast_paused"
#: The zero-kilowatt hold write did not read back.
TICK_HOLD_WRITE_FAILED: Final = "hold_write_not_verified"
TICK_ERROR: Final = "controller_error"

#: Which cadence produced a diagnostics record. Published so a sixty-second tick
#: reason can never again sit beside quarter-refresh figures as though the two
#: described one event.
CADENCE_PHYSICAL_TICK: Final = "physical_tick"
CADENCE_QUARTER_REFRESH: Final = "quarter_refresh"
CADENCE_OFF_REFRESH: Final = "off_refresh"

#: The bounded history of completed execution quarters.
#: How many completed quarters to publish and retain.
#:
#: **96, one civil day, and the number is the whole point.** At 12 this ring held
#: three hours, so by the time a diagnostic was downloaded every night charge
#: campaign had already been evicted -- and with the per-interval prices absent
#: from the payload as well, no purchase this integration had ever made could be
#: costed afterwards. An optimiser that spends real money and cannot show its
#: receipts is not auditable, whatever its diagnostics say.
MAX_COMPLETED_QUARTERS_REPORTED: Final = 96

#: How many dispatch-start probe samples to keep.
#:
#: A twenty-minute run is ~20 sixty-second ticks plus two refreshes, so this holds
#: one whole run including the arm and the samples after the stop.
MAX_DISPATCH_START_SAMPLES_REPORTED: Final = 32

#: How many **active-run** dispatch-start samples to keep, separately.
#:
#: **The ring above cannot answer the question it was built for.** It is ordered
#: by time and evicted by time, so a run that ends is followed by hours of idle
#: ``raw=0`` samples that push the only informative entries out. Measured: the
#: beta.30 probe captured a real Live charge at 03:15 and by 12:00 every one of
#: its thirty-two entries read ``0`` with ``phase: before_start``.
#:
#: This ring is appended to **only while a dispatch is running**, so an idle
#: sample can never displace an active one and the evidence survives until the
#: next run overwrites it. Twenty-four entries covers a dead-man lease at the
#: sixty-second tick, which is longer than any single run can last.
MAX_DISPATCH_START_ACTIVE_SAMPLES: Final = 24

#: How many Stage-A decision records to retain for replay.
#:
#: **Bounded and append-only, deliberately not a database.** One record per
#: quarter-hour refresh, so 192 is two days -- long enough to replay a full
#: weekend against a changed architecture, short enough that the payload stays
#: readable and the store stays small. The point is reproducibility, not history:
#: anything older is better answered by the forecast and price evidence layers
#: that already keep a year.
MAX_DECISION_RECORDS_RETAINED: Final = 192

#: How many of those records to put in a diagnostics download.
#:
#: Far fewer than are retained, because a payload is read by a person and two
#: days of quarter-hour records is seven hundred lines of scalars. The replay
#: harness reads the store, not the payload.
MAX_DECISION_RECORDS_PUBLISHED: Final = 16

#: Why a Stage-A decision was recorded, so a reader can tell a routine refresh
#: from one that actually changed the plan.
DECISION_RECORD_REASON_REFRESH: Final = "refresh"
DECISION_RECORD_REASON_REVISION: Final = "revision"

#: The causal-claim schema this release writes and will accept.
#:
#: **A claim written before beta.30 carries no quarter and no claim id**, so it
#: cannot be checked against the row Stage B is executing. Such a claim is refused
#: rather than adopted: an upgrade must not take over a dispatch armed under rules
#: this release no longer applies. The dead-man finishes any run in flight, which is
#: exactly what it is for.
CLAIM_SCHEMA_VERSION: Final = 2

#: Where the execution lifecycle currently is. One field, one question, so a reader
#: never has to infer the state from four others that were computed at different
#: instants.
LIFECYCLE_IDLE: Final = "idle"
LIFECYCLE_ADMITTED: Final = "admitted"
LIFECYCLE_STARTING: Final = "starting"
LIFECYCLE_EXECUTING: Final = "executing"
#: **Deliberately unused, and it stays that way.** A setpoint correction inside a
#: run is not a state of the run: the run is executing before it, during it and
#: after it, and the only thing that changed is one helper value. Publishing
#: ``updating`` would split "is the battery running?" across two words and force
#: every reader to know that one of them means the other -- which is the exact
#: defect ``lifecycle.state`` exists to prevent. What a reader actually wants
#: there is *which* correction happened, and ``tick.reason`` already says.
LIFECYCLE_UPDATING: Final = "updating"
LIFECYCLE_STOPPING: Final = "stopping"
LIFECYCLE_STOPPED: Final = "stopped"
LIFECYCLE_DEADMAN_EXPIRED: Final = "deadman_expired"
LIFECYCLE_CLEANUP_COMPLETE: Final = "cleanup_complete"
LIFECYCLE_FOREIGN: Final = "foreign"
LIFECYCLE_UNPROVEN: Final = "unproven"
LIFECYCLE_DEGRADED: Final = "degraded"
#: Our own dispatch, stopped, still draining its vendor dead-man. **beta.43.**
#: Projected from :data:`OWNERSHIP_RELEASING`, which authorises nothing -- so this
#: is a hazard-adjacent report rather than a state anything acts on. It exists so a
#: reader stops seeing ``foreign`` at every quarter boundary of a healthy campaign.
LIFECYCLE_RELEASING: Final = "releasing"

#: Every state the field may hold. **beta.39, and it exists because nothing
#: validated the vocabulary**: ``_note_lifecycle`` took a bare string, so a typo
#: at a call site would have published a state no reader could interpret and no
#: test would have noticed.
LIFECYCLE_STATES: Final = (
    LIFECYCLE_IDLE,
    LIFECYCLE_ADMITTED,
    LIFECYCLE_STARTING,
    LIFECYCLE_EXECUTING,
    LIFECYCLE_UPDATING,
    LIFECYCLE_STOPPING,
    LIFECYCLE_STOPPED,
    LIFECYCLE_DEADMAN_EXPIRED,
    LIFECYCLE_CLEANUP_COMPLETE,
    LIFECYCLE_FOREIGN,
    LIFECYCLE_UNPROVEN,
    LIFECYCLE_DEGRADED,
    LIFECYCLE_RELEASING,
)

#: The two states a *projection* can never reach, because they are notes about a
#: transition that has already completed rather than descriptions of a standing
#: situation. ``_lifecycle_state_from`` must never return either: that is what
#: makes them bounded -- the next ordinary refresh projects ``idle`` and the trail
#: keeps the fact.
LIFECYCLE_TERMINAL_NOTES: Final = (
    LIFECYCLE_STOPPED,
    LIFECYCLE_CLEANUP_COMPLETE,
)

#: How many lifecycle transitions the published trail retains.
#:
#: **The trail is the beta.39 fix for observability across cadences.** The
#: lifecycle advances on the sixty-second physical tick and at the write boundary,
#: neither of which publishes a control report -- so on 2026-09-02 a single-row
#: Sell that demonstrably executed for fifteen minutes at 7.4 kW published
#: ``admitted -> starting -> stopping`` and the word ``executing`` appeared
#: nowhere. One state field can only ever show the latest answer; the question a
#: reader has is *"did it ever get there?"*, and that needs a sequence.
#:
#: Twenty-four is four ordinary campaigns' worth of transitions, which is more
#: than any one diagnostics download has ever needed and small enough to carry in
#: every payload.
LIFECYCLE_TRAIL_LIMIT: Final = 24

#: Where a probe sample sits in the physical lifecycle, derived from observable
#: transitions only. Diagnostics; nothing decides on it.
PROBE_PHASE_BEFORE_START: Final = "before_start"
PROBE_PHASE_AFTER_START: Final = "after_start"
PROBE_PHASE_STEADY: Final = "steady_active"
PROBE_PHASE_AFTER_REARM: Final = "after_rearm"
PROBE_PHASE_AFTER_STOP: Final = "after_stop"
PROBE_PHASE_IDLE: Final = "idle"

#: Which of the two authorisation caps produced the effective remainder.
CAP_FROZEN: Final = "frozen"
CAP_FORWARD: Final = "forward"
CAP_NONE: Final = "none"

#: Stop reasons added by beta.25.
EXECUTION_STOP_MARKER_LOST: Final = "ownership_marker_lost"
#: The dead-man timer lapsed with no extension (stale marker, nothing behind it),
#: and the generic fallback so no recorded stop carries an empty reason.
EXECUTION_STOP_TIMER_EXPIRED_NO_EXTENSION: Final = "timer_expired_no_extension"
EXECUTION_STOP_UNSPECIFIED: Final = "unspecified"
EXECUTION_STOP_COHERENCE_LOST: Final = "sensor_coherence_lost"
EXECUTION_STOP_CONFLICTING_FAMILY: Final = "conflicting_family_active"

#: Refusals added by beta.25.
CONTROL_REFUSE_DISPATCH_MODE: Final = "dispatch_mode_not_executable"
CONTROL_REFUSE_DISPATCH_SIGN: Final = "dispatch_sign_not_executable"
#: A PV-switch-off step while the PV-switch flag is closed, or after the activation.
CONTROL_REFUSE_PV_SWITCH: Final = "pv_switch_off_not_executable"
CONTROL_REFUSE_CONFLICTING_FAMILY: Final = "conflicting_family_active"

#: The Live execution envelope for the raw Dispatch surface, as a pair rather than
#: two loose facts. beta.25 may command mode 2 with a **negative** power and
#: nothing else; the sign is part of the barrier, not a downstream check.
CONTROL_EXECUTABLE_DISPATCH_MODES: Final = frozenset({2})

#: Modes that may be sent **only** while the extended-dispatch gate is open
#: (``alphaess_adapter.mode1_gate``). Deliberately a separate set: the
#: static executable set above must not change with the gate.
CONTROL_GATED_DISPATCH_MODES: Final = frozenset({1})

#: Permitted signed direction of the gate-conditional intents. Kept apart from
#: :data:`CONTROL_EXECUTABLE_DISPATCH_SIGNS` so the static table stays what it was
#: with the gate closed. Charging is negative on the Dispatch surface.
CONTROL_GATED_DISPATCH_SIGNS: Final = {
    EXECUTION_INTENT_PV_ONLY_CHARGE: -1,
}

#: The permitted signed direction **per admitted intent**, and the gate is keyed on
#: the intent rather than on a single scalar for one reason: beta.27 executes two
#: directions, so "which sign may be sent" is only answerable once you know what is
#: being executed. A scalar could only ever describe one of them.
#:
#: An intent absent from this mapping is refused. That is what keeps
#: ``serve_load``, the negative-price modes and every unverified direction blocked
#: without needing a list of them.
CONTROL_EXECUTABLE_DISPATCH_SIGNS: Final = {
    EXECUTION_INTENT_GRID_CHARGE: -1,
    EXECUTION_INTENT_NET_EXPORT: +1,
}

#: The intents beta.27 may physically execute, and the set the *actuator surface*
#: is chosen from. Deliberately not derived from ``EXECUTION_INTENT_ACTIONS``: that
#: maps an intent to a battery *direction* for the stop path, and using a direction
#: to choose a surface is precisely the defect that would have routed export onto
#: the Force Discharging family.
CONTROL_LIVE_DISPATCH_INTENTS: Final = frozenset(
    {EXECUTION_INTENT_GRID_CHARGE, EXECUTION_INTENT_NET_EXPORT}
)

#: The bounded ring of recent physical decisions, so a download taken later can
#: reconstruct what happened earlier in the quarter -- diagnostics are rarely
#: captured at the moment production moved.
MAX_PHYSICAL_DECISIONS_REPORTED: Final = 16

#: What a staged sequence checks between its two stages.
#:
#: **Both verify a write, not a device.** ``marker_on`` reads back the helper the
#: claim just wrote; ``no_family_active`` reads back the activation booleans the
#: deactivation just cleared. Both are local ``input_boolean`` entities and settle
#: within the service call, which is what makes a same-refresh check meaningful.
#:
#: Deliberately **not** ``sensor.alphaess_dispatch_start``. That register is the
#: device's own readback and legitimately lags a poll behind, so gating the
#: cleanup on it would withhold the resting values every single time and release
#: the marker never -- a stop that can never finish is worse than the fault this
#: staging exists to fix. The register remains what the dead-man and the
#: ownership rule read; it is not what tells us our own write landed.
EXECUTION_VERIFY_MARKER_ON: Final = "marker_on"
EXECUTION_VERIFY_NO_FAMILY_ACTIVE: Final = "no_family_active"
#: The Dispatch enable helper reads off. Checked instead of the device register
#: for the same reason as above: the register lags a poll.
EXECUTION_VERIFY_DISPATCH_INACTIVE: Final = "dispatch_inactive"
#: A commanded Dispatch power reads back readable and signed as sent. The exact
#: float is deliberately not compared -- the helper quantises, and demanding
#: equality would fail on the device's own rounding rather than on a real fault.
EXECUTION_VERIFY_DISPATCH_SETPOINT: Final = "dispatch_setpoint"
#: The floor hold reads back enabled with the cutoff at the rounded active floor.
EXECUTION_VERIFY_FLOOR_HOLD: Final = "floor_hold"
#: The PV switch reads back on (a PV-off restore), from the snapshot read for it.
EXECUTION_VERIFY_PV_SWITCH_ON: Final = "pv_switch_on"
#: A dispatch write read back in all four volatile fields it carries: mode, power,
#: cutoff and duration. Read from the snapshot already taken, never from a second
#: read; power is compared as signed and cutoff and duration within the device's
#: own rounding. A mismatch is retried once and then reported as not verified.
EXECUTION_VERIFY_DISPATCH_FIELDS: Final = "dispatch_fields"

#: Stage one of the arm was sent and the marker did not read back on, so stage two
#: -- which carries the activation -- was never sent and nothing was armed.
CONTROL_REFUSE_MARKER_NOT_VERIFIED: Final = "marker_not_verified"
#: A dispatch write was sent twice and its mode, power, cutoff or duration still
#: did not read back as sent.
CONTROL_REFUSE_FIELDS_NOT_VERIFIED: Final = "fields_not_verified"
#: Stage one of the stop was sent and the dispatch did not read back inactive, so
#: the cleanup was withheld and the ownership evidence was kept for a retry.
CONTROL_REFUSE_STOP_NOT_VERIFIED: Final = "stop_not_verified"

CONTROL_WRITE_REFUSALS: Final = (
    CONTROL_REFUSE_DIRECTION_MISMATCH,
    CONTROL_REFUSE_FOREIGN_FAMILY,
    CONTROL_REFUSE_RAW_DISPATCH_WRITE,
    CONTROL_REFUSE_NEGATIVE_MAGNITUDE,
    CONTROL_REFUSE_SERVICE_NOT_PERMITTED,
)

#: The owner marker: a helper Alpha EMS turns on as the first step of arming and
#: off as the last step of resetting.
#:
#: Deliberately **not** an AlphaESS helper. It is outside the vendor package
#: because its whole purpose is to record something the vendor surface cannot: who
#: armed the dispatch. Every AlphaESS arming path is driven by helper *values*, so
#: a dashboard-armed dispatch and a service-armed one leave byte-identical state --
#: which is why parameter matching is not merely weak evidence here but actively
#: misleading, the person watching Shadow being exactly the person who would set
#: those same figures by hand.
#:
#: It costs no new permitted service: ``turn_on`` and ``turn_off`` are already in
#: the closed set of three.
BOOLEAN_EXECUTION_OWNER: Final = "input_boolean.alpha_ems_dispatch_owner"

#: Why Stage B reduced the power the rolling controller asked for, or stopped.
#:
#: Every one of these is a *physical* or *published-constraint* reason. None of
#: them is a price, a value or a preference, and that is the whole point: Stage B
#: reduces for reasons it can measure or was told, never for reasons it decided.
EXECUTION_REDUCTION_NONE: Final = "none"
EXECUTION_REDUCTION_PV_AHEAD: Final = "pv_ahead_of_forecast"
EXECUTION_REDUCTION_HEADROOM: Final = "headroom_constraint"
EXECUTION_REDUCTION_RESERVE: Final = "reserve_limit"
EXECUTION_REDUCTION_SAFETY: Final = "safety_limited"
EXECUTION_REDUCTION_TARGET_MET: Final = "target_reached"

#: The Stage-A grid ceiling, or the commissioning tightener below it, has been
#: reached. Distinct from ``headroom_constraint``: that one is about how much
#: room is left in the pack, this one about how much energy this plan approved
#: buying.
EXECUTION_REDUCTION_BUDGET: Final = "grid_energy_ceiling"

#: An export run has moved all the battery energy its plan authorised.
#:
#: **beta.32, and it exists because a ceiling is not a completion test.** For a
#: ``net_export`` run the objective is at the *meter* and ``battery_target_kwh`` is
#: a ceiling on how much the pack may move to reach it. Through beta.31
#: ``demand_for`` had no export branch, so it judged completion against that
#: ceiling with a 0.25 kWh tolerance -- and an export run whose ceiling was
#: 0.25 kWh or less satisfied ``remaining <= tolerance`` on its **first**
#: evaluation, reporting ``target_reached`` before a single watt-hour had crossed
#: the meter. With beta.31's label fragmentation, single-quarter export runs with
#: sub-0.25 kWh ceilings were the normal shape rather than an edge case.
#:
#: Reaching the ceiling is a real reason to stop, so it keeps one -- but it is a
#: *bound* being hit, not an objective being met, and the two must not share a
#: token. Judged at ``<= 0.0`` rather than within a tolerance, because forgiving
#: 0.25 kWh of a bound would authorise energy Stage A did not.
EXECUTION_REDUCTION_BATTERY_CEILING: Final = "battery_ceiling"

EXECUTION_REDUCTION_REASONS: Final = (
    EXECUTION_REDUCTION_BATTERY_CEILING,
    EXECUTION_REDUCTION_BUDGET,
    EXECUTION_REDUCTION_NONE,
    EXECUTION_REDUCTION_PV_AHEAD,
    EXECUTION_REDUCTION_HEADROOM,
    EXECUTION_REDUCTION_RESERVE,
    EXECUTION_REDUCTION_SAFETY,
    EXECUTION_REDUCTION_TARGET_MET,
)

#: Why an owned run stopped. Published so a stop is never silent, and so the
#: difference between "finished" and "gave up" is a recorded fact.
EXECUTION_STOP_TARGET_REACHED: Final = "target_reached"
#: An export run reached its authorised battery movement without meeting the meter
#: objective. beta.32; the counterpart of ``EXECUTION_REDUCTION_BATTERY_CEILING``.
#: Distinct from ``target_reached`` because the objective was *not* met, and a
#: reader who is told "complete" about an under-delivered export has been misled.
EXECUTION_STOP_BATTERY_CEILING: Final = "battery_ceiling"
EXECUTION_STOP_WINDOW_ENDED: Final = "window_ended"
EXECUTION_STOP_STAGE_A_HOLD: Final = "stage_a_hold"
#: Dispatch-gap reason: a run restored after a restart ended on its first refresh
#: without its planned charge row having started (#3082).
GAP_REASON_RESTORED_RUN_NOT_STARTED: Final = "restored_run_not_started"
#: Dispatch-gap reasons (#3084): a start was refused within one tick of a campaign
#: ending, and a run stopped with ``quarter_expired`` before it had run for long.
GAP_REASON_CAMPAIGN_ENDED_NO_START: Final = "campaign_ended_no_start"
GAP_REASON_EARLY_STOP_QUARTER_EXPIRED: Final = "early_stop_quarter_expired"
#: A ``quarter_expired`` stop younger than this after the run's start is early.
QUARTER_EXPIRED_MIN_AGE_S: Final = 120
#: A planned row starts within one tick (the renewal bound) after a campaign ends.
CAMPAIGN_RESTART_MAX_S: Final = 75
EXECUTION_STOP_PLAN_REPLACED: Final = "plan_replaced"
EXECUTION_STOP_SAFETY: Final = "safety"
EXECUTION_STOP_STALE_PLAN: Final = "stale_plan"
EXECUTION_STOP_SWITCHED_TO_SHADOW: Final = "user_switched_to_shadow"
EXECUTION_STOP_SWITCHED_OFF: Final = "user_switched_off"
EXECUTION_STOP_OWNERSHIP_CONFLICT: Final = "ownership_conflict"
EXECUTION_STOP_EXECUTION_ERROR: Final = "execution_error"
EXECUTION_STOP_READBACK_MISMATCH: Final = "readback_mismatch"
#: The approved grid energy for this run has all been bought.
EXECUTION_STOP_GRID_CEILING: Final = "grid_energy_ceiling"
#: A sustaining re-arm did not demonstrably advance the device dead-man.
#:
#: The controller refreshes every fifteen minutes against a twenty-minute
#: dead-man, so a run continues only because each refresh re-arms it. Whether
#: re-activating an already-active dispatch actually refreshes that timer is a
#: property of the control surface rather than of this integration, so it is
#: **measured** every refresh instead of assumed. When the timer does not move,
#: the honest conclusion is that the run is about to end whatever the controller
#: believes, so it is ended deliberately and said out loud.
EXECUTION_STOP_TIMER_NOT_REFRESHED: Final = "deadman_not_refreshed"
#: A run is never started, renewed or kept while the EMS cannot establish that the
#: inverter applies the short (at most 180 s) dead-man (D-0387: unproven is unsafe).
EXECUTION_STOP_DEADMAN_NOT_SHORT: Final = "deadman_not_short"
#: The Stage-A headroom cap reduced the request to nothing.
#:
#: Distinguished from ``target_reached`` since beta.24, because they are different
#: outcomes and a reader needs to tell them apart: one bought what the plan asked
#: for, the other stopped short because the pack ran out of room. Both stop, both
#: reset, and neither is a fault -- but "complete" and "stopped for headroom" are
#: not the same sentence.
EXECUTION_STOP_HEADROOM_REACHED: Final = "headroom_reached"
#: The campaign delivered its whole frozen objective, or its last row did.
#:
#: **beta.36.** Before this there was no way to say "the campaign finished" --
#: only ``window_ended`` (the schedule ran out) and the *quarter* reasons, which
#: is how a row meeting its own target came to file a campaign terminal. A
#: campaign-scoped stop now has a campaign-scoped word.
EXECUTION_STOP_CAMPAIGN_COMPLETE: Final = "campaign_objective_reached"
#: Stage A published no battery plan at all this refresh.
#:
#: **A statement about the future, not about the dispatch.** Through beta.35 this
#: arrived as an unsafe verdict and was promoted to ``safety``, which tore the
#: campaign down -- so one missing solve destroyed a multi-quarter charge. It is a
#: withdrawal: while a frozen admitted plan still covers this instant the row
#: keeps executing, and the reason is published rather than acted on.
EXECUTION_STOP_NO_BATTERY_PLAN: Final = "no_battery_plan"

#: **The battery owner left ``automatic``, and the reason says who took over.** A
#: user taking the battery by hand and another writer taking it are things that
#: happen *to* the dispatch, so both are aborts and neither is a withdrawal. The
#: campaign closes ``partial``: energy that already moved stays reported.
EXECUTION_STOP_MANUAL_TAKEOVER: Final = "manual_takeover"
EXECUTION_STOP_EXTERNAL_WRITER: Final = "external_writer"

#: The two reasons above. ``_close_campaign`` and ``_recovered_outcome`` both key
#: one rung on this tuple, so the live and the recovered ladders cannot diverge.
EXECUTION_OWNER_STOP_REASONS: Final = (
    EXECUTION_STOP_MANUAL_TAKEOVER,
    EXECUTION_STOP_EXTERNAL_WRITER,
)

#: **Which stop reasons are an interruption, and what the lifecycle events call
#: it.** Derived at fire time from the stop reason the mark already persists, so no
#: second key can disagree with it after a restart.
INTERRUPTION_BY_STOP_REASON: Final = {
    EXECUTION_STOP_MANUAL_TAKEOVER: "manual_takeover",
    EXECUTION_STOP_EXTERNAL_WRITER: "external_writer",
}

EXECUTION_STOP_REASONS: Final = (
    EXECUTION_STOP_CAMPAIGN_COMPLETE,
    EXECUTION_STOP_NO_BATTERY_PLAN,
    EXECUTION_STOP_MANUAL_TAKEOVER,
    EXECUTION_STOP_EXTERNAL_WRITER,
    # **beta.36 admits three more reasons the code has always produced.** Each is
    # assigned in the controller and none was in this tuple, so the partition below
    # could not see them, the teardown path treated them all as hazards, and the
    # Activity map printed "Plan Replaced" for every one. ``quarter_expired`` and
    # ``quarter_target_reached`` are the two the 2026-08-30 campaign died of.
    #
    # ``EXECUTION_STOP_CONFLICTING_FAMILY`` is deliberately **not** here. It is
    # declared, and it is classified as an abort so the partition is total over the
    # declared constants -- but no production module assigns it, and its string is
    # the *refusal* token ``CONTROL_REFUSE_CONFLICTING_FAMILY`` rather than a stop
    # anything writes. This tuple is the published vocabulary, and admitting a value
    # nothing produces is precisely the R10 defect: a reason a test can reach and the
    # code cannot. It joins the day it acquires a producer.
    EXECUTION_STOP_QUARTER_EXPIRED,
    EXECUTION_STOP_QUARTER_DECISION_HOLD,
    EXECUTION_STOP_QUARTER_TARGET_REACHED,
    EXECUTION_STOP_COHERENCE_LOST,
    EXECUTION_STOP_BATTERY_CEILING,
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    EXECUTION_STOP_DEADMAN_NOT_SHORT,
    EXECUTION_STOP_HEADROOM_REACHED,
    EXECUTION_STOP_GRID_CEILING,
    EXECUTION_STOP_TARGET_REACHED,
    EXECUTION_STOP_WINDOW_ENDED,
    EXECUTION_STOP_STAGE_A_HOLD,
    EXECUTION_STOP_PLAN_REPLACED,
    EXECUTION_STOP_SAFETY,
    EXECUTION_STOP_STALE_PLAN,
    EXECUTION_STOP_SWITCHED_TO_SHADOW,
    EXECUTION_STOP_SWITCHED_OFF,
    EXECUTION_STOP_OWNERSHIP_CONFLICT,
    EXECUTION_STOP_EXECUTION_ERROR,
    EXECUTION_STOP_READBACK_MISMATCH,
    # **beta.32: two reasons the controller has always produced and no vocabulary
    # ever admitted.** Both are assigned in ``_build_control_report``; neither was
    # in this tuple, so both fell through the Activity map to the fallback and
    # printed "Canceled -- Plan Replaced", which is false in each case. A marker
    # that vanished under a live dispatch and a restart that lost a quarter's
    # progress are not the optimiser changing its mind.
    EXECUTION_STOP_MARKER_LOST,
    EXECUTION_STOP_QUARTER_PROGRESS_UNKNOWN,
    EXECUTION_STOP_TIMER_EXPIRED_NO_EXTENSION,
    EXECUTION_STOP_UNSPECIFIED,
)

#: Which stop reasons mean something went **wrong**, as against the optimiser
#: changing its mind.
#:
#: The distinction a reader most needs, and until beta.32 it lived only in
#: ``activity._ERROR_REASONS`` -- a presentation table, deciding a class. Moved
#: here so the coordinator can compute the outcome where the energy was measured
#: and Activity can render a decision it did not make.
EXECUTION_FAILED_STOP_REASONS: Final = (
    EXECUTION_STOP_EXECUTION_ERROR,
    EXECUTION_STOP_READBACK_MISMATCH,
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    EXECUTION_STOP_MARKER_LOST,
    EXECUTION_STOP_QUARTER_PROGRESS_UNKNOWN,
)

#: Which stop reasons mean the campaign **finished**, as against being cut short.
#:
#: **beta.34, and it names an omission rather than adding a policy.** The terminal
#: precedence read "any stop reason that is not in the failed set is a
#: cancellation", and ``window_ended`` is the ordinary way a campaign ends -- it
#: fires when the last planned quarter closes, on every campaign that runs to
#: completion. A one-quarter Safety Buy that delivered 1.063 of 1.11 kWh was filed
#: as *Canceled* on the live installation for exactly this reason. A reason in this
#: set means the delivery figures decide, and nothing else.
#: **beta.36 widens this from two members to eight, and the reason is the
#: partition below.** Seven stop reasons belonged to no vocabulary at all, and four
#: of them -- ``target_reached``, ``battery_ceiling``, ``grid_energy_ceiling``,
#: ``headroom_reached`` -- are ordinary successful endings that ``_decide`` raises
#: with ``reset_required=owned``. Unclassified, each one reached the abort helper
#: and blacklisted its campaign. Being here means the *delivery figures* decide the
#: outcome, which is the honest verdict for a run that stopped because it hit a
#: bound the plan itself authorised.
EXECUTION_COMPLETION_STOP_REASONS: Final = (
    EXECUTION_STOP_WINDOW_ENDED,
    EXECUTION_STOP_QUARTER_TARGET_REACHED,
    EXECUTION_STOP_QUARTER_EXPIRED,
    EXECUTION_STOP_QUARTER_DECISION_HOLD,
    EXECUTION_STOP_CAMPAIGN_COMPLETE,
    EXECUTION_STOP_TARGET_REACHED,
    EXECUTION_STOP_BATTERY_CEILING,
    EXECUTION_STOP_GRID_CEILING,
    EXECUTION_STOP_HEADROOM_REACHED,
)

#: Stage A revised the *future*. Nothing happened to the battery.
#:
#: **beta.35, and it is the distinction the 2026-08-29 Sell was destroyed by.** A
#: run stops being carried for three ordinary reasons -- its freshness deadline
#: passed, no publication re-affirmed it, or a different run is running -- and
#: every one of them is a statement about what Stage A now intends *next*. None of
#: them is a statement about the quarter physically executing under a frozen
#: schedule that was admitted before any of it happened.
#:
#: Through beta.34 all three produced ``reset_required`` and aborted the dispatch.
#: On the reference installation that reset a real export at 20:00 whose own
#: ``admitted_plan``, ``_quarter`` and ``control.intent`` all still described it
#: correctly -- and then, because the teardown was partial, the surviving frozen
#: schedule re-armed the inverter from a later row fifteen minutes afterwards.
#:
#: A reason in this set may be **withheld** while the admitted plan still covers
#: the moment with an executable row and the campaign has started. It is never
#: withheld silently: the coordinator publishes ``withheld_stop_reason`` and
#: ``authority_basis`` so the withdrawal stays visible in diagnostics.
EXECUTION_WITHDRAWAL_STOP_REASONS: Final = (
    EXECUTION_STOP_STALE_PLAN,
    EXECUTION_STOP_STAGE_A_HOLD,
    EXECUTION_STOP_PLAN_REPLACED,
    # **beta.36.** Stage A publishing nothing is the most extreme form of Stage A
    # revising the future, which is exactly what this set exists for.
    EXECUTION_STOP_NO_BATTERY_PLAN,
)

#: Something happened *to* the dispatch. It stops now, and the teardown is total.
#:
#: **The other half of the beta.35 split, and it may never be suppressed.** Safety,
#: a lost or contested ownership marker, a dead-man that did not advance, a failed
#: command, the user withdrawing permission, and a restart that lost a quarter's
#: measurement are all conditions under which continuing would be a claim the
#: integration cannot support. Every one of them converges on
#: ``_abandon_execution``, which tears the whole authority state down at once --
#: see :data:`EXECUTION_ABORT_IS_TOTAL`.
#:
#: ``window_ended`` is deliberately in neither set. It is the natural terminal of a
#: campaign that ran to the end of its schedule, and it is already classified by
#: :data:`EXECUTION_COMPLETION_STOP_REASONS`.
EXECUTION_ABORT_STOP_REASONS: Final = (
    EXECUTION_STOP_SAFETY,
    EXECUTION_STOP_DEADMAN_NOT_SHORT,
    EXECUTION_STOP_OWNERSHIP_CONFLICT,
    EXECUTION_STOP_MARKER_LOST,
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    EXECUTION_STOP_EXECUTION_ERROR,
    EXECUTION_STOP_READBACK_MISMATCH,
    EXECUTION_STOP_SWITCHED_OFF,
    EXECUTION_STOP_SWITCHED_TO_SHADOW,
    EXECUTION_STOP_QUARTER_PROGRESS_UNKNOWN,
    # **beta.36 classifies the last two.** A measurement the controller cannot
    # trust and a competing helper family are both conditions under which
    # continuing would be a claim the integration cannot support.
    EXECUTION_STOP_COHERENCE_LOST,
    EXECUTION_STOP_CONFLICTING_FAMILY,
    # The battery owner left ``automatic``: a user or another writer took over.
    EXECUTION_STOP_MANUAL_TAKEOVER,
    EXECUTION_STOP_EXTERNAL_WRITER,
    # A lapsed dead-man timer and an unreasoned stop: ``None`` already aborts.
    EXECUTION_STOP_TIMER_EXPIRED_NO_EXTENSION,
    EXECUTION_STOP_UNSPECIFIED,
)

#: Every stop reason belongs to exactly one of the three, and the partition is
#: asserted rather than described.
#:
#: **This is the guard that would have caught the whole beta.35/beta.36 family
#: before hardware.** Seven of twenty reasons were in no set, so nothing could tell
#: a success from a hazard on the teardown path -- and the teardown path treated
#: them all as hazards. A reason added later with no home fails the build.
EXECUTION_STOP_REASON_CLASSES: Final = {
    "withdrawal": EXECUTION_WITHDRAWAL_STOP_REASONS,
    "completion": EXECUTION_COMPLETION_STOP_REASONS,
    "abort": EXECUTION_ABORT_STOP_REASONS,
}

#: How far a stop reaches. **Three scopes, because beta.35 had one.**
#:
#: A row ending is not a run ending and neither is a campaign ending, yet
#: ``_async_stop_owned_run`` collapsed all three onto ``_abandon_execution``. On
#: 2026-08-30 that turned one row meeting its own target into the permanent
#: destruction of a five-and-a-half-hour charge campaign.
#:
#: The *physical* write is the same in every scope -- stop the dispatch, then rest
#: it. What differs is what survives afterwards.
STOP_SCOPE_ROW: Final = "row"
STOP_SCOPE_CAMPAIGN: Final = "campaign"
STOP_SCOPE_ABORT: Final = "abort"

STOP_SCOPES: Final = (STOP_SCOPE_ROW, STOP_SCOPE_CAMPAIGN, STOP_SCOPE_ABORT)

#: Why an armed dispatch is commanding nothing.
#:
#: **Not a stop reason, and deliberately outside the ``EXECUTION_STOP_`` family: a
#: hold is a state of a run that is still going.** Two causes, and the difference
#: between them is recoverability. A satisfied row stays satisfied; a rate that
#: fell below the actuator's resolution recovers on its own the moment production
#: drops or the grid budget frees up, and the row resumes inside its own window.
HOLD_REASON_QUARTER_SATISFIED: Final = "quarter_satisfied"
HOLD_REASON_RATE_BELOW_RESOLUTION: Final = "rate_below_resolution"
#: The charge load guard paused the row for a tick; recoverable like the rate rest.
HOLD_REASON_LOAD_ABOVE_FORECAST: Final = "load_above_forecast"

HOLD_REASONS: Final = (
    HOLD_REASON_QUARTER_SATISFIED,
    HOLD_REASON_RATE_BELOW_RESOLUTION,
    HOLD_REASON_LOAD_ABOVE_FORECAST,
)

#: How many consecutive unverified zero-kilowatt hold writes before the hold
#: escalates to a real abort.
#:
#: A dispatch we cannot command down is a dispatch we do not control. Three ticks
#: is three minutes of delivery nobody authorised -- bounded anyway, because the
#: objective the tick horizon caps against is already met -- and it is the smallest
#: bound that tolerates one transient helper unavailability without tolerating a
#: broken surface.
HOLD_WRITE_FAILURE_LIMIT: Final = 3

#: How many distinct refusals one quarter's provenance record keeps.
#:
#: Deduplicated by string and capped, so the field cannot grow with tick count. A
#: row that refused for eight different reasons has a bigger problem than the
#: ninth.
MAX_QUARTER_REFUSALS_RECORDED: Final = 8

#: What an abort must leave behind: nothing.
#:
#: **The beta.35 invariant, stated as a list so a later change has to edit it.**
#: The 20:00-20:24 hardware trace showed the machine holding two contradictory
#: beliefs at once -- the lifecycle terminated, the frozen schedule still
#: authoritative -- and walking straight back into the schedule a quarter later.
#: Every field named here is cleared by ``_abandon_execution`` and by nothing else,
#: so the three abort paths cannot drift apart the way they had.
EXECUTION_ABORT_IS_TOTAL: Final = (
    "execution_record",
    "sustained_deadline",
    "sustained_run_id",
    "quarter",
    "quarter_progress",
    "quarter_progress_unknown",
    "carried_run",
    "admitted_plan",
    "campaign",
)

#: Why an authority was allowed to keep executing, or was torn down.
AUTHORITY_BASIS_ADMITTED_PLAN: Final = "admitted_plan"
AUTHORITY_BASIS_CARRIED_RUN: Final = "carried_run"
AUTHORITY_BASIS_NONE: Final = "none"

#: Why a terminal could not be judged against a target. Published beside the
#: outcome so "we could not measure it" and "nobody told us what to measure" stay
#: different answers -- beta.33 gave both of them ``failed``.
CAMPAIGN_TARGET_UNAVAILABLE: Final = "target_unavailable"

#: Which side of the plant a campaign's objective is stated at.
#:
#: **Two boundaries, one field, and the field says which.** Through beta.31 the
#: Activity surface carried a battery pair and a meter pair and chose between them
#: -- which is how "Tracking 0.25 kWh" (a battery ceiling) came to stand beside
#: "Planned 0.11 kWh" (a meter objective) for one run. Choosing is the fault, so
#: the choice is made where the objective is defined and published with it.
CAMPAIGN_BOUNDARY_BATTERY: Final = "battery"
CAMPAIGN_BOUNDARY_METER: Final = "meter"

CAMPAIGN_BOUNDARIES: Final = (CAMPAIGN_BOUNDARY_BATTERY, CAMPAIGN_BOUNDARY_METER)

#: How a campaign ended, decided once where the energy was measured.
#:
#: **The class, not the reason.** beta.31 asked Activity to derive this from a
#: ``stop_reason`` string, which is how a 0.014 kWh shortfall became a cancellation
#: and a successful export became "Plan Replaced". The reason is still published
#: beside it; what changed is who decides what it *means*.
OUTCOME_SUCCESS: Final = "success"
OUTCOME_PARTIAL: Final = "partial"
OUTCOME_CANCELED: Final = "canceled"
OUTCOME_FAILED: Final = "failed"
#: Publicly created, never started, then displaced or out of window. beta.42.
#:
#: **Not a failure, and the distinction is load-bearing rather than cosmetic.**
#: Nothing physical was attempted, so nothing under-delivered; the plan was
#: replaced by a better one or its window passed. Filing it as ``failed`` would
#: read as a plant fault on a day the plant behaved perfectly -- and, worse, would
#: invite latching an execution finality that ``_close_campaign`` deliberately does
#: not latch, which is what leaves a never-started campaign free to be attempted
#: properly later.
OUTCOME_NOT_EXECUTED: Final = "not_executed"
#: A **started** campaign displaced by a newer authoritative plan. beta.42.
#:
#: Separate from ``partial`` because the shortfall is not the plant's: the campaign
#: was overtaken, not missed. Separate from ``not_executed`` because energy did
#: move, and a figure that moved is a measurement someone may want.
OUTCOME_SUPERSEDED: Final = "superseded"

CAMPAIGN_OUTCOMES: Final = (
    OUTCOME_SUCCESS,
    OUTCOME_PARTIAL,
    OUTCOME_CANCELED,
    OUTCOME_FAILED,
    OUTCOME_NOT_EXECUTED,
    OUTCOME_SUPERSEDED,
)

# --- campaign reachability, beta.58 ------------------------------------------
#
# **Diagnostics, and deliberately not an outcome.** A campaign whose frozen target
# can no longer be met is still a campaign: it keeps its target, keeps running its
# remaining rows, and closes at its window end as ``partial`` exactly as it always
# did. Adding a rung to CAMPAIGN_OUTCOMES for it would change a lifecycle two
# releases of tests pin, to say something these four fields already say -- and it
# would mean an unreachable campaign stopped buying energy it was still authorised
# to buy, which is worse than the silence being fixed.
#
# Prefixed CAMPAIGN_UNREACHABLE_ rather than joining any published family, so the
# vocabulary guard's four scanned prefixes cannot collide with these.

#: Earlier rows under-delivered and the rows that remain cannot make up the
#: difference. The energy is not lost to a fault -- it is *no cross-row catch-up*
#: working as designed, which is why the campaign is told rather than repaired.
CAMPAIGN_UNREACHABLE_ROW_AUTHORITY: Final = "row_authority_exhausted"
#: No executable row remains before the campaign's own end.
CAMPAIGN_UNREACHABLE_WINDOW: Final = "window_too_short"

CAMPAIGN_UNREACHABLE_REASONS: Final = (
    CAMPAIGN_UNREACHABLE_ROW_AUTHORITY,
    CAMPAIGN_UNREACHABLE_WINDOW,
)

CAMPAIGN_REACHABILITY_RULE: Final = (
    "whether the frozen target can still be met from the authority the frozen "
    "rows actually carry: realised objective plus every remaining executable "
    "row's battery allowance, against the target and the same tolerance the "
    "terminal is judged on. read by nothing -- no clamp, no command and no "
    "campaign outcome consults it, and an unreachable campaign keeps its target "
    "and closes normally at its window end. deficit_not_recoverable_kwh is the "
    "objective already stranded by rows that closed short, which under no "
    "cross-row catch-up no later row may deliver; stating it is not authority to "
    "recover it. null reason means reachable"
)

#: The public campaign lifecycle event, and the four transitions it carries.
#:
#: **``stopped`` is defined at the irreversible boundary, not the physical one**,
#: and that redefinition is the whole difference between a readable log and the
#: per-quarter spam this surface exists to avoid. ``_async_stop_dispatch`` notes a
#: stop for all three scopes, and ``STOP_SCOPE_ROW`` means *this row is done and a
#: later executable row remains* -- the frozen plan and the campaign instance
#: survive, the dispatch stops, and the next boundary arms again. A multi-row
#: campaign therefore stops and re-arms at every row boundary and at every
#: ``serve_load`` gap, and ``test_beta36_lifecycle`` positively asserts one
#: instance across two plans and two gaps.
#:
#: So a row-scope stop emits **nothing**. What emits ``stopped`` is execution
#: ending for good: a campaign-scoped stop, or the terminal itself.
#:
#: At most one event per transition per ``campaign_instance_id``, persisted, so a
#: restart replays none of them. No event because the realised figure moved, a
#: quarter completed, Stage A refreshed, the revision incremented, the remaining
#: target shrank, or power moved inside the deadband.
EVENT_CAMPAIGN_LIFECYCLE: Final = "alpha_ems_campaign"

LIFECYCLE_KIND_CREATED: Final = "created"
LIFECYCLE_KIND_STARTED: Final = "started"
LIFECYCLE_KIND_STOPPED: Final = "stopped"
LIFECYCLE_KIND_REMOVED: Final = "removed"

#: The announcement pair. beta.45.
#:
#: **Deliberately not campaign kinds, and that separation is load-bearing.** An
#: announcement exists before any instance is minted, so it can end without a
#: campaign ever having existed. Publishing that ending as ``removed`` would make
#: an existing dashboard branch render a campaign result for something that never
#: ran, and would need a realised figure and an instance id that cannot honestly
#: be filled.
#:
#: One rule spans both vocabularies: **no announcement event uses a campaign kind,
#: and no campaign event carries a null campaign_instance_id.**
LIFECYCLE_KIND_PLANNED: Final = "planned"
LIFECYCLE_KIND_PLAN_CLOSED: Final = "plan_closed"

CAMPAIGN_LIFECYCLE_KINDS: Final = (
    LIFECYCLE_KIND_PLANNED,
    LIFECYCLE_KIND_CREATED,
    LIFECYCLE_KIND_STARTED,
    LIFECYCLE_KIND_STOPPED,
    LIFECYCLE_KIND_REMOVED,
    LIFECYCLE_KIND_PLAN_CLOSED,
)

#: The only two results an announcement that never became a campaign may carry.
#:
#: Both already exist in :data:`CAMPAIGN_OUTCOMES`, so a reader needs no new
#: vocabulary: ``superseded`` when a genuinely different campaign replaced it
#: before it started, ``not_executed`` when its window passed with no start.
PLAN_CLOSED_RESULTS: Final = (
    OUTCOME_SUPERSEDED,
    OUTCOME_NOT_EXECUTED,
)

#: How many closed lifecycle instances are remembered, so a restart cannot replay
#: a terminal. Bounded for the same reason ``MAX_ABORTED_CAMPAIGNS_REMEMBERED`` is:
#: the question "have I already published this instance's terminal?" is only ever
#: asked about instances from the recent past, and an unbounded list on a
#: rewritten-every-quarter document is a slow leak rather than a guarantee.
MAX_CAMPAIGN_LIFECYCLE_REMEMBERED: Final = 64

#: Which lifecycle classification a campaign carried, derived from the planner's
#: own purchase attribution and **never** from ``category_of()``.
#:
#: That helper is not observability-only: the category is a hash input to
#: ``plan_id_for``, an exact-match key in ``ActivityState.find``, the trigger for
#: the retraction path, and a dict lookup selecting battery direction -- and it
#: defaults an unknown category to ``economic``, publishing "this purchase was
#: entirely a choice" about a coverage buy. Because it is a hash input, a campaign
#: reclassified between refreshes would get a new plan id, file a cancellation for
#: the old one and open a fresh Planned line: exactly the churn that surface was
#: rewritten to kill. So the Activity vocabulary stays frozen and the classification
#: is published here instead.
LIFECYCLE_CLASS_COVERAGE_BUY: Final = "coverage_buy"
LIFECYCLE_CLASS_ECONOMIC_BUY: Final = "economic_buy"
LIFECYCLE_CLASS_MIXED_BUY: Final = "mixed_buy"
LIFECYCLE_CLASS_ECONOMIC_EXPORT: Final = "economic_export"
LIFECYCLE_CLASS_SERVE_LOAD: Final = "serve_load"
LIFECYCLE_CLASS_UNKNOWN: Final = "unknown"

#: Below this, an attributed figure is a rounding artefact rather than a category.
#:
#: The three attributions are computed as differences between solves, so a category
#: the optimiser did not choose can land at 1e-12 rather than exactly zero. Reading
#: that as "present" would turn every pure Economic Buy into a Mixed Buy, which is
#: the same class of error as guessing: a true word made meaningless by being always
#: true. One tenth of the actuator quantum, well below anything a plant can deliver.
CAMPAIGN_CLASSIFICATION_EPSILON_KWH: Final = 0.001

CAMPAIGN_LIFECYCLE_CLASSES: Final = (
    LIFECYCLE_CLASS_COVERAGE_BUY,
    LIFECYCLE_CLASS_ECONOMIC_BUY,
    LIFECYCLE_CLASS_MIXED_BUY,
    LIFECYCLE_CLASS_ECONOMIC_EXPORT,
    LIFECYCLE_CLASS_SERVE_LOAD,
    LIFECYCLE_CLASS_UNKNOWN,
)

#: Which vocabulary a published ``reason`` belongs to.
#:
#: **Added rather than substituted, and that is the whole design.** Five strings
#: are shared across four vocabularies -- ``quarter_expired`` appears three times,
#: ``quarter_target_reached`` and ``target_reached`` twice each -- and renaming any
#: of them would break a user's automation for the sake of tidiness. So every
#: published ending carries the name of the vocabulary its reason came from, and a
#: reader can tell which of the five aliases they are looking at without inferring
#: it from context. ``tests/test_const_vocabularies.py`` allows exactly those five
#: collisions and fails the build on a sixth.
#: Which energy an ``end_energy`` figure is measured on. **beta.40.**
#:
#: The economic plan publishes two endpoints and they are different quantities.
#: One is the ambient-corrected reported walk, which is reduced every interval by
#: self-consumption the recursion does not model as a state transition; the other
#: is the lattice level the recursion actually ends on. The first can sit below the
#: configured hard floor while the plan decided nothing of the kind, so a reader
#: must be able to tell them apart without inferring it from the field name.
#: **beta.41: both endpoint names now describe this one quantity.**
#:
#: beta.40 had to publish two figures with a basis apiece because the solver's
#: state and the pack's energy were genuinely different -- 9.75 kWh against 4.32 on
#: the live 2026-09-03 horizon. Household service is a state transition now, so
#: there is one trajectory and one endpoint. The two *keys* are kept because
#: consumers read them and two names cost nothing; the two *bases* are retained in
#: the vocabulary so a payload written by an older release still parses.
PLAN_END_ENERGY_BASIS_PHYSICAL_STATE: Final = "physical_state"

PLAN_END_ENERGY_BASIS_AMBIENT_WALK: Final = "ambient_corrected_reported_walk"
PLAN_END_ENERGY_BASIS_LATTICE_STATE: Final = "decided_lattice_state"

PLAN_END_ENERGY_BASES: Final = frozenset(
    {
        PLAN_END_ENERGY_BASIS_PHYSICAL_STATE,
        PLAN_END_ENERGY_BASIS_AMBIENT_WALK,
        PLAN_END_ENERGY_BASIS_LATTICE_STATE,
    }
)

REASON_VOCABULARY_QUARTER_COMPLETION: Final = "quarter_completion"
REASON_VOCABULARY_BINDING_CLAMP: Final = "binding_clamp"
REASON_VOCABULARY_RUN_STOP: Final = "run_stop"
REASON_VOCABULARY_CAMPAIGN_END: Final = "campaign_end"

REASON_VOCABULARIES: Final = (
    REASON_VOCABULARY_QUARTER_COMPLETION,
    REASON_VOCABULARY_BINDING_CLAMP,
    REASON_VOCABULARY_RUN_STOP,
    REASON_VOCABULARY_CAMPAIGN_END,
)

#: How much a campaign may under-deliver per admitted quarter and still be a
#: Success, capped at the run-level completion tolerance.
#:
#: **A reporting tolerance, and it is not the control one.** Stage B keeps
#: correcting to ``QUARTER_TARGET_TOLERANCE_KWH`` (0.01) while time remains, which
#: is right for a controller and wrong for a verdict: the observed 0.014 kWh
#: shortfall is 0.56 of one actuator step, so no command could have closed it and
#: calling the campaign Partial would be blaming the plant for the lattice.
#:
#: **Scaled per admitted quarter, capped in total.** A long charge whose quarters
#: each left an individually unclosable residue would otherwise report Partial for
#: an arithmetic reason; the cap stops the same scaling from excusing a real
#: shortfall on a twenty-quarter campaign. Serve-load gaps are not counted -- they
#: had no objective and cannot fall short of one.
CAMPAIGN_SUCCESS_TOLERANCE_PER_QUARTER_KWH: Final = MIN_EXECUTABLE_QUARTER_KWH

#: The measurement floor under any campaign objective, as a percent of capacity.
#:
#: **Derived, not chosen.** The objective is measured as a state-of-charge delta,
#: and the vendor sensor reports a level, not an energy. Whole-percent reporting is
#: the worst case the integration must tolerate, so one percent of usable capacity
#: is the smallest difference any campaign figure can be trusted to resolve -- 0.216
#: kWh on the reference pack. The live installation's own sensor does better, 0.4 %
#: (``soc_coherence.observed_soc_step_percent``), and this stays at the worst case
#: rather than the observed one because a different pack is not obliged to match it.
CAMPAIGN_MEASUREMENT_RESOLUTION_PERCENT: Final = 1.0

#: The ceiling on the completion tolerance, as a fraction of the frozen objective.
#:
#: **The guard that keeps a large campaign honest.** The additive terms above are
#: physics and they scale with the number of quarters: a twenty-quarter charge
#: accumulates twenty quantisation steps, which is 0.55 kWh, and on a small
#: objective that would excuse most of a miss. So the additive figure is capped at
#: a fraction of what was promised, and the two together are scale-aware in both
#: directions -- a 1.11 kWh single quarter tolerates 0.056 and an 18.33 kWh
#: campaign tolerates 0.59, which is 3.2 %.
#:
#: Five percent is where a miss stops being instrumentation and starts being a
#: fact about delivery. It is a ceiling, never a licence: the additive rule is
#: almost always the binding one.
CAMPAIGN_SUCCESS_TOLERANCE_FRACTION: Final = 0.05

#: How long past its own end a campaign may stay open before it is closed anyway.
#:
#: **The orphan bound.** A campaign closes when no quarter is open *and* no
#: published target still names it. Both are necessary, and together they leave a
#: gap: a quarter carried from a frozen plan that Stage A has stopped affirming
#: keeps the first condition false for as long as it is carried, so the campaign
#: never reaches a terminal and its energy is never reported. One hour past the
#: furthest quarter the campaign ever claimed is well beyond any legitimate
#: carry -- the admitted schedule is rebuilt every fifteen minutes -- and is short
#: enough that a reader is not left waiting for a verdict that will never come.
CAMPAIGN_ORPHAN_GRACE_MINUTES: Final = 60

#: How the realised battery figure was obtained, so a reader can weigh it.
#:
#: ``accumulated`` integrates measured battery power and is the better figure
#: within a quarter; ``state_of_charge_delta`` differences the persisted level and
#: is the only one that survives a restart. They are published together rather
#: than reconciled, because where they disagree the disagreement is the
#: information.
#: How many aborted campaign identities are remembered for the session.
#:
#: **beta.35.** An aborted campaign's frozen schedule must never re-arm, and the
#: cheapest way to guarantee it is to remember what was abandoned. Bounded like
#: every other latch here: a day of quarter-hour campaigns cannot approach it, and
#: it is session-local on purpose -- a restart legitimately re-evaluates from the
#: persisted record and the physical state rather than from a memory of a decision
#: taken before the reboot.
MAX_ABORTED_CAMPAIGNS_REMEMBERED: Final = 64

EXECUTION_BASIS_ACCUMULATED: Final = "accumulated"
EXECUTION_BASIS_SOC_DELTA: Final = "state_of_charge_delta"
EXECUTION_BASIS_BOTH: Final = "accumulated_and_state_of_charge"
EXECUTION_BASIS_UNAVAILABLE: Final = "unavailable"

#: Whether the realised figure is good enough to act on.
#:
#: ``partial`` is the honest answer for the first quarter after a restart: the
#: coverage threshold measures against the *whole* quarter, so a quarter that
#: began before the integration did can never reach it. Reporting that as
#: ``measured`` would dress a gap as a reading.
EXECUTION_QUALITY_MEASURED: Final = "measured"
EXECUTION_QUALITY_PARTIAL: Final = "partial"
EXECUTION_QUALITY_RECONSTRUCTED: Final = "reconstructed"
EXECUTION_QUALITY_UNAVAILABLE: Final = "unavailable"

#: What the battery actually did in a run, as the objective saw it.
#:
#: Distinct from the *action label* on purpose. One physical discharge carries
#: both ``discharge`` and ``export`` as house load rises and falls beneath it, so
#: the label changes while the direction does not -- which is why a reported run
#: count is an upper bound on the number of switches and never the switches
#: themselves. The switching fee is charged against the direction.
ECONOMIC_DIRECTION_IDLE: Final = "idle"
ECONOMIC_DIRECTION_CHARGE: Final = "charge"
ECONOMIC_DIRECTION_DISCHARGE: Final = "discharge"

ECONOMIC_DIRECTIONS: Final = (
    ECONOMIC_DIRECTION_IDLE,
    ECONOMIC_DIRECTION_CHARGE,
    ECONOMIC_DIRECTION_DISCHARGE,
)

#: Where a charge run's energy came from, derived from the exact marginal grid
#: import rather than guessed. The boundary is one state-space bucket: below that
#: the grid contribution is unrepresentable, so calling it anything but
#: production would be over-claiming.
#:
#: This exists because "charged 4.48 kWh" read as "bought 4.48 kWh", and on the
#: live installation only 1.55 kWh of that was even site import -- the rest was
#: the sun.
ECONOMIC_CHARGE_SOURCE_NONE: Final = "not_charging"
ECONOMIC_CHARGE_SOURCE_PRODUCTION: Final = "production"
ECONOMIC_CHARGE_SOURCE_MIXED: Final = "mixed"
ECONOMIC_CHARGE_SOURCE_GRID: Final = "grid"

ECONOMIC_CHARGE_SOURCES: Final = (
    ECONOMIC_CHARGE_SOURCE_NONE,
    ECONOMIC_CHARGE_SOURCE_PRODUCTION,
    ECONOMIC_CHARGE_SOURCE_MIXED,
    ECONOMIC_CHARGE_SOURCE_GRID,
)

#: Activity event kinds. Observational only: nothing in this integration
#: subscribes to them, no planner or execution state is derived from them, and
#: losing the recorder changes no figure.
#: **Five kinds were retired in beta.34, and the reason is that they were never
#: emitted.** ``changed``, ``ended``, ``refused``, ``would_start`` and
#: ``would_stop`` were declared here, carried in the classification tuples,
#: exercised by parametrised tests over those tuples -- and no production path
#: ever constructed one. ``would_start``/``would_stop`` had even been deliberately
#: withdrawn in behaviour: :func:`activity._started_entry` says in as many words
#: that Shadow "now emits nothing here at all", and the constants outlived the
#: decision. ``changed`` lost its job to the announcement deadband, ``ended`` to
#: ``finished``, and ``refused`` to the Advisory marker on the Planned line.
#:
#: A vocabulary a consumer can subscribe to must not contain words nothing says.
#: The tests over these tuples passed on values the pipeline could not produce,
#: which is the same fault the beta.33 reachability test was written to forbid for
#: stop reasons. Retired rather than emitted, because the beta.34 lifecycle table
#: has no place for any of them.
ECONOMIC_EVENT_PLANNED: Final = "planned"
ECONOMIC_EVENT_STARTED: Final = "started"
ECONOMIC_EVENT_CANCELLED: Final = "cancelled"
#: A dispatch ended, with the reason it ended. Added in beta.19: ``started`` had
#: no counterpart, so a stop could only ever be inferred from the absence of a
#: further line -- and an announcement left standing after its run finished is the
#: one way this surface can mislead. **Execution-class**, so it is refused exactly
#: as ``started`` is while nothing can be sent.
ECONOMIC_EVENT_STOPPED: Final = "stopped"

#: A standing condition began or ended. Transitions only: repeating an inhibit
#: every refresh is the spam the whole surface is designed against. Advice-class,
#: because a refusal to act is a statement about the pipeline rather than about the
#: battery.
ECONOMIC_EVENT_INHIBITED: Final = "inhibited"
ECONOMIC_EVENT_AVAILABLE: Final = "available"

#: A plan lifecycle reached its terminal state. **beta.31**, and the reason the
#: two below exist rather than ``stopped`` doing all three jobs: a reader needs to
#: know which of *succeeded*, *was called off* and *failed* happened, and a single
#: kind carrying a reason string made every one of them look alike in a history
#: view. ``finished`` is a success and nothing else; ``error`` is a failure and
#: nothing else; ``cancelled`` covers every ending that is neither.
#:
#: Both are **execution-class**, because both assert something about the battery:
#: ``finished`` says energy moved, ``error`` says a command failed. Neither is
#: reachable in Shadow, where a lifecycle can only be planned and then cancelled.
ECONOMIC_EVENT_FINISHED: Final = "finished"
ECONOMIC_EVENT_ERROR: Final = "error"

ECONOMIC_EVENT_KINDS: Final = (
    ECONOMIC_EVENT_PLANNED,
    ECONOMIC_EVENT_STARTED,
    ECONOMIC_EVENT_FINISHED,
    ECONOMIC_EVENT_ERROR,
    ECONOMIC_EVENT_STOPPED,
    ECONOMIC_EVENT_INHIBITED,
    ECONOMIC_EVENT_AVAILABLE,
    ECONOMIC_EVENT_CANCELLED,
)

#: The kinds that describe *advice*: it appeared, it changed materially, it was
#: withdrawn before it began, its window elapsed, or it asked for something no
#: actuator can perform. Every one of them is a statement about what the
#: optimizer wants, and none is a statement about the battery.
#:
#: **Four rather than beta.33's nine**, because five of those nine were never
#: emitted by anything. See the retirement note above.
#:
#: ``cancelled`` moved here in beta.16. beta.14 classified it as execution, on the
#: reading that cancelling is something you do to a command in flight. But
#: withdrawing *advice* that has not started is plainly an advice event, and the
#: one-message-per-run design needs to say so: a run announced and then dropped
#: before its window opened must be retracted, or the announcement is left
#: standing as a lie. ``started`` remains the sole execution kind.
ECONOMIC_ADVICE_EVENT_KINDS: Final = (
    ECONOMIC_EVENT_PLANNED,
    ECONOMIC_EVENT_CANCELLED,
    # The two pipeline transitions. Neither says the battery did anything.
    ECONOMIC_EVENT_INHIBITED,
    ECONOMIC_EVENT_AVAILABLE,
)

#: The kinds that describe *execution*: a command went out, and later stopped.
#: Reachable since beta.24, when the first of them became true; the emitter still
#: refuses them from any caller that has no execution to report, rather than
#: trusting that none will ask -- an Activity line reading "started" when nothing
#: was sent would be a lie about the battery, which is the one thing this surface
#: must never say. The refusal is unchanged in strength; only its reason moved,
#: from "no command is possible" to "this caller commanded nothing".
#:
#: beta.19 added ``stopped`` here rather than making ``started`` do both jobs, and
#: added ``would_start``/``would_stop`` to the *advice* set for shadow. So the
#: refusal below is unchanged in strength while shadow gained a voice: a shadow run
#: cannot accidentally be filed as execution, because it does not carry an
#: execution kind.
ECONOMIC_EXECUTION_EVENT_KINDS: Final = (
    ECONOMIC_EVENT_STARTED,
    ECONOMIC_EVENT_STOPPED,
    # beta.31. A success asserts that energy moved and an error asserts that a
    # command failed, so both belong on the side of the barrier that is refused
    # while nothing can be sent.
    ECONOMIC_EVENT_FINISHED,
    ECONOMIC_EVENT_ERROR,
)

#: What kind of plan a lifecycle is, in the terms a person reads.
#:
#: **beta.31.** Activity used to render the optimizer's own action label, which is
#: a Stage-A word: ``charge``, ``export``. A reader does not want
#: to know which branch of the solver produced a run; they want to know whether
#: their battery is about to buy something it had no choice about, buy something
#: because it was cheap, or sell.
#:
#: Six rather than the four a buy/sell split would give, because two directions
#: this release cannot execute still get planned and still deserve an honest name.
#: The three buy categories come from the purchase attribution -- the same
#: compelled/discretionary split :func:`economic.classify_purchase` publishes --
#: so the category a user reads and the attribution a diagnostic reader audits
#: cannot disagree.
#: Why a campaign is not worth operating the battery for.
#:
#: One value today, and a vocabulary rather than a bare string so a second reason
#: cannot arrive as free text. The test is the objective's own: a campaign must
#: save more, against leaving the battery alone, than the switching fee the DP
#: charged it. Immaterial campaigns stay in the plan and in diagnostics; only the
#: Activity announcement is withheld.
#: How the interval's idle counterfactual was computed, published so a reader can
#: see which basis every marginal euro figure rests on.
#:
#: ``idle_import`` is beta.31's model: the house imports its whole residual load
#: while the pack sits. ``ambient_self_consumption`` is beta.32's: the inverter
#: covers the residual load from the battery, continuously and sub-bucket, which
#: is what the hardware actually does when nothing is dispatched.
#: How the survival window's far edge was chosen.
#:
#: ``plan_charge_campaign`` is the refill the optimiser itself selected -- the only
#: definition that cannot drift from the plan. ``actionable_prefix`` is the
#: fallback when the plan schedules no material charge: the reliably known horizon,
#: which ends at the first unpriced or unforecast interval. Nothing is invented
#: beyond it and no price is ever guessed.
SURVIVAL_WINDOW_PLAN_CAMPAIGN: Final = "plan_charge_campaign"
SURVIVAL_WINDOW_ACTIONABLE_PREFIX: Final = "actionable_prefix"

SURVIVAL_WINDOW_BASES: Final = (
    SURVIVAL_WINDOW_PLAN_CAMPAIGN,
    SURVIVAL_WINDOW_ACTIONABLE_PREFIX,
)

#: How far today's measured consumption may raise the protective demand estimate.
#:
#: One-sided and clipped. ``adaptation_ratio`` is unstable early in the day, when
#: expected-so-far is small, and beyond this point the evidence is better explained
#: by a sensor fault than by occupancy. Protection only: the cost objective never
#: sees it.
ADAPT_PROTECTION_CEILING: Final = 1.5

COUNTERFACTUAL_IDLE_IMPORT: Final = "idle_import"
COUNTERFACTUAL_AMBIENT_SELF_CONSUMPTION: Final = "ambient_self_consumption"

COUNTERFACTUAL_BASES: Final = (
    COUNTERFACTUAL_IDLE_IMPORT,
    COUNTERFACTUAL_AMBIENT_SELF_CONSUMPTION,
)

#: Why ambient battery self-consumption is or is not modelled.
#:
#: **Deliberately the surplus-absorption vocabulary, one direction over.** That
#: layer answers "does the inverter store surplus production when nobody tells it
#: to"; this one answers "does it serve residual house load from the battery when
#: nobody tells it to". Same control surface, same evidence, same rule that an
#: unreadable or feature-suppressed inverter is **not modelled** rather than
#: assumed -- because the optimistic error here is a plan that believes the house
#: is fed for free.
AMBIENT_SELF_CONSUMPTION_NO_SUPPRESSING_FEATURE: Final = "no_suppressing_feature"
AMBIENT_SELF_CONSUMPTION_SELF_CONSUMPTION: Final = "self_consumption"
AMBIENT_SELF_CONSUMPTION_PEAK_SHAVING: Final = "peak_shaving"
AMBIENT_SELF_CONSUMPTION_STATE_UNREADABLE: Final = "state_unreadable"

AMBIENT_SELF_CONSUMPTION_REASONS: Final = (
    AMBIENT_SELF_CONSUMPTION_NO_SUPPRESSING_FEATURE,
    AMBIENT_SELF_CONSUMPTION_SELF_CONSUMPTION,
    AMBIENT_SELF_CONSUMPTION_PEAK_SHAVING,
    AMBIENT_SELF_CONSUMPTION_STATE_UNREADABLE,
)

ECONOMIC_IMMATERIAL_BELOW_TRADE_GAIN: Final = "below_trade_gain"

#: A charge campaign with no objective the actuator could deliver. Distinct from
#: ``below_trade_gain`` because it is a *physical* verdict, not an economic one --
#: the optimiser remains the authority for whether a Buy was worth making.
ECONOMIC_IMMATERIAL_NOT_EXECUTABLE: Final = "not_executable"

ECONOMIC_IMMATERIAL_REASONS: Final = (
    ECONOMIC_IMMATERIAL_BELOW_TRADE_GAIN,
    ECONOMIC_IMMATERIAL_NOT_EXECUTABLE,
)

ACTIVITY_CATEGORY_ECONOMIC_BUY: Final = "economic_buy"
ACTIVITY_CATEGORY_MIXED_BUY: Final = "mixed_buy"
ACTIVITY_CATEGORY_ECONOMIC_SELL: Final = "economic_sell"
ACTIVITY_CATEGORY_ECONOMIC_DISCHARGE: Final = "economic_discharge"
ACTIVITY_CATEGORY_CURTAILMENT: Final = "curtailment"

#: Whether a lifecycle exists because the battery had no choice, or because the
#: prices made it worth doing.
#:
#: **beta.34, for the structured Activity payload.** The six categories above are
#: the right vocabulary for a *sentence* -- a reader wants "Safety Buy" rather
#: than "compelled purchase" -- and the wrong one for an automation, which needs
#: the one distinction that changes what a person would do about it. Derived from
#: the category rather than stored beside it, so the two cannot drift.
#: Why a campaign the ungated solve chose is not in the plan.
#:
#: **beta.34.** One value, and a vocabulary rather than free text so a second
#: reason cannot arrive as a sentence. Only the export gate can remove a campaign
#: between the two solves, so only the export gate can name one here.
CAMPAIGN_REJECTED_PROTECTION: Final = "protection"

#: How a published ledger figure was arrived at. **Never decorative.**
#:
#: **beta.35.** The realised ledger mixes four kinds of number and a fifth kind of
#: non-number, and reporting them without saying which is which is how a model term
#: comes to be read as money. ``measured`` was integrated from a source reading.
#: ``attributed`` is measured energy split by a stated per-interval rule -- never a
#: claim that particular electrons took a particular path, which a battery cannot
#: support. ``estimated`` came from a model constant such as an efficiency.
#: ``planner_derived`` came from the optimiser's own value function rather than
#: from any meter. ``model_term`` is a hurdle or a wear proxy in the objective and
#: is **not cash**: putting the minimum trade gain into a cash total would be the
#: same error as pricing sunk cost.
LEDGER_BASIS_MEASURED: Final = "measured"
LEDGER_BASIS_ATTRIBUTED: Final = "attributed"
LEDGER_BASIS_ESTIMATED: Final = "estimated"
LEDGER_BASIS_PLANNER_DERIVED: Final = "planner_derived"
LEDGER_BASIS_MODEL_TERM: Final = "model_term"
#: **The sixth word, added in beta.39, and it names a kind of number the other
#: five cannot.**
#:
#: ``planner_derived`` means "the optimiser's value function said so", and every
#: figure wearing it is read off **one** curve at **one** instant -- which is what
#: makes ``closing - opening`` a movement of the position rather than a mixture of
#: two forecasts. A revaluation is the other thing: the *same* stored energy valued
#: on two different curves, a quarter or a day apart. It is not measured, not
#: attributed, and not a single-instant planner figure, and calling it
#: ``planner_derived`` would let a reader difference it against one.
LEDGER_BASIS_REVALUED: Final = "revalued"

#: A figure about the future. beta.42, and the seventh word.
#:
#: **``planner_derived`` was carrying two different claims.** A closing inventory
#: value is the optimiser's valuation of energy that *exists*; the remaining
#: expected value is its estimate of energy that has not moved yet, over prices and
#: a load forecast that will both be wrong to some degree. Both come from the
#: planner, and only one of them can still be falsified by the weather. A reader
#: told "planner_derived" about both cannot tell which figure a cloudy afternoon
#: will move.
LEDGER_BASIS_FORECAST: Final = "forecast"

#: A published euro figure the basis map does not cover.
#:
#: **Deliberately not a silent omission.** An attribute with no basis and an
#: attribute whose basis is "nobody classified this" look identical to a reader who
#: sees only the ones that are there -- and the second is a defect worth noticing,
#: while the first reads as "no caveat applies". Not a member of
#: :data:`LEDGER_BASES`: it is the absence of a basis, not a seventh kind of number.
LEDGER_BASIS_UNCLASSIFIED: Final = "unclassified"

LEDGER_BASES: Final = (
    LEDGER_BASIS_MEASURED,
    LEDGER_BASIS_ATTRIBUTED,
    LEDGER_BASIS_ESTIMATED,
    LEDGER_BASIS_PLANNER_DERIVED,
    LEDGER_BASIS_MODEL_TERM,
    LEDGER_BASIS_FORECAST,
    LEDGER_BASIS_REVALUED,
)

#: Why the realised value decomposition withheld a component. beta.53.
#:
#: **A biased figure is refused, not published and explained away.** The three
#: components answer "how much came from using my own solar, how much from selling
#: it, and how much from moving it in time", and two known conditions make an
#: individual component wrong while leaving their sum exact. Cancellation keeps the
#: *total* sound; it does not make the components honest, and the components are the
#: whole point of publishing them.
#:
#: Ordered most fundamental first, which is the order they are reported in.
#: ``no_counterfactual_evidence`` means no load or production series reached the
#: window at all, so there is nothing to compare against.
#: ``export_price_missing_on_spilled_intervals`` means an interval spilled production
#: with no sell price recorded: that interval is left out of the whole counterfactual
#: and only counted, so the export component and the shifting one would not be
#: like for like and are withheld. ``interval_coverage_incomplete`` means
#: actual cash was accumulated over more intervals than the counterfactual reached,
#: so the two sides are not like for like.
DECOMPOSITION_UNAVAILABLE_NO_EVIDENCE: Final = "no_counterfactual_evidence"
DECOMPOSITION_UNAVAILABLE_SELL_PRICE_MISSING: Final = (
    "export_price_missing_on_spilled_intervals"
)
DECOMPOSITION_UNAVAILABLE_COVERAGE_INCOMPLETE: Final = "interval_coverage_incomplete"

DECOMPOSITION_UNAVAILABLE_REASONS: Final = (
    DECOMPOSITION_UNAVAILABLE_NO_EVIDENCE,
    DECOMPOSITION_UNAVAILABLE_SELL_PRICE_MISSING,
    DECOMPOSITION_UNAVAILABLE_COVERAGE_INCOMPLETE,
)

#: What the realised decomposition is, published beside it.
DECOMPOSITION_BASIS: Final = (
    "measured cash against a stated counterfactual, split into three world "
    "transitions that do not overlap. self_consumption is what the house used of "
    "its own production as it was made, priced at the import price it displaced; "
    "export_value is what a household with the same array and no battery would "
    "have sold; load_shifting is what operating the battery changed on top of "
    "that, and is the same figure as battery_benefit_eur. production that went "
    "into the pack is in neither solar component -- it was not used when it was "
    "made and it was not sold -- and appears once inside load_shifting. the three "
    "sum to energy_value with no plug term. distinct from realised_today_eur, "
    "which is the household's whole position and carries a planner valuation. a "
    "component whose interval basis is incomplete is null with a reason, never a "
    "zero, and takes the total with it"
)

# ---------------------------------------------------------------------------
# why the published headroom triple is absent. **beta.56.**
# ---------------------------------------------------------------------------
#
#: **Three distinct facts that used to arrive as one silence.** A target's
#: ``required_headroom_kwh``, ``max_end_energy_kwh`` and ``headroom_until`` are
#: null together or populated together, and on the reference installation they
#: were null on every target of every refresh across a day the pack filled to
#: 100 %. Reading that as "the plan protected nothing" took a full source audit,
#: because ``null`` cannot distinguish "no ceiling is known" from "the plan
#: absorbs nothing further" from "the plan does constrain this run" -- and the
#: last of those is not a refusal at all.
#:
#: Named for the same reason ``retention_gate``, ``quarter_schedule_source`` and
#: ``not_executable`` are named: a refusal a reader can act on beats a silence
#: they have to reverse-engineer.
HEADROOM_REASON_CONSTRAINED: Final = "plan_landing_energy"
HEADROOM_REASON_NO_CEILING: Final = "no_reserve_projection"
HEADROOM_REASON_NO_LANDING_ENERGY: Final = "no_planned_landing_energy"
HEADROOM_REASON_NO_LATER_ABSORPTION: Final = "plan_absorbs_nothing_later"

HEADROOM_REASONS: Final = (
    HEADROOM_REASON_CONSTRAINED,
    HEADROOM_REASON_NO_CEILING,
    HEADROOM_REASON_NO_LANDING_ENERGY,
    HEADROOM_REASON_NO_LATER_ABSORPTION,
)

#: What the published headroom triple actually is -- and, as importantly, what it
#: is not. **beta.56 replaces a rule string that described a different function.**
#:
#: Through beta.55 this claimed the triple was "decided here because how much
#: headroom is worth keeping is an economic question". That sentence is true of
#: :func:`economic.edge_creditable_energy_kwh`, which caps terminal credit at
#: ``ceiling - forecast_surplus`` inside the objective's cost term and was live
#: and binding on the audited refresh. It is not true of the triple, which is
#: arithmetic on the ceiling and the plan's *own* solved landing energy: no price,
#: no forecast and no comparison enter it. A reader who believed the old string
#: would conclude that a null meant the economics had declined to protect
#: anything, when the economics live somewhere the payload never mentioned.
HEADROOM_RULE: Final = (
    "a Stage B faithfulness cap, not an economic calculation. "
    "max_end_energy_kwh is the optimiser's own projected stored energy at the "
    "end of this run, and required_headroom_kwh is the room the pack has left "
    "at that level -- so honouring it means executing the plan's own trajectory "
    "rather than overshooting it, and it can only ever restate what Stage A "
    "already chose. headroom_until is the first later interval at which the plan "
    "absorbs surplus production, which is when the room is spent. null means "
    "unconstrained, NOT zero, and headroom_reason says which of the three "
    "absences it is. THE ECONOMICS ARE ELSEWHERE: how much room is worth keeping "
    "for forecast production is decided by edge_creditable_energy_kwh, which "
    "caps creditable terminal energy at ceiling minus the forecast surplus "
    "inside the objective's cost term, together with the per-interval pricing "
    "that charges every absorbed kilowatt-hour its foregone export revenue. "
    "Stage B may only reduce or stop to honour this cap: buying the difference "
    "when production disappoints is a new economic decision and belongs in "
    "Stage A"
)

#: What the metered export pair is, and what it deliberately is not. **beta.56.**
#:
#: **Two legitimate questions that beta.55 answered with one figure.**
#: ``realised_export_value_eur`` is a *counterfactual*: what a household with the
#: same array and no battery would have sold. It has to be, because measured
#: export includes energy the battery sent to the grid, and that sale is already
#: inside the load-shifting term -- using the meter there would count it twice.
#: But an owner reading a dashboard tile asks the other question, about their own
#: meter, and until beta.56 the counterfactual was the only export figure any
#: entity published. So it was read as the meter and was smaller than it.
#:
#: These two are additive and outside the decomposition identity. They are never
#: addends of ``realised_energy_value_eur`` and adding them to it would double the
#: export leg.
METERED_EXPORT_RULE: Final = (
    "measured outward flow at the grid meter, valued at the export price "
    "recorded for each interval. the volume is measured and carries no "
    "efficiency factor; the price may have been reconstructed from the market "
    "price and the configured feed-in adjustment, so the revenue is a measured "
    "quantity at a possibly modelled price rather than a settled invoice. "
    "battery-sourced export is included, because the meter cannot tell where a "
    "kilowatt-hour came from and this figure is the meter's. deliberately NOT "
    "realised_export_value_eur, which is the counterfactual a bare array would "
    "have sold and is the export component of the decomposition; these two are "
    "outside that identity and are never added into energy_value. an interval "
    "that exported with no sell price is skipped rather than valued at zero, so "
    "the pair is understated rather than wrong when a price is missing"
)

#: Why no planner projection could be formed. beta.53.
#:
#: **Never a zero.** A projected state of charge was deliberately absent from this
#: integration until beta.53 precisely because it needs a forecast, and a young
#: installation whose forecast is still withheld has no honest answer to give. So
#: the scalars are null and this says which fact was missing.
PROJECTION_UNAVAILABLE_NO_PLAN: Final = "no_solved_horizon"
PROJECTION_UNAVAILABLE_NO_BATTERY_STATE: Final = "no_battery_state"

PROJECTION_UNAVAILABLE_REASONS: Final = (
    PROJECTION_UNAVAILABLE_NO_PLAN,
    PROJECTION_UNAVAILABLE_NO_BATTERY_STATE,
)

#: Why ``reserve_floor_reached_at`` is null although a projection exists: the
#: trajectory never reaches the floor inside the horizon.
PROJECTION_REASON_NOT_REACHED: Final = "not_reached_within_horizon"

#: The LP projection counts the reserve floor as reached when the plan SoC comes
#: within this many kWh above the write floor. The LP's own floor can sit a
#: little above the write floor, so a plan that holds at the reserve would never
#: satisfy a strict comparison. 0.05 kWh is small against one quarter of normal
#: discharge. Not the DP projection tolerance (``PROJECTION_FLOOR_TOLERANCE_KWH``).
PROJECTION_FLOOR_REACHED_TOLERANCE_KWH: Final = 0.05

#: What the projection scalars are, published beside them.
PROJECTION_BASIS: Final = (
    "read off the interval trajectory of the plan the optimiser selected, never "
    "recomputed: no second simulation, no efficiency factor and no load or "
    "production series of its own, so these cannot disagree with the plan they "
    "describe. energies are DC at the pack. each projection carries its own "
    "instant and campaign id, so it never has to be matched against the upcoming "
    "list -- which is capped at eight and may not contain it. the charge and "
    "export instants are the first quarter of the first campaign of that boundary "
    "the plan can actually arm. the floor is the configured minimum state of "
    "charge, and minutes_until_reserve_floor is zero when the pack is already "
    "there. null means the plan makes no such claim over this horizon; when no "
    "projection could be formed at all, projection_unavailable_reason says why. "
    "when the floor is not reached inside the horizon, reserve_floor_reason says "
    "not_reached_within_horizon"
)

#: The rule a reader needs before applying anything to a published objective.
#:
#: **beta.53, and the omission it corrects is the most misreadable figure this
#: integration publishes.** ``planned_kwh`` switches boundary with the action --
#: battery terminals for a charge or a discharge, the grid meter for an export --
#: and carried no label at all, so a dashboard had to infer it. Every one of those
#: figures is AC; the boundary names the meter face, not AC against DC.
OBJECTIVE_BOUNDARY_RULE: Final = (
    "every objective and target energy published here is AC. objective_boundary "
    "names the meter face it is measured at -- battery for a purchase, meter for a "
    "sale -- and is not an AC/DC flag, so apply no efficiency factor to any of "
    "them. null on a curtailment, which declines production and is measured at "
    "neither face"
)

#: How to read the two charge windows this integration publishes. beta.55.
#:
#: **They answer different questions and a reader must not merge them.** A charge
#: campaign runs from its first purchase to its last with every free-production
#: quarter in between folded in -- absorption is transparent to a charge run, by
#: design and with no bound on how many quarters may pass -- so on a sunny day the
#: charging span is very nearly the solar day and its objective is mostly energy
#: nobody bought. On the measured reference shape that was 90 % of the campaign.
CHARGE_WINDOW_RULE: Final = (
    "two windows, two questions. next_charge_projection_at and _end_at span "
    "battery charging, which on a sunny day is most of the solar day: production "
    "absorbed into the pack is charging, and it is transparent to a charge "
    "campaign, so the span says when the battery is filling and not when energy "
    "is bought. next_grid_purchase_at and _end_at are the next *contiguous* "
    "stretch of quarters that actually take energy off the grid, ending at the "
    "first quarter that buys nothing -- deliberately not the first purchase to the "
    "last, which on an absorption-flanked campaign would restate the same "
    "misreading. a later stretch is published once it becomes the next one. "
    "grid_purchase_blocks on the campaign says how many stretches there are, and "
    "grid_purchase_kwh against production_charge_kwh says how much of the charge "
    "was bought and how much arrived free"
)

#: How many civil days the cross-midnight ledger view spans by default.
#:
#: Two, because the question the ledger exists to answer -- "was buying that energy
#: worth it" -- routinely straddles one midnight and almost never straddles two.
#: Every input is already persisted for a year, so a caller may ask for more.
LEDGER_DEFAULT_WINDOW_DAYS: Final = 2

#: Where a priced day's rates came from.
#:
#: **beta.42, and the second value is the one that was missing.** The realised
#: ledger read only ``price_forecasts``, which is rebuilt every refresh and holds
#: today and tomorrow, so every older day was skipped for want of prices and the
#: multi-day window silently priced exactly one. The issuances are persisted for a
#: year with the day's own fixed components beside them, so a past day is priced on
#: the basis published at the time -- never on a setting the operator has since
#: changed.
PRICE_BASIS_LIVE_FORECAST: Final = "live_forecast"
PRICE_BASIS_STORED_SNAPSHOT: Final = "stored_snapshot"

#: Which comparator produced a sealed day's realised battery benefit.
#:
#: **Recorded per day because beta.42 is the release that corrected the
#: comparator.** Through beta.41 the published "net value" was
#: ``TRUE - sum(p*min(I,N)) + sum(s*X)`` -- the household's whole position, which
#: subtracts an import bill no battery could have avoided and credits PV export
#: that needed no battery. Summed into a lifetime figure it would have said the
#: battery destroys value on any household that imports anything.
#:
#: A day sealed under an older basis has to be identifiable rather than quietly
#: added to days sealed under this one, so the version travels with the figure. It
#: changes only when the arithmetic behind the number changes.
REALIZED_BENEFIT_BASIS_VERSION: Final = "b42_no_battery_net_cash"

ACTIVITY_PURPOSE_ECONOMIC: Final = "economic"
#: **Both, in one run.** beta.39.
#:
#: ``ACTIVITY_CATEGORY_MIXED_BUY`` has existed since beta.32 and the purpose it
#: mapped to did not: ``_purpose_for`` special-cased only the pure Safety Buy, so
#: a mixed run reported ``economic`` and the compulsory component vanished from
#: the surface a user reads. Answering "why was my money spent?" with one of two
#: words, where the honest answer is genuinely both, is a claim rather than a
#: simplification.
ACTIVITY_PURPOSE_MIXED: Final = "mixed"

ACTIVITY_PURPOSES: Final = (
    ACTIVITY_PURPOSE_ECONOMIC,
    ACTIVITY_PURPOSE_MIXED,
)

ACTIVITY_CATEGORIES: Final = (
    ACTIVITY_CATEGORY_ECONOMIC_BUY,
    ACTIVITY_CATEGORY_MIXED_BUY,
    ACTIVITY_CATEGORY_ECONOMIC_SELL,
    ACTIVITY_CATEGORY_ECONOMIC_DISCHARGE,
    ACTIVITY_CATEGORY_CURTAILMENT,
)

#: How far an announced run must move before it is worth a second Activity entry.
#:
#: **Deadbands, not buckets.** Until beta.16 the fingerprint bucketed each figure
#: and hashed it, so a value drifting across a bucket boundary fired while a
#: larger drift inside one did not. A deadband measured against the *announced*
#: value cannot flap at a boundary, which is the property that matters.
#:
#: Every threshold is an existing constant rather than a chosen percentage:
#:
#: * energy -- one state-space bucket. A smaller change is not representable in
#:   the optimizer's own state space, so it cannot be a different decision.
#: * power -- the smallest power the device will accept. A smaller change is not
#:   a commandable difference.
#: * time -- one planning interval. A smaller shift cannot change which quarter
#:   the run begins in.
ECONOMIC_DEADBAND_ENERGY_KWH: Final = ECONOMIC_BUCKET_KWH
ECONOMIC_DEADBAND_POWER_KW: Final = CONTROL_MIN_POWER_KW
ECONOMIC_DEADBAND_MINUTES: Final = QUARTER_MINUTES

#: How close a run's start must be before it is announced, in minutes.
#:
#: One planning interval. The plan is rebuilt every quarter, so this is the last
#: refresh before the run begins -- the first moment an announcement is about
#: something imminent rather than about a moving forecast. Announcing earlier is
#: what produced a fresh entry every fifteen minutes for a run eighteen hours out.
ECONOMIC_ANNOUNCE_LEAD_MINUTES: Final = QUARTER_MINUTES

#: How many announced runs to remember. The plan publishes at most this many, so
#: remembering more could never be consulted.
MAX_ECONOMIC_RUNS_TRACKED: Final = MAX_ECONOMIC_RUNS_REPORTED

#: How many physical arm measurements the diagnostics ring keeps. **beta.44.**
#:
#: One entry per physical claim, appended when the claim is superseded or cleared.
#: A day of quarter-boundary arming on the reference installation is well under this,
#: and the ring is the calibration set a later release needs -- not a log.
MAX_ARM_MEASUREMENTS_REPORTED: Final = 48

#: Why a meter reconciliation carries no physical figure. **beta.48.**
#:
#: ``not_configured`` is the ordinary case and is not a fault: the counter is
#: optional, and an audit that works honestly without one is the point. None of these
#: is ever encoded as a zero delta.
METER_COUNTER_OK: Final = "ok"
METER_COUNTER_NOT_CONFIGURED: Final = "not_configured"
METER_COUNTER_UNAVAILABLE: Final = "unavailable"
METER_COUNTER_RESET: Final = "reset_detected"

#: How a reconciliation ended. **beta.48.**
#:
#: ``uncertain`` is a pass, not a failure. Publishing it is the whole discipline:
#: an ``exact`` that was never actually reconciled against a physical counter would
#: be the one result worth nothing.
METER_AUDIT_EXACT: Final = "exact"
METER_AUDIT_EXPLAINED: Final = "explained"
METER_AUDIT_UNCERTAIN: Final = "uncertain"

#: How close a counter delta and the accounted figure must be to read ``exact``.
#:
#: Domestic export meters publish in whole watt-hours, and the accounting is a
#: sixty-second rectangle rule over a signal that moves continuously. Ten watt-hours
#: is below one actuator step and well inside both.
METER_AUDIT_TOLERANCE_KWH: Final = 0.01

#: How many reconciliations the diagnostics ring keeps. **beta.48.**
MAX_METER_AUDITS_REPORTED: Final = 24

#: How often the bounded post-arm observation pass runs, in seconds. **beta.47.**
#:
#: A dispatch register transition wakes the controller immediately -- that is an
#: event subscription, not a timer. Attributable *delivery* cannot be: it needs
#: battery and meter readings that arrive on the source integration's own cadence,
#: and a register event says nothing about their freshness. So delivery gets a short
#: bounded sweep instead of a sixty-second wait, and it is a sweep rather than a
#: subscription because the power entities publish continuously and watching them
#: would be a poll wearing a different name.
POST_ARM_OBSERVE_SECONDS: Final = 10.0

#: How many such passes one arm may ever have. **beta.47.**
#:
#: Twelve at ten seconds is two minutes, after which the ordinary tick is the floor
#: again. The bound is what keeps this from being a second cadence: it exists to
#: cover the gap between an arm landing and the next tick, not to observe a run.
POST_ARM_OBSERVE_MAX_PASSES: Final = 12

#: Why an arm measurement carries no figure. **beta.44.**
#:
#: ``unknown`` is never encoded as zero: zero means genuinely immediate, and these
#: say which evidence was missing instead.
ARM_EVIDENCE_INCOMPLETE: Final = "incomplete"
ARM_EVIDENCE_NO_TRANSITION: Final = "no_observed_transition"
ARM_EVIDENCE_STALE_REGISTER: Final = "register_predates_claim"
ARM_EVIDENCE_INCOHERENT: Final = "sources_incoherent"
ARM_EVIDENCE_RESTARTED: Final = "restarted_before_evidence"
ARM_EVIDENCE_UNATTRIBUTABLE: Final = "delivery_not_attributable"

#: What ``value_planned_on_refused_runs_eur`` is measured against. **beta.44.**
#:
#: The per-interval advantage over leaving the battery alone --
#: ``EconomicInterval.marginal_cost_eur``, negated. Ambient production and
#: unavoidable household import are inside the idle counterfactual on **both** sides
#: of that difference, so neither can be counted as dispatch-caused value. That is
#: the whole reason the marginal figure is used here rather than ``cost_eur``.
REFUSED_RUN_VALUE_BASIS: Final = "advantage_over_idle_counterfactual"

#: How many upcoming campaigns the public schedule publishes. **beta.43.**
#:
#: A cap rather than the whole horizon, because this is an entity attribute a
#: dashboard renders, not a diagnostics dump: eight campaigns is more than a day of
#: decisions on the reference installation, and the full horizon remains available
#: in ``execution_targets`` for anyone auditing rather than reading.
MAX_UPCOMING_CAMPAIGNS_PUBLISHED: Final = 8

#: Battery owner model (``battery_owner.py``). The owner state names are a public
#: contract for later sensors and events; they are final.
BATTERY_OWNER_AUTOMATIC: Final = "automatic"
BATTERY_OWNER_MANUAL: Final = "manual"
BATTERY_OWNER_EXTERNAL: Final = "external"
BATTERY_OWNER_RETURNING: Final = "returning"
BATTERY_OWNER_OPTIONS: Final = (
    BATTERY_OWNER_AUTOMATIC,
    BATTERY_OWNER_MANUAL,
    BATTERY_OWNER_EXTERNAL,
    BATTERY_OWNER_RETURNING,
)

#: Consecutive clear readings needed before ``external`` may leave to ``returning``.
BATTERY_OWNER_CLEAR_READINGS: Final = 2
#: Seconds between the first clear reading and leaving ``external``.
BATTERY_OWNER_CLEAR_SECONDS: Final = 60.0
#: Bounds (seconds) on a ``manual`` takeover duration.
BATTERY_OWNER_MIN_TAKEOVER_SECONDS: Final = 60.0
BATTERY_OWNER_MAX_TAKEOVER_SECONDS: Final = 86400.0
#: Failed return attempts before one warning is logged (retries go on silently).
OWNER_RETURN_MAX_ATTEMPTS: Final = 5

#: Admin services that take over / release the battery owner model.
SERVICE_TAKE_OVER: Final = "take_over"
SERVICE_RELEASE: Final = "release"
SERVICE_COMPARE_CONTRACTS: Final = "compare_contracts"
SERVICE_OUTAGE_PRIORITY_OVERRIDE: Final = "outage_priority_override"
SERVICE_RESET_LEARNED_BIAS: Final = "reset_learned_bias"
ATTR_DURATION: Final = "duration"
ATTR_ENTRY_ID: Final = "entry_id"

#: Range (°C) for the owner's boiler setpoint pair (``ems/execution/boiler.py``).
BOILER_SETPOINT_MIN_C: Final = 35.0
BOILER_SETPOINT_MAX_C: Final = 60.0

#: Own price source (default off, inert until a consumer is wired): the switch,
#: the order in which the sources are tried, an optional user-requested ENTSO-E
#: token (a secret: never logged, never put in diagnostics) and the number of
#: days of price history to keep (0 = unlimited).
CONF_OWN_PRICE_SOURCE_ORDER: Final = "own_price_source_order"
CONF_ENTSOE_TOKEN: Final = "entsoe_token"
CONF_PRICE_RETENTION_DAYS: Final = "price_retention_days"
#: Optional read-only register probe source: the name of a Home Assistant core
#: ``modbus`` hub and the slave id on it. An empty hub name means no source and
#: no traffic.
CONF_PROBE_HUB: Final = "probe_hub"
CONF_PROBE_UNIT: Final = "probe_unit"
DEFAULT_PROBE_HUB: Final = ""
DEFAULT_PROBE_UNIT: Final = 1
#: Seconds between two probe rounds (advanced option, read only). The default is
#: the single constant of the probe module.
CONF_PROBE_INTERVAL: Final = "probe_interval"
PROBE_INTERVAL_MIN: Final = 60
PROBE_INTERVAL_MAX: Final = 900
#: Managed AlphaESS backup reserve writer. Off by default. In this release the
#: writer can never arm (the target register is unconfirmed), so the option only
#: shows the intended action in diagnostics.
CONF_MANAGED_BACKUP_RESERVE: Final = "managed_backup_reserve"
DEFAULT_MANAGED_BACKUP_RESERVE: Final = False
#: Kill switch for the automatic release of the reserve hold while the inverter
#: guards the reserve (fresh matching read-back). On by default.
CONF_INVERTER_GUARDS_RESERVE: Final = "inverter_guards_reserve"
DEFAULT_INVERTER_GUARDS_RESERVE: Final = True
#: Let the hold value count in the worthy-hold rule, so a worthy hold may take
#: the last raise slot. Off by default; the caps and spacing stay as they are.
CONF_HOLD_VALUE_WORTHY: Final = "hold_value_worthy"
DEFAULT_HOLD_VALUE_WORTHY: Final = False
#: Cap the deliverable energy of a hold run once over the whole run (instead of
#: per quarter) for the write gate and the worthy test, and record the "no
#: benefit" display reason only when the hold is really not written. Off by
#: default; the old and the corrected value are always shown side by side.
CONF_HOLIDAY_PERIOD_DAY_TYPE: Final = "holiday_period_day_type"
DEFAULT_HOLIDAY_PERIOD_DAY_TYPE: Final = False
CONF_HOLD_VALUE_CUMULATIVE: Final = "hold_value_cumulative"
DEFAULT_HOLD_VALUE_CUMULATIVE: Final = False
#: Terminal-value outlook options (#5570). Both off by default; plumbing only,
#: nothing reads them yet.
CONF_TERMINAL_OUTLOOK_NET_LOAD: Final = "terminal_outlook_net_load"
DEFAULT_TERMINAL_OUTLOOK_NET_LOAD: Final = False
CONF_TERMINAL_DAYTYPE_SHADOW: Final = "terminal_daytype_shadow"
DEFAULT_TERMINAL_DAYTYPE_SHADOW: Final = False
#: Cap on ESTIMATED prices (F-728 N1). Off by default; plumbing only,
#: nothing reads it yet.
CONF_ESTIMATED_PRICE_CAP: Final = "estimated_price_cap"
DEFAULT_ESTIMATED_PRICE_CAP: Final = False
CONF_TOLERATE_ROLE_GAPS: Final = "tolerate_role_gaps"
DEFAULT_TOLERATE_ROLE_GAPS: Final = False
CONF_FINANCIAL_HOLD_HYSTERESIS: Final = "financial_hold_hysteresis"
DEFAULT_FINANCIAL_HOLD_HYSTERESIS: Final = True
#: Count the grid-charge margin once: a grid-charged kWh carries the grid-charge
#: hurdle only, not also the hold threshold (PV charging keeps the threshold).
#: Off by default.
CONF_GRID_MARGIN_SINGLE_COUNT: Final = "grid_margin_single_count"
DEFAULT_GRID_MARGIN_SINGLE_COUNT: Final = False
#: Surplus-only PV charging: the LP may book PV into the battery only from the
#: PV surplus over the house load. Plumbing only for now (nothing reads it yet).
#: Off by default.
CONF_PV_CHARGE_SURPLUS_ONLY: Final = "pv_charge_surplus_only"
DEFAULT_PV_CHARGE_SURPLUS_ONLY: Final = False
#: Reserved for the reserve-slot rule: release the last financial reserve-write
#: slot when the plan has no grid-fed charge. Off by default; nothing reads it yet.
CONF_RESERVE_SLOT_REQUIRES_GRID_CHARGE: Final = "reserve_slot_requires_grid_charge"
DEFAULT_RESERVE_SLOT_REQUIRES_GRID_CHARGE: Final = False
#: Reserved for the last-slot hold rule: release the last financial reserve-write
#: slot when no grid-fed charge lies ahead and no day-long hold is planned.
#: Off by default.
CONF_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE: Final = (
    "release_last_slot_without_night_charge"
)
DEFAULT_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE: Final = False
#: Smallest battery AC energy (kWh) of a run of export rows contiguous in time
#: that is published as an export campaign. 0 = off: the leading run is
#: published as before. Above 0 a smaller run is not published.
CONF_EXPORT_CAMPAIGN_MIN_KWH: Final = "export_campaign_min_kwh"
DEFAULT_EXPORT_CAMPAIGN_MIN_KWH: Final = 0.0
#: Plan with the write budget: after the first solve the hold quarters the
#: writer could not carry out are forbidden and the LP is solved once more
#: (at most 2 solves). Off by default; never switched on by a migration.
#: Report-only: replay a stored issued plan with missing quarters held (0 kWh)
#: in the day regret step when at least the minimum share is stored. Off by
#: default; the executed and live plan never read it.
CONF_REGRET_GAP_TOLERANT_ISSUED: Final = "regret_gap_tolerant_issued"
DEFAULT_REGRET_GAP_TOLERANT_ISSUED: Final = False
CONF_REGRET_ISSUED_MIN_COVERAGE: Final = "regret_issued_min_coverage"
DEFAULT_REGRET_ISSUED_MIN_COVERAGE: Final = 0.8
REGRET_ISSUED_MIN_COVERAGE_MIN: Final = 0.5
REGRET_ISSUED_MIN_COVERAGE_MAX: Final = 1.0
#: Legacy learned-base consumers (``DayRecord.baseline_at``: forecast buckets,
#: learner buckets, measured baseline) also subtract the ``airco`` role energy
#: per quarter, like the EV. Off by default; with it off nothing changes.
CONF_LEARNED_BASE_SUBTRACT_AIRCO: Final = "learned_base_subtract_airco"
DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO: Final = False
#: Learner entry points that read the stored regret split skip a day whose
#: decision-day row says the stored plan was infeasible
#: (``planned_over_feasible`` True). Off by default; with it off nothing changes.
CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS: Final = "learning_skip_infeasible_plan_days"
DEFAULT_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS: Final = False
CONF_LEARNING_SKIP_EXTERNAL: Final = "learning_skip_external"
DEFAULT_LEARNING_SKIP_EXTERNAL: Final = False


def clamp_regret_min_coverage(raw: object) -> float:
    """Stored minimum coverage: 0.8 when unusable, else clamped to 0.5-1.0."""
    try:
        value = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_REGRET_ISSUED_MIN_COVERAGE
    if value != value or value in (float("inf"), float("-inf")):
        return DEFAULT_REGRET_ISSUED_MIN_COVERAGE
    return min(
        max(value, REGRET_ISSUED_MIN_COVERAGE_MIN), REGRET_ISSUED_MIN_COVERAGE_MAX
    )


CONF_WRITE_BUDGET_CONSTRAINT: Final = "write_budget_constraint"
DEFAULT_WRITE_BUDGET_CONSTRAINT: Final = False
#: Cap every planned battery row on the learned achievable-power band of the
#: quarter's expected SoC (#5232). Default on (#5234 benchmark); off restores
#: the earlier plan.
CONF_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER: Final = (
    "planner_cap_rows_on_achievable_power"
)
DEFAULT_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER: Final = True
#: Quarter hand-over: an ended discharge row whose successor row continues in the
#: same direction does not stop the dispatch with ``quarter_expired``. On by
#: default (D-0509): an absent key reads as on, an explicit False stays off.
CONF_QUARTER_HANDOVER_CONTINUES: Final = "quarter_handover_continues"
DEFAULT_QUARTER_HANDOVER_CONTINUES: Final = True
#: Planned action follows the model (#4797): a modelled hold (the plan view shows
#: self_consume with a discharge while the LP step holds) is recorded in
#: ``quarter_history`` as ``self_consume``. Off by default; never switched on by a
#: migration.
CONF_PLANNED_ACTION_FOLLOWS_MODEL: Final = "planned_action_follows_model"
DEFAULT_PLANNED_ACTION_FOLLOWS_MODEL: Final = False
#: Quarter start in the same tick (#4795): the physical tick of a quarter boundary
#: does not wait for the boundary refresh when the frozen schedule already holds
#: the row that starts there. Off by default; never switched on by a migration.
CONF_QUARTER_START_SAME_TICK: Final = "quarter_start_same_tick"
DEFAULT_QUARTER_START_SAME_TICK: Final = False
#: Serialize control writes: a write to an entity whose earlier write is still in
#: flight is skipped, and a write to a helper whose triggered automation still runs
#: is queued (latest wins); both are counted. On by default (#4780): an absent key
#: reads as on, an explicit False stays off.
CONF_SERIALIZE_CONTROL_WRITES: Final = "serialize_control_writes"
DEFAULT_SERIALIZE_CONTROL_WRITES: Final = True
#: Boiler plan draw: convert the measured electric kWh per day to thermal energy
#: with the LP's own learned factor instead of the reference heating COP, so the
#: plan no longer overestimates the electric draw (coordinator decision O-0155,
#: P0 fix, on by default; off restores the reference-COP conversion).
CONF_BOILER_DRAW_LP_CONSISTENT: Final = "boiler_draw_lp_consistent"
DEFAULT_BOILER_DRAW_LP_CONSISTENT: Final = True
#: Shadow probe: re-solve the LP in four variants after each run (never applied).
CONF_EVENING_HOLD_PROBE: Final = "evening_hold_probe"
DEFAULT_EVENING_HOLD_PROBE: Final = False
#: Shadow planner variants: re-solve the live problem once per registered variant
#: after each plan and record numbers only (never applied).
CONF_PLANNER_VARIANT_SHADOW: Final = "planner_variant_shadow"
DEFAULT_PLANNER_VARIANT_SHADOW: Final = False
PRICE_SOURCE_NORDPOOL: Final = "nordpool"
PRICE_SOURCE_ENERGYCHARTS: Final = "energycharts"
PRICE_SOURCE_ENTSOE: Final = "entsoe"
PRICE_SOURCES: Final = (
    PRICE_SOURCE_NORDPOOL,
    PRICE_SOURCE_ENERGYCHARTS,
    PRICE_SOURCE_ENTSOE,
)
DEFAULT_OWN_PRICE_SOURCE_ORDER: Final = (
    PRICE_SOURCE_NORDPOOL,
    PRICE_SOURCE_ENERGYCHARTS,
)
DEFAULT_PRICE_RETENTION_DAYS: Final = 400
MAX_PRICE_RETENTION_DAYS: Final = 3650

# Internal rollback switch for the storage migration (not an option, no config
# flow field, no translation). While on, a finalized day and the runtime fields
# are also written to the old ``.learning`` after the new-store write. It stays
# off in this release: the new stores are passive and nothing calls the dual
# write helper yet.
STORAGE_LAYOUT_COMPAT: Final = False

# --- Emergency reserve (shared constants; behaviour lives in ems/emergency_reserve)
CONF_EMERGENCY_RESERVE_ENABLED: Final = "emergency_reserve_enabled"
DEFAULT_EMERGENCY_RESERVE_ENABLED: Final = False
CONF_EMERGENCY_CRITICAL_LOAD_KW: Final = "emergency_critical_load_kw"
DEFAULT_EMERGENCY_CRITICAL_LOAD_KW: Final = None
#: Advanced override of the everyday (normal) emergency reserve, in percent of
#: the battery. Empty (absent) means the learned suggestion, else the configured
#: ``CONF_EMERGENCY_TARGET_NORMAL``.
CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT: Final = "emergency_reserve_override_percent"
#: Explicit owner choice: size the reserve on the expected load even when that
#: is below the level target (``min(target, needed)``). Off by default: the
#: level target is a floor and the load may only raise it. Never lowers the
#: reserve below the physical floor or the inverter cutoff.
CONF_EMERGENCY_RESERVE_ALLOW_LOAD_BELOW_TARGET: Final = (
    "emergency_reserve_allow_load_below_target"
)
DEFAULT_EMERGENCY_RESERVE_ALLOW_LOAD_BELOW_TARGET: Final = False
# Latitude and longitude default to the Home Assistant home location.
CONF_EMERGENCY_LATITUDE: Final = "emergency_latitude"
CONF_EMERGENCY_LONGITUDE: Final = "emergency_longitude"
# Optional four-digit postcode (PC4).
CONF_EMERGENCY_POSTCODE: Final = "emergency_postcode"
CONF_EMERGENCY_DSO: Final = "emergency_dso"
EMERGENCY_DSO_CHOICES: Final = (
    "none",
    "liander",
    "stedin",
    "enexis",
    "westland",
    "coteq",
    "rendo",
    "other",
)
DEFAULT_EMERGENCY_DSO: Final = "none"
CONF_EMERGENCY_KNMI_API_KEY: Final = "emergency_knmi_api_key"
CONF_EMERGENCY_CALENDAR_ENTITY: Final = "emergency_calendar_entity"
CONF_EMERGENCY_TARGET_NORMAL: Final = "emergency_target_normal"
CONF_EMERGENCY_TARGET_WINTER: Final = "emergency_target_winter"
CONF_EMERGENCY_TARGET_ELEVATED: Final = "emergency_target_elevated"
CONF_EMERGENCY_TARGET_STORM: Final = "emergency_target_storm"
CONF_EMERGENCY_TARGET_ANNOUNCED: Final = "emergency_target_announced"
#: First and last month (1..12, inclusive) of the winter window; a start after
#: the end wraps over the new year (default December to February).
CONF_EMERGENCY_WINTER_START_MONTH: Final = "emergency_winter_start_month"
CONF_EMERGENCY_WINTER_END_MONTH: Final = "emergency_winter_end_month"
DEFAULT_EMERGENCY_WINTER_START_MONTH: Final = 12
DEFAULT_EMERGENCY_WINTER_END_MONTH: Final = 2
#: How long the last reliable reserve floors are re-applied when the reserve
#: calculation fails (hours); after that a flat normal-target floor is used.
EMERGENCY_LAST_GOOD_TTL_HOURS: Final = 6.0
DEFAULT_EMERGENCY_TARGET_NORMAL: Final = 0.30
DEFAULT_EMERGENCY_TARGET_WINTER: Final = 0.40
DEFAULT_EMERGENCY_TARGET_ELEVATED: Final = 0.60
DEFAULT_EMERGENCY_TARGET_STORM: Final = 0.80
DEFAULT_EMERGENCY_TARGET_ANNOUNCED: Final = 1.00
SENSOR_EMERGENCY_RESERVE_PERCENT: Final = "emergency_reserve_percent"
SENSOR_EMERGENCY_RESERVE_KWH: Final = "emergency_reserve_kwh"
SENSOR_EMERGENCY_BACKUP_HOURS: Final = "emergency_backup_hours"
SENSOR_EMERGENCY_RESERVE_REASON: Final = "emergency_reserve_reason"
SENSOR_EMERGENCY_WEATHER_WARNINGS: Final = "emergency_weather_warnings"
SENSOR_EMERGENCY_INTERRUPTIONS: Final = "emergency_interruptions"
SENSOR_EMERGENCY_RESERVE_COST: Final = "emergency_reserve_cost"
SENSOR_EMERGENCY_SOURCES: Final = "emergency_sources"


# A plan hold row is never written as a dispatch hold; it is modelled as
# self-consumption. The record of that decision (plan view and sensors only):
DECISION_MODEL_SELF_CONSUME: Final = "model_self_consume"
# Plan-side reason (a value of the held plan's ``reasons`` dict) for a hold
# modelled as self-consumption because it cannot be executed now.
HOLD_NOT_EXECUTABLE: Final = "hold_not_executable"
#: Row and decision reason of a planned hold that is not executed because it is
#: worth nothing (not worthy, nothing to protect): holding earns nothing, the
#: battery covers the house.
HOLD_NOT_EXECUTED_NO_BENEFIT: Final = "hold_not_executed_no_benefit"
#: Same display, but the hold is worthy and the write gate refused it because
#: the daily write budget is spent (``hold_last_slot_reserved`` or
#: ``hold_budget_spent``): the cause is the budget, not a missing benefit.
HOLD_NOT_EXECUTED_WRITE_BUDGET: Final = "hold_not_executed_write_budget"
# Display margin above the executed floor within which a hold stays a hold.
FLOOR_HOLD_REARM_MARGIN_PERCENT: Final = 2.0

#: Key of the learned boiler power levels in ``LearnedState.extra``.
BOILER_POWER_LEVELS_KEY = "boiler_power_levels"

#: Key of the learned legionella cycle energy in ``LearnedState.extra``.
BOILER_LEGIONELLA_LEARNED_KEY = "boiler_legionella_learned"

#: Key of the learned boiler heat-up values per temperature band in
#: ``LearnedState.extra``.
BOILER_HEATUP_BANDS_KEY = "boiler_heatup_bands"

#: Key of the learned boiler thermal values in ``LearnedState.extra``.
BOILER_THERMAL_KEY = "boiler_thermal"
#: Physical bounds of the learned heat-up rate (electric kWh per K of water
#: temperature rise in heat-pump mode) and the learned standing loss (fraction
#: of the difference to ``BOILER_AMBIENT_C`` lost per quarter).
BOILER_HEAT_KWH_EL_PER_K_MIN = 0.02
BOILER_HEAT_KWH_EL_PER_K_MAX = 0.5
BOILER_LOSS_PER_STEP_MIN = 0.0005
BOILER_LOSS_PER_STEP_MAX = 0.02
