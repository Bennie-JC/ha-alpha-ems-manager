# Architecture

Developer reference for the Alpha EMS Manager integration. The
[README](../README.md) describes what the integration does for a user; this
document describes how it is put together and, where it matters, why.

The design rules for EMS Next Generation are in
[EMS_NG_ARCHITECTURE.md](EMS_NG_ARCHITECTURE.md). The field names of the daily
quarter watch in the diagnostics are in
[ems-ng/QUARTER_WATCH_FIELDS.md](ems-ng/QUARTER_WATCH_FIELDS.md).

Read this before changing the learning, persistence or energy-balance layers —
several sections record decisions that a reasonable-looking change would silently
undo.

## Scope

Phases 1, 2 and 3 are **observation only**. Phase 1 measures household
consumption, learns a baseline demand profile and forecasts it. Phase 2 records
each forecast and matches it against what actually happened. Phase 3 decides what
the battery *should* do and simulates the consequence. **None of them issues a
command to the battery, schedules anything, or calls a service.** Phase 3's
recommendation is published as advice; the executed path is Phase 8 Stage B, and
it does not read the Phase-3 recommendation.

Phase 2 adds no feedback loop. It *records* forecast error; nothing reads that
error back into the model. Adaptive correction belongs to a much later phase, and
keeping the boundary sharp is what makes the recorded evidence trustworthy: the
history is a measurement of the model, not a product of it.

Phase 8 Stage A decides what would be economically best to do with the battery
and publishes it. **Stage B executes part of it.** `CONTROL_EXECUTABLE_ACTIONS` is
`frozenset({ACTION_CHARGE})`, so the derived `CONTROL_EXECUTION_AVAILABLE` is
**true**, and two Stage-B intents reach the inverter: `grid_charge`, and
`net_export` inside an admitted quarter. Both use the Dispatch mode 2 surface
only — negative power charges, positive exports — and the force-charging and
force-discharging helper families are never written for either.

`serve_load` and `curtail_pv` execute nothing, and for different reasons.
`serve_load` has an economic action and a capability but no executable intent: it
is refused at `direction_permitted`, again at `permitted_sign`, and a third time
at the send site. `curtail_pv` is not an `EXECUTION_INTENT` at all — no actuator
can decline production here — and is the one remaining live use of
`ECONOMIC_BLOCKED_NO_PRIMITIVE_CURTAIL`.

The authoritative statements of this scope live in the source, at
`coordinator._EXECUTION_SCOPE` and `execution.execution_scope`. Prefer them to
this paragraph if the two ever disagree.

**Several module and constant docstrings still describe the pre-beta.24 world**
— `select.py`, `reserve.py`, `alphaess_adapter.async_execute`,
`const.CONTROL_EXECUTION_AVAILABLE` and `execution.py` among them. They are stale
prose beside executable code that contradicts them; do not treat them as
evidence.

The previous 0.1.0 release contained an advisory battery and trading layer —
`recommendation`, `reserve_satisfied`, a trade engine, a reserve model, a PV
forecast correction and safety-buy logic. All of it was removed. It remains in
Git history and will be redesigned on top of this learning foundation in a later
phase. Do not reintroduce any of it here.

## Development workflow

```bash
pip install -r requirements-test.txt
python -m pytest        # pytest.ini supplies everything
ruff check .
ruff format --check .
```

To run against a real Home Assistant, copy `custom_components/alpha_ems_manager/`
into `config/custom_components/` and restart.

Minimum supported Home Assistant is **2025.6.0**, driven by `entry.runtime_data`,
generic `ConfigEntry` typing, coordinator `config_entry` support and
`supports_response` on `async_register_admin_service` (first in 2025.6.0). Keep
`hacs.json`, the README and this file in agreement.

## Module map

| File | Role |
|---|---|
| `const.py` | Every tunable constant and configuration key, each with the reasoning for its value. |
| `normalization.py` | Unit conversion and sign normalisation. The only place a source's convention is interpreted. |
| `quarter.py` | `QuarterAccumulator`: time-weighted integration of one power signal into quarter-hour results. Home-Assistant-free. |
| `storage.py` | `DayRecord` and `LearningStore`. Interval identity, DST-safe day shape, persistence, retention. |
| `forecast.py` | The multi-window statistical model and same-day adaptation. Pure. |
| `confidence.py` | The confidence score and its component breakdown. Pure. |
| `energy_balance.py` | Optional sanity check on the flow identity. Pure. |
| `forecast_history.py` | Phase 2 record model: immutable snapshots, day outcomes, fingerprinting, matching rules. Home-Assistant-free. |
| `history_store.py` | Partitioned, versioned persistence for forecast evidence. |
| `metrics.py` | All derived forecast-error statistics. Pure, and persists nothing. |
| `forecast_recorder.py` | Orchestration: issue, match, prune, read back. |
| `api.py` | The frozen read-only interface later phases consume. |
| `validation.py` | Entity validation used by the config and options flows. |
| `coordinator.py` | Runtime orchestration: listeners, timers, both accumulators, ingest, derived values. |
| `config_flow.py` | Five-step config flow, and a four-page options flow behind a menu: sources, battery planning, control, economics. |
| `sensor.py` | The seventeen sensors, and the one description that also files a logbook line. |
| `diagnostics.py` | Everything that does not justify an entity. |
| `__init__.py` | Entry lifecycle, config-entry migration guard, missing-source guard. |

The pure modules carry the interesting logic deliberately: they can be tested
against synthetic timelines without a Home Assistant instance, which is why the
DST and forecast tests are fast and exhaustive.

### Phase-8 modules

| Module | Role |
|---|---|
| `economic.py` | the lattice it solves on, the physics table, the horizon, the solver, the four solves, the labels, the marginal attribution, the execution contract, the bounded payload and the stored snapshot. Pure |
| `realized.py` | what actually happened, priced at what it actually cost. Pure, and importable by nothing that decides anything |
| `activity.py` | the sentence one logbook line says, the identity a run keeps while it runs, and the guard that refuses to say the battery moved. Pure |

### Phase-6 modules

| Module | Role |
|---|---|
| `price_forecast.py` | the price model, the mapping, the export reconstruction, both fingerprints, provenance and the stored snapshot. Pure |
| `frank_source.py` | the read-only source boundary. Reads published state and calls nothing |

### Phase-5 modules

| Module | Role |
|---|---|
| `pv_forecast.py` | the production model, the mapping, both fingerprints, provenance and the evidence pair. Pure |
| `solcast_source.py` | the read-only source boundary. Fetches values and decides nothing |

### Phase-3 modules

| Module | Role |
|---|---|
| `battery.py` | physical model, limits, and the single clamp. Pure |
| `simulation.py` | interval stepper and reduced trajectory. Pure |
| `policy.py` | objectives. Pure, and enforces nothing |
| `plan.py` | one refresh's decision, and the only Phase-3 consumer of `api` |

## Source selection

Two styles, chosen per integration:

- **Entity selectors** for AlphaESS, the grid meter and the EV charger. The
  AlphaESS Modbus package is YAML template sensors with no config entry and no
  device, so there is nothing to discover. Nothing is auto-bound.
- **Config-entry pickers** for Frank Quarter Prices (`frank_quarter_prices`) and
  Solcast (`solcast_solar`), which are real config-entry integrations.
  Referencing the entry survives entity renames.

There are **no hard-coded entity IDs** anywhere in the integration. Keep it that
way.

## The three load quantities

```
measured   = whatever the house-load source reports (EV included)
flexible   = whatever the optional EV source reports
baseline   = max(measured - flexible, 0)
```

`measured` is ground truth and is always stored. `baseline` is always derived,
never stored, so the relationship stays auditable and a future change of
definition does not invalidate history.

Baseline is *valid* only when `measured` exists and, if a flexible source is
configured, `flexible` exists too. A missing EV reading invalidates the baseline
for that interval rather than being read as "no charging" — assuming zero would
fold a charging session into the baseline, which is precisely what this exists to
prevent.

The forecast learns **baseline**. A future optimiser must not reserve battery
energy to cover a load it may itself schedule.

## Measurement

`QuarterAccumulator` integrates one power signal with left-handed integration:
the latest reading is held until the next arrives, which is the correct reading
of a change-driven sensor. Gaps longer than `MAX_SAMPLE_GAP_SECONDS` contribute
neither energy nor coverage. An interval is accepted at `MIN_QUARTER_COVERAGE`,
measured against the *full* interval so a partially observed one can never
qualify.

House load and EV get **separate accumulator instances** advanced by the same
`_sample()` call, so unsynchronised sources need no special handling and nothing
is ever approximated as `power × 0.25`.

Three triggers, all registered through `entry.async_on_unload`:

```
state change on house load / EV  ─┐
60 s safety sampler              ─┼─→ _sample() ─→ both accumulators ─→ _ingest()
:00/:15/:30/:45 + 5 s            ─┘                                        │
                                                                    async_request_refresh()
                                                                            │
                                                              _async_update_data()
                                                                            │
                                                          forecast + confidence → sensors
```

## Interval identity and DST

This is the part most likely to be broken by a well-meaning change.

A day stores its **real** number of intervals: 92 on a spring-forward day, 96
normally, 100 on a fall-back day, from `expected_quarters_for()`. Interval `i`
begins at `utc_midnight(day) + i × 15 min` — an absolute instant, so every real
quarter has a distinct ordered identity.

The **behavioural** wall-clock slot (0..95) is *derived* from that instant, never
used as the storage key. On a fall-back day chronological intervals 8–11 and
12–15 both map to behavioural slots 8–11, and both are kept; both contribute to
the statistics for those slots.

Rules to preserve:

- Never key persisted identity on `hour * 4 + minute // 15`. An earlier design
  did, and the repeated hour silently overwrote itself — the day total no longer
  matched the sum of stored intervals.
- Never add a `timedelta` to an aware local datetime to advance time. Python does
  wall-clock arithmetic there and skips or repeats an hour. Work in UTC.
- Never subtract two aware datetimes that share a `tzinfo` object and expect
  DST-correct elapsed time; CPython short-circuits to naive arithmetic. Convert
  to UTC first.
- Elapsed/remaining calculations use the chronological index from
  `_elapsed_intervals()`, which is monotonic. A wall-clock index moves backwards
  through the fold and re-counts consumed energy.
- Forecasts are generated for the target day's real length, not a fixed 96.

`tests/test_dst_persistence.py` exists to catch regressions in all of the above.

## Persistence

`Store` under `.storage/alpha_ems_manager.<entry_id>.learning`, **schema
version 2**.

```jsonc
{
  "days": {
    "2026-10-25": {
      "tz": "Europe/Amsterdam",   // recorded explicitly, never re-inferred
      "n": 100,                   // real interval count for this civil day
      "m": [0.25, null, ...],     // measured kWh, chronological, null = gap
      "e": [0.0, null, ...],      // flexible kWh (omitted when never configured)
      "x": [1, 1, ...]            // flexible-load expected flag (omitted with "e")
    }
  },
  "balance": {"ok": 0, "total": 0},
  "last_finalized": "2026-10-25T00:00:00+00:00"
}
```

Writes are debounced by `STORE_SAVE_DELAY` and flushed on unload and on Home
Assistant stop. Retention is `MAX_HISTORY_DAYS`, pruned when a new day is
created.

Two rules protect the history, and both exist because they were once broken:

- **Prune before inserting.** `prune()` clamps its reference to at most one day
  past the newest stored day, so a clock excursion cannot define "now". That
  clamp is inert if the new day has already joined the set being clamped
  against — which is what `get_or_create` used to do, so a single future-dated
  record deleted the entire retention window and the debounced save wrote the
  empty document to disk within the minute.
- **Never write after a failed read.** `async_load` degrades an unreadable
  document to an empty history so setup can continue; without a guard, that empty
  history is written back over the file on the next unload or shutdown, turning
  one transient I/O error into permanent loss. `corrupt` suspends all writes for
  the session and is reported as `storage.writes_suspended`.

A timezone change is handled by reloading the entry. Both accumulators capture
the zone once, at `async_start`, while the storage layer stamps each day with the
zone it was written in — and Home Assistant does not reload config entries when
its timezone changes, so the two halves of the write path otherwise ran on
different calendars until the next restart. Intervals are additionally indexed in
the record's own zone rather than the live one, and `record_interval` reports an
out-of-range index instead of dropping it silently.

`_LearningStoreBackend._async_migrate_func` discards any pre-v2 document with a
warning. There is no faithful mapping from the v1 wall-clock-slot format, and
reading it as chronological intervals would corrupt every DST day. Only this
integration's own document is affected.

## Config-entry versioning

`CONFIG_ENTRY_VERSION = 2`. The 0.1.0 model shares **no** keys with this one, so
`async_migrate_entry` returns `False` for version 1 and logs what to do. That is
deliberately louder than loading: before the guard existed, a legacy entry set up
cleanly, created four sensors, registered no listener and learned nothing
silently.

`async_setup_entry` additionally raises `ConfigEntryError` when no house-load
entity is configured, which covers any other route to a source-less entry.

## Forecasting

Three overlapping windows (`FORECAST_WINDOWS` = 7/14/28 days) blended per
behavioural slot with `FORECAST_WINDOW_WEIGHTS` (0.20/0.35/0.45), renormalised over whichever windows have at least
`MIN_OBSERVATIONS_PER_WINDOW` observations. Weekday/weekend split engages once
there are `MIN_DAYS_FOR_DAY_TYPE` days of a type; below that all days are pooled.

Observations are bucketed once per forecast in `_collect_observations()`, so the
per-window lookups stay cheap. The windows are short so the blend follows a
seasonal trend; `FORECAST_MODEL_VERSION` is 2 (1 blended five windows up to 365
days). `MAX_HISTORY_DAYS` (365) is retention only, not a look-back.

### Honesty rules — do not relax these

An `unknown` forecast is a correct answer. Two guards enforce that, and both were
added after the alternative shipped and produced a fabricated day.

1. **A forecast is published only when at least `MIN_DAY_COMPLETENESS` of the
   target day's intervals actually blended.** Below that, `source_days` is set to
   0 so `available` is false. Without this, a fresh install that had only ever
   seen the evening reported 38 kWh against a real 14 kWh.
2. **`_fill_unknown_intervals()` fills from the nearest observed interval, never
   from the whole-day mean.** The mean is actively misleading for the case this
   exists to handle: a flexible-load sensor that goes unavailable overnight
   invalidates the same early-morning slots every day, and a mean that includes
   the evening peak overstated the night by more than half while the day still
   counted as learned. Distance is linear, not circular, so a leading gap inherits
   the first known interval rather than a 23:45 peak.

`source_days` counts **learned** days only, so the published `model_days`
attribute agrees with the Learning Days sensor. Unlearned past days still
contribute the intervals they did measure — a valid interval is real data — they
just do not count as days the model was built from.

`tests/test_forecast_honesty.py` pins all of the above.

Same-day adaptation is damped (`TODAY_ADAPT_DAMPING`) and clamped
(`TODAY_ADAPT_RATIO_MIN/MAX`), and suppressed before
`TODAY_ADAPT_MIN_ELAPSED_SLOTS`.

## Coverage semantics

Four different populations answer four different questions, and conflating them
is how a healthy installation came to report 25 % coverage at 06:00 and recover
by itself at midnight.

| Reported as | Population | Denominator |
|---|---|---|
| `learning.*` | every retained day | intervals that have **elapsed** (`elapsed_quarters_for`) |
| `learning.completed_days.*` | finalised days only | their full civil length, 92/96/100 |
| `learning.current_day.*` | the day in progress | quarters that have **closed** |
| `confidence.*` | learned days only | their full civil length |

`elapsed_quarters_for` needs no branch for the three cases: a past day returns its
whole civil length, a future day returns zero, and the running day returns what
has actually closed. Daylight saving falls out of the same arithmetic, because the
count is absolute time since the day's UTC midnight clamped by
`expected_quarters_for`.

The running day is judged by nothing. It cannot be a learned day, cannot enter the
confidence score, and cannot be an input to its own forecast until midnight
finalises it — so measuring it against a full civil day reported the unlived
remainder of today as missing data.

## Rejection attribution

Every route to a rejected quarter ends in the same place — the interval failed to
reach `MIN_QUARTER_COVERAGE` — but the causes are unrelated, and a bare count
could not distinguish a normal restart from an entity that had been publishing
kWh instead of W since the day it was selected.

`describe_power_problem()` classifies a reading exactly as `normalize_power_w`
accepts it, and the coordinator adds the reasons only it can see. Counters are
keyed by a fixed set of literals, so the mapping cannot grow with runtime:

`source_entity_missing`, `state_unavailable`, `state_not_numeric`,
`unit_missing`, `unit_not_power`, `value_implausible`,
`interval_outside_stored_day`, `insufficient_sample_coverage`.

Logging is throttled per reason, so a new kind of fault is never rate-limited by
an older one. `insufficient_sample_coverage` logs at debug rather than warning:
it is the expected outcome of every restart, and a message that fires every time
teaches the user to ignore the channel.

## Confidence

```
confidence = 100 × maturity × quality
maturity   = 1 - exp(-learned_days / CONFIDENCE_DAYS_TAU)
quality    = weighted mean of coverage / recency / stability / balance
```

Coverage is **baseline** coverage, because baseline is what the forecast learns.
Measured coverage is reported separately for diagnostics so a gap can be
attributed to the right source. A component with no data drops out and the rest
renormalise. The multiplication is what stops a long-but-gappy history scoring
highly.

A day is *learned* at `MIN_DAY_COMPLETENESS` baseline coverage, so a day whose EV
sensor was down keeps its measured history but does not count.

The in-progress day is excluded everywhere, via `learned_days(before=today)`: a
day can only be judged once it can no longer gain intervals. Every consumer must
go through the value the coordinator publishes rather than recomputing it.
Diagnostics called `learned_days()` without `before` and so counted today from the
moment its baseline coverage crossed the bar — around 19:15 on a clean day — and a
download taken that evening reported one more learned day than the Learning Days
sensor showed. `coordinator.learned_day_dates()` had the same unfiltered form.
`tests/test_diagnostics.py` now asserts the two agree.

### Model history and the day rollover

Only days strictly before the reference are model inputs, so `modelled_intervals`
is **fixed for the whole civil day** and does not creep up as today fills in. A
behavioural slot needs `MIN_OBSERVATIONS_PER_WINDOW` observations, so with two
prior days the modelled set is their *intersection*.

That has a consequence worth knowing before reading a fresh installation's
numbers: a partial install day still pairs its slots with the following complete
day, so a forecast can publish on rather less than a second complete day — and in
that band it publishes with `model_days: 1`, because the newest day is not yet
learned. `model_days: 1` alongside an available forecast is therefore honest
reporting, not a fault. `tests/test_day_rollover.py` pins the whole transition,
including the exact 19-interval overlap the live installation reported.

## Energy balance

A quality signal only: `_sample_balance()` feeds `BalanceMonitor` and the
persisted `BalanceStats`, and nothing else. It can never reject a learning
interval, and `tests/test_balance_robustness.py` asserts that directly.

Three layers, in the order they apply:

1. **Availability** — a partial snapshot returns `None` and is counted as
   `unavailable_samples`. No verdict.
2. **Coherence** — `measure_coherence()` compares the participating sources'
   `last_reported` timestamps (falling back to `last_updated`, which does not
   advance when a value repeats and would make a steady sensor look stale).
   Too much skew, or too old, and the sample is *skipped*: excluded from the
   pass rate in both numerator and denominator.

   **One source is exempt, under one condition.** A PV source whose current
   value is *exactly* zero contributes no timestamp at all. The age gate asks
   whether a source's value may have changed since it was last published; for a
   term that is exactly zero, the answer cannot change the verdict, because the
   contribution to the identity is exactly zero however old the reading is.

   The residual risk is self-announcing rather than hidden. If real generation
   `P` started while the sensor stayed silent at zero, substituting zero makes
   `supply` short by exactly `P`, so the sample *fails* by `P`. The exemption can
   never manufacture a pass, which is the only direction that matters.

   The scope is deliberately narrow, and narrow in two separate ways:

   - **Exactly zero, with no band around it.** A stale `5 W` injects five
     fabricated watts of supply, and any tolerance drawn around zero would be a
     threshold with no physical quantity behind it. A stale *positive* reading is
     worse still: it contributes a real term that can cancel a genuine fault in
     either direction, which is precisely what this check exists to catch.
   - **PV only, not "any zero flow".** The arithmetic argument is source-
     agnostic; the *need* is not. Night is a predictable eight to twelve hours in
     which generation is genuinely zero and a change-driven source has no reason
     to republish, so PV alone accumulates a sustained skip rate — 185 of 189
     skips on the reference installation. Battery idle, a null grid reading and a
     zero house load are transient states, not a nightly regime, so relaxing them
     would buy no measurable coverage while widening the surface on which a
     genuinely dead source could pass unnoticed. House load in particular is the
     learning target; its silence is information.

   An *unreadable* source is never a zero: `unavailable`, `unknown` or a bad unit
   yields no verdict at all, so the exemption is not even consulted. The
   exemption is self-terminating — a sensor that starts generating publishes a
   new value by definition, so at sunrise it is simultaneously fresh and non-zero
   — and every exemption is counted per entity in
   `energy_balance.quiescent_zero_source_counts`, because a relaxation that
   leaves no trace is one nobody can audit.

   `tests/test_stale_zero_pv.py` pins both halves: that the exemption fires where
   it should, and that it cannot be stretched to cover anything else.
3. **Debounce** — `BALANCE_SUSTAINED_FAILURES` consecutive coherent failures are
   required before a warning. This, not the coherence gate, is what suppresses
   transients: a load step can fail one sample while all four timestamps look
   fresh, because the lag is inside the sensors rather than in their publishing.

`BalanceMonitor` is session state and deliberately **not** persisted, so a
restart never inherits a failure run that may already be resolved.

### The tolerance model

The verdict is an **absolute allowance in watts**, built from the three physical
reasons the identity cannot close exactly. It is not a percentage.

```
dc_power = pv + battery_charge + battery_discharge     # gross, not netted
ac_power = max(supply, demand)

allowed  = BALANCE_BASE_ALLOWANCE_W                    # 40 W  inverter aux + rounding
         + BALANCE_CONVERSION_LOSS_FRACTION * dc_power # 5 %   DC<->AC conversion
         + BALANCE_METERING_TOLERANCE       * ac_power # 3 %   two instruments

pass     = abs(residual) <= allowed
```

Why not a flat relative tolerance, which is what this replaced: PV and battery
are **DC-side** quantities on a hybrid inverter while house load and grid are
**AC-side** ones, so the residual scales with *conversion*, not with total power.
A flat 15 % was simultaneously too tight in a low-power conversion mode — a
battery delivering 240 W AC from 300 W DC is a healthy 20 % "error" — and far too
loose at high power, where 15 % of 10 kW hid a 1.5 kW mis-selected entity.
`test_the_new_model_catches_a_fault_the_old_rule_let_through` pins that gain.

`dc_power` sums PV and battery rather than netting them because PV charging a
battery is converted twice, by the MPPT stage and the battery DC-DC stage.
Charging and discharging are mutually exclusive, so the battery is not
double-counted.

Below the old 250 W floor the two models agree to within a couple of watts, which
is deliberate: overnight behaviour was known-good.

`relative_error` is still computed and logged, but only as a readable figure. It
is **not** the gate.

Do not widen these without re-checking `test_balance_tolerance_model.py`, which
derives each threshold from inverter efficiency and meter accuracy and asserts
both directions — that realistic residuals pass at 100 W, 1 kW and 10 kW, and
that sign inversions, missing sources and implausible efficiencies still fail.

### Warning wording

`gross_fault_suspected` splits the two messages. A residual both
`BALANCE_GROSS_FAULT_MULTIPLE` times its allowance **and** over
`BALANCE_GROSS_FAULT_FLOOR_W` tells the user to re-check entities and sign
conventions. A merely moderate one attributes itself to measurement boundaries
and says learning is unaffected — because telling someone to re-check a correct
entity is worse than saying nothing.

The two wordings carry **separate throttle keys**. Sharing one let the reassuring
message rate-limit the escalated one for a full hour: a moderate residual warned,
a passing sample re-armed `BalanceMonitor.should_warn()`, and the gross fault that
followed inside the throttle window was discarded — permanently, because only a
passing coherent sample re-arms the one-shot flag and a real fault never produces
one. `_ThrottledLogger.warning()` therefore returns whether it emitted, and
`balance.last_warning` is stamped only when it did; otherwise diagnostics reported
a warning timestamp for a log line that was never written.

### Failure attribution

A pass rate cannot say *why* a minority of samples failed, and the three
candidate explanations call for completely different action. `BalanceMonitor`
therefore records, per session:

| Field | What it distinguishes |
|---|---|
| `passed_samples_by_mode` / `failed_samples_by_mode` | Failures confined to converting modes (DC/AC boundary) versus low-power modes (a constant inter-instrument offset) versus all modes (a real configuration error). |
| `skipped_due_to_skew` / `skipped_due_to_stale_source` | Sources describing different instants — normal for Modbus registers on separate poll intervals — versus a source that has stopped publishing. |
| `least_recently_reported_source_counts` | *Which* entity holds the comparison back, so a high skip rate is actionable. |
| `worst_excess_sample` | The largest overshoot of an allowance, not the largest residual: 300 W is healthy at 10 kW and a fault at 300 W. |
| `worst_residual_w`, `worst_relative_error`, `worst_skew_seconds` | Peak magnitudes, including the evidence for or against the 90 s skew gate itself. |

Mode labels come from `infer_balance_mode()`, so the key space is bounded by the
subsets of three sources and three sinks and cannot grow with runtime. These are
counters only — no per-sample history is retained, and nothing reaches an entity
attribute.

Why this matters more than a wider tolerance: the allowance collapses to a near
absolute floor whenever nothing is converting — 46 W at 200 W of load, 58 W at
600 W, 76 W at 1.2 kW — while reaching ~580 W when PV and a battery are both
active. A roughly *constant* boundary offset above about 60 W therefore fails
overnight and passes all afternoon, producing exactly the shape of a high pass
rate punctuated by short failure runs. Widening the tolerance to absorb it would
blind the check at every power level in order to explain one regime.
`tests/test_balance_attribution.py` pins that arithmetic, including the ~3.5 kW
crossover for a 150 W offset with nothing converting.

### Known open item

The live system produced a sustained, coherent `supply 740 W vs demand 586 W`.
It fails under **every** flow decomposition that could have produced it, and
explaining it would need a ~10-13 % conversion allowance, so it was not tuned
away. The grid source is a separate P1 meter while house load, PV and battery all
come from the AlphaESS inverter, which makes a boundary mismatch the leading
hypothesis — but the AlphaESS Modbus semantics are not documented here and the
original warning recorded only the two totals. `BalanceSample.as_dict()` records
the full flow breakdown, the mode and the allowance, and the attribution counters
above record which modes and which source, so the next occurrence is diagnosable
from diagnostics alone.

**Second occurrence, 2026-08-20, and it behaved exactly as designed.** Mode
`pv+grid->house+battery`, `supply 661 W`, `demand 506 W`, residual `+155 W`
against an allowance of `95 W`. The allowance reconstructs exactly from the
model — `40 + 0.03 x 661 + 0.05 x 703 = 95 W` for `703 W` of gross DC flow — and
the reported `23 %` is `155 / max(661, 506, 250)`, so the arithmetic and the
attribution are both sound. The **sign** is the informative part: `supply -
demand` is *positive*, meaning measured input exceeds accounted output, which is
what an unmeasured conversion loss and an inverter's own auxiliary draw look
like. A negative residual in that mode would be the suspicious one, because it
would mean energy arriving from nowhere.

`155 W` at `703 W` DC is more loss than a conversion stage alone explains, and
that is consistent with the leading hypothesis rather than against it: two
instruments on different electrical boundaries differ by a roughly *constant*
offset, which is a negligible fraction of a busy afternoon and a large fraction
of a quiet one. The check then cleared by itself — 374 of 378 eligible samples
passed, a 98.9 % rate with `consecutive_failures` back to zero — which is the
debounce doing its job rather than a fault going away.

No threshold was changed. Widening the base allowance to cover a `155 W` offset
would blind the check at every power level in order to explain one regime, and it
would hide the wiring or sign error the check exists to catch.

**Nothing in Phase 2 depends on this result.** The balance score reaches exactly
one thing — the confidence component — and confidence is recorded *on* a snapshot
as provenance, excluded from the fingerprint, and read by no scoring, matching,
retention or storage decision. A balance failure therefore cannot invalidate,
alter or suppress a forecast comparison.
`tests/test_forecast_scoring_proof.py` pins that twice: once by scoring an
identical day with a 0 % pass rate and comparing every figure, and once
statically, by asserting that no scoring module imports the balance check at all.

## Phase 2: the forecast evidence layer

Phase 1 produced a forecast and threw it away the moment a newer one replaced
it. Phase 2 keeps it, together with what the house went on to do, so the question
*was it right, and why not* has an answer later.

### The property everything rests on

`build_forecast()` is a pure function of `(records, reference, target, tz)`. The
in-progress day is excluded from its own forecast — `collect_forecast_inputs()`
keeps only `0 < age <= horizon` — and the only writer that touches a *past* day
mid-run is the midnight close of the previous day's last quarter.

**So between one midnight and the next, the forecast cannot change.** Ninety-six
refreshes rebuild the same arrays from an unchanged input set.

`tests/test_forecast_issuance.py::test_the_forecast_is_constant_within_a_civil_day`
pins this. If it ever fails, the issuance policy needs redesigning rather than
patching: it would mean the model is moving in a way nothing is recording.

### Issuance policy

Change-triggered, deduplicated by a content fingerprint. A snapshot is written
when — and only when — the forecast's content and provenance differ from the last
one kept for that target day.

```
fingerprint = sha256(target day, tz, look-ahead, interval count,
                     available + reason, predicted array, fill mask,
                     model_days, usable_days, day type, pooled, windows,
                     modelled/filled counts,
                     model version, model parameter hash, baseline definition)
```

Deliberately **excluded**: the issuance instant, the confidence percentage and
the energy-balance score. Balance is resampled every sixty seconds, so including
it would write a snapshot per refresh and defeat the entire policy. Those fields
are recorded *on* the snapshot; they simply do not decide whether one is written.

Deliberately **included**, and the one exception to "content only": the
look-ahead. A prediction made a day ahead and one made on the day are different
observations even when they carry identical numbers, because the question they
answer differs. Excluding it collapsed the two into one record whenever the model
happened not to move — common on a settled household — and left the day-of side
of any look-ahead comparison systematically empty of exactly the days the model
found easy. It costs nothing in churn: look-ahead is constant for a whole civil
day.

Under the Phase-1 model this yields exactly **two records per target day**: H-1
issued while the target was "tomorrow", and H-0 issued on the day itself, after
the model gained a learned day.

Consequences that fall out for free: a reload, a restart, the first refresh after
setup and duplicate coordinator callbacks all recompute the same fingerprint and
write nothing. Duplicate protection is structural, not defensive.

`FORECAST_MAX_SNAPSHOTS_PER_TARGET` caps a runaway future input at 32 per day and
**logs when it bites** — a silent cap reads as full coverage when it is not.

### What is recorded, and what is refused

A withheld forecast **is** recorded, with its `unavailable_reason` and no array.
Without that, an installation whose first month published nothing would later
look like a model that was never wrong.

The snapshot is never the *adapted* Today figure. Same-day adaptation blends
measured energy into the remainder of the day, so that total is a hybrid of
prediction and reality and is not a like-for-like prediction of anything. The
unadapted baseline forecast is what gets stored and scored.

Arrays are copied, not referenced. `DayForecast` is a mutable dataclass rebuilt
every refresh; holding a reference would make "immutable snapshot" a comment
rather than a property.

### Matching

At the first refresh of a new civil day, every unmatched past day is matched.
The ordering already works: `_handle_quarter_boundary` samples **synchronously**,
closing 23:45 into yesterday's record, before scheduling the refresh.

The actual is `DayRecord.baseline_at(index)` — `max(measured - flexible, 0)`,
`None` when either half is untrustworthy. That is deliberately the same quantity
the model predicts; scoring a baseline forecast against raw measured load would
charge the model for energy an EV drew.

Per-interval status codes are a fixed, bounded key space:

| Code | Meaning |
|---|---|
| `0` | valid baseline measurement |
| `1` | no usable measured reading |
| `2` | measured present, flexible-load reading unusable |
| `3` | interval had not elapsed (clock stepped backwards) |

`1` and `2` are kept apart because they call for different action — check the
house-load sensor, or check the charger — and collapsing them would throw away
the only clue.

A day is **kept but never scored** when its two sides are not comparable:
`no_record`, `shape_mismatch`, `timezone_changed`, `definition_changed`. The
prediction and the measurement are both true facts; only their comparability is
void. Index-matching two different day shapes would line an 18:00 prediction up
against a 17:00 measurement and look entirely plausible doing it.

`definition_changed` is judged from the evidence rather than the configuration:
the record's own `ev_expected` flags say what was expected of each interval, so a
flexible load switched on at noon is caught even though the configuration looks
consistent by the time the day is finalised.

**Only observed intervals have an opinion, and that distinction is load-bearing.**
`ev_expected` is written by `record_interval()`, which the coordinator calls once
per *accepted* quarter — so an interval that never reached coverage, or that fell
inside a restart, keeps the `False` its list was padded with. Reading those
padded entries as "no flexible load was configured then" is what made a single
missing quarter on a day *with* a charger look like the definition changing at
that quarter: `any(expected) and not all(expected)` was true and the whole day
was excluded from every statistic, permanently. That was the beta.5 defect that
left 19 August 2026 unscored on the live system after the upgrade restart.

A gap is a gap. The status codes above describe it exactly, and it says nothing
about what "baseline" meant. So the judgement is made over the intervals with a
measurement, and a day with no observation at all makes no claim either way — it
has no comparable interval regardless, and adding a reason that was never
established is the reason a maintainer would go and investigate.

| Situation | Verdict |
|---|---|
| Charger configured all day, quarters missing to a restart | comparable — scored on the observed intervals |
| Charger selected at noon | `definition_changed` |
| Charger removed between issuance and the day being measured | `definition_changed` |
| No charger at all, quarters missing | comparable |
| Nothing observed at all | no flag; `unmatched` for want of a comparison |
| Entry reloaded, options unchanged | comparable |
| Model version or parameter hash changed | comparable — recorded on the snapshot, never a matching flag |

### Restating a match

`FORECAST_MATCHER_VERSION` versions the *matching* rules, separately from
`FORECAST_MODEL_VERSION`, which versions the numbers a forecast contains. Every
summary row records the generation that produced it; a row without the field is
generation 1, which is exactly what every beta.5 row is.

A matching rule that turns out to be wrong is not only wrong going forward. The
days already matched carry its verdict and nothing revisits them, because
finalisation only looks at days that were never matched at all. On a dataset that
accrues one irreplaceable day at a time that leaves a permanent scar for every
rule ever corrected, so a day whose row predates the current generation is
**re-derived**. Snapshots are never touched — they are the evidence; only the
match, a derived reading of them, is restated.

It is safe only because of how narrowly it is bounded. Re-derivation needs:

- retained snapshots — past the raw-retention horizon there is no prediction left
  to re-derive against, and a re-derivation there would replace a real comparison
  with an empty one;
- a **retained learning record** — without it `build_outcome()` would honestly
  return `no_record`, and writing that over a sound match would destroy the
  evidence the sweep exists to preserve;
- the same suspension rule and the same per-refresh budget as finalisation.

Once every row carries the current generation the sweep finds nothing and costs
nothing: it reads the always-loaded index and the learning history already in
memory. `tests/test_beta6_audit_regressions.py` pins each bound, including that
the sweep runs once and does not rewrite the document afterwards.

### Lifecycle

Derived, never stored. The only state committed to disk is `finalized_at`.

```
pending      -> has a prediction, and the day has not finished
unresolved   -> the day has finished and it is still unmatched
validated    -> matched, comparable, and something survives to compare
unmatched    -> matched, but nothing comparable came out of it
```

A stored state field would be a second source of truth, and the first time the
two disagreed it would be the stored one that got believed — a record labelled
`validated` whose actual is null. Both callers go through `lifecycle_state()`, so
a diagnostics count and a scored day cannot tell different stories.

### The suspension rule — do not remove this

**Nothing is matched while `LearningStore.corrupt` is true.**

That store degrades an unreadable document to an empty history so setup can
continue, which is right for availability — but then `baseline_at` returns `None`
for every interval of every day. Matching against it would write immutable
records stating that every measurement was missing, for days whose data is very
probably intact on disk.

This is the beta.4 write-after-failed-read defect one layer up, and worse: the
learning document survives that failure, while these records are final by design.

Nothing is lost by waiting. Matching is a pure recomputation from persisted data,
so the days stay unmatched and resolve on the next refresh after a successful
read. `tests/test_forecast_matching.py` pins both halves.

### Persistence

Separate documents from the learning history, on their own schema version, so
neither can damage the other — and the learning document is already discarded
outright by its own migration guard.

```
alpha_ems_manager.<entry_id>.forecast_index        # always loaded, small
alpha_ems_manager.<entry_id>.forecast.<YYYY-MM>    # one per month of target days
```

The index carries one lightweight row per target day: interval count, the
fingerprints already kept, `finalized_at`, and the reduced summary facts. Because
the fingerprints live there, **the hot path performs no disk access at all** —
a refresh reproducing the previous forecast is two string comparisons.
`test_an_unchanged_refresh_touches_no_storage_at_all` enforces that by making
`Store.async_load` raise.

Month partitioning exists because `Store` rewrites a whole document on every
save: a year-long file would be about a megabyte through the executor on each
write, and one corrupt byte would cost the lot. Writes are atomic — forecast
evidence cannot be regenerated the way a lost quarter can.

Both learning-store safety rules are reproduced: **never write after a failed
read** (per document, so a corrupt month costs one month), and **clamp the prune
reference** to at most one day past the newest stored target.

The clamp only works if pruning runs **before** issuance, and in beta.5 it did
not. Issuing first put the bogus future target inside the very set the clamp
measures against, so one refresh under a host whose clock was years ahead — a Pi
without a real-time clock, before NTP corrects it — dropped every retained
prediction array in the history. This is the beta.4 `get_or_create()` ordering
defect one store along, and the store-level test that was meant to cover it
called `async_prune()` directly and so never exercised the real path.

Order per refresh, and it matters in this order:

```
prune (day change only) -> issue -> finalise -> restate -> schedule save
```

The clamp costs one day of lag when the newest stored target is far behind the
reference: that first pass declines to expire anything, and the next day-change
prunes correctly against recorded time. That is the intended behaviour — a
reference far ahead of the recorded history is indistinguishable from a wrong
clock until real days start arriving.

### Retention

| Class | Kept | Why |
|---|---|---|
| Raw per-quarter arrays | 365 days | Exactly `MAX_HISTORY_DAYS`, so a record can always be correlated with the learning history that produced it. Past that the inputs are gone and the arrays could no longer explain *why* a forecast was wrong. |
| Reduced daily summaries | 3650 days | About 200 bytes. Sufficient statistics — summed absolute error, summed actual, compared count — so MAE, bias and WAPE can be rebuilt for any window. |

An **unfinalised** day is never pruned: dropping its prediction would leave a
record nothing can ever answer.

Roughly 3.5 kB/day, so about 1.3 MB at the 365-day steady state.

### Metrics

Nothing derived is persisted. Predictions and actuals are the facts; every
statistic is recomputed. A stored `mae` field would freeze one definition into
the history and would eventually disagree with the data beside it.

Sign convention, fixed once: `error = predicted - actual`. **Positive means the
model over-predicted.**

Published: MAE, mean signed error, and WAPE = `sum(|error|) / sum(actual)` over
the window. RMSE and the breakdowns are diagnostics only.

**Never computed:** a per-interval percentage error. Quarter-hour baseline load is
routinely a few hundredths of a kilowatt-hour at four in the morning, so MAPE
divides by something arbitrarily close to zero and one interval swamps any
average it enters. It is not stabilised with a floor — a floor is a threshold
with no physical quantity behind it — it is simply not computed. Likewise there
is no `100 - error` accuracy figure: it is unbounded below and invites comparison
with unrelated systems.

A day-level percentage *is* safe, because the denominator is a whole day of
demand, and it returns `None` when that day measured nothing.

`FORECAST_MIN_INTERVALS_FOR_METRIC` (192 — roughly two full days) is a
**minimum-sample rule on the rate, and only on the rate**. Below it, MAE, bias
and WAPE are withheld, because the figure would be whichever handful of intervals
happened to resolve and a fresh installation's noise would be read as forecast
quality. The sample size and the two summed energies are *facts about the window*
rather than judgements of the model, so they are reported throughout. beta.5
dropped them to their `0.0` dataclass defaults instead, which had the rolling
sensor advertising `predicted_kwh: 0.0` and `actual_kwh: 0.0` beside an
`intervals_compared` of ninety-six — a claim that the house consumed nothing,
published by the one sensor whose whole purpose is to refuse that substitution.
`None` now means no comparison, at every layer.

`Forecast Error Yesterday` has no such threshold: one validated prior day is one
real comparison, and it is published as soon as there is one.

Diagnostics reports the rolling statistics **ungated** — a maintainer wants the
figure whatever its sample size — so it also carries what the entities actually
publish, under `quality.published`, together with the threshold that separates
the two. Without that a download showed a WAPE of 25 % next to an entity reading
`unknown`, with nothing in the payload saying which was wrong. Neither was.

Every loader refuses non-finite numbers. Nothing this integration writes can
produce a `NaN`, but a hand-edited or externally damaged document can and
Python's `json` accepts the literals — and `NaN` compares false against every
threshold, so the completeness guards would wave it straight through into a
sensor state.

Day-level comparison uses the **intersection** of intervals valid in the actual
and predicted in the snapshot. Comparing a whole-day prediction against a partly
observed day reports the unmeasured hours as a forecast that came in high, which
is a systematic bias manufactured out of a sensor outage.

### Context, and keeping it from becoming a dumping ground

Provenance travels in namespaced, versioned blocks declared by a
`ContextProvider`: a key, a version and an exact field set. Anything undeclared
raises. Phase 2 registers exactly one provider, `load_model`. A later phase adds
its own key without touching it, and unknown blocks read from disk are
**preserved verbatim** so a downgrade is not destructive.

`model_params_hash()` fingerprints the constants that shape a forecast. Without
it, one future tuning change would silently split the historical error series in
two and a later phase would read the discontinuity as the household changing its
habits.

### The Phase-3 boundary

`api.py` is the only module a later phase may import. `forecast_history`,
`history_store`, `forecast_recorder` and `metrics` are implementation — if Phase 3
reads a partition dictionary directly, the storage layout can never change again
without breaking battery logic. `tests/test_api_boundary.py` enforces this
statically over the real source files, the same way
`tests/test_no_external_polling.py` enforces the network boundary.

Phase 3 respects it: `plan.py` is the only Phase-3 module that imports `api`, and
none of the four imports a private module. It also does **not** publish its plan
here. `api.py` reports what was predicted and how that prediction performed;
adding a decision to it would mean deleting the grep guard that keeps it
descriptive, and Phase 3 needs no public surface because nothing may consume it
yet. **When Phase 4 needs one it should get its own module.**

`load_forecast_from` was added to this surface because `current_forecast` reads
the *last published* coordinator data, which is one refresh stale for anything
running inside the refresh that produces it. It converts and copies; it decides
nothing.


## Phase 3: battery decision and simulation

Phase 3 answers one question: *given what is legitimately known now, what should
the battery do, what constrains it, and what would happen next.* It controls
nothing, and that is enforced rather than intended —
`tests/test_phase_three_boundaries.py` reads the real sources and asserts no
Phase-3 module imports a network client or calls a service.

Four pure modules, none of which imports Home Assistant, so every rule can be
tested against synthetic state exactly as `forecast_history` and `metrics` are:

| Module | Responsibility |
|---|---|
| `battery.py` | the physical model, and **the one place a limit is enforced** |
| `simulation.py` | walking intervals forward; decides nothing |
| `policy.py` | what the battery *should* do; enforces nothing |
| `plan.py` | one refresh's decision and the evidence behind it |

### The electrical boundary — the expensive decision

`energy_kwh`, `soc_percent` and `capacity_kwh` are **DC-side**: the state of the
pack. Charge and discharge power, the grid residual and every household energy
are **AC-side**.

**Efficiency is applied exactly once, when energy crosses that boundary, and
never in state-of-charge arithmetic.**

This is the most expensive thing here to get wrong. It is baked into a value the
user typed *and* into what gets stored, it is the frame every other quantity is
defined against, and a self-consistent model with the boundary flipped passes
every round-trip test that can be written while carrying a few per cent of
systematic bias — comfortably inside the noise of an integer-percent
state-of-charge sensor. So it is in the field labels (“Usable battery capacity
(DC)”, “Maximum charge power (AC)”), in diagnostics, and in one bit-exact test:

> 10 kWh of AC energy at 90 % round trip raises stored DC energy by exactly
> `9.486832980505138` kWh, and discharging all of it returns exactly `9.0` kWh AC.

One configured round-trip percentage is split symmetrically,
`eta_c = eta_d = sqrt(eta_rt)` — the only split that reproduces the measured round
trip while staying agnostic between directions, and no user knows the halves
separately. The resulting 5.13 % per crossing agrees with
`BALANCE_CONVERSION_LOSS_FRACTION` (0.05) to within 0.13 %, which is an
independent check on the default. The model nonetheless stores
`charge_efficiency` and `discharge_efficiency` as **two** fields, because
photovoltaic charging never crosses the AC boundary at all — Phase 5 needs
asymmetry, and Phase 9 may want to learn them.

#### Two known optimistic biases — do not present these figures as exact

Both push the same way, so `Usable Battery Energy` is an **upper bound**:

1. A constant efficiency flatters a real inverter at low power. The balance
   tolerance model above documents ~20 % conversion loss in that regime, where
   this assumes 5.13 %.
2. Inverter auxiliary draw is not modelled at all — roughly 0.0125 kWh per
   interval, about the size of the modelled loss on an overnight discharge.

Neither is modelled, because both would mean inventing a third and fourth
unverifiable hardware property. They are documented, reported in diagnostics, and
are the first Phase-5/9 candidates. A 20 % floor dwarfs both in practice.

### Two floors, and why they are not one

| Concept | Phase 3 | Enforced by | May be crossed? |
|---|---|---|---|
| `configured_min_soc_percent` | the user's setting | **the clamp** | never |
| `effective_min_soc_percent` | equal to it | the **policy** | Phase 8 only, never below configured |

Numerically identical today, so the user-visible promise holds exactly. Kept apart
because Phase 7 will raise the effective reserve dynamically and Phase 8 must be
able to say “a price spike justifies dipping into the reserve, but never below the
floor the user set”. Merging two names later is free; splitting a persisted one is
not.

`BatteryReserve` is built only through a factory, so the `max()` that protects the
user's floor lives inside `static_reserve` rather than at a call site — Phase 7
adds `dynamic_reserve` beside it and cannot forget. The clamp reads only the
configured floor; the policy reads only the effective one; both halves are
asserted structurally.

### A request carries a mode, not a sign

Two defects in the first draft of this model made that non-negotiable, and both
were reproduced numerically before the design was accepted:

* **A negative requested power created energy.** `min(-1.0, max_discharge)`
  returns `-1.0`, the non-negativity guards sat on the available energy rather
  than the request, and −0.25 kWh AC became **+0.2635 kWh DC** — an effective
  efficiency of 1.054. A negative is exactly what arrives if a caller passes a
  raw battery-power sensor.
* **Charging and discharging in one interval destroyed energy invisibly.** Two
  independently firing rules asking 4 kW each leave the grid residual *exactly*
  equal to the load — identical to doing nothing — while stored energy falls by
  `1/eta − eta` = 0.10541 kWh. Over ninety-six intervals that is **10.1 kWh, an
  entire pack**, with a perfectly balanced grid trace. Phase 1 *assumed* this
  away; Phase 3 enforces it.

`BatteryRequest` therefore carries a mode and a non-negative magnitude, making
both unrepresentable rather than checked. Signed power exists only where
`Planned Battery Power` is published — and that sign is the plan's own, unrelated
to the configured `battery_power_sign`, which describes the user's sensor and is
resolved away long before.

### The single clamp

`battery.apply_request` is the only thing that reduces a request. No policy,
simulator, entity or coordinator may re-implement a limit: a second copy is a
second thing to keep in step, and the first time the two disagreed it would be
the copy that got believed.

* the **power** limit is applied in AC terms — the side the nameplate and the
  grid residual are denominated in;
* the **energy** limit is applied in DC terms — the state of charge is the pack's
  physical state and the available window is a window in it;
* the conversion back to AC happens *after* the energy clamp, so the two
  conversions are exact inverses and an allowed power fed back reproduces itself.

Clamping the AC energy instead would be arithmetically equivalent — measured
across 200 000 magnitudes the two differ by at most 9e-16 kWh and neither ever
exceeds the available energy. `_clamp_energy` is a **backstop**, measured to be
one: neutralised and swept over 7840 combinations with 200 repeated applications
each, it never fired. It is kept because it is two comparisons and it turns an
invariant that happens to hold into one that cannot stop holding.

`tests/test_phase_three_boundaries.py` enforces the single clamp structurally, by
looking for the limit names inside a comparison or a `min`/`max` call rather than
anywhere in the file — reporting a limit is not enforcing one.

### Interval duration is derived, never passed

Every quarter-hour is fifteen minutes. Daylight saving changes how many a civil
day *contains* — 92, 96, 100 — never how long one lasts. `INTERVAL_HOURS` is
derived from `QUARTER_MINUTES` and there is no parameter, because accepting one
invites `1.0`, `900` or, worst, `0.91666` “for the short DST hour”.

That is also why the trajectory starts at the **next** whole interval: every
interval it walks is a whole one, so the partial interval in progress never needs
a different duration. The *recommendation* is separate — it is for the interval
now in progress and needs no trajectory.

The horizon runs to the end of tomorrow, because Phase 2 already publishes
tomorrow's forecast. That costs nothing and exercises the multi-day path Phase 10
needs from the first release.

### PV blindness — a battery-only counterfactual

There is **no photovoltaic term**. Predicting production is Phase 5, and inventing
one here would be the fabrication this project exists to avoid. Two consequences
have to be stated wherever the figures appear:

* for a household with solar, **simulated grid import substantially exceeds
  reality** — the real array is covering load the model cannot see;
* a whole-day state-of-charge projection is wrong on any sunny afternoon.

Which is why **`Projected Battery SoC` is diagnostics-only**, carries an explicit
PV-blind note, and is not an entity. A visibly wrong entity costs more trust than
it buys. Phase 5 makes it publishable.

Read as a conditional — “given the predicted baseline load and no other
generation, where does the battery end up and when does the floor bite” — this is
not a defect but the definition, and it is exactly what Phase 7 needs to size a
reserve.

### The grid residual is unsigned

```
net             = load_ac + charge_ac − discharge_ac     # local only
grid_import_kwh = max(0, net)
grid_export_kwh = max(0, −net)
```

Shaped like `split_grid_power`. A signed field would reintroduce the reasoning
`PowerFlows` was built to end, and grid sign is the one thing this project has a
*tested* opinion about — it is a user-facing option precisely because it is the
field's most common error. Import and export are also priced differently, so any
cost layer must split them anyway.

No grid limit is modelled. Adding one later makes the clamp a **fixed-point
problem**, because a grid clamp constrains the battery request which changes the
residual.

### Policy, and why nothing charges

An objective is a pure callable of `(state, demand)` with an identity and a
version. Two ship: `HoldPolicy` (the reference trajectory the what-if measures
against, and what Phase 8 will price) and `ReserveGuardPolicy`.

**No Phase-3 policy asks to charge.** Every reason to would need information this
phase does not have — surplus production is Phase 5, a cheap half-hour Phase 6, a
storm Phase 7, an arbitrage spread Phase 8 — and the inverter already absorbs
photovoltaic surplus by itself. The charge path exists, is clamped and is
simulated so those phases have somewhere to land and so what-if works, and a test
asserts over the real `SHIPPED_POLICIES` that none of them emits one.

`ReserveGuardPolicy` is **not an optimisation**, and describing it as one would be
a lie: with no forecast of production and no prices, “reduce grid import”
collapses to “discharge to cover load”, which the inverter already does. What it
adds is the reserve boundary made explicit and computable — where the floor bites,
how much is genuinely available above it, and a decision path that provably cannot
cross it. `policy_version` travels on every decision so a later, genuinely
optimising policy is never pooled with this one.

`ForecastUncertainty.interval_margin_kwh` is deliberately **not** consumed: widening
a plan by measured error is reserve sizing, which is Phase 7. It is reported in
diagnostics so Phase 7 has it to hand.

### Deciding, and declining to decide

Two failures are kept apart:

* a **missing hardware fact** — no state of charge, capacity, power limit, or an
  impossible efficiency — means there is nothing to reason with:
  `ACTION_NO_DECISION`, and the recommendation entity reads `unknown`;
* a **missing forecast** means the battery is known and the load is not, so
  holding is a real answer: `ACTION_HOLD` with the reason
  `forecast_unavailable`, and the trajectory is withheld.

`Usable Battery Energy` survives the second case, which is why it was chosen over
a projected state of charge: it needs no forecast, so a young installation still
gets the number the minimum-SoC setting controls.

`NO_DECISION` is made safe by an invariant rather than by hope — it always carries
zero allowed energy, so it is behaviourally identical to a hold and semantically
distinct. That invariant was found to be **untested** by deliberately breaking it,
which is why the test exists.

### Configuration

Five keys, in a second Options page behind a menu. Sources and hardware figures
are edited on different occasions, and appending five numbers to a form that
already had thirteen would have buried them. Keys stay **flat**: sections would
deliver nested values, which the effective-configuration rule, the
unknown-key-preservation rule and the cleared-optional rule all read flat.

| Key | Default | Boundary |
|---|---|---|
| `battery_capacity_kwh` | **none** | DC |
| `battery_min_soc_percent` | 20 | — |
| `battery_max_charge_kw` | **none** | AC |
| `battery_max_discharge_kw` | **none** | AC |
| `battery_round_trip_efficiency_percent` | 90 | AC→AC |

Capacity and the two power limits have **no default**, because nothing can derive
them — a percentage sensor says nothing about how many kilowatt-hours a percent is
worth, and a power limit cannot be inferred from a capacity without assuming a
C-rate. Absent means Phase 3 declines and names the missing field. Required in the
config flow, so a new installation is complete; optional in Options, so an
installation upgrading from beta.6 can fill them in when it has the figures.

`max_soc_percent` stays an internal constant at 100: nothing in Phase 3 charges,
so a user-facing ceiling would be an untested field. The charge clamp is written
and tested against it so Phase 5 can promote it without touching the clamp.

Validation adds one rule, and it is a real one rather than a narrowing of the
range: `min_soc < max_soc`, so a floor leaves some usable energy. **0 % is legal**
— it means no EMS reserve, and the inverter's own floor still protects the cells.
The efficiency range starts at 50 % to catch `0.90` typed where `90` belongs.

**No config-entry version bump.** Additive keys with defaults supplied at read
time need no migration.

### Measured state of charge

One additive optional array on `DayRecord`, `s`, following `e`/`x` exactly:
sampled at each interval boundary, omitted from the document when empty, and read
as “no samples” on every earlier document. `STORAGE_MINOR_VERSION` 2.1 → 2.2; the
major version does not move, so nothing migrates.

Sampled rather than integrated, because a state of charge is a *level*: it does
not pass through `QuarterAccumulator`. When several quarters close together after
a restart, **only the one that just ended takes the sample** — where the battery
was two hours ago is genuinely unknown, and writing the current reading across a
backlog would be inventing history.

It is recorded for one reason: a plan is a pure function of the stored forecast,
the stored configuration and the state of charge at the time, so any plan can be
*recomputed* — but where the battery actually was cannot be recovered from
anything. Every day without it is a day the physical model can never be checked
against reality. That is also why Phase 3 persists **no plan documents** and adds
no storage layer of its own.

**The invariant, and it has its own file.** Adding, removing or corrupting
state-of-charge samples must not move `completeness`, `is_learned`, `baseline_at`,
the forecast, the confidence score, Learning Days, or any Phase-2 figure. It is
additive evidence for a later phase, never a learning input.
`tests/test_soc_persistence.py` holds that down, including a day whose battery
reported happily all day while the house-load sensor was down — which must still
not count as learned.

### Entities

Three, taking the integration to nine.

| Entity | State | Classes |
|---|---|---|
| **Battery Recommendation** | `hold` / `charge` / `discharge`; `unknown` for no decision | `device_class: enum`, no state class |
| **Planned Battery Power** | signed kW, positive = charge, **interval average** | kW, measurement, **no** device class |
| **Usable Battery Energy** | kWh above the reserve, an **upper bound** | kWh, `energy_storage`, measurement |

`Planned Battery Power` is an *average*, not an inverter setpoint: in the last
partial interval before the floor a real device delivers full power for part of it
and nothing after. Naming it for what it is avoids Phase 4 reading it as a
setpoint and under-delivering. No device class, for the same reason
`Forecast Error Yesterday` has none — a signed quantity must not be offered to the
Energy dashboard.

Attributes are capped at eight flat values with no mappings, against a closed
allow-list. Everything else — the reduced trajectory, the per-band split, the
binding-constraint tally, the what-if comparison, the projection — is
diagnostics-only. A ninety-six-interval array would breach the sixteen-entry
ceiling every diagnostics list is held to, and would be written to the recorder on
every state change.

### Failure isolation

Phase 3 is additive, so a fault in it costs only Phase 3. `_build_battery_plan`
is wrapped exactly as `_async_record_forecast_evidence` is: an exception degrades
three entities to `unknown`, names itself in diagnostics, and leaves learning,
both forecasts and both forecast-error sensors untouched. Tested in both
directions — a corrupt forecast history does not take the battery down either.

## Phase 4: control

Phase 4 builds the whole path from a decision to an inverter command. Every stage
is real: the intent, the safety gate, the vendor mapping, the ordered command
list, the authorization.

**As shipped in Phase 4 it could not walk that path** — the last step was closed by
a single build-time constant, and the two paragraphs below record why. Phase 8
Stage B opened it: `CONTROL_EXECUTABLE_ACTIONS` is no longer empty, and the
ownership problem described here was solved by the owner marker plus a persisted
causal record rather than by parameter matching. Read this section as the design
of the gate, not as a statement that the gate is shut.

That is not caution for its own sake. Two things are unresolved, and either alone
would be enough (see *Ownership*, below and *Known open items*). It is also worth
saying plainly what the layer would achieve today if it could act: the shipped
policy asks for the discharge that covers the interval's forecast load, which is
what a self-consumption inverter already does by itself — and does better, because
it tracks load continuously while a fixed-power dispatch cannot. The pipeline is
built now so it can be watched for months before anything depends on it, and so
that the phase which finally has a reason to act — a price signal — inherits a
proven translation layer rather than writing one under pressure.

    Phase 3 decision → ControlIntent → SafetyGate → plan_commands()
                                    → ExecutionAuthorization → (nothing)

### Modules

| Module | Pure? | Holds |
|---|---|---|
| `control.py` | yes | `ControlIntent`, `translate()` — the projection from a decision |
| `safety.py` | yes | `ControlContext`, `evaluate()`, `authorize()` |
| `alphaess_device.py` | yes | the entire vendor mapping: helper ids, quantisation, ordered command list |
| `alphaess_adapter.py` | no | reads the state machine; the only module that could call a service |
| `soc_coherence.py` | yes | instrumentation comparing state of charge against battery power |

The split between `alphaess_device` and `alphaess_adapter` is what makes the
mapping testable: everything that decides *which helper, which number, which
order* is pure, and the impure part only fetches values. Shadow mode and the real
path run identical code up to the final call.

### Eligibility is not permission

Two questions that look alike and are not:

* `evaluate()` asks **would this be safe**. It never reads the control mode, so it
  returns the same verdict in shadow as in active.
* `authorize()` asks **may this be sent**. It knows nothing about hazards beyond
  whether the gate passed.

An earlier draft merged them, with `mode_not_active` as the first gate condition.
Shadow then stopped at that condition and reported it — telling the user nothing
about whether the command would have been safe, which is the only question shadow
exists to answer. Splitting them cannot weaken anything, because `authorize()`
requires `verdict.safe` before considering anything else, and
`tests/test_control_pipeline.py` asserts that over the full cross-product of the
condition table, both modes and both enable states.

The gate **never scales a command.** A request that cannot be sent safely is
refused whole, with one precise reason. There is deliberately no magnitude on
`SafetyVerdict` at all, so nothing downstream could mistake it for a smaller
command. A gate that trimmed a request to fit would have made a decision, and
deciding is Phase 3's job.

### Ownership — the problem that had to be solved first

The control surface has exactly one arming path per direction, driven entirely by
helper *values*. A dispatch armed from a dashboard and one armed by a service call
leave byte-identical helper states, register values, timer and read-backs.
**Nothing records a writer.**

So matching power, cutoff, duration or mode is not evidence of ownership. It is
worse than no evidence: the person most likely to have armed exactly the figures
Alpha EMS would have sent is the one watching the shadow recommendation, so a
parameter-match test would be most confident precisely when it was most likely to
be wrong. A call context does not help either — it cannot separate this
integration from any other automation, and a restart discards it.

The consequence is not confined to stopping a dispatch. *Continuing* one needs the
same proof, so until ownership can be established **no command spanning more than a
single interval is expressible**: Alpha EMS would arm at one refresh and inhibit on
its own dispatch at the next.

Therefore, and asserted rather than intended:

* `owned` is a constant `False`, and no module derives it — `ast`-checked.
* Any active dispatch inhibits, with no reference to its parameters.
* **There is no stop path.** A stop whose authorization cannot be established is
  worse than none, because the next reader inherits an open safety question
  dressed as working code.

### What `off` promises

`off` means **this integration attempts no control**. It does not mean an inverter
reverts. In this release the distinction cannot arise — nothing here can start a
dispatch, so there is never one of ours to revert — and the select's own
description says so rather than calling it an emergency stop. A later release that
can execute has to choose which of the two it promises, and it cannot promise the
second until ownership is solved.

### Energy to power and duration

The decision layer's actionable primitive is `allowed_energy_ac_kwh`, and its
`average_power_kw` carries a warning against reading it as a setpoint. Both are
respected, and the mapping is still legitimate:

* the device cannot be told an energy — it takes a power and a duration, so *some*
  mapping is unavoidable;
* the window a command acts over is the **planning cadence**, not the duration:
  each refresh supersedes the last, so the duration never expires in normal
  operation;
* over a fixed window there is exactly **one** constant power delivering a given
  energy. One admissible value means no choice, and no choice means no decision.

What the warning does forbid is commanding full power and letting the device's own
cutoff stop it — that would deliver the right energy by accident. So the cutoff is
a backstop, and `energy_limit_bound` is carried from `decision.constraints` so a
read-back that stopped at the cutoff can be told from one that stopped because the
clamp bound.

**Every quantisation resolves downwards**, giving one provable promise:

> `device_power_kw(e, h) * h <= e` for every input, with equality exactly when the
> energy is a whole number of power steps.

Swept over five thousand energies in one watt-hour steps. The cost is bounded: at
most one 0.1 kW step over one interval. The cutoff is raised one percent instead,
because the device's register *truncates* percent to bits and would otherwise stop
a fraction below the floor the user set — swept over every integer floor.

The verification loop inside `device_power_kw` is a **measured backstop that does
not fire**: zero walk-backs across that sweep, because the only interval this
integration uses is a quarter hour, `0.25` exactly, and multiplying by a power of
two is lossless. It is kept so the promise does not quietly depend on that.

### Export safety

Since beta.15 this is a **clamp with a refusal behind it** rather than a refusal
alone. The two halves are in different modules on purpose:

| stage | where | what it owns |
|---|---|---|
| the bound | `safety.safe_discharge_power_kw` | measured capacity, less the margin |
| the reduction | `alphaess_device.limit_command` | quantisation and energy bookkeeping |
| the refusal | `safety.evaluate` | `would_export`, unchanged |

`safe_discharge_power_kw` is the **single** definition of the bound: the clamp
reduces to it and the gate checks against it, so the number a command was reduced
to and the number it is judged against cannot drift apart. The same reasoning that
makes `split_grid_energy` the sole grid-residual authority — two expressions of one
safety bound is one too many.

**The ordering is fixed and every step of it matters:**

```
measure capacity at the meter          0.99 kW
apply the margin to the CAPACITY       0.891 kW      (never to the command)
clamp the request to what remains      min(1.1, 0.891)
quantise DOWNWARDS to a helper step    0.8 kW        (0.9 would exceed the bound)
recompute the commanded energy         0.2 kWh
```

Applying the margin to the command instead would leave it sitting at the capacity
itself, with no margin at all — `1.1 × 0.9 = 0.99`, precisely the measured figure.
Rounding before the margin, or rounding up, would put a command back above the
bound the margin exists to create. All four wrong orders have mutation tests.

**The gate still never scales anything.** The clamp is upstream; the gate is handed
an already-safe command and passes it. That preserves the rule this layer has had
since Phase 4: safety may only ever **subtract**, and `final_power <= requested_power`
holds unconditionally.

**Refusing is preferred to rounding up.** When nothing representable survives —
no capacity, an already-exporting site, or a safe power below the two-step device
minimum — `limit_command` returns the command **unchanged** and the gate refuses
the original request whole, with the original reason and the original figures.
Reducing it to zero inside the clamp would have moved the refusal into the wrong
module and reported the wrong cause.

**Energy bookkeeping follows the power, not the request.**
`commanded_energy_ac_kwh` is recomputed from the reduced power over the *same*
duration; `allowed_energy_ac_kwh` is the decision layer's own clamped figure and
is untouched, so what the reduction gave up appears in
`undelivered_energy_ac_kwh`. The duration is deliberately **not** extended to
compensate: it is a dead-man margin, not a delivery window, and a stretched
command would outlive the planning interval that is supposed to supersede it. The
next refresh issues its own command, which is the architecture's answer.

**`eligible` changed meaning, narrowly.** It now means *a safe command remains*
rather than *the requested command was safe*. A safely reduced command is
`eligible`; only "nothing safe remains, or another rule refused" is `inhibited`.

**One context, read once.** The bound is taken from a context describing the
*requested* command and the single changed field is then `replace`d, rather than
reassembling the context around the reduced command. Every other field is a live
reading, and re-reading them would let the bound and the gate describe different
instants — the exact defect that once made a correct inhibit look arithmetically
wrong beside the figures printed next to it. This is sound because
`safe_discharge_power_kw` reads only the meter, the battery power and the margin,
never `device_power_kw`, and a test pins that independence.

**Meter noise needs no hysteresis, measured rather than assumed.** ±150 W around a
0.99 kW working point moves the command between four adjacent steps, every one
below the bound. The `eligible`/`inhibited` boundary sits at 222 W of absorption,
768 W below that working point, so crossing it takes a load switching off rather
than noise. And `CONTROL_COOLDOWN_SECONDS` already rate-limits any *restart* to one
planning interval while exempting every reduction — reducing cannot increase risk.
No stateful mechanism was added.

#### What this is not

It is **not** an export primitive. The Phase-8 `export` action deliberately wants
grid export; this clamp exists so grid export does not occur, so it can never be
the vehicle for one. There is no helper family for an export at all, `gap_reason`
still reports `no_primitive`, and `economic_value_forgone_eur` still reflects the
missing actuator honestly. `limit_command` names no grid-rate actuator and imports
nothing from the planner — both asserted from the source.

It is also **not** a planner change. The optimizer plans its economic ideal; the
safety layer bounds what would be sent. Two refreshes whose absorbing capacity
differs by more than a kilowatt produce identical desired plans, capability plans
and euro figures.

#### Why it has to be software at all

A forced discharge sets the **battery** rate, so whatever the house cannot absorb
leaves through the meter — and the dispatch path does not honour the inverter's
configured feed-in limit. That limit is read and reported; it is never written,
because it is a flash-backed grid-safety setting. `Max Feed to Grid` appears in
diagnostics so a reader can see the limit the dispatch path ignores.

So there is nothing downstream to catch an over-large discharge, which is why the
bound above is enforced here and why it is measured at the meter rather than
inferred. Two earlier versions of this rule are worth remembering: beta.8 compared
the command against the **house load** alone, which read 2 kW of capacity on a
sunny site that was already exporting a kilowatt; and every release up to beta.14
refused the whole command rather than reducing it, which was safe and cost the user
every partially-available discharge.

### Charge is a battery rate, not a grid rate

The control surface offers both, and they are not interchangeable:

| Actuator | The slider means | So |
|---|---|---|
| Force Discharging | battery discharge rate | grid export = value − house load |
| Force Charging | battery charge rate | grid import = value + house load |
| Force Export | grid feed-in rate | battery discharge = value + house load |
| Force Import | grid import rate | battery charge = value − house load |

A battery decision maps only to the first two, so the number commanded is the
number the decision layer computed, in the units it computed it in. Mapping onto
one of the grid-rate actuators would be wrong by the size of the house load. A
structural test asserts neither appears anywhere in the package.

### Hold means two opposite things

Phase 3's `ACTION_HOLD` means *do not move the battery*. The control surface's
Hold flag means *keep forcing it after the cutoff is reached*. Letting those two
words meet would be a genuine hazard, so the second is only ever spelled
`device_hold_flag`, and it is always left off — which gives the device one more
automatic route back to normal operation when the battery stops moving.

The same monitor is why there is a minimum commandable power. It reads a battery
inside a ±50 W band for ten seconds as finished and tears the dispatch down, and a
dispatch tracks the commanded power rather than matching it — so the minimum is
two helper steps, four times that band, and anything smaller is refused rather
than rounded up.

### Flash memory

The dispatch registers are not flash-backed; the schedules, their persistent
cutoffs, the feed-in limit, the PV capacity and the grid-safety settings are. Only
the dispatch helpers are ever written, and a structural test reads the real
sources to confirm the others are not so much as *named* — including the two that
differ from the ones Phase 4 does use by a single word
(`discharging_cutoff_soc` against `force_discharging_cutoff_soc`).

### Fail-safe, and the recovery paradox that does not arise

Recovery needs no write, for three independent reasons: the duration expires by
itself; the control surface resets its own dispatch on Home Assistant start; and
it resets again when the inverter connection drops. Alpha EMS deliberately keeps
no copy of that mechanism — a second copy of a safety mechanism is a second thing
to keep in step — and instead **refuses to consider a command when it is absent or
switched off**. At setup it observes and reports; it never writes.

### The energy-balance residual is not a control gate

An earlier design gated control on `gross_fault_suspected`. Live data disproved
it. Where the house-load figure is derived from the inverter's own grid register
while the balance check reads a separate meter, substituting one into the other
cancels every term:

    residual  ≡  meter_grid − inverter_grid   (+ a PV filter lag)

The battery power cancels identically. The state of charge never appears. So the
residual is a two-grid-meter comparison, and its magnitude is not evidence about
either reading a command depends on. Two live samples make it concrete, and
`tests/test_balance_is_not_a_control_gate.py` reproduces both from their real flow
values:

* **+1394 W** (2026-08-20, `grid->house+battery`, allowance 112.9 W, 12.35×,
  labelled a gross fault). Reconstructs exactly as `2139 − 745`: a load drawing
  through the meter that the inverter's register does not see.
* **−10149 W** (2026-08-19, allowance 913.3 W, during a 10.18 kW charge ramp).
  The same difference, from latency between two sources that both timestamp
  promptly — which the coherence gate structurally cannot catch.

Neither is a broken sensor; both would have blocked control. **No tolerance was
widened and no threshold tuned** — the allowance still produces exactly the figures
it always did, both samples are still labelled gross, and they still warn. What
changed is only that control no longer consults them.

What was added instead is evidence: the *sign* of each failure (which every
existing statistic discarded by taking an absolute value first), the mean signed
residual, failures and accumulated overshoot per AC-power band, and a windowed
failure count that can see the alternating fault the consecutive counter cannot.
A fixed difference between two instruments shrinks against the allowance as power
rises; a mis-selected or mis-signed source grows with it. That is the feature that
could eventually tell them apart. All of it is diagnostics-only.

### What could gate control instead

`soc_coherence.py` asks the one question that constrains the two readings a battery
command actually depends on: over a closed interval, did the stored energy move the
way the measured power said it would? A stuck, mis-scaled or sign-inverted sensor
fails it; a disagreement between two grid meters cannot, because neither is
involved.

It is **instrumentation only**, and the honest reason is that its resolution is a
property of the installation rather than something to assume — so it measures the
smallest movement it actually sees and reports that. Promoting it to a gate is a
question for a later phase with months of that evidence in hand. Two limits are
worth recording now: the battery power is sampled at the boundary rather than
integrated, because no integral exists; and below the sensor's own resolution the
comparison is *inconclusive*, which is not the same as passing.

### Entities

Two. `select.alpha_ems_control_mode` is the control a user sets, and it is an
entity rather than a configuration field because reaching for it should not mean
opening a dialog. `sensor.alpha_ems_control_state` says what the pipeline did:
`inhibited` (the gate refused), `eligible` (it did not, and only the barrier
stopped a command), `idle` (the gate passed and there was nothing to send), or
`off`.

`inhibited` and `eligible` being distinct is the whole value of shadow mode.
Everything else — the capability report, the read-back snapshot, the intent, the
quantised command, the ordered command list, the event trail — is in eight flat
attributes and in diagnostics. A gate with twenty-five ways to refuse must not
become twenty-five rows on a dashboard.

There is deliberately no "last control action" entity. Its state would be a
timestamp, its history *is* the thing it reports, and the recorder already stores
every state change of the control state with its attributes.

### Failure isolation

A third additive layer, isolated the way the two before it are: its own throttle
key, its own `try`/`except`, its own degraded return. A control fault costs the two
control entities and nothing else, and a Phase-3 fault does not take the control
layer down with it. Both directions are tested.


## Phase 5: the PV forecast

Alpha EMS was blind to the sun. It read the PV entity for the energy-balance check
and nothing else, which had a visible consequence rather than a theoretical one:
on a sunny afternoon the recommendation was to discharge the battery to cover a
load the panels were already covering, and the export gate agreed to it.

### Modules

| Module | Pure? | Role |
|---|---|---|
| `pv_forecast.py` | yes | the model, the thirty-to-fifteen-minute mapping, both fingerprints, provenance, the snapshot/outcome evidence pair and the scoring |
| `solcast_source.py` | no | capability discovery, site discovery, the two read-only calls, response parsing |

### Energy is the primitive, and the unit is read once

The source publishes **average power in kilowatts** per period. Conversion happens
once, at the boundary, and everything downstream is kilowatt-hours per
chronological quarter-hour — the same unit and the same index as
`LoadForecast.intervals`. That identity *is* the compatibility contract later
phases depend on: any consumer that handles one handles the other with no
alignment code.

Reading that figure as interval energy is the single most plausible mistake
available, and on a thirty-minute source it doubles every number. It has its own
mutation test, as does reading the offset-aware timestamp as UTC — which moves the
whole day, two hours on this installation, from index 48 to index 56.

### Piecewise-constant, and the period is measured

A period covering two quarters gives each quarter the same average power, so the
two sum to exactly the period's energy. A curve between periods would invent
intra-period shape the source never published, and would not conserve energy.

The period length is measured from consecutive timestamps. Every row this project
has seen was thirty minutes, which is exactly why assuming it would be untestable:
a resolution change would silently halve or double every stored series.

Two subtleties that cost real defects while being written:

* **A row covers its own period and never more than the gap to the next row.**
  Rows cannot overlap. Without the second half of that rule, a hole in the series
  made the measured gap sixty minutes and every row was then stretched across an
  hour — fabricating generation for precisely the intervals the source had
  declined to describe.
* **Two rows an hour apart cannot be told from a half-hourly series with one row
  missing.** There is no way to know from the response, so the measured period is
  *reported* rather than guessed at. Reporting it is the whole reason it is
  measured.

DST needs no special case, because mapping is by instant: the repeated autumn hour
yields two distinct chronological indices sharing one wall-clock slot, and the
spring gap simply has no rows.

### Missing is missing

`None` means no forecast for that interval, and it is never zero. Zero is a
forecast of no generation — true after dark and a fault at noon — and collapsing
the two makes the whole evidence layer meaningless.

### Site membership is declared, never inferred

A Solcast account can hold sites that have nothing to do with the AlphaESS system
a config entry manages. Consuming the aggregate unconditionally folds those into
the plan, and no amount of provenance recovers a number that was already wrong
when it was summed. So Phase 5 adds exactly one configuration key,
`selected_solcast_site_ids`, and asks exactly one question: which sites belong
here.

The user is **never** asked to classify a site as AC- or DC-coupled, hybrid-side
or grid-inverter-side. Solcast partitions a roof by *orientation* and AlphaESS
partitions it by *electrical coupling*, so equal site counts prove nothing — and
that correspondence is not reliably knowable to a user. It is recorded as
`electrical_correspondence: unknown`, and a structural test proves no
configuration key and no translated string asks about it.

Three states are kept distinct because they are three different facts:

| Stored | Meaning |
|---|---|
| nothing | resolve to every discovered site and **write that down once** |
| a set | use it exactly; a site the source no longer offers stays in it, reported as missing |
| an empty set | a named unavailability. Falling back to everything would overrule a decision |

Persisting the default is the load-bearing part. Resolving "all of them" afresh
every refresh would mean a site added to Solcast next year silently joining this
installation's plan, which is the failure the option exists to prevent.

Two fingerprints, and **neither contains the display name**: `selected_sites_identity`
over the identifier set, and `selected_sites_model` over
`(resource_id, capacity, capacity_dc, azimuth, tilt, loss_factor)` plus the
source's own exclusions. A rename is the same roof; a re-tilt is not. `loss_factor`
is in the model key because it scales every figure the source returns — an earlier
draft omitted it, so a site rescaled from 0.9 to 0.85 would have looked identical.

### Aggregate and subset

All sites selected uses the source's own aggregate in one request. A strict subset
queries each declared site and sums them per interval, with P10, P50 and P90 summed
independently — none derived from another. Neither path costs API allowance, which
is what makes the subset path usable at all on an account with ten calls a day.

A declared site missing an interval never contributes a zero. The sum of what
reported is kept, tagged `partial_sites` with the contributing count, and excluded
from scoring. It is a known *under*-estimate — the benign direction, because
understated production raises net demand while export protection comes from the
meter.

**Percentile sums are not calibrated percentiles.** Adding each site's
tenth-percentile outcome assumes every site has its bad day simultaneously, which
bounds the aggregate *more* conservatively than the true joint tenth percentile.
Safe to compute, but a reserve calculation that treated it as a calibrated band
would size against a scenario far rarer than one day in ten. Hence
`percentile_aggregation`, which is `comonotonic_sum` for our sums and
`source_aggregate` where the source did its own and we do not know its convention.

### The read-only boundary

Two actions, `query_forecast_data` and `diagnostic`. Both response-only, both
served from the source integration's cache, neither consuming allowance. The
service-caller guard was widened from one module to two — deliberately, and with
three companions that together say more than the single-caller rule did:

1. Every call site names its domain and action **statically**, resolved through
   the constants. This is the mirror image of the Phase-4 adapter, whose single
   call site passes variables from a planned command; between them neither module
   can reach an arbitrary domain, and they fail closed in opposite directions.
2. **No function takes a domain or an action as an argument**, which is what stops
   a helpful `_call(domain, service, data)` appearing later and becoming the
   escape hatch.
3. Every mutating Solcast action is named once in `const` and proven to appear
   nowhere else.

API keys are dropped at the boundary: only named fields are read out of the
response at all, so "no key material is exposed" is a property of the code rather
than a promise. A test asserts it against a response that carries one.

### The plan sees net demand

Production is netted against load in AC energy **before** anything is converted,
and floored — so at most one of net demand and surplus is non-zero and the
single-direction-per-interval invariant is preserved structurally. Netting after
conversion destroys energy invisibly, for the same reason `BatteryRequest` refuses
a signed power.

The seam is one property. `IntervalDemand.power_kw` derives from net demand, and
`ReserveGuardPolicy` already asks for the discharge that covers the demand it is
shown — so when the sun covers the house it asks for nothing, entirely by its
existing rule. **No policy gained an objective**, and with no forecast the value is
the raw baseline exactly as before.

### Surplus absorption is ambient, conditional, and cannot become a command

The inverter storing surplus is environment, not intent. Three properties keep it
that way:

* it applies **only** where the policy asked for nothing, so no interval carries
  both a requested direction and an ambient one;
* it goes through `battery.apply_request`, so the power limit, the headroom and
  the one-way efficiency apply once, where they are implemented;
* `ControlIntent` derives from the *policy's* action, and a structural test
  asserts the control layer cannot even name a trajectory.

**It is not unconditional physics, and the approved design was wrong about that.**
The vendor control surface says so in its own notes: with **Excess Export** on, PV
below the inverter's AC limit is directed to house load and feed-in and the battery
is charged with *zero*. Peak Shaving arms its own dispatch, and the dispatch
vocabulary contains modes that forbid charging. What does *not* gate it is the
charging/discharging settings helper, whose four options cover grid charging and
timed discharge only — which is why baseline self-consumption is real in the
default configuration.

So it is predicated on observable state, and the distinction that matters is
between a helper that is **absent** and one that is **unreadable**:

| Observed | Absorption |
|---|---|
| a feature is on, or a dispatch is running | not modelled |
| a feature exists and cannot be read | not modelled — it could be suppressing it invisibly |
| the features do not exist here | **modelled** — nothing can be suppressing them |

Reading absence as ignorance would leave every installation without the vendor
package permanently pessimistic about its own battery, which is wrong rather than
cautious. When absorption is not modelled the surplus becomes simulated export,
which projects a *lower* state of charge and never claims stored energy the
inverter is sending to the grid.

Neither feature boolean is in `REQUIRED_ENTITIES`, so neither appears in
`missing` or `unavailable` — which originally made an unreadable Excess Export
indistinguishable from one switched off, the unsafe direction. `DeviceCapability`
now carries both raw states the way it already carried the failsafe state.

This reads the inverter's state in **every** control mode, including `off`.
Reading is not controlling: `off` still means no writes and no attempted control,
and the off-mode report says so explicitly rather than leaving the old claim to
become untrue.

### The export gate is measured, not reconstructed

Beta.8 compared a proposed discharge against house load alone, which is
under-protective whenever production already covers that load. Three live
shadow-mode samples show it — at 15:33, 2071 W of house load against 3132 W of PV,
so the site was exporting a kilowatt and the absorbing capacity was the 22 W of
import recorded, while the gate read 2071 W and passed.

    capacity = max(0, grid_import - grid_export + battery_discharge)

A forced discharge first displaces import and only spills onto the grid once
import reaches zero, so that expression is the bound — derived, not tuned.
Subtracting PV from house load would also have caught all three, but the meter
needs no PV term at all: no answer to the mixed DC/AC boundary question, no
exposure to the vendor's low-pass filter on the PV signal, and no daylight rule
for a sensor that legitimately reads zero all night. It also bounds loads no
house-load sensor sees — about 1.4 kW on this installation.

Two conditions were **added** rather than replaced: an unreadable meter and a
stale one both refuse. So the gate is strictly tighter than before, 25 conditions
to 27, and it still refuses whole commands and still never scales one.

### Evidence, and the correction that is not computed

Snapshots and outcomes live in the **existing** forecast-history partitions under
PV-namespaced keys (`pvs`, `pvo`, and `pvfp` in the index row). A third
partitioned store would have duplicated seven hundred lines of partitioning,
atomic writes, write ordering, corruption suspension and the month sweep — and
Phase 3 rejected exactly that reasoning for plan storage. The counter-argument,
different failure blast radii, is weaker here: load and PV evidence for the same
day are analysed together, and the load snapshots already share a partition with
their own outcomes.

Issuance is change-triggered by content fingerprint, which folds in provenance
identity — so a forecast carrying the same numbers after the declared set changed
is still a different issuance. The source updates a handful of times a day at
best, so this bounds growth naturally rather than by a tuned cap.

Scoring **classifies and computes nothing**. Eight per-interval codes rather than
one residual, because a figure that folds "the forecast was wrong", "the sensor
was down", "it was night", "no forecast was ever obtained" and "one declared site
went quiet" into one number is not evidence of anything. A PV-blind interval is
never scored: comparing a forecast that was never obtained against a real reading
manufactures error out of an outage, which is the mistake the load-side scoring
already refuses for a partly observed day.

Metrics are derived from the two stored sides on demand — a stored statistic is a
second source of truth, and the first time it disagreed it is the stored one that
would be believed. The **signed** error is kept beside the absolute one, because
the sign is the whole diagnostic: a structural conversion difference or clipping
biases one way and forecast noise does not.

No correction exists, and it is unreachable rather than merely absent.
`score_pv_day` never receives a forecast and the snapshot it does receive is
frozen; `build_forecast` cannot name an outcome, a metric or an actual series.

### Boundaries recorded rather than solved

| Fact | Status |
|---|---|
| the measured figure sums DC strings and an AC meter | declared, `actual_pv_boundary` |
| the source does not state its own boundary | declared, `forecast_boundary: unspecified` |
| which site feeds which subsystem | `unknown`, never guessed and never asked |
| clipping | flagged where the AC limit is readable, suppressed where it is not, corrected never |
| the source's own dampening and actuals blending | recorded; either turning on means "raw" is no longer raw |

On a big day the forecast exceeds the actual **by design**, because an inverter
cannot pass more than its limit however bright it is. A later phase must not learn
a correction for physics.

### Daylight is advisory

`get_astral_event_date` rather than the `sun` entity, which exposes only the
*next* events and so cannot describe tomorrow. It never modifies a value and sits
on no safety path. What it buys is the best available detector for a whole class of
timezone and offset bugs — generation forecast in the dark — caught on an
installation rather than only in a test. When the window cannot be determined the
detector is suppressed rather than a window invented.

### The three disclaimer branches

The PV-blind note was pinned by a test on purpose, and the honest response to the
limitation changing is to change the words rather than delete them: a projection
published without its limitation costs more trust than it buys.

| Condition | What it says |
|---|---|
| no forecast | PV-blind, as before, verbatim |
| forecast and absorption modelled | PV-aware, with the covered-interval count |
| forecast and absorption suppressed | PV-aware, and a **lower bound** |

`Battery Recommendation` gains one attribute, `pv_aware`, taking it from eight to
nine. "Eight" was a convention rather than a rule, and this is the one fact needed
to read the recommendation that cannot live in the prose beside it, because prose
cannot be automated against.

## Phase 6: prices

Phase 6 knows what electricity costs. It decides nothing because of it, and the
interesting part of the design is which of those two statements is enforced by
structure rather than by a test.

### The neutrality is structural, and deliberately so

An earlier draft proposed carrying a price on the trajectory interval and proving
with a regression test that the recommendation was unchanged. That was rejected.
Phase 5 added `pv_kwh` to `IntervalDemand` **because the simulator consumed it**;
a price field would have no consumer at all, and a field with no consumer is an
invitation. Worse, it converts a property the structure guarantees for free into
one that depends on somebody continuing to run a comparison.

So the price layer is simply not reachable from the decision layer:

- neither `price_forecast` nor `frank_source` is imported by `plan`, `policy`,
  `simulation`, `battery`, `control` or `safety` — asserted from the syntax tree,
  in both directions;
- no identifier in those four decision modules contains `price`, `tariff`,
  `cost`, `arbitrage`, `cheap`, `expensive`, `eur` or `spread`. That guard existed
  before prices did and **passes unchanged**, which is a far stronger statement
  than a behavioural comparison: an economic term added with a zero coefficient
  would behave identically today and be load-bearing tomorrow;
- obtaining prices calls **no service at all**, so the two-module service-caller
  exact set is untouched and there is no call site through which Alpha EMS could
  make the source fetch.

The behavioural regression is still written, as belt-and-braces rather than as the
guarantee.

### Three prices, and only one of them is a measurement of the same kind

| Concept | Status |
|---|---|
| wholesale / market | published, per interval |
| cost to import 1 kWh | published, per interval (`total_price_eur_kwh`) |
| revenue from exporting 1 kWh | **not published — reconstructed** |

The upstream endpoint exposes no feed-in field at all; every such field name is
rejected with a validation error. So the export figure is `market_price +
adjustment`, optionally times 1.21, where the adjustment and the VAT flag are
**options on the source's config entry** — user configuration, not market data.
Each interval carries an `export_basis` naming which of the three rules produced
it, mirrored verbatim from the source's own vocabulary, so a
configuration-derived estimate can never be read as a published price.

Naming a field `export_price` beside `market_price` and `import_price` without
that label would put an estimate on the same footing as two measured facts.

**The asymmetry is load-bearing.** `sourcing_markup_price + energy_tax_price` is a
fixed 0.129 EUR/kWh floor on the import side — exact on every captured block — and
absent from the export side. Consequence: on a negative wholesale interval,
importing still costs money while exporting earns a negative amount. Phase 8
cannot answer "what does buying cost" and "what does exporting earn" from one
field, which is why all four floats plus the two components survive Phase 6.

### Reusing the source's semantics, not approximating them

The formula is re-implemented rather than imported: a code-level import of another
custom integration's *internal* module fails at import time when that integration
is absent, is not the Home-Assistant-facing contract this phase is built on, and
Alpha EMS declares no dependency on that domain.

Re-implementation means matching field for field, including two accessors with
**different** tolerances:

| Option | Rule |
|---|---|
| `feed_in_adjustment` | `int`/`float` only. Booleans and strings rejected, falling back to `0.0` |
| `apply_feed_in_vat` | plain `bool()`. Python truthiness |

Both are surprising, in opposite directions. `feed_in_adjustment = "0.05"` makes
the source use `0.0`, so parsing `0.05` here would put Alpha EMS at odds with the
sensor on the user's dashboard. `apply_feed_in_vat = "false"` is *truthy*, so the
source applies VAT — and a stricter parser here would disagree with the running
integration. The point is not to be correct in the abstract; it is to agree with
the figure the user can see.

### Capability, and the probe that is gone

`_entry_loaded` is deleted, along with the `ConfigEntryState` import that existed
only to serve it. That probe asked whether a consumed integration's config entry
was `LOADED`, and it produced a live false negative on every restart, twice: an
integration's usability has nothing to do with which phase of setup its entry
happens to be in when you look. A test asserts the symbol appears nowhere in the
package, so reintroducing the pattern means reintroducing the import.

Capability is now four demonstrable facts: an entry is selected, that entry
exists, the entities resolve **through the registry by unique id**, and their state
is readable.

Resolving by unique id rather than by a guessed `sensor.` name matters three ways.
The entry id is *inside* the unique id, so two entries can never be combined and
isolating the selected one is not a filter that could be forgotten. It survives a
rename. And it needs no new configuration.

`runtime_data` would be a more direct route to the source's coordinator and is
refused: private, deleted on unload, and not the interface another integration is
entitled to plan against.

### The publication gap is normal operation

Between market midnight and the next day's publication — observed around 13:00 to
14:00 market time, and never requested before noon — a healthy installation is in
this state:

```
today.available    = true      (complete current-day series)
tomorrow.available = false     (no next-day series yet)
availability signal = off
```

It must not make the source unavailable, must not read as degraded, and must not
be filled in. Today alone is a complete, correct result.

**The disambiguator is the separate binary entity, not the price entity's
attributes**, and the reason is a Home Assistant behaviour rather than a
preference: the state write is guarded by `if available:` around *both*
`state_attributes` and `extra_state_attributes`. The next-day price sensor
overrides `available` to be false precisely when the day is unpublished, so its
own `available` attribute is **absent in exactly the case one would consult it**.
Reading it would give `None` forever. The binary entity has no such override.

| Signal | Next-day entity | Meaning | Reason |
|---|---|---|---|
| `off` | unavailable | **normal** | `frank_tomorrow_not_published` |
| `on` | unavailable | abnormal — claimed, not carried | `frank_prices_unavailable` |
| `on` | available, `[]` | abnormal — claimed and empty | `frank_prices_empty` |
| any | today unavailable | abnormal — today is not optional | `frank_prices_unavailable` |

`frank_prices_empty` is deliberately **not** overloaded for the unpublished case.
One means "not got it yet"; the other means "claims to have it and it is empty".
Collapsing them hides a real fault behind a daily routine.

**State beats the clock, in both directions.** Never "it is past 13:00, so
tomorrow ought to exist" — publication can be late. Never "it is before 13:00, so
tomorrow cannot exist" — if the source reports it, consume it. Market timezone
belongs in provenance for context and is never an input to an availability
decision; Alpha EMS does not reimplement anyone else's publication scheduler.

The midnight rollover is the source's. There is no old-tomorrow-to-new-today copy
on this side, no retained stale day, and no synthesised D+2.

### Mapping, and why by instant is mandatory

The source publishes a **market** day — midnight to midnight in `Europe/Amsterdam`
or `Europe/Brussels`, explicitly refusing Home Assistant's timezone — while Alpha
EMS plans a Home Assistant civil day. For anyone outside the market zone those are
different spans, so positional mapping is not merely fragile: it is wrong, and
silently. Coverage below 1.0 is then a normal outcome to be *reported*, not a
fault to be repaired by extrapolation.

Two reported values are not trusted for mapping, and neither is a defect in the
source — both are summaries being used for the wrong job if leaned on:

- **`resolution_minutes`** is derived from the *first block alone* and snapped to
  15 or 60, so a thirty-minute source is reported as 15. It is provenance. Alpha
  EMS measures every block from its own instants and flags a disagreement.
- **"one civil date per array"** holds in the source's own harness only because
  that harness runs in the market timezone. Alpha EMS relies on it nowhere, and
  the last block of every day already ends on the *next* civil date.

A period longer than one planning interval is split **piecewise-constant**: a
price is a rate, so every quarter of an hourly block carries the same rate.
Interpolation would invent prices nobody published. A period that is not a whole
multiple of fifteen minutes is refused and counted rather than rounded.

### Unknown is never zero

An interval with no price is absent from the series. An interval priced `0.0` is a
known zero. Beyond the horizon there are no intervals at all — not placeholders,
not zeroes. On disk the arrays are the length of the day so a hole is a `None` at
a known position rather than a shorter array whose gap could be anywhere.

`economic_price_horizon_end` is the end of the last interval in the **contiguous**
run of known prices, defined now so a later phase inherits one definition rather
than inventing its own. Contiguity is deliberate: knowing prices on both sides of
a hole is not knowing them continuously, so the run stops at the first gap and
`intervals_beyond_horizon` keeps the isolated remainder visible. It causes
nothing.

### Evidence, with no outcome half

Price issuances are persisted in the existing partitioned forecast store,
change-triggered by content fingerprint, minor `1.2` → `1.3`.

There is deliberately **no outcome counterpart**. A price has no "what actually
happened" to be scored against; it *was* the price. What cannot be recovered
afterwards is **which future prices were visible when a plan was made** — they get
revised and republished, so a later phase reading today's series has no way to
tell what nine o'clock knew. That hindsight bias can only be avoided in advance.

Four floats an interval, and `market_price_tax` is one of them. An earlier design
stored three and derived the tax from `0.21 × market_price`. That was revoked in
review, and the reasoning is worth keeping: the identity is asserted in the
source's prose and in its own test fixture, never against real API data; it is VAT
legislation rather than arithmetic; and storage decisions are irrecoverable, so an
identity that quietly stopped holding would corrupt the very evidence the store
exists to preserve. It is a *checked observation* now, flagged as
`vat_ratio_unexpected` when it deviates.

"Minimum" therefore means the minimum **source fields actually consumed**, not the
minimum after applying an unenforced arithmetic claim. The two fixed components sit
at day level with a variation flag, which is a genuine observation about contract
terms.

Not stored: the raw arrays (~25 kB per state change, reconstructible), and none of
the derived sensors.

### What is deliberately not consumed

The source also publishes cheapest/most-expensive figures, cheap and expensive
*zones*, and optional optimal-period entities. None is read.

The zones are computed from margins configured on the *source's* entry, and the
optimal periods are a precomputed answer to a question that needs load, generation,
state of charge, efficiency, limits and reserve to answer honestly. Consuming
either would make Alpha EMS's behaviour depend on another integration's settings —
a stronger argument than "we want our own optimiser". They are reported in
diagnostics as context, labelled as refused.

### The three layers of the contract, and what each proves

Alpha EMS's CI checks out **only** this repository, so a test that read the
source's own module would fail or be skipped — and a skipped guard is not a guard.
Instead:

1. **A captured live artefact**, taken from a running installation before any code
   was written, headed with the source version, commit and capture date. It keeps
   the fields Alpha EMS ignores and asserts they stay ignored.
2. **Synthetic tests** of this implementation against the observed contract,
   covering everything the capture could not reach and labelled as synthetic
   throughout.
3. **The runtime cross-check** — the current interval against the source's own
   import and return figures — which is the *only* layer that can fail when the
   **source** changes.

Stated plainly: layers 1 and 2 prove Alpha EMS reads *the shape that was
observed*; only layer 3 proves it reads the source. Blurring that distinction is
precisely how the beta.10 defect shipped, and the plan does not pretend otherwise.

One hazard the live data creates rather than the code: on the captured
installation `feed_in_adjustment` and `sourcing_markup_price` are **both
0.01815**. Reaching for the markup where the adjustment was meant — two small
per-kWh addends sitting side by side — reconstructs the export price *correctly*
and passes every check including the cross-check. Every synthetic fixture
therefore uses an adjustment distinct from both components, and a test asserts the
three stay distinct.

### Known and unresolved

**Freshness is observed, not reported.** The source's own `last_update` is not
exposed on any entity, so what is recorded is when the state machine last wrote —
a different fact, labelled as one. Asking for it to be published is a reasonable
future request upstream.

**A two-second race.** The source refreshes at second 3 of each quarter; Alpha EMS
reads at second 5. A slow fetch means reading the previous quarter's series.
Harmless here, and harmless in principle because mapping is by instant — a stale
read is an older series, not a misaligned one — but it is in provenance so Phase 7
does not assume the current quarter is present.


## Phase 7: the dynamic reserve

One question, and it is physical rather than economic:

> `required_reserve_kwh` is the minimum DC energy present at the start of an
> interval such that, following the forecast sequence, the battery covers every
> unit of net demand it is physically capable of serving — the only grid import
> being demand above the discharge power limit.

Computed every refresh, published as one sensor and one diagnostics section. **It
does not raise the configured floor, and Phase 8 plans subject to it.**
`build_plan` still calls `static_reserve`, so `effective_min_soc_percent` still
equals the user's configured minimum and `ReserveGuardPolicy` still discharges to
the same place; what changed with Phase 8 is that `horizon.planning_reserve_kwh`
enters the optimiser's recursion as `violations`, ranked lexicographically above
cost. The requirement therefore shapes the plan without ever moving the floor
Stage B's clamp defends. The published
recommendation, planned power, usable energy and control state are what beta.12
produced for the same inputs, and `test_reserve_published` asserts it.

### Why the floor is not the answer

The obvious formulation — "the minimum energy such that the pack stays above the
hard floor" — has the answer *the floor*, always, for every interval.
`apply_request` clamps there and unserved demand spills to the grid, so no
starting energy can drive the pack below it. The floor is enforced, not risked.

So the requirement is defined against what is actually at stake, which is the
grid. That is the definition above, and it is the reason this phase is about
running short rather than about crossing a line.

### The recursion, and the proof

With `s(k) = x(k) − y(k)` the signed DC movement of interval `k`, "never runs
short" means `E(j) = E(i) − Σ s(k) ≥ F` for every later `j`, which holds exactly
when `E(i) ≥ F + max(0, max_j Σ)`. That maximum, floored at zero, is a two-line
backward pass:

```
R[n] = F
R[i] = max(F, R[i+1] + x(i) − y(i))
```

`max(F, …)` is a **documented backstop, not the safety mechanism** — the term it
guards is already non-negative — exactly as `_clamp_energy` is a measured backstop
rather than what keeps a trajectory in its band.

Both `x` and `y` are read as the energy difference `apply_request` produced. So
`reserve.py` performs **no efficiency arithmetic at all**: it divides by no
efficiency, multiplies by none, converts no percentage, and defines no interval
duration. The AC/DC direction is not merely tested but unrepresentable, which
removes four of the mutation shapes this phase was warned about from the space of
possible bugs. The discharge power limit comes from the same call, so it is not a
second copy of a limit either.

The definition is proved against an **independent oracle** rather than restated:
for six horizon shapes, starting at the requirement is handed to
`simulation.simulate` — which imports nothing from this module — and the pack
touches its floor without crossing it while the only grid import is what the
inverter could never have delivered in time. One step below, import strictly
increases. Necessity and sufficiency, both asserted.

### Superseded: same-interval netting only

An earlier revision of this phase specified that production may reduce
*simultaneous* demand but forecast surplus may never be credited as future battery
energy. **That decision is withdrawn**, and it is recorded rather than quietly
replaced, because the replacement is the one assumption the phase makes.

Withdrawn because with no cross-interval credit `s(k) ≥ 0`, so the recursion
reduces to `F +` all remaining net demand to the end of the forecast. Three things
disqualify that as a physical requirement: it grows when the forecast horizon
lengthens, so it is a property of the forecast rather than of the battery; on the
reference installation it lands 21.3 kWh against a 22 kWh pack on a sunny August
day with 30 kWh of production forecast; and the brief's own worked example — 8 kWh
of load made "materially lower" by 5 kWh of expected production — describes
production arriving *before* the load it offsets, which same-interval netting
cannot express.

The replacement, stated once:

> **Forecast surplus may offset accumulated deficit in the same window, up to that
> deficit and no further.** Capped per interval by the inverter's charge power
> through the clamp, converted at the **charge** boundary (`S × η`, the smaller of
> the two conversions and therefore the safe one — the discharge boundary would
> credit `S / η`, eleven per cent more), floored so it never accumulates across a
> zero, and flagged where capacity would have prevented it.

It is arithmetically equivalent to assuming forecast surplus becomes usable future
battery energy, and it is a *forecast* rather than an observation: it does not
prove the real inverter will store that surplus. What makes it auditable rather
than merely declared is that the superseded definition is still computed every
refresh, as `required_same_interval_only_kwh`, with the difference published as
`replenishment_dependency_kwh`. The cost of the relaxation is measured, per
interval, rather than argued once here.

Time is part of the arithmetic rather than a thing to check: surplus arriving
*after* the demand it would pay for credits nothing, because walking backwards it
meets a deficit of zero and the floor stops the credit propagating past it.

### The requirement is not the peak

`R` is **not monotone**, and that is correct: it is low while replenishment is
imminent and high once it has passed. An earlier draft published the running
maximum instead — the largest requirement anywhere in the horizon — which is a
different quantity and wrong as a reserve, because it demands that energy needed
later already be present now and so ignores every charging opportunity in between.

Two cases show it. At midday with production arriving before the evening, the
requirement is the floor and the peak is the coming night: publishing the peak
would reserve energy the sun is about to supply. At a cheap overnight hour the
requirement is 5.98 kWh and the peak 8.62, so a later phase acting on the peak
would buy 2.6 kWh it never needed. It survives as `peak_required_reserve_kwh`, a
diagnostic — it *is* what the pack will be asked to hold, which Phase 8 needs —
and `test_reserve_mutations` pins the substitution as a caught mutation.

### Blind by construction

`build_reserve` takes limits, a floor energy and a sequence of demands. That is
the whole of its input, and the signature is asserted exactly, so a price, a
control mode, a dispatch state or an absorption flag cannot reach the requirement
because there is nowhere to put it.

This is not hypothetical. On the reference installation `pv_absorption.modelled`
flipped from true to false inside fifteen minutes because a dispatch began, while
both forecasts stood still — and the projected end-of-horizon state of charge in
diagnostics fell from 55.1 % to 20.0 % on that flag alone. A requirement that
consulted it would have jumped from roughly 15 kWh to 21.3 for no physical reason,
and an earlier belief would not be reproducible from stored evidence.

So the pair is **recorded and read by nothing**. Recording it is what makes the
blindness checkable: two snapshots differing only in the flag carry the same
requirement and the same fingerprint, and that comparison is impossible if the
flag was never written down. Three layers hold the rule — the pinned signature,
the absence of any such identifier in the calculation, and `reserve` on the
price-neutrality module list, a guard that existed before this module did.

### Two ways the figure can understate, both named

`lower_bound_reason` is `None`, `truncated`, `headroom_limited`, or both.

**Truncated** means the deficit was still climbing at the last interval anyone
forecast, so demand continues past the horizon. A backward recursion from a
cut-off horizon always understates, and publishing that without saying so would be
the mistake the PV-blind disclaimer exists to prevent.

**Headroom-limited** means some requirement *in* the horizon exceeds the whole
pack, so later credit pulled the published figure back down and erased an
infeasibility no starting energy could have fixed. The detector is `peak >
ceiling`, and getting there took a wrong turn worth recording: an earlier version
tested whether the *cumulative excursion* exceeded usable capacity, which fires on
a correct answer — thirty kilowatt-hours of surplus followed by fifteen of demand
needs only the floor and delivers no grid import from it. The recursion is exact
under a ceiling as long as every intermediate requirement fits, because clipping a
full pack only discards credit that was not needed.

Neither is ever corrected, and neither selects a different reserve model. There is
exactly one authoritative figure.

### Missing data

An unforecast **load** interval stops the recursion: every earlier requirement is
`None` and `required_now` is `None` with `reserve_horizon_incomplete`. Reading the
hole as zero produces a smaller, entirely plausible-looking figure, which is worse
than no figure.

A missing **production** interval is PV-blind: no netting *and* no credit, which
raises the requirement. Conservative, and declared — `pv_blind_intervals` counts
them, so a requirement built on a covered horizon is distinguishable from one built
on a partly uncovered one. `IntervalDemand.surplus_kwh` already returns zero when
either term is absent, so this is reused rather than re-decided.

No state of charge means no shortfall and still a requirement: it does not depend
on what the pack currently holds, which is what keeps it reproducible.

### Evidence, and why the fingerprint is over the inputs

A fourth change-fingerprinted snapshot family, scalars only. The per-interval curve
is not stored: 192 floats a refresh, recomputable from the two forecast snapshots
plus the configuration fingerprint and `RESERVE_MODEL_VERSION`.

The **configuration fingerprint is the whole reason the family exists.** Both
forecasts are already persisted, so the arithmetic is reproducible — but capacity,
the floor, the power limits and the efficiency live in the config entry, which
keeps no history. Raising a minimum state of charge would otherwise make every
earlier belief unverifiable.

The digest is over the **inputs, not the answer**, and that distinction is
load-bearing. The requirement is a function of the interval it is asked from — the
horizon starts at the next boundary — so it genuinely differs every quarter-hour
even when nothing has changed. An earlier version digested the figure, stored
ninety-six documents a day, and broke the rule that a refresh reproducing what it
produced fifteen minutes ago costs no I/O at all. `test_forecast_issuance` caught
it; `fingerprint_forecast` had already solved the same problem the same way.

No outcome half, like the price evidence. The natural outcome is the measured state
of charge, which the learning store already keeps per interval — scoring one
against the other is Phase 9, and a verdict written here would be one this phase
has no basis for.

### What Phase 8 receives

`required_reserve_kwh` per interval, plus `lower_bound_reason`,
`replenishment_dependency_kwh`, `peak_required_reserve_kwh`, the three
fingerprints and the model version. One clean input with no economic content, and
the two floors still separate and numerically identical — so "a price spike
justifies dipping into the reserve, but never below the floor the user set" is
still sayable.

### Known open items — Phase 7

**The requirement carries no margin for forecast error.**
`ForecastUncertainty.interval_margin_kwh` exists and stays deliberately unread;
widening a figure by measured error is reserve *sizing under uncertainty*, which is
Phase 9. On the reference installation the measured load bias is currently
negative — the model under-predicts — so the requirement may be biased low. The
direction is reported in provenance and stated in the sensor's own basis string.
Naming it is this phase's obligation; correcting for it is not.

**A persistently non-absorbing installation makes the figure optimistic
indefinitely.** With Excess Export or Peak Shaving left enabled, forecast surplus
structurally never reaches the battery, so the replenishment assumption never
holds. `required_same_interval_only_kwh` is the applicable figure there. Phase 7
does not substitute it automatically, because selecting a reserve model on a live
control flag is exactly what would make the requirement irreproducible — the same
reason the absorption pair is recorded rather than consulted.

**Winter behaviour is designed and unobserved.** With nothing to credit the
requirement is the horizon's whole net demand, `truncated`, and a lower bound. That
is honest and cannot be confirmed against a real December before December.

**The forecast and the measured production sit on different, undeclared
electrical boundaries** (Phase 5). The requirement inherits that ambiguity:
netting AC load against a possibly-DC production figure is a few per cent in an
unknown direction. Recorded, not corrected.


## Phase 8 Stage A: economic optimisation

Phase 7 identifies *need*. Phase 8 decides the *action* — and Stage A publishes
that decision without executing any part of it. `CONTROL_EXECUTION_AVAILABLE` is
still false, `PERMITTED_SERVICES` is still exactly three, and neither Phase-8
module imports the control layer, names an inverter helper or calls a service.
`tests/test_phase_eight_boundaries.py` enforces all of that statically.

### The objective, and why it has no fallback

Backward induction over `(interval, energy bucket, run state)`. The value of a
state is the pair

```
(reserve violation, economic cost)
```

compared **lexicographically**. Both terms are additive over intervals and the
order is monotone, so Bellman optimality holds and the search is a plain dynamic
program rather than a constrained one.

The consequence that matters: there is no mode switch and no fallback. When some
shortfall is unavoidable everywhere, the first term ties and the order degenerates
to pure cost — which minimises cost *while holding the shortfall at its
unavoidable minimum*. An earlier draft instead dropped the reserve term once it
became unsatisfiable, which meant a deficit **unlocked** the export: the emptier
the battery, the freer the optimizer. That is precisely backwards, and the
lexicographic order is what makes it unwritable rather than merely discouraged.

`reserve_protection_cost_eur` is published beside the plan: the difference between
the lexicographic optimum and the same solve with the reserve relaxed to the
configured floor. A lexicographic order needs that number visible rather than
argued, because it is the only thing that would expose a reserve being defended at
an absurd price.

### The state space, and the three quantisation directions

`bucket_kwh` is a constant 0.25, so solve cost scales with pack capacity rather
than precision varying by installation. `N = ceil(ceiling / bucket)` and the top
state is the ceiling exactly.

| quantity | direction | why |
|---|---|---|
| reserve requirement | **up** | protecting one bucket too much is the safe error; ignoring one bucket of shortfall is not |
| measured state of charge | **down** | never assume the pack holds energy it might not |
| configured floor | **not at all** | it is the user's setting, enforced by the clamp; quantising it would move it |

The first two together do more than either alone. Both sides of
`energy − requirement` land on the grid, so a violation is an exact bucket
multiple and a sub-bucket shortfall is **unrepresentable** rather than merely
ignored. That is a property of the state space, not of a rounding rule, and it is
what bounds the worst over-payment: the marginal value of one bucket plus at most
one `minimum_trade_gain_eur`, about €0.21 at a peak price of 0.45.

`quantisation_margin_kwh` publishes the bound rather than leaving it to be
inferred.

### The physics table

Every reachable transition is precomputed once per refresh by asking
`battery.apply_request`, because `apply_request` depends only on state and request
and never on the interval. Roughly seventeen thousand clamp calls, about fourteen
milliseconds, reused by all four solves.

The consequence is the point: the optimizer performs **no efficiency arithmetic at
all** and compares against **no hardware limit**. There is no `math.sqrt`, no
reference to `round_trip_efficiency_percent`, and no `min`/`max` against a power
or headroom figure — a second copy of a safety limit is a second thing to keep in
step, and the first time the two disagreed it would be the copy that got believed.

The two conversion ratios are **measured** from a calibration probe rather than
read off `BatteryLimits`, which is why they agree with the simulator to fourteen
decimal places instead of to within a modelling assumption.

### `charge` means buying — the ratified action semantics

**`ECONOMIC_ACTION_CHARGE` and `allow_grid_charging` refer specifically to
discretionary economic *grid* charging.** They are not about energy moving into
the pack. The distinction is user-facing and it is the right one:

> physical battery charging from ambient production
> **≠**
> Alpha EMS economically choosing to buy energy from the grid

So **ambient production absorption is not an economic charge action.** When
surplus naturally enters the battery while Alpha EMS takes no economic battery
action, `Economic Action` reads **`hold`**. That absorption:

- creates no economic action run;
- pays no `minimum_trade_gain_eur` switching cost;
- does not require `allow_grid_charging`;
- remains part of the physical trajectory;
- can still create future economic value through the energy it stored.

This is a ratified refinement of the approved Phase-8 plan, which stated the
charge permission in terms of direction. It was approved because the
direction-only reading made the release non-functional in its **default**
configuration: with `allow_grid_charging` off, the model believed a battery never
absorbs its own solar.

### Permission is measured against the idle baseline, in both directions

The mechanism that implements the above, and the invariant this phase got wrong
twice in mirror image — both caught by its own tests.

The idle case for an interval is computed first. Only what the battery causes
*beyond* it counts as a choice the optimizer made:

- **Export.** Production exceeding house load spills to the grid whatever the
  battery does. Measured on direction alone, unavoidable spill made every sunny
  state illegal, which silently collapsed the desired plan onto the capability
  plan and reported a value forgone of zero.
- **Import.** Storing production the house cannot use draws nothing from the grid.
  It is **ambient physical behaviour, never intent** — the same thing
  `simulation.simulate` models as `absorb_surplus` — so it is always permitted,
  labelled `hold`, and charged no switching fee.

A charge that *does* draw grid import is a purchase and needs
`allow_grid_charging`. A discharge that *does* export beyond the baseline is a
sale and needs `allow_battery_export`. Both default to off.

Because the run state is derived from this economic classification rather than
from the move's physical mode, ambient absorption earns no run and no switching
fee. Reading the mode instead would have reported the sun arriving as a trade the
optimizer decided to make — and, worse, a high enough gain threshold would then
have had the battery decline free energy to save money nobody pays.

### The terminal condition: there isn't one

`terminal_floor_kwh` is the **user's configured minimum**, expressed on the
solver's bucket grid, and nothing else. The pointwise Phase-7 reserve is the only
physical floor the economic optimizer is given. Stored energy is assigned **no
price**, so the objective still makes no claim whatever about prices after the
horizon.

Until beta.18 the constraint was `E(n) >= E_hold(n)`, the Phase-3 hold
trajectory's endpoint — "a plan may not leave the battery worse off than doing
nothing would have". The argument for it was that without *some* terminal
requirement the optimizer sells everything above the floor in the final priced
interval whenever the export price is positive, which is an artefact of where the
data stops rather than economics.

**The argument was right about the risk and wrong about the remedy.** Three things
were wrong with the rule, and the third is the one that made it indefensible.

*It was not the rule it appeared to be.* "End no lower than doing nothing would
have" sounds like a prohibition on dumping. It is only that when the idle walk
*rises*, which needs surplus production ahead of it. On any horizon whose tail has
no surplus — every evening, in other words — the idle walk is flat, so the
requirement read **"end no lower than you are now"** and forbade net discharge
outright. When the dearest quarters of the day were the last ones visible, selling
into them would end lower, so the plan did not sell. Measured on a 19-quarter
horizon ending in four quarters at 1.20 EUR/kWh from 19.5 kWh: **+0.87 EUR having
sold 1.17 kWh**, against **−5.52 EUR having sold 8.29 kWh** with no such floor.

*It ratcheted.* The floor was recomputed from the current state of charge at every
refresh. A charge raised it, the next refresh inherited the raised value, and the
pack was locked out of late value for the remainder of the day. Rolled forward
across an evening the enforced floor climbed **19.5 → 20.5 → 21.5 → 22.0 kWh** and
stopped there, having sold **nothing** into the peak and *bought* 0.450 kWh inside
it. With the floor fixed, the same walk sells **6.665 kWh**.

*It was a second, hidden reserve.* "Doing nothing" is not a physical requirement
and not an economic one. The genuine requirement already existed, and duplicating
it in a second place with different semantics is how the two came to disagree.

#### Why the reserve is sufficient, and why this document used to say it was not

The old text argued that the reserve *cannot* double as a terminal condition,
because its backward recursion is seeded with zero deficit at its final interval
and therefore decays to the configured floor plus one interval's demand wherever
the forecast stops — 4.72 kWh against a 4.40 kWh floor. A requirement that asks for
almost nothing at midnight cannot protect the night after midnight.

**That is true of a projection that ends where the prices end, and production never
builds one.** The reserve's own inputs are physical forecasts, and physical
forecasts legitimately outlive prices: production is forecast for today *and*
tomorrow, and the learned load baseline is a diurnal profile defined for any
interval, whereas prices extend only as far as the source has published. On the
live installation that is **143 reserve intervals against a 47-interval price
horizon**. The decay to floor-plus-one-interval happens at the end of the
*forecast*, roughly a day past the last priced quarter — so at the price boundary,
which is the only place a terminal condition could act, the requirement is at its
most substantial: **15.7 kWh in summer and 19.4 kWh in winter**, against a 4.25 kWh
configured floor.

So the reserve does not need help at the boundary. It is also strictly stronger
than any terminal floor in the place that matters, because it is enforced at
**every** interval rather than only the last: a plan cannot dip below the
requirement mid-horizon and climb back to satisfy an endpoint test.

This correction matters beyond the conclusion, because the mistake is easy to
repeat. Every early campaign on this question passed the solver a **constant**
reserve. A flat floor has nothing holding up the tail of the horizon, so removing
the terminal bound appeared to empty the pack — dumping that the real profile
prevents — and that invented dumping is what justified keeping the floor for two
releases. The sweep and a dedicated mutation test now both use the real recursion
over demands extending past the prices, and
`test_the_reserve_used_here_really_does_outlive_the_prices` asserts the asymmetry
is present rather than assuming it.

#### The evidence for removing it

Rolled forward with the optimizer and the scorer on **separate information sets** —
the optimizer sees only prices published by that step plus forecasts that
legitimately reach further; the scorer sees the truth, and only afterwards —
across 200 seeded adversarial worlds randomising price level, production, load,
forecast error and publication time:

| rule | total regret vs oracle | worst world | reserve shortfall |
|---|---|---|---|
| hold-trajectory endpoint | **+39.694 EUR** | +14.813 | 3742.75 kWh |
| the reserve alone | **−19.629 EUR** | +6.490 | **3742.75 kWh** |

The shortfall column is the safety result: **identical to the kilowatt-hour.**
Candidate B introduces no new reserve violation, avoidable or otherwise. Every
remaining shortfall belongs to a world that begins *below* an already-saturated
requirement, where no terminal rule can help and every candidate behaves alike.

The two rules choose identically on **175 of 200** worlds. On the three where the
old rule finishes ahead it does so by at most **0.4542 EUR**.

Churn is **comparable, not improved**, and an earlier reading of this that claimed
otherwise was measured on too few shapes. Counting changes of executed direction
across the deterministic set: 0, 1, 0, 4, 0, 0, 0 for the old rule against
1, 1, 0, 5, 0, 0, 0 without the floor. Removing the floor can add one change,
because a sale it used to forbid is itself a change of direction. It does not
oscillate: no scenario shows the floor's removal producing repeated reversals.

The deterministic campaign shows the same shape and locates the disagreement
precisely, which matters more than the totals:

| scenario | old floor | reserve alone |
|---|---|---|
| summer late peak, **tomorrow unpublished** | **+3.7701** — sold 0.000, bought 6.835 | **−4.0894** — sold 4.318 |
| summer late peak, **tomorrow published** | **−3.3684** — sold 3.843 | −2.7423 — sold 3.369 |
| cheap tail, nothing worth selling into | +0.7018 | +0.5974 |
| negative prices in the tail | +0.2966 | +0.2966 — identical |
| winter, no production | +6.6421 | +6.6421 — identical |

So the old floor is genuinely better in one case, by **0.63 EUR**: a peak with
tomorrow's prices already visible. That is not a coincidence — when the optimizer
can see past the peak, holding something back really is sound, and the floor
happens to encode it. The trouble is that it cannot distinguish that case from the
one where the peak is the last thing in view, and in that case, which is every
evening before publication, it costs nearly eight euros of the fourteen-quarter
result and sells *nothing* into the peak. A rule that is right with foresight and
badly wrong without it loses to one that is close to right either way.

Three scenarios are identical across every candidate, and the reason is worth
recording rather than reading as a null result: the pack begins **below** an
already-saturated requirement. In winter with no production the requirement pins
the pack at the ceiling, so there is no discretionary energy for any terminal rule
to govern, and 0.25 kWh of shortfall is present for all three candidates alike. The
sweep's shortfall total behaves the same way — **178 of 200 worlds** carry some
shortfall, every one of them shared identically with the old rule, and **zero** are
introduced by the removal.

A **boundary bridge** — a floor at the reserve's own requirement at the price
boundary — was tested as a serious candidate and is **bit-identical** to having no
terminal floor at all, on every case tried. It is not adopted: a second constraint
restating an existing one is a second place to keep correct. A **linear salvage
value** was rejected again on beta.17's grounds, that its coefficient spans the
entire answer space between the cheapest and the mean visible price, which makes it
a knob rather than a rule.

#### The bucket clamp stays, and it is not a policy

`terminal_floor_kwh` is still reduced to the nearest representable bucket at or
below the request, and still clamped to the endpoint of the bucketed
idle-with-absorption walk. That clamp is a **reachability guard**: a floor the
lattice cannot express makes every state infeasible, and a bound nobody can satisfy
is not a bound but a refusal to plan. With the configured floor as the request it
almost never binds — the configured minimum is reachable by construction from any
legal state — but removing it is not free, and removing it during this change
produced 27 unavailable plans reporting `terminal_unreachable`. What changed in
beta.18 is *what the caller supplies*, not how the solver expresses it.

`TERMINAL_BASIS` moves with the rule, from `hold_trajectory_end_on_bucket_grid` to
**`configured_floor_on_bucket_grid`**. A basis string naming a trajectory the floor
no longer follows would be a false statement about a number on the dashboard.

#### What happened to the figures that priced it

beta.16 added a fourth solve with the bound relaxed to the configured floor, to
publish what the bound cost; beta.17 renamed the result `terminal_plan_cost_eur`
after establishing that the published figure overstated the realised difference
roughly fortyfold, and added `first_run_changed` and `near_field_cost_eur` as the
part a reader could act on.

With the constraint gone, the relaxed solve *is* the desired solve. The difference
would be identically zero — and **a zero would say the constraint is free, which is
a different claim from there being no constraint.** So the fields are `null`, and
the fourth solve is gone: three solves per refresh, not four.

The fields themselves are kept rather than deleted, because documents written by
beta.16 and beta.17 must still read back with the values they recorded. Nothing is
migrated to make old and new figures look continuous, for the same reason the
beta.17 lattice discontinuity was left visible: making them match would be a
fabrication. The three-way classification applied to every terminal field:

| | fields | treatment |
|---|---|---|
| **still meaningful** | `terminal_floor_kwh`, `terminal_binding`, `basis`, `rule` | published, with `basis` and `rule` updated to describe what is now enforced |
| **historical, read-only** | `terminal_plan_cost_eur`, `terminal_plan_import_kwh`, `terminal_near_field_cost_eur`, `terminal_first_run_changed` | `null` when computed now; old stored values still load and still round-trip |
| **obsolete** | none | nothing was removed from the schema, so no storage migration was performed |

`terminal_binding` stays, but read it carefully: it reports whether the plan ended
at **`terminal_floor_kwh`**, which is now the configured minimum and nothing else.
After beta.18 it is therefore **almost always `false`**, and that is the correct
answer rather than a broken one — the configured floor genuinely is not what stops
these plans. What stops them is the reserve requirement at the horizon's end, and
measured on the reference shapes the plan lands on that figure exactly: 10.00 kWh
of requirement, 10.00 kWh of stored energy, with the configured floor 5.75 kWh
below and irrelevant.

So the reserve section, not this flag, is where a reader learns what bound the
plan. The flag was not repurposed to mean that: quietly widening a published
boolean to cover a different constraint would make every historical `false` mean
something it did not mean when it was written.

### Desired versus capability — two solves, not one and a downgrade

`desired` optimises over every action the physics allows. `capability` is a
*separately computed* plan over `IMPLEMENTED_ACTIONS` — charge and discharge; export
and photovoltaic curtailment have no primitive at all.

Keeping them apart is what lets the optimum stay undistorted by which actuators
happen to exist, and it is what makes `economic_value_forgone_eur` meaningful. A
filtered copy would have kept the desired plan's charge *window*, chosen to feed a
sale that no longer happens, and would therefore have reported a capability the
actuators do not have.

`capability_action` is computed **before** the global execution barrier, and that
is the whole contract: it is not a claim that anything was or could be executed in
this release, only that the actuators which exist could have produced it.
`execution_blocked_reason` is the separate fact, and while the barrier stands it is
the only value that field can take — no per-action reason may mask the fact that
the release sends nothing.

`capability_gap_reason` compares the two on the underlying **direction**, with
a reserve-driven purchase normalised back to the charge it is. Otherwise a desired charge
attributed to the reserve and a capability charge that was not would read as a
capability gap while both plans did the same thing in the same intervals for the
same reason.

### Safety buy is a label, not a mechanism

A third solve, identical except that the reserve is relaxed to the configured
floor, is compared against the desired plan. A charge run whose charging shrinks
by more than one bucket in the relaxed plan is a charge the reserve was
responsible for.

Attribution by comparison rather than by inspection of prices, because a cheap
interval and a reserve deadline coincide constantly — no price threshold could
separate them. The relaxed plan is never published as a plan and never acted on.

Note that the relaxed solve still respects the *configured* floor. It is the
reserve that is relaxed, never the user's own setting.

### Every euro is grid AC energy

```
cost = import_price × grid_import_kwh − export_price × grid_export_kwh
```

with the residual split supplied by `battery.split_grid_energy` and by nothing
else. Two formulas for a residual is one too many, and the one that got it wrong
omitted production entirely: a five-kilowatt discharge against a one-kilowatt load
with five kilowatts of sun exports nine, not four.

Each interval and each run carries six energies separately, each from an existing
primitive:

| quantity | source | boundary |
|---|---|---|
| `battery_delta_dc_kwh` | `apply_request` | DC |
| `battery_charge_ac_kwh` | `apply_request` | AC, battery side |
| `battery_discharge_ac_kwh` | `apply_request` | AC, battery side |
| `grid_import_kwh` | `split_grid_energy` | AC, meter |
| `grid_export_kwh` | `split_grid_energy` | AC, meter |
| `pv_curtailed_kwh` | the closed-form curtailment | AC |

`Economic Action.energy_kwh` is **the AC energy of the flow the action
controls**, which is a different field per action: the charge for `charge`, the discharge for `discharge`, the *grid export* for `export`, and
the production declined for `curtail_pv`. `export` is deliberately the one
grid-side figure — the commanded quantity is still a battery rate and exceeds the
export by the house load, and both are in the per-run diagnostics, but a user
reading "export 4.5 kWh" means the meter.

`price_eur_kwh` follows the same boundary: the import price for a charge, the
export price for an export, and for a load-serving discharge the import price it
*avoids*, which is the price that makes load-shifting worth anything.

### `minimum_trade_gain_eur`

### Two thresholds, and why one was not enough

``minimum_trade_gain_eur`` is a fixed amount per run. It gates thin trades and it
**does not scale**: measured on the released beta.17 optimizer, once a trade cleared
the fixed gain the volume behind it was unconstrained, and a 14.230 kWh round trip
was planned while earning 0.0371 EUR per grid-caused kWh. Cleared once, by the
trade as a whole.

``grid_charge_margin_eur_per_kwh`` (beta.18, default 0.0) is the additional
per-kilowatt-hour requirement. **Where it is charged is the whole design.** The
value table is ``value[bucket][run_state]`` -- there is no accumulated-run-energy
axis, so at the run boundary where the fixed gain is charged the search does not
yet know how large the run will become. A cost proportional to a whole run's energy
cannot be expressed there without adding an axis and multiplying the state space.

A cost proportional to **this interval's own** marginal grid-caused charging can,
and needs nothing new. Adding ``margin * kWh`` to an interval's cost is exactly the
requirement "this energy must earn at least ``margin`` per kWh beyond what it costs
to buy". The boundary is strict: a trade is taken while its net benefit per kWh
*exceeds* the margin.

The basis is marginal grid import caused by charging, which is what makes the
exemptions structural rather than written. Ambient absorption causes no extra
import, so the basis is zero. A mixed quarter is charged on its grid share only.
A discharge is not charging, so load avoidance and export are outside it. And
reserve feasibility cannot be blocked at any margin, because the objective compares
``(violation, cost)`` lexicographically -- proven at 10 000 EUR/kWh.

It is **not** a degradation model, and the two thresholds are not
interchangeable: one asks whether a trade is worth starting, the other asks whether
each bought kilowatt-hour is worth buying. Both are charged, and both are reported
separately from ``cost_eur`` so every euro in the payload still reconciles to grid
energy at the interval's own prices.

### The switching fee itself

One knob, charged once per **discretionary economic action run** inside the
objective — which is why the run state is a dimension of the search. Ambient
production absorption is not a discretionary action, so it is never charged; see
*`charge` means buying* above.

It is also, since beta.16, **transparent** to a charge campaign it interrupts. A
sunny quarter inside a charging window draws nothing extra from the grid, so it
was classified as plain idle — which ended the run, and made the next purchasing
quarter pay the fee again. A partly-sunny cheap afternoon could pay several fees
for one campaign, and that is a defect in the *plan*, not merely in the report.

`_RUN_ABSORB` is the fix, and its narrowness is the whole design: it is a fourth
*classification*, not a fourth dimension of the search, resolved by a single rule
that carries an incoming charge forward and collapses to idle otherwise. So
absorption continues a charge and can never continue a discharge — it *is* a
charge, and letting it bridge a reversal would suppress the fee a genuine
direction change owes. A quarter where the battery truly does nothing still ends
a run. The first implementation of this got it wrong in exactly that way, and an
existing regression caught it.

Charging the fee per interval would suppress exactly
the wrong trades: a long profitable window pays it once per interval and dies,
while a single-interval micro-cycle pays it once and survives.

It is **not** a degradation model. It is the user's answer to "how small is too
small", and it suppresses the micro-cycle a per-kWh cost cannot — a tenth of a
kilowatt-hour at a wide margin still earns only a few cents.

Reserve-protection charging happens below it with **no exemption rule**, because
reserve feasibility already outranks cost. A special case would be a thing that
can be applied in the wrong place.

`expected_net_value_eur` is `hold_cost − cost`, **plus** the switching cost added
back. Nobody pays the switching cost; it is a notional device for suppressing
pointless action, so reporting a gain net of it would understate what the plan
actually earns. Both terms are published separately.

### The counterfactual has to be the same physical world

`hold_cost` used to freeze the battery outright, and that made it the wrong
baseline. A frozen battery *sells* surplus production that a plan doing nothing in
particular would simply *bank*, and stored energy carries no price -- so the
baseline collected export revenue the plan could not, and the reported gain was
understated by roughly the export value of everything absorbed.

Since beta.16 both are priced on one ambient trajectory: `_ambient_walk`, promoted
from the endpoint calculation the terminal bound performed at the time. There is a
single definition of "doing nothing", consumed by the baseline and by the solver's
reachability clamp, so the two cannot drift apart. beta.18 removed the terminal
rule but kept the walk, which is still needed for both of those jobs. `hold_cost` never enters the
objective, so this changed no plan -- only what is said about one.

### What a run caused, exactly rather than apportioned

Three quantities were being read as one. Energy into the pack is not energy
bought; `grid_import_kwh` is *site* import including house load; and neither is
what a run caused. A run charging 4.48 kWh under a PV bell may have bought
1.5 kWh.

No heuristic is needed, because the DP already computes each interval's idle
counterfactual -- `unavoidable_import`, `unavoidable_export`, `idle_cost_eur` --
in order to decide whether a charge is discretionary at all. What a run caused is
therefore a *difference*, summed per interval:

```
marginal_grid_import_kwh = sum(flows.import - idle.import)
marginal_grid_export_kwh = sum(flows.export - idle.export)
marginal_cost_eur        = sum(cost_eur     - idle.cost_eur)
```

`charge_source` follows from the first of these -- `production`, `mixed` or
`grid` -- with the boundary at one state-space bucket, below which a grid
contribution is unrepresentable and claiming one would over-state it.

`marginal_cost_eur` also repairs the most misleading figure in the payload. The
old per-run `expected_value_eur` was a negated cash flow with no counterfactual,
so every charge run read negative *by construction*, and a discharge that exactly
covered house load read `0.00` while avoiding the whole import bill -- the most
valuable thing a battery does, reported as nothing. The cash flow survives,
renamed `net_cash_flow_eur` to say what it is.

### Run count is not switch count

`runs_from` groups by the action *label*, and the label flips between `discharge`
and `export` as house load rises and falls beneath a constant battery discharge.
The run state does not flip, and the fee follows the state. Seven reported runs
on the live shape were three direction changes.

Neither number is wrong; reporting only the first invites the reader to conclude
the optimizer is churning. Each run now states its `direction` and whether it
`charged_switching_fee`, and each plan states `direction_changes`, which is the
count the fee was charged on.

### Peak power, and the bucket chosen to reach it

**beta.16 got two things wrong here and beta.17 corrects both.** It published one
figure where there are two, and it rejected the fix after costing the wrong
candidate.

The quantisation itself was described correctly: the state space is quantised in
**DC** energy while the nameplate limit is an **AC** power. With a 0.25 kWh
bucket a quarter-hour at 10 kW is 2.3717 kWh DC, which is 9.487 buckets -- nine
are reachable at 9.4868 kW, ten need 10.54 kW, and the clamp correctly discards
them.

**The first error: one figure for two quantities.** A maximum-power quarter is a
*different* amount of DC energy charging than discharging -- they differ by the
round-trip efficiency -- so a lattice that expresses one exactly generally
truncates the other, and the loss is asymmetric. beta.16 published
`max(charge, discharge)`. On a 15 kWh / 7.5 kW pack that reads 7.4620 kW, half a
per cent short of nameplate and entirely reassuring, while the discharge side
reaches 6.5666 kW. And "roughly five per cent" was this installation's number: on
a 10 kWh / 3 kW pack the charge side reached **70.3 %** of nameplate. Both
directions are now published, beside the configured limits.

**The second error: the wrong fix was costed.** Refining the bucket does cost
solve time as `1/bucket^2` -- 0.25 to 0.10 kWh reaches only 9.8663 kW and takes
461 ms against 80 ms -- so rejecting *that* was right. But the fix is not a finer
bucket, it is an **aligned** one: divide a maximum-power quarter into a whole
number of buckets. That is a rounding, and it costs nothing. On the reference pack
`bucket = 2.3717 / 9 = 0.26352` reaches **10.0000 kW in both directions** on
**84** states instead of 88, slightly faster than before.

Crucially it preserves the invariant beta.16 was right to protect: the bucket is
still constant *within* a solve, so every surviving move is still exactly linear
in its delta. The alternative beta.16 considered -- a per-state AC override for
one clamped maximum-power move -- would have broken that, which is why it was
correctly refused and why this is a different proposal rather than the same one
reconsidered.

`select_bucket_kwh` searches integer divisors under three **hard** constraints,
and a candidate failing any is discarded rather than traded off:

* **no regression in either direction.** Both representable peaks must be at least
  what the beta.16 bucket produced. The obvious one-sided alignment fails this: on
  a 22 kWh / 5 kW pack it takes charging to exactly 5 kW while pushing discharging
  from 5.1 % short to 10.0 % short.
* **energy resolution cannot collapse.** The bucket stays within
  `ECONOMIC_BUCKET_BAND_KWH`. Unconstrained, the search proposed *ten states for a
  22 kWh pack*: exact power, state of charge resolved to 2.4 kWh, every energy and
  reserve figure ruined.
* **complexity must buy something.** The state count may grow by at most
  `ECONOMIC_BUCKET_STATE_BUDGET`.

When nothing qualifies the beta.16 bucket is kept, so an installation is left as
it was or improved and never compromised. Across a fourteen-configuration matrix
twelve improve and two are unchanged. Both the bucket and the rule that chose it
are published, because two installations can now legitimately run different
lattices and a diagnostics reader cannot interpret the figures without knowing
which.

### Curtailment, in closed form

If the export price is negative, decline exactly the energy that would otherwise
have been exported, and no more. Declining past that point forces import at a
positive price to cover load that free production was about to meet.

Curtailment has no actuator, so it only ever appears in the desired plan.

### Grid limits are unknown, and say so

The integration has no way to learn a connection or contractual limit. The
advisory peaks in provenance are derived from the plan's own per-interval
residuals — so production is in them by construction and the peak cannot be
understated by a formula that forgot it — and they are bounded by the inverter and
the battery only. `connection_limit_kw` is `None`,
`connection_limit_source` is `"unknown"`, and the payload states out loud that a
reported peak may exceed what the connection can carry. Executing nothing is what
makes that safe.

### The Stage-A to Stage-B contract

Stage A decides *what* should happen; Stage B decides *how* to make the inverter do
it. ``execution_target`` is the seam. Since beta.19 it is **consumed by
``execution.py``**, and since beta.24 that path reaches a real actuator:
``CONTROL_EXECUTION_AVAILABLE`` is true, and ``grid_charge`` and ``net_export`` are
sent on the Dispatch mode 2 surface. In Shadow the same command is computed and
none is sent, which is what makes Shadow a rehearsal rather than a simulation.

Four things were added to the contract in beta.19, and each exists for the same
reason: Stage B must be able to do its job without ever forming an economic view.

**Freshness is anchored to the issue instant.** beta.18 derived ``stale_after`` from
``window_start``, which measured the wrong thing entirely -- a run eighteen hours out
carried a deadline eighteen and a half hours out. ``issued_at`` is published beside
it, the window stays a separate fact, and the deadline is now *enforced*.

**Two power figures, because one was misnamed.** ``initial_average_power_kw`` is the
run's mean and always was. It keeps its name and value, and ``first_power_kw`` sits
beside it.

**The charge-window balance.** Expected production, expected house load, expected
production *reaching the battery*, the expected grid contribution as a maximum, and
``charge_source``. The third is the substance: expected production is not production
available to the battery, because the house consumes throughout the window and takes
its share first. Publishing the gross figure would invite Stage B to preserve
headroom against energy the house was always going to eat.

**The headroom cap.** ``required_headroom_kwh``, ``max_end_energy_kwh``,
``headroom_until`` and -- since beta.56 -- ``headroom_reason``. An old cheap-grid
charge target that fills the pack early displaces production the plan meant to absorb,
so Stage B is given a bound: the plan's own landing energy is the cap, and the deadline
is the next interval at which the plan absorbs surplus. ``null`` means unconstrained,
never zero, and the reason says which of three absences it is -- no reserve
projection, no solved landing energy, or a plan that absorbs nothing further.

**And it is a faithfulness bound, not the headroom economics.** Through beta.55 the
published ``headroom_rule`` said it was "decided here because how much headroom is
worth keeping is an economic question". That sentence was wrong about this mechanism
and right about a different one, which is a costly kind of wrong: ``headroom_of``
computes ``ceiling - landed[run.end_index]`` off the DP's *own* solved trajectory and
contains no price, no forecast and no comparison at all. It can only restate a decision
already taken -- which is a real job, stopping Stage B overshooting the plan, and the
only one of the three fields with a consumer (``headroom_ceiling_kw``) does exactly
that.

The economics live in ``economic.edge_creditable_energy_kwh``, which caps *creditable*
terminal inventory at ``ceiling - forecast_surplus`` inside the objective's cost term,
together with the per-interval pricing that charges every absorbed kilowatt-hour its
own foregone export revenue and the plain fact that a full pack loses the absorption
move outright. On the audited 2026-09-10 refresh that cap was live and binding at
``21.6 - 3.2 = 18.4`` while all three published fields read ``null`` -- a group of
nulls that read as "nothing was protected" and meant "there is nothing left to
protect". The reason field exists so that reading no longer requires a source audit.

None of the four changes a plan. Every figure is an aggregate or projection of
something the solve already computed, no new term enters the objective, and there are
still three solves -- ``test_stage_a_contract_inertness.py`` holds all of that,
including the solve count, because a projection that needed one more solve would be a
performance regression dressed as reporting.

Three properties, each of which is a defect avoided rather than a feature added:

**Two boundaries, two fields.** ``battery_target_kwh`` is AC energy at the battery
and is what a charge command must aim at; ``grid_target_kwh`` is AC energy at the
meter and exists only for a net export. The per-run ``energy_kwh`` published since
beta.14 changes meaning with the action, and the live installation shows why that
matters: 1.3 kW of intended net export needs 2.2 kW of battery against 0.9 kW of
house load, so a controller handed one generic figure would command 1.3 and deliver
0.4. Symmetrically, a charge setpoint is a battery figure and house load must
**not** be added to it -- 3.7 kW of charging against 1.1 kW of house and 0.63 kW of
production draws 4.170 kW at the meter, and the meter figure is a consequence, not
a command.

**Absolute instants.** The window is ``window_start``/``window_end``, never an
index. A horizon-relative index moves every quarter, which is precisely the defect
that made the beta.16 Activity log repeat itself, and Stage B would have inherited
it.

**Identity that survives replanning.** ``plan_id`` is ``(intent, start instant)``,
so a run keeps its identity while its remaining energy shrinks -- otherwise a
controller would abandon and restart its own dispatch every fifteen minutes.
``revision`` increments only past one state-space bucket of movement, so
floating-point drift cannot produce control jitter. ``stale_after`` is a contract
timestamp for the dead-man Stage B implements, and since beta.19 it **is**
enforced: a stale target may not start, and an owned run whose target goes stale is
stopped.

``intent`` separates ``serve_load`` from ``net_export``, which the action label only
half does. There is no ``curtail_pv`` intent: no actuator can decline production,
and offering one would advertise a capability that does not exist.

### Realised economics, and the ledger that is deliberately absent

``realized.py`` computes what actually happened from measured flows at the prices
recorded for the same intervals. It needed **no new storage**: the evidence was
already recorded per interval and per day -- house baseline, production, state of
charge, grid import and grid export -- so this is a multiplication over data on
disk, at about 0.1 ms per day.

**There is no cost basis, and that is a decision rather than an omission.** It is
tempting to carry a purchase price for the energy in the pack and refuse to sell
below it. That is economically wrong: energy that cost 0.20 EUR/kWh is a sunk cost,
and if exporting it at 0.18 makes room for production that would otherwise be
curtailed, or for energy at 0.05, then selling at a "loss" is correct. A
cost-basis rule would forbid the right decision.

So no decision module can even import the module -- asserted over the import graph,
not trusted -- and inside the optimizer only the payload builder may name it.

``trade_profit_eur`` is likewise absent on purpose. Attributing a discharged
kilowatt-hour to a particular earlier charge needs an inventory convention, and a
battery has no physical ordering that makes weighted-average or first-in-first-out
true rather than merely conventional. Load avoidance and cash flow are reported
instead, because both are measurable without inventing anything. Energy already
stored when a window opens is opening inventory of **unknown provenance** and is
never priced.

### Activity

One logbook line per material change, via `EVENT_LOGBOOK_ENTRY` with both `domain`
and `entity_id` set — the domain alone files the line under the integration but
attaches it to nothing, which is not where a user looking at the economic action
will look.

Three properties, each enforced by the shape of the code:

- **Strictly observational.** `next_activity` receives the previous entry, the
  economic outcome and a preformatted clock window, and nothing else. It cannot see
  the plan, the control report, the safety state or the recovery machinery because
  they are not arguments, so a later phase that wants to log an execution event has
  to change the signature.
- **Write-only.** Nothing subscribes, no figure is derived from a line, and an
  installation without the recorder produces identical numbers.
- **It cannot claim the battery did anything.** The six event kinds partition
  into five about *advice* — `planned`, `changed`, `ended`, `refused`,
  `cancelled` — and one about *execution*, `started`. The execution kind is
  refused unless a command genuinely went out, and an advice line carries the
  advisory qualifier only where the action really has no actuator. A line reading
  "charge started" on a release that sent no command would be a lie about the
  hardware, which is the one failure mode this surface must not have — and since
  beta.32 the mirror of it would be too, so a Live sale no longer carries the
  advisory marker.

  `cancelled` sat on the execution side until beta.16, on the reading that
  cancelling is something done to a command in flight. Withdrawing advice that
  never began is advice, and a design that announces a run once has to be able to
  retract that announcement or leave it standing as a falsehood. Reversing a
  documented decision is worth stating plainly rather than slipping in.

#### Identity, content, and why the log used to repeat itself

The first design keyed a run on `start_index` -- a horizon-relative index -- and
hashed its bucketed figures. Every part of that is unstable in a way that has
nothing to do with the plan changing:

- the horizon starts at `elapsed + 1`, so a **run already under way loses its
  leading interval on every refresh**: the index advances, the energy shrinks, the
  first power becomes the next interval's. A `changed` line every quarter of an
  hour, for a run doing exactly what it said it would;
- **midnight rebases every index by a whole day** with no change in meaning;
- bucket-and-hash **flaps at boundaries**: a hundredth of a kilowatt across one
  speaks, a fifth inside one stays silent.

So identity and content are now separate things.

**Identity is `(direction, start instant)`** -- the run state rather than the
label, and an absolute instant rather than an offset. Immune to horizon shifting,
to midnight, and to a `discharge` relabelled `export` mid-run.

**Content is compared against the announced value with deadbands**, never hashed.
A deadband cannot flap at a boundary; bucketing can. Each is an existing constant
rather than an invented percentage: `ECONOMIC_BUCKET_KWH` for energy, because
smaller is unrepresentable; `CONTROL_MIN_POWER_KW` for power, because smaller is
not a commandable difference; `QUARTER_MINUTES` for time, because smaller cannot
change which quarter a run starts in.

**A run is announced once, when it is about to happen.** The lead time decides:
more than one planning interval away is silent, which is the change that removes
the spam; within one interval announces, once, keyed on identity; already under
way and never announced announces once in the in-progress form, which covers a
reload. A run whose window has already *closed* is never announced
retrospectively -- a log line about something that will not happen is worse than
no line at all.

Thereafter it is silent unless something is genuinely different: one `changed`
past a deadband, one `cancelled` if it leaves the plan before its window opens,
one `ended` when its window elapses. At most one entry per refresh,
structurally -- the function returns a single optional entry, so it cannot flood
by construction.

Energy and power are compared only while a run has *not* started, because a
running run's remaining energy shrinks for the honest reason that it is being
consumed. Its end instant is still watched, since that genuinely can move.

`next_activity` reads **no clock of its own** -- a structural test enforces it --
and the instant it is given is the one the coordinator published for the whole
refresh. One clock per refresh, or two surfaces could disagree about which
quarter it is.

The state is held on the entity and reset by a reload, bounded to
`MAX_ECONOMIC_RUNS_TRACKED`. It costs at most one redundant line after a reload
and buys not persisting a logbook cursor -- storing it would make an
observational surface a thing that can be restored wrong.

### Evidence, and why the fingerprint is over the inputs

A fifth change-fingerprinted snapshot family, scalars only. It exists because the
*economic settings and the actuator capability* a plan was computed under are not
recoverable afterwards: prices, load, production and the reserve are all persisted
already, so the arithmetic is reproducible, but a threshold the user changed or an
opt-in they turned on would otherwise make every earlier plan unverifiable.

The digest is over the six input fingerprints and the model version, **never** over
the plan. A plan's horizon starts at the next boundary, so the answer differs every
quarter-hour even when nothing has changed — digesting it would store ninety-six
documents a day and break the rule that an unchanged refresh costs no I/O. Phase 7
shipped that defect once; it is pinned here from both sides.

There is no outcome half. What a plan *actually* cost needs measured grid flows,
which this release begins recording per interval and which Phase 9 will score
against.

### Solve cost

Three solves per refresh over a horizon of up to ninety-six intervals and
eighty-nine buckets. The first working version took 670 ms, because
`split_grid_energy` was called once per state transition — roughly nine hundred
thousand times.

The AC energies for a given change in stored energy are identical from every
bucket, because the clamp rejects any move it had to reduce and every surviving
move is therefore exactly linear. So the per-interval outcomes are precomputed by
bucket delta: about a hundred and seventy-seven entries per interval instead of one
per state, thirty-four thousand calls instead of nine hundred thousand. All three
solves over a full ninety-six-interval day now take about 185 ms, on top of a 14 ms
table build, inside a fifteen-minute refresh, in the executor.

`test_economic_model.py` guards a full-day solve against the refresh budget so the
regression cannot come back silently.

### Two index frames, and the boundary between them

The optimiser indexes intervals two ways, and confusing them is a real defect
class rather than a hypothetical one.

- **Absolute index.** `IntervalDemand.index` and `EconomicInterval.index` carry
  the civil-day index of the interval: 0–95 today, 96–191 tomorrow. (The DP-era
  `EconomicRun` and `EconomicCampaign` classes that inherited it have been removed.)
- **Horizon offset.** Everything positional inside a solve — `planning_reserve_kwh`,
  `export_floor_kwh`, `protect_price`, `export_free`, the DP's `position` — is
  indexed from the **head** of the horizon, which is `elapsed_intervals + 1`.

**The rule: a function that returns a position must state which frame it is in,
and a frame conversion happens at exactly one place — the caller boundary, with
the head passed in explicitly rather than inferred.**

`survival_window_end()` (a DP-era helper, since removed) was the worked example. Through `beta.33` one of its two
branches returned an absolute campaign index and the other returned a count, and
`survival_curves()` consumed both as offsets. Every test horizon starts at index
zero, where the two frames coincide, so the suite could not tell them apart. On
the live two-day horizon at 2026-08-29 14:00 the head was interval 57 and the
next refill was interval 132; the correct offset was 75 and the published figure
was 132. It now takes `head_index` and returns `max(0, start - head)`, clamped to
the actionable prefix, and the returned value is asserted to be bounded by it.

The same class of fault has been found twice before in this codebase — a reserve
list positioned by offset and indexed by interval id in `beta.21`, and this one —
so the naming convention is load-bearing: **`_index` is absolute, `position` and
`offset` are relative, and a `_count` is neither.**

### A protection quantity must be reachable to be evidence

`export_floor_kwh` is compared against `energies[move.target]`, whose maximum is
the physics table's ceiling. A floor above that ceiling is therefore true for
every reachable bucket at every interval, in both directions, permanently — it
has stopped discriminating and become a prohibition.

Two consequences, both structural:

1. **Every published protection quantity is clamped to what the pack can hold**,
   the way the reserve head already was. The unclamped figure is published beside
   it (`export_floor_raw_dc_kwh`) so an impossible requirement stays visible as
   evidence.
2. **Where a requirement is unsatisfiable the energy test is dropped and the
   price test stands alone.** The price comparison is the economically meaningful
   question — is this export worth more than the energy it spends — and it is
   still applied. This cannot loosen any case where the floor is reachable.

The general rule: *a test that cannot be passed is not a test.* Before adding any
new gate quantity, ask what its maximum reachable value is and what the gate does
when the requirement exceeds it.

### The arm and the claim are one decision

Stage B may arm the inverter from either of two authorities:

- the **carried run**, which is the common case; or
- the **admitted plan's open row**, which is `beta.29`'s design. Stage A's horizon
  head is `elapsed + 1`, so the publication made *at* 19:45 covers 20:00 onward
  and structurally cannot affirm the 19:45 run. The run ends, the row stays open,
  and the row is the authority.

**Invariant: whatever authority builds the command writes the ownership claim,
and an activation with no authority is not sent at all.**

Through `beta.33` these two were different conditions — the command came from
either authority, the claim required the carried run — and the disagreement was
invisible until it produced an unowned dispatch on real hardware for twenty
minutes on 2026-08-29. The refusal lives at the send site because that is the last
point where the staged command list and the claim are both in scope, which is the
only place the two can be held to one condition.

Nothing here grants ownership. A claim is written *before* the writes and is only
a claim; ownership still requires the later `dispatch_start` readback to match, so
a dispatch somebody else began cannot be appropriated. `AdmittedPlan` keeps the
publication it was admitted from so the claim is a full round trip, and
`target_as_published()` must stay a round trip — it silently dropped `campaign_id`
from `beta.32` until `beta.34`, which broke campaign continuity across a restart.

### Known open items — Phase 8 Stage A

**No actuator exists for export or for photovoltaic curtailment.** They are
modelled so the strategy can be validated before anything is built to perform
them, and `economic_value_forgone_eur` is the number that would justify building
one. Until then a desired `export` shows a capability of `discharge` or `hold`,
and that gap is reported rather than smoothed over.

**No connection or contractual grid limit is known.** Recorded as unknown, with
the advisory peaks beside it. A Stage-B blocker: a plan that could actually be
executed must not be able to command a flow the connection cannot carry.

**`device_cutoff_percent` rounds up**, which is wrong for a charge ceiling and
harmless while nothing charges. Carried forward from Phase 4, still a Stage-B
blocker, still with its own test.

**The requirement carries no margin for forecast error**, and the optimizer
inherits that. `ForecastUncertainty.interval_margin_kwh` stays deliberately unread:
widening a plan by measured error is optimisation under uncertainty, which is
Phase 9.

**No outcome is scored.** Measured grid import and export are now recorded per
interval and read by nothing. Whether a plan was right is Phase 9's question, and
a verdict written here would be one this phase has no basis for.

## Phase 8 Stage B: the frozen row, and the two things it is

Stage A decides *what*; Stage B decides *how*. The seam is `execution_target`, and
since `beta.24` Stage B genuinely executes across it. What follows is the part of
that seam a reader most often gets wrong, because one field does two jobs.

### A row's battery figure was both the objective and the ceiling

`decide_charge` seeds its command from the row's own objective:

    applied_kw = progress.battery_rate_kw          # remaining / remaining hours

and **every line after the seed only reduces it**. `ChargeLimits` says so in its own
docstring: *"Every field can only reduce."* That is right for a purchase — a target
that has fallen behind may slow down or stop and must never catch up, because
catching up would spend energy Stage A did not authorise.

It is wrong for production nobody bought, and `beta.36` only got half of it. That
release made production *substitute* for planned grid energy inside the objective:
`battery_cap_kw = pv_surplus + grid_rate_cap`, so a sunny quarter meets the same
objective with less grid. It still could not let production *exceed* the objective,
and the objective is sized to a **forecast**.

Measured on the reference inverter on 2026-09-03 at 12:14, mid-campaign, owned,
executing, 25 of 25 safety checks passing:

| | |
|---|---|
| Production | 3.309 kW |
| House | 0.792 kW |
| Surplus | 2.517 kW |
| Battery | 1.490 kW |
| **Meter, outward** | **0.942 kW** |
| Pack headroom | 12.6144 kWh |
| Grid authorisation still unspent | 8.527 kWh |

The row's objective had 0.037 kWh left over a floored 0.025 h, so
`battery_rate_kw` was 1.49 kW; `battery_cap_kw` was 2.517 and never bound; and
`desired_grid_kw` came out **-1.027**. The controller predicted the export in watts
before anybody measured it — the same signature `beta.36` was diagnosed from, with
the binding term the other way round.

**The plan was not the defect.** The window's three 2.50 kWh rows are exactly its
three cheapest quarters, at full inverter power: the optimiser already concentrates
its purchase. The fifteen 0.28 kWh rows are one lattice bucket each — `max_charge_kw
× 0.25 ÷ k` with `k = 9`, the 1.111 kW the payload publishes three times — sized to
the forecast surplus. At interval 49 that was 0.22 kWh of production against
0.06 kWh of grid, i.e. 0.88 kW. Reality delivered 2.517. **A frozen row turns a
forecast into a hard cap**, and the cap is what beta.40 addresses.

### The retention verdict: Stage A answers whether, Stage B answers how much

One question, per interval, from the optimiser's own dual:

    keep beats sell   <=>   eta_charge · eta_discharge · V  >  export_price

`V` is the gradient of the cost-to-go table across one bucket — the same figure the
Economic Value sensor publishes as `stored_energy_marginal_value_eur_kwh`. It
arrives as `None` with a reason where the lattice cannot define it, and `None`
refuses.

`RetentionGate` holds those two numbers and nothing else, and the omission is the
design. **How much** free production the plant can take is a question about inverter
power and pack headroom, and `economic.py` is forbidden to hold either: every
physical bound in this integration comes out of one clamp, because a second copy is
a second thing to keep in step and the first time the two disagreed it would be the
copy that got believed. `test_phase_eight_boundaries` enforces that for the whole
module. So the published row carries a **verdict**, `retention_authorised`, and not
a kilowatt-hour.

Stage B then adds the first term in `decide_charge`'s history that may *raise* a
command:

    absorb_kw  = pv_surplus_kw if retention_authorised else 0.0
    applied_kw = max(applied_kw, absorb_kw)

A `max` and never a `min`. The objective may legitimately exceed the surplus because
the objective may be grid-fed; applying this as a `min` would cap total battery
power by a free-production figure and re-break `beta.36` in mirror image. The
magnitude is then bounded by `inverter_kw` and `headroom_kw` through
`clamp_charge_kw`, exactly as every other charge is.

**It cannot buy a watt, and the proof is not about one capture:**

    delta = max(objective, surplus) − objective = max(0, surplus − objective)
          ≤ surplus = pv − house
    ⇒ desired_grid = house − pv + applied ≤ 0

Same row, same objective, same authorisation, on the figures above: `applied_kw`
**1.490 → 2.500** and `achievable_grid_kw` **−1.027 → −0.017**.

**A verdict alone was too broad, and a pre-release audit proved it.** The
comparison is made at the level the pack stands at. One quarter at full charge power
moves the pack several lattice steps, and the dual falls as the pack fills -- so the
first kilowatt-hour of a row can clear the tariff while a later one in the same row
does not. Reachable in five of the seven horizon shapes, worst case -0.171 EUR/kWh
over 2.108 kWh DC. Free production is not exempt from this: it still carries the
opportunity cost of the export it forgoes, which is what the comparison prices.

So the row also carries `retention_until_dc_kwh` -- the stored energy above which
keeping stops paying on that interval's own price. It is the **first** crossing
above the current level, because the curve is not concave: swept at full resolution
it rises again in places, so the passing levels are not an interval and there is no
highest-passing level to aim at. Stopping early where the curve later recovers
forgoes a gain; carrying on past a crossing takes a loss.

Stage B differences that level against a **live** state of charge, together with the
pack's own ceiling, and bounds the absorption branch by whichever is lower. That
second half matters on its own: `headroom_kw` is `None` unless Stage A published
`max_end_energy_kwh`, so before the corrective a charge had no per-tick pack-energy
clamp in software at all -- at 99.9 % the branch commanded the full inverter limit
and only the device's charge cutoff and the pack's own management stopped it.

**Invariant: an opened row keeps the verdict it opened with.** The verdict is frozen
with the rest of the row, so an ordinary replan reaches rows that have not opened
and nothing else. The two downward-only purchase caps —
`frozen_remaining_at_admission_kwh` and the run-level forward allowance — are
deliberately **not** inherited: they bound *buying*, and a verdict that provably
causes no import has nothing to bound. Inheriting them would let a rolling replan
carrying a slightly different production forecast silently revoke an open row's
authority, which is the class of defect `beta.38` was released to close.

### Objective and absorbed, and why a campaign is judged on one

`_completion_scope` ends a campaign when realised reaches the target frozen at first
activation, summed from each row's `battery_kwh`. Free production stored above a
row's objective must not enter that sum, or a sunny afternoon ends a campaign that
has not finished buying.

    objective = min(total, allowance)      absorbed = total − objective

Derived, not integrated — and that is a proof rather than a shortcut. Crediting the
objective first and capping it hard gives `obj = min(T, A)` for any sequence of
increments, and an opened quarter's allowance cannot move (`beta.27`). So there is
no second accumulator to reset, capture, restore or lose across a stop, and the
coordinator's capture tuples are positional. A row's shortfall is judged on the
objective too: absorbed production must not paper over a promise the row missed.

### The satisfied row, and the total hold

`beta.36` measured what Mode 2 at 0 kW does: it is a **total** hold that suppresses
charging as well as discharging. A satisfied row therefore had two outcomes and both
stopped the battery, which makes it precisely where free production is guaranteed to
leak.

There is now a third. A satisfied objective, with the verdict on the row and
measured surplus present, falls through to the ordinary setpoint path. The
target-reached latch **stays set**, so the moment production goes the next tick takes
the `beta.39` path and the row is satisfied and held exactly as before — no new
lifecycle state, and no recovery path to invent. `_quarter_is_satisfied` became
"satisfied *and* not absorbing" for one reason: the refresh cadence reads it to force
a zero setpoint, and left alone it would write a zero straight over a live
absorption.

Two conditions are load-bearing. The surplus must clear `CONTROL_MIN_POWER_KW`,
because the below-resolution hold is guarded on the latch and would otherwise leave
the tick writing a trickle the device cannot express. And the pack's room is read
**live** from the state of charge rather than from `battery_plan`, whose state is
rebuilt on the economic cadence — a quarter of an hour at the surplus this branch
will command is long enough to fill the room a stale figure still reports.

### The run budget is an energy, not a pace

`grid_authorised_kwh` on the row is Stage A's per-row grid budget and paces the row
through `progress.grid_rate_kw`. The *run's* remaining budget exists to stop the
total being exceeded — and until `beta.40` `_charge_limits` expressed it as
`remaining / run_remaining_hours`, a flat average, which `decide_charge` then folded
into `battery_cap_kw` and applied as an instantaneous cap.

That is the `beta.36` defect one level up. `beta.36` stopped the row's own grid
authorisation capping battery power; the run's average was still doing it. Measured
on 2026-09-03 it throttled the three rows Stage A had sized at full inverter power to
34–44 % of the power they needed, each predicted by `pace + measured surplus` to
within 0.5–2.8 %, and left 5.076 kWh of authorised purchase unspent on a campaign
that delivered 5.939 of 13.100 kWh.

The run figure is now expressed at the **open row's** clock, so it permits at most its
remaining budget across that row and binds only when the budget is genuinely nearly
spent. The total is unchanged — `revised` is recomputed every tick from measured
`grid_charged_kwh` — and it is not catch-up, because each row is bounded by its own
frozen authorisation first.

### A campaign scope is not a campaign reason

`_completion_scope` answers "what does this stop end?" and returns `campaign` for two
different endings: the objective was delivered, or the last planned row closed without
it. One scope is right for both — the same dispatch stops — but
`campaign_objective_reached` is a claim about the objective, and only one ending
supports it.

`_campaign_stop_reason` now decides from the energy, at the same tolerance the terminal
verdict and the scope test use, and returns `window_ended` for a short window. That
reason already existed and is already a completion reason, so the outcome mapping is
untouched: a short campaign is `partial`, never `canceled`.

### Two plan endpoints, and only one is a decision

`end_energy_dc_kwh` is the ambient-corrected reported walk. `start_energy_dc_kwh` is
reduced every interval by `ambient_self_consumption_ac_kwh`, while
`battery_delta_dc_kwh` — the lattice move the recursion chose — is not. The two are
in different resolutions deliberately: 0.105 kWh of ambient discharge against a
0.264 kWh bucket is not representable.

So the projection can sit below the configured hard floor while the plan decided
nothing of the kind, and `violation_kwh` is correctly 0.0 because violations are
evaluated on the decided state. `edge_energy_kwh` **is** that decided state — proven
equal to the lattice walk's endpoint in all seven horizon shapes — and it is the
figure the terminal credit was priced on.

Swept over 250 solves, the decided trajectory never discharges below the configured
floor and never below where it started. The only sub-floor levels are the seed's own
downward quantisation (`bucket_at_or_below` models a measured 4.32 kWh as 4.2164), and
the plan holds there rather than digging deeper. Both endpoints are now published with
their basis named.

### Known open items — Phase 8 Stage B

**The dual is read at the head layer only.** `V` is the worth of standing at this
energy with the whole horizon ahead, so one number is applied to every row of a
schedule while the export price it is compared against is per-interval. Stage A
republishes every quarter and Stage B freezes a row one refresh before it opens, so
the row that executes is at most one refresh stale — the same staleness its objective
already carries. A per-interval dual would mean retaining every layer of the value
table, and the recursion discards them by design.

**The tie-break is measured and not chosen.** In a genuinely flat window the DP's
cost is exactly linear, so many temporal allocations of the same energy tie, and the
enumeration order resolves it arbitrarily — smallest charge first, once the per-run
fee has excluded idle. Its correct direction is *undetermined*: front-loading
concentrates cheaply and destroys the capacity headroom free production needs;
deferring preserves it and pays the run fee again. `beta.40` deliberately ships no
change here, because the envelope makes the smeared shape harmless and shipping a
guess would trade a proven gain for an unproven one.

**The retention ceiling is a level, not a schedule.** It is computed from the head
layer's curve against one interval's export price, so a row whose price differs from
the head's is bounded by a curve read at the head. Refreshed every quarter and
frozen one refresh before a row opens, which is the staleness the objective already
carries -- but a per-interval curve would be exact.

**The device charge cutoff is the last line, and it is a device promise.** The pack
cannot be charged past `floor(max_soc_percent)` because the cutoff is written on
every arm, rest and sustain, and the caller refuses the command when it cannot be
established. Software now bounds the same thing per tick, so the two agree; the
cutoff remains what makes a missed tick safe.

**Two readings of production exist in one tick.** The accrual and the retention gate
read the PV entity (`has_pv`-gated, absent is `None`); `decide_charge` receives
`pv_kw` from `_live_kw`, which treats an absent sensor as zero. The entity reading is
authoritative wherever authority is granted, so absence earns nothing — but the two
paths should eventually be one.

**Absorbing lowers `in_progress_interval_eur` while it happens.**
`open_quarter_value_eur` is pure cash with no inventory term, so the forgone export
revenue is visible immediately and the value returns through inventory revaluation at
quarter close. The five terms still reconcile exactly; the consequence is that only
`total_economic_value_today_eur` measures this release, never realised cash alone.

## Campaign lifecycle, realised accounting and sealing

Three layers that sit between "Stage B moved some energy" and "a figure a user can
trust". They were built after the Stage-B seam above and are documented here
because each has a rule that a reasonable-looking change would silently break.

### The campaign, and why it is not a run

`runs_from` groups adjacent intervals of one direction; `campaigns_from` groups
runs into the thing a user recognises as *one decision*. A campaign therefore
outlives a run, and one economic campaign can ask for several physical arm cycles.

**A production-absorption quarter is transparent to a charge run and to nothing
else.** `_resolved_run_state` folds `_RUN_ABSORB` into a charge that is already
under way, with **no bound on how many may pass**, so a sunny quarter does not
split a paid charging window in two and pay the switching fee twice. The
consequence is that a charge campaign's *span* and its `objective_kwh` both cover
free production, and on an absorb-heavy day most of both is energy nobody bought.
A discharge has no equivalent state, which is the whole of the charge/export
asymmetry.

Lifecycle transitions fire `alpha_ems_campaign`, each kind exactly once, behind
guards the integration already maintains — `created` where the instance id is
minted, `started` behind a mark on the persisted record, `removed` behind a
**persisted** `closed_lifecycle` latch. A restart therefore replays neither
`created` nor `started`, and only genuinely unfinished terminals are published
once. `MAX_CAMPAIGN_LIFECYCLE_REMEMBERED` bounds that latch set.

Classification (the reserve-driven buy / `coverage_buy` / `economic_buy` / `mixed_buy` /
`economic_export` / `serve_load`) is derived from the planner's purchase
attribution, **never** from `activity.category_of()`. A safety buy is not a
mechanism: it is what satisfying the reserve looks like, labelled by re-solving
with the reserve relaxed and diffing.

The event is emitted under every steering mode. Under `ems_lp`, `lp_target` gives its
target a deterministic `campaign_id` (first steered quarter and intent, stable across
re-plans of the same window) and a `campaign_end`, so the same lifecycle opens. The
LP classification step runs after the legacy `_classify_campaigns` replacement each
refresh and classifies LP charge campaigns `economic_buy` with `economic_buy_kwh` equal
to the planned energy; the other buy fields are `0.0`. LP `net_export` campaigns are
classified `economic_export` with `grid_export_kwh` from the target's `grid_target_kwh`;
any other intent stays unclassified.

### Realised accounting

Every euro published carries a **basis** from a closed vocabulary — `measured`,
`attributed`, `estimated`, `planner_derived`, `model_term`, `revalued`, `forecast`,
`unclassified`. `figure_basis` on `Economic Value` projects that map over every
`_eur` attribute, so a reader can tell which figures may legitimately be summed.
Adding figures of different basis is the defect this vocabulary exists to make
visible.

Two rules that are easy to break:

- **One counterfactual throughout.** Every avoidance figure, realised and planned,
  is measured against a household with no battery. The planner's own
  `avoided_import_eur` uses a smaller baseline (leaving the battery alone *this*
  interval) and the two are never added.
- **The interval in flight is a separate term** and joins realised history only when
  its measurement closes, which is what makes `realised_today_eur` monotone.

A missing addend takes the total with it; `accounting_unavailable_reason` names it.
There is never a zero standing in for an unknown.

### Day sealing

A civil day's realised benefit is computed once and **written once**. `day_finalizable`
decides whether a day may seal, `_day_benefit_eur` computes it, and
`note_final_benefit` is write-once — a sealed day never moves again, which is what
makes the lifetime figure behind `Battery Return` additive rather than a rolling
recomputation.

`SEAL_TERMINAL_REFUSALS` separates days that can never seal from days that merely
have not sealed yet, and `unsealed_day_reasons` is the instrument that says which.
A day short of coverage, or lacking prices, stays unsealed rather than being sealed
on partial evidence.

Net-return sealed days (`SealedDay`) also persist `incomplete_reasons`: minutes of an
incomplete day per cause (`measurement_gap`, `before_first_refresh`, `unpriced_quarter`), written next to
`incomplete_minutes` in the document and `None` on days sealed before the field. It is
read only by the `payback_window` diagnostics block; the seal and the payback maths
ignore it.

`Battery Return` reads only sealed days. No forecast, no planner valuation and no
day in progress reaches it — which is why it is the one money figure on the
integration that is purely measured cash.

### What beta.55 publishes about a charge window

`grid_purchase_blocks()` walks the published rows and returns the contiguous
stretches that actually take energy off the grid, judging adjacency on **instants**
(`next.start == this.end`) rather than list position, because one campaign is
published as one target per run.

A block ends at the first quarter that buys nothing, and a later block stays a later
block. **A first-to-last span would restate the very misreading the release
corrects**: on a day that buys at 07:15, absorbs until 15:45 and buys again at
16:00, first-to-last calls nine hours a purchase window. A quarter counts as buying
when its **grid** authorisation clears `MIN_EXECUTABLE_QUARTER_KWH` — the grid
figure, not the battery figure, because an absorbing quarter carries a large battery
objective and a marginal grid import of exactly zero.

Nothing in this reaches a decision: `grid_purchase_blocks()` has two call sites,
both publication.

## Entity contract

**Seventeen sensors and one select.** Four from Phase 1, two from Phase 2, three
from Phase 3, one sensor and the select from Phase 4, one from Phase 7, and six
from Phase 8 — `Economic Action`, `Next Planned Action`, `Economic Value`,
`Current Campaign`, `Last Campaign Result` and `Battery Return`. Phases 5 and 6
add **none**: expected production and price both reach the plan or
the diagnostics without becoming published state, and a price entity would
duplicate one the source already publishes. Phase 7 adds one, because the
requirement it computes is invisible in every existing entity — `Usable Battery
Energy` is measured against the *configured* floor, so without a sensor the whole
phase would be a diagnostics download from the user's chair. Its two
counterfactuals, the peak, the constraint tallies and the provenance stay in
diagnostics. Phase 8 adds six for the same reason: what it computes appears in
no existing entity, and without them the whole phase would be a diagnostics
download from the user's chair. `Economic Action` reports the executing quarter and
`Next Planned Action` the plan ahead, because "now" and "next" are different
questions and one sensor answering both was what made the tense ambiguous.
`Economic Value` and `Battery Return` separate the *position* from the *realised
cash*, and the two campaign sensors carry the lifecycle. Attribute sets are capped
as a *set* rather than a count, so a useful attribute cannot be swapped for a
useless one; both plans' totals, the per-run detail, the counterfactuals, the
solver figures and the provenance stay in diagnostics.

**"Trading Log" is not an entity.** `Economic Action` is the only sensor carrying an
`activity_fn`, and it fires `EVENT_LOGBOOK_ENTRY` at each campaign-lifecycle
transition. The rendering is Home Assistant's; see
[TRADING_LOG.md](TRADING_LOG.md). Unique IDs
`{entry_id}_{key}`, all on one service device named from the entry title. Names
are literal English with **no** `translation_key`: Home Assistant derives the
entity ID from the translated name, so a translation key would give a Dutch user
Dutch entity IDs. This matches the sibling Frank Quarter Prices integration, and
it is why the two new sensors carry no translation entries either.

Neither forecast sensor sets `state_class` — a prediction must not become a
long-term statistic. Nor do `Battery Recommendation` or `Economic Action`: a
device class of `enum` permits none, and a long-term statistic over a category
means nothing.

The two Phase-2 error sensors invert both halves of that rule, deliberately. They
**do** set `state_class`, because they measure error that has already happened
and a record of it belongs in long-term statistics. They set **no**
`device_class`: `forecast_error_yesterday` is a signed difference, and an energy
class would offer it to the Energy dashboard beside real consumption.

Both read `unknown` rather than `0` when there is nothing to report. Zero is the
value of a perfect forecast.

Attributes are small scalars only. Never expose a per-interval profile; the
recorder writes every attribute on every state change.

`tests/test_entity_contract.py` freezes this.

## Boundaries

The integration reads the Home Assistant state machine, the entity registry and
the config-entry registry, and nothing else. No HTTP client is imported,
`requirements` is empty, and the coordinator has no `update_interval`.
`tests/test_no_external_polling.py` enforces this both statically and at runtime.

Exactly two modules call a service — `alphaess_adapter` and `solcast_source` — and
that set is asserted as an exact list. Phase 6 did not extend it: prices are read
from published state, so "Alpha EMS cannot make the price source fetch" is a
property of there being no call site rather than of a name being avoided. Phase 8
did not extend it either, and `PERMITTED_SERVICES` is still exactly three.

Phase 8 fires one event, `EVENT_LOGBOOK_ENTRY`, and subscribes to none. Firing it
is harmless on an installation without the logbook — the event simply goes unheard
— so `dependencies` stays absent from the manifest rather than turning a
decoration into a setup requirement.

## Future phases

Things Phases 1 to 5 deliberately keep possible without implementing: grid
import/export limits, degradation modelling, and EV scheduling using the
flexible-load series already being recorded.

What each next phase needs, and where it plugs in:

| Phase | Needs | Seam |
|---|---|---|
| ~~**5** Solcast PV~~ | *shipped in beta.9* | production is a second series on the same index; the stepper still takes a sequence of demands. Asymmetric efficiency remains available and unused |
| ~~**6** Frank prices~~ | *shipped in beta.12* | the series exists, normalised and stored, and is reachable from no module that decides anything. Phase 8 adds a cost function over the trajectories what-if already compares |
| ~~**7** Dynamic reserve~~ | *shipped in beta.13, calculation only* | the requirement is computed and published. **Phase 8 plans subject to it**: `horizon.planning_reserve_kwh` enters the recursion as `violations`, ranked lexicographically above cost, so reserve feasibility dominates economics without a mode switch. `dynamic_reserve` itself is still deliberately **unwritten** and its tripwire test is still green, so this phase remains structurally incapable of raising the configured floor -- the floor Stage B's clamp defends at runtime is the *configured* minimum SoC, not this curve. `interval_margin_kwh` remains unread, and the P10/P90 series remains unused — read `percentile_aggregation` first: a per-site sum is not a calibrated band |
| ~~**8** Economic optimisation, automatic buy and sell, **safety buy**~~ | *Stage A shipped in beta.14, calculation only; corrected in beta.16 and beta.17* | the plan is computed and published, and **Stage B executes two intents of it** since beta.24 and beta.27: `grid_charge` and `net_export`. `serve_load` and photovoltaic curtailment still have no actuator. `HoldPolicy` turned out to serve twice — as the counterfactual every euro is measured against *and* as the terminal bound, and beta.16 made both read the same ambient walk so they cannot drift apart. The first live horizon showed the decisions were sound and the figures published about them were not; beta.16 fixes the reporting, makes solar absorption transparent to a charge campaign, and prices the terminal bound instead of changing it. beta.17 then found that three of the four things the *second* live day made look wrong were also reporting defects -- and that the one real finding was a state-space rounding that had left five per cent of the inverter unreachable. beta.18 **deleted the terminal bound**: pricing it had shown it cost real money, and measuring it properly showed it was a duplicate of the pointwise reserve that collapsed to "never discharge on balance" every evening. The reserve is now the only physical floor the optimizer is given, and `HoldPolicy` serves once again as the counterfactual alone. `dynamic_reserve` is still **unwritten** and its Phase-3 tripwire is still green: the optimizer plans subject to the reserve without raising the floor. Stage B is the actuators and the execution path |
| **9** Adaptive feedback | provenance and joins | recorded state of charge joins the Phase-2 snapshot by chronological index and target day; plans are recomputable; `policy_version` prevents pooling generations; separate efficiency fields let them be learned |
| **10** Multi-day | a longer horizon | the simulator is horizon-agnostic and already walks today plus tomorrow |

### Known open items — Phase 4

**Ownership cannot be established.** Nothing in the control surface records who
armed a dispatch, so Alpha EMS cannot prove a running one is its own. This blocks
both stopping and continuing a command, and is therefore the primary prerequisite
for real execution — ahead of any price signal. Do not solve it by comparing
parameters.

**The command latency is computed, not measured.** A command would act for roughly
one interval less about ten seconds (the refresh offset, the control surface's own
two-second settle, and service latency), delivering about 98.9 % of the allowance.
Shadow mode cannot measure this, because nothing is sent. It stays an estimate.

**The two features that drive the battery independently** — Excess Export and Peak
Shaving — re-arm their own dispatch on a five-minute dead-man. Either being on
inhibits Alpha EMS, so control and those features are mutually exclusive. That is
a product decision, deliberately resolved in the user's favour: Alpha EMS stands
down rather than switching off a setting somebody chose.

**The residual carries a PV filter term.** The house-load template uses a
low-pass-filtered PV figure while the balance check reads the raw one, so a third
term joins the two-meter difference during PV transients. Diagnostics-only, like
the rest.

### Capability is established from facts, never from another entry's state

beta.9 decided whether the Solcast source could be read by asking whether its
config entry was in state ``LOADED``. That was a category error, and it produced a
live false negative on every Home Assistant restart: Solcast registers its actions
at component level, so both are visible while its config entry is still setting
up, and Alpha EMS takes its first refresh during its own setup. One diagnostics
download reported both actions registered and the entry not loaded, in a single
call.

The rule now, asserted from the syntax tree: **the probe may not read any config
entry internals.** Existence is a fact about configuration and is fair game;
setup state, runtime data and everything else say nothing about whether a
registered action can be called. ``ConfigEntryState`` is not imported in the
module at all, so reaching for it again is a visible decision rather than an easy
one.

What replaced it is provable: an entry is selected, the stored id names an entry
that exists, and the actions are registered. Failure is handled where it actually
occurs -- a call that raises is caught and reported as a failed call, which is
strictly better information than a guess made in advance.

### Both actions wrap their result

``query_forecast_data`` returns a list under ``data``; ``diagnostic`` returns a
mapping under it. beta.10 unwrapped the first and read the second at the top
level, so an account with two rooftop sites produced no sites, no estimate key,
no version and no API figures -- every field absent at the same time.

That pattern is worth learning to recognise. **Everything empty simultaneously
means the reader looked in the wrong place**, not that the source had nothing to
say; a source with nothing to say still reports its version. The shape is now
recorded on the facts as ``response_shape``, so the next convention change shows
up as a named fact rather than as a total, unexplained absence.

The flat shape is still accepted. One branch, and it means a future release that
stopped wrapping would degrade rather than lose PV entirely.

The reason the tests did not catch this is the more useful lesson. The Solcast
fake was written from a *human-readable transcription* of a diagnostics download
rather than from the raw action response, so it encoded the same assumption the
parser made and could only ever agree with it. A fixture derived from the code's
own expectations tests nothing. The fake now returns the wrapped shape with the
full live field set, including the fields Alpha EMS deliberately does not read --
because a fixture carrying only what the parser wants cannot catch a parser that
reads the wrong thing, and cannot show that unread fields stay unread.

### A setup-time reading is provisional

The first refresh happens during this entry's own setup, and refreshes are then
driven by the quarter-hour tick rather than an interval. Anything read at setup --
before the AlphaESS Modbus sensors have published, or before a consumed
integration has loaded -- therefore stood for up to fifteen minutes. That is what
made the beta.9 symptom look permanent, and it is also why the battery plan
reported a missing state of charge beside a live reading of 96 %.

A refresh now also runs on ``async_at_started``, which fires immediately when Home
Assistant is already running so a reload behaves like a cold boot. It uses
``async_refresh`` rather than ``async_request_refresh``: the requesting form is
debounced, and a startup refresh colliding with a user action inside the cooldown
would collapse the two -- with the survivor possibly being the one taken *before*
the user acted.

One consequence worth knowing: a reload now performs two refreshes rather than one,
so per-refresh tallies such as duplicate issuances double. Nothing is issued twice;
the same content fingerprint is simply recognised twice.

### Two instants, said out loud

Diagnostics mixes live probes with snapshots from the last refresh, and beta.9
printed a stale capability beside a live availability flag computed by a *different
rule*. The pair contradicted itself and there was nothing in the payload to say
why.

Now there is one definition of availability, the capability block is probed at
download time, the last refresh's capability is kept beside it under its own name,
and the refresh instant is published. An invariant test asserts the two cannot
disagree.

### Known open items — Phase 5

**Which selected site feeds which AlphaESS subsystem is unknown.** Solcast divides
a roof by orientation and AlphaESS divides it by electrical coupling, so equal
counts prove nothing. Membership is declared by the user and that is all that is
asked; the correspondence is recorded as unknown. Do not solve it by asking the
user, and do not solve it by inferring from capacities — the raw per-site
capacities are stored, so a later phase that finds a sound derivation can classify
retroactively.

**The per-site query path is implemented against the documented contract rather
than against an observed response.** The aggregate path is verified live; the
subset path is exercised only against a fake. Every snapshot records `query_mode`,
so a future disagreement between the two is attributable rather than mysterious.
Confirming it needs one read: per-site queries over a window already fetched as an
aggregate, comparing the sums. If the percentile bands do not agree,
`percentile_aggregation` stops being a formality.

**Forecast and measured production sit on different electrical boundaries** — DC
strings plus an AC meter on one side, an unstated boundary on the other. A
persistent difference between them is a conversion property of the installation.
Recorded, never corrected.

**The source can correct its own output in two ways**, dampening and actuals
blending, and both were off on the installation this was built against. Either
turning on means the series Alpha EMS reads is no longer raw, and a later adaptive
phase would then be learning on top of somebody else's learning. Both are in
provenance for exactly that reason.

`ForecastUncertainty` exists so a reserve can be sized from measured forecast
error rather than a guessed margin — note that its fields are `None` when there is
no evidence, and `None` means "no evidence", never "no error".

An adaptive phase should read the stored evidence through the same boundary, and
should check `model_version` and `model_params_hash` before pooling records: two
different values there describe two different models.

## Behaviour on HA restart, communication loss, fallback and missing plan

All protection here is the **volatile floor hold**: dispatch mode 2, power 0 and
the cutoff at the rounded reserve floor, renewed every `FLOOR_HOLD_RENEW_MINUTES`
by the physical tick. It is enforced in own mode, in `lp_missing`/fallback and
in the first cycles after an HA restart. Nothing persistent is written, and in
the off and trial modes nothing is written at all.

| Situation | Persistent / volatile | Source | Behaviour |
|---|---|---|---|
| HA restarts mid-dispatch | volatile | `_async_enforce_floor_hold` | The dispatch keeps running on the device; the first tick writes the hold again. |
| Missing plan row or fallback | volatile | `_async_enforce_floor_hold` | Holds at the floor; the reserve plan does not need an LP result. |
| Plan known before the first reserve decision (after an HA restart) | volatile | `_floor_hold_percent`, `_held_floor_percent` | The plan floor is then only the protection floor. The hold is never below the rounded emergency reserve once that is known. While the plan floor is missing (plan loading, or the reserve on with no decision or no plan discharge floor yet) a recorded hold keeps its floor (with no recorded hold, an active dispatch keeps its cutoff). Never below the read-back inverter cutoff. The cases are in `tests/test_floor_hold_restart_matrix.py`. |
| LP step not executed, or a run that has not armed, at or below the floor | volatile | `decide_lp_floor_hold`, `_run_owns_battery` | A step the frozen quarter decision does not execute (below the minimum delivery, a refused charge, a `hold` with reason `below_reserve`) counts as a hold step, and an admitted run without a run record commands nothing (its window still closed, or open with nothing commanded), so the hold is written; its open quarter does not keep the hold away either. The hold stays in memory until the run arms, so the run's start replaces it; an executable step or a run record keeps the hold away. The cases are in `tests/test_floor_hold_gap.py` and `tests/test_reserve_recovery_run.py`. |
| Admitted reserve-recovery run below the reserve, superseded by a newer plan | volatile | `align_with_decision`, `_recovery_quarter_open` | A newer plan that moved its own recovery row one quarter on decides `hold` / `below_reserve` for the open quarter. That hold vetoes letting the battery go lower, not the admitted run's frozen reserve-recovery charge, so the charge is commanded at the run's own clamped rate. Every other charge beside a hold is still dropped. If the run still commands nothing, the row above writes the hold. |
| HA or communication lost | volatile | device dead-man | **No persistent safety net exists.** The dispatch expires after its duration and the inverter returns to self-consumption. The only protection is the renewed hold up to that expiry. What the vendor does after that is unconfirmed. |
| Contact returns after expiry | volatile | `_async_renew_floor_hold` | The whole hold is written again at once. |
| Confirmed real outage | volatile | `_async_renew_floor_hold` | The cutoff falls to the protection floor. In the fake (which models an islanded inverter serving the house load in every mode, capped at `max_discharge_kw`) the reserve is then used down to that floor and not below. The hold never writes a discharge power. Real-inverter behaviour is unconfirmed. |

The scenarios are in `tests/test_emergency_dispatch_scenarios.py`, parametrised
over reserve off, on-not-raised and on-raised.

## Climate rooms in the diagnostics report

The top-level `climate_rooms` list has one entry per room (legacy airco units
included), taken from the read-only room shadow. It is an empty list when there
are no rooms. Nothing in it writes to a device. The field names are a contract:

- `room_id`: the room id.
- `source`: `configured` (rooms option) or `legacy_fallback` (legacy unit list).
- `stage`: the room stage (`off`, `shadow` or `active`).
- `computed`: true when the room's indoor temperature was readable and its
  comfort band was computed.
- `blocker`: why the room is not controlled, or null. One of `stage_off`,
  `no_outdoor_signal`, `no_indoor_signal`, `planning_off`, a room block reason,
  `control_off` or `stage_shadow`, in that priority.
- `comfort_band_c`: object with `min` and `max`, the comfort band in degrees
  Celsius for the current step (null values when not computed).
- `planned_kw`: planned electrical power; null when the room is not planned
  (blocker `planning_off`).
- `would_write`: whether the plan holds a command for the room; false while no
  per-room write outcome exists.
- `writes_sent`: number of writes sent for the room; 0 in the shadow.
- `settlement_7d`: shadow settlement of the room over the last 7 days, from the
  climate rows of the shadow log: `planned_kwh`, `measured_kwh`, `planned_eur`,
  `measured_eur`, `delta_eur` (measured minus planned), `days_with_coverage` and
  `reasons`. Measured is the room's energy meter (kWh delta per quarter) at the
  day's import price; planned is the executed plan load and exists only while
  airco planning is on (otherwise null with `planning_off`; there is no estimate
  and no extra solve). A room without a meter reports null and
  `no_energy_meter`, never 0. Only days with enough covered quarters count.
