# Learning limits

Every learner in the EMS accepts a result only inside fixed bounds, or only after a
minimum amount of evidence. This page lists them in one place: the bound, where it comes
from, what the EMS does when the bound is not met, and whether the learned value survives a
restart. The values live in the named constants; `tests/test_docs_learning_limits.py`
checks that every module and constant named here still exists.

The **Source** column says whether a bound is physical (a limit of the hardware or the
physics), statistical (a minimum sample size or shrinkage), or a provisional engineering
choice that has not been calibrated against real installations. No bound here is an
installation measurement. Modules are relative to `custom_components/alpha_ems_manager/`;
constants are listed as `NAME`.

| Learner | Module | Constants | Bound or minimum evidence | Source | Fallback | Persistence |
| --- | --- | --- | --- | --- | --- | --- |
| Battery round trip | `ems/forecast/battery_learn.py` | `ROUND_TRIP_VISIBLE_RANGE`, `ROUND_TRIP_AC_RANGE`, `AC_SIDE_VISIBLE_BELOW`, `DEFAULT_INVERTER_EFFICIENCY`, `CHARGE_EFF_RANGE`, `DISCHARGE_EFF_RANGE`, `MIN_ACTIVE_QUARTERS`, `MIN_SPAN_DAYS`, `MIN_SWINGS` | Visible battery part (`eta_b`) accepted 0.70 to 0.995 (open interval, reason `at_bound`); composed AC round trip `eta_i**2 * eta_b` accepted 0.70 to 0.95 (open interval, reason `ac_out_of_range`); one-way efficiency clamped to 0.83 to 0.998; at least 500 active quarters over 7 days and 5 swings | Physical and datasheet based: a visible round trip at or beyond 99.5 % is implausible, not a measurement; hybrid inverters 95 to 97.6 % per conversion, LFP visible round trip 0.95 to 0.99, lead-acid 0.78 to 0.88 (public datasheets); one field analysis found about 0.98 on the battery side | Result rejected, confidence 0, the fixed fallback round trip (0.90) is used | Learned state in storage, restored on restart |
| Standby loss | `ems/forecast/battery_learn.py` | `STANDBY_W_RANGE`, `MIN_IDLE_QUARTERS` | 0 to 150 W; at least 200 idle quarters | Physical plausibility range for a home battery | Learned value rejected; the configured or default standby loss stays | Learned state in storage |
| Capacity | `ems/forecast/battery_learn.py` | `CAPACITY_FRAC_RANGE`, `CAPACITY_MAX_SPREAD_FRAC`, `CAPACITY_MIN_COVERAGE_SOC_DELTA`, `SWING_MIN_FRACTION` | 0.7 to 1.05 of the configured capacity; per-swing spread at most 15 %; swings cover at least 30 % of the SoC range | Provisional engineering limits, not calibrated | The configured capacity is kept; nothing is learned when evidence or spread fails | Learned state in storage |
| Load bias | `ems/forecast/load.py` | `ERROR_WINDOW`, `MIN_ERRORS_FOR_BAND`, `DRIFT_MIN_ERRORS`, `DRIFT_THRESHOLD`, `RATIO_OUTLIER_CLAMP`, `MIN_FORECAST_KWH` | Window of 672 errors; at least 96 errors for a band or drift check; ratio clamped to 0.25 to 4.0 | Statistical: one week of quarter-hour errors; clamp stops tiny forecasts giving huge ratios | Uncorrected forecast (bias 1.0) and no band | Error history in the learned state |
| Load components | `ems/forecast/load_components.py` | `MIN_CLEAN_DAYS`, `MIN_HEATING_DAYS`, `HEATING_BALANCE_C`, `OUTLIER_MAD_K`, `COMPONENT_BIAS_CLAMP`, `FALLBACK_NO_HISTORY` | At least 14 clean days and 3 heating days; outliers beyond 3 MAD; component bias clamped to 0.5 to 2.0 | Statistical (MAD outlier rule) plus a 16 C heating balance point | A reason code (`no_history`, `no_temperature`, `no_heating`) and the plain load forecast | Learned state in storage |
| PV correction per day part | `ems/forecast/pv.py` | `FACTOR_MIN`, `FACTOR_MAX`, `MIN_FORECAST_KWH`, `DEFAULT_ALPHA`, `DEFAULT_RHO`, `BUCKETS` | Factor per day part (morning, midday, afternoon) clamped to 0.5 to 1.5; forecast below 0.2 kWh ignored | Provisional clamp; smoothing constants are tuning defaults | Factor 1.0 (uncorrected PV forecast) | Factors in the learned state |
| Heat-pump COP | `ems/forecast/cop_learn.py` | `MIN_DEGREE_DAYS`, `MIN_ELECTRICITY_KWH`, `MIN_BIN_DAYS`, `MIN_BINS`, `SHRINK_K`, `GATE_MIN_BIN_DAYS`, `GATE_MIN_RUN_BINS` | 2 K bins; at least 3 days per bin and 3 bins to fit; the gate needs 10 days per bin over 4 contiguous bins | Statistical: shrinkage towards the default COP with a 20-day constant | Default heating and cooling COP | Samples and fit in the learned state |
| Weather error | `ems/forecast/weather_errors.py` | `MIN_PAIRS`, `SHRINK_K`, `BIAS_CLAMP_K`, `MAX_POINTS`, `ISSUE_CAP`, `BUCKETS` | At least 48 forecast and observation pairs; bias clamped to 3 K; 400 points kept | Statistical: sample size and shrinkage | No bias correction of the weather forecast | Error table merged with the previous one in storage |
| Airco room model (RC) | `ems_runtime/load_models.py`, `const.py` | `DEVICE_DEMAND_KEY`, `AIRCO_LEARNED_A_MIN`, `AIRCO_LEARNED_A_MAX`, `AIRCO_THERMAL_B` | Learned `a` accepted from 0.5 to 0.999 | Physical: below 0.5 the room loses over half its offset per step, 1 or more is unstable | Default thermal constants (`AIRCO_THERMAL_B` and its neighbours, estimates only) | Learned state in storage |
| Signatures and device demand | `ems/forecast/signature_roles.py`, `ems/forecast/device_demand.py` | `BASE_MAX_SLOPE_KWH_PER_K`, `BASE_SHRINK_DAYS`, `DEFAULT_PRIOR`, `MIN_DAYS`, `FULL_CONFIDENCE_DAYS` | Base slope at most 0.25 kWh per K; device demand needs 7 days, full confidence at 28 | Statistical: shrinkage over 30 days towards a prior; the slope cap is provisional | The zero prior (no signature); no device demand below 7 days | Learned state in storage |
| Challenger gate | `ems/forecast/challenger.py` | `REQUIRED_STREAK`, `MIN_SCORED_STEPS`, `MAX_PAUSE_DAYS` | 28 consecutive better days; at least 20 scored steps per day; a pause of more than 3 days resets | Conservative rule: switch only on sustained evidence | The champion forecaster stays active | `challenger` entry in the learned state |
| Learned emergency-reserve profile | `ems/emergency_reserve/learned.py` | `MIN_SAMPLES`, `FULL_CONFIDENCE_SAMPLES` | At least 3 samples; full confidence at 10 | Statistical minimum sample size; the result is advisory | No suggestion; the configured reserve applies. The inverter discharge cutoff is never touched | Outage profile in the learned state |
| Price forecast | `ems/forecast/price.py` | `PROFILE_DAYS`, `MIN_HISTORY_DAYS`, `SCALE_MIN`, `SCALE_MAX`, `SHRINK`, `BAND_LOW_Q`, `BAND_HIGH_Q` | 28 day profile; at least 7 days of history; scale clamped to 0.5 to 2.0; band from the 10th to 90th percentile | Statistical window; the clamp is provisional | No learned price forecast; known prices only | Not persisted: rebuilt from price history |
| Legacy day profile | `forecast.py`, `const.py` | `REASON_NO_HISTORY`, `REASON_INSUFFICIENT_MODEL_DAYS`, `MIN_DAY_COMPLETENESS`, `MIN_DAYS_FOR_DAY_TYPE`, `MIN_OBSERVATIONS_PER_WINDOW`, `TODAY_ADAPT_MIN_ELAPSED_SLOTS`, `TODAY_ADAPT_MIN_BASELINE_KWH` | Day counts only with 80 % valid data; day-type split needs 2 days; 2 observations per window; same-day adaptation after 8 quarters and 0.5 kWh | Provisional engineering choices | All-day statistics, then a reason code and no baseline | Rebuilt from the stored day records |
| Error trend | `ems/forecast/error_trend.py` | `MAX_WEEKS`, `MAX_DAYS`, `BIAS_MIN_EVIDENCE_DAYS`, `BIAS_MAX_STEP`, `BIAS_MAX_DEVIATION`, `BIAS_DEADBAND`, `BIAS_TTL_DAYS` | 12 weeks and 35 days kept (each day carries an optional basis tag; windows use only the current basis, the weekly list keeps all bases); bias needs 5 evidence days, moves at most 0.01 per step, stays within 0.15, deadband 0.01, expires after 14 days; with a classified flex role, load bias reports `reason: not_applied_by_design` instead of `below_minimum_evidence`, and that `bias_correction.load` entry carries `evidence_block: bias_evidence` plus a `note` saying the correction is not applied there by design; on that flex route a passive collector (`bias_evidence` in diagnostics, `BIAS_EVIDENCE_RETENTION` = 30 days kept) lists per closed day `eligible`, `forecast_share` and `bias_pct` of the base-load champion trend, with `applied: false`, `required_days: null` (no evidence target on the flex route), `status: not_applied_by_design`, `route_note: not applied by design (flex route)` and a `sign_convention` text (`bias_pct` = 100 x (forecast - actual) / actual, so positive means over-forecast): it never changes a factor or the LP series. On that route a second passive block `flex_bias_shadow` (30 rows kept) stores per closed day the issued LP total, the shadow total (shadow factor on the base part only, add-back unchanged, factor from strictly earlier evidence days), the target (actual base + add-back) and `improvement_kwh` (positive: the shadow was closer), with `applied: false`; kWh only, nothing is applied. Each row also carries a second, shadow-only estimate that ignores eligibility: `ratio_factor` is the pooled ratio of measured base load to LP base load over the previous `SHADOW_RATIO_WINDOW_DAYS` = 7 closed days, clamped to `[SHADOW_RATIO_MIN_FACTOR` = 0.5, 1.0]` (1.0 without prior rows), with `ratio_shadow_kwh` (= `ratio_factor` x `lp_base_kwh` + `addback_kwh`), `actual_base_kwh`, `lp_base_kwh`, `addback_kwh` and `day_type` (`weekend` or `workday`); the existing `factor` and gate do not use it. A third, faster shadow estimate uses the same pooled ratio over only the previous `SHADOW_FAST_WINDOW_DAYS` = 2 closed days (same clamp, 1.0 without prior rows): `ratio2_factor` and `ratio2_shadow_kwh` (= `ratio2_factor` x `lp_base_kwh` + `addback_kwh`); it never steers the forecast. Each row also carries an absence detector from measured base load: `absence_flag` (bool), `absence_days` (consecutive low days ending the day before) and `absence_ratio` (latest prior day's `actual_base_kwh / lp_base_kwh` relative to the baseline ratio, or `null`). The baseline is the pooled ratio of rows in the previous `ABSENCE_BASELINE_DAYS` = 28 days, leaving out the 2 most recent days and rows that are flagged (at least `ABSENCE_MIN_BASELINE_ROWS` = 5 rows, else no flag). The flag is set when both of the 2 most recent days are below `ABSENCE_RELATIVE_MAX` = 0.85 of the baseline and stays until the latest day is back at `ABSENCE_RELATIVE_RELEASE` = 0.93; it is shadow-only and changes no forecast, `factor`, `ratio_*` or `ratio2_*`. When the closed day has per-quarter data (stored as `base_quarters` pairs of `[lp_base, actual_base]` in the alignment row, kept out of the diagnostics `load_forecast_alignment` list), the row also carries `bias_raw_pct`, `bias_corrected_pct`, `wape_raw_pct`, `wape_corrected_pct` and `under_corrected_pct` (WAPE = 100 x sum of absolute errors / sum of measured; corrected uses `ratio_factor`; `under_corrected_pct` is positive when the corrected total is below the measured total; with the same per-quarter data the row also carries `ratio2_bias_corrected_pct`, `ratio2_wape_corrected_pct` and `ratio2_under_corrected_pct` for `ratio2_factor`, and there is no `ratio2` raw field: `bias_raw_pct` and `wape_raw_pct` are the shared raw baselines). A read-only `flex_bias_shadow.gate` verdict (`SHADOW_GATE_DAYS` = 7, `SHADOW_GATE_MAX_WORSE_KWH` = 0.5) reports `passed` after 7 consecutive calendar days with `improvement_kwh` above 0, `collecting` while fewer, and `blocked` when a day in the walk is worse than 0.5 kWh; a missing day, a zero or an unknown value resets the streak, and no option or code path reads the verdict. A read-only `flex_bias_shadow.promotion` block reports whether the ratio-corrected base series has earned activation: over the newest run of consecutive calendar days with the metric fields (capped at `PROMOTION_MIN_DAYS` = 7) it pools bias, WAPE (weighted by `actual_base_kwh`), `days_better` and `worst_under_pct`, and gives `criterion_met` with a `reason` (`collecting_days`, `missing_day_type`, `bias_too_high`, `wape_gain_too_small`, `too_few_days_better`, `under_forecast_risk` or `met`) against the echoed `thresholds` (`PROMOTION_MAX_ABS_BIAS_PCT` = 10, `PROMOTION_MIN_WAPE_GAIN_PP` = 5, `PROMOTION_MIN_DAYS_BETTER` = 5, `PROMOTION_MAX_UNDER_PCT` = 5); nothing reads it and nothing is activated automatically. `promotion.indicative_eur` (label `indicative, apportioned`) lists per promotion window day the stored `forecast_load` regret euro and an apportioned `saving_eur` (= euro x (1 - corrected error / raw error), daily-total base errors from the shadow row), plus `total_saving_eur`; days without an attribution (only the last 7 days are kept) give `null` and are skipped; it is not an exact counterfactual. A later activation must scale the base part only, because the LP series includes the add-back | Provisional bounds that keep an automatic correction small and reversible | `insufficient_evidence`; no correction applied | Trend and bias entries in the learned state |

### Battery round trip: how the bounds combine

- The visible battery part `eta_b` outside 0.70 to 0.995, on either side, is a measurement
  fault: confidence 0, reason `at_bound`.
- Only when nothing is known about the inverter (profile source `default`), a visible value
  below 0.90 is taken as measured on the AC side: the inverter efficiency counts as 1.0 and
  the value is kept. With a registry or voltage-class profile the known inverter efficiency
  is used, even below 0.90, so lead-acid on a known hybrid composes to its real AC range.
- Only the composed AC value decides acceptance, in the open interval 0.70 to 0.95. The
  lower bound covers lead-acid; the upper bound sits just above `0.976**2 * 0.99 = 0.943`.
  Outside it: confidence 0, reason `ac_out_of_range`.
- The estimate carries the reason (`rejected_reason`). The diagnostics and the efficiency
  sensor report it, with the rejected value (visible raw for `at_bound`, the composed value
  for `ac_out_of_range`); an estimate restored without the field falls back to the visible
  raw value.
- `estimate_windowed` feeds the daily battery learning job: it solves the round trip per closed 7-day window
  (`WINDOW_DAYS`) and takes the median of the newest 8 (`MAX_WINDOWS`). A window with fewer
  than 100 active quarters (`MIN_WINDOW_ACTIVE_QUARTERS`), a stored-energy swing below 2 kWh
  (`MIN_WINDOW_SWING_KWH`) or a visible value outside the range above is skipped and counted
  (`windows_skipped`, with the count per reason in `window_reject_reasons`; the valid count
  is `windows_valid`). With fewer than 4 valid windows (`MIN_VALID_WINDOWS`) there is no round
  trip: the stored round-trip fields are empty with confidence 0, never the whole-history
  value. Standby and capacity still come from the whole-history `estimate`. Confidence falls with fewer windows and a wider spread. It reacts more slowly to real
  ageing than a single fit.
- The configured efficiency (default 90 %) is the anchor. `resolve_efficiency` replaces it
  with a learned value only when the confidence is at least 0.5
  (`MIN_LEARNED_EFFICIENCY_CONFIDENCE`), at least 4 valid windows back it
  (`MIN_TRUSTED_WINDOWS`) and it lies inside the composed AC range. A proven value becomes
  the last trusted value; a later rejected or thin result falls back to it for at most 30
  days (`LAST_TRUSTED_MAX_AGE_DAYS`), then to the configured value. The resolution reports
  `source` (`override`, `learned`, `last_trusted`, `default`), `age_days` and
  `not_used_reason`. The daily learning job stores the last trusted value inside the
  `battery` section (`last_trusted`: value, confidence, day) and a rejected run never
  clears it; the planner and diagnostics resolve with it. Diagnostics show it under
  `battery_efficiency.resolved` (`source`, `confidence`, `last_trusted_age_days`).
- The bounds rest on public datasheets and one field analysis, not on a calibration. The
  tests run six synthetic installation profiles (`tests/fixtures/installation_profiles.py`).

No learner writes an inverter or battery setting. The inverter's own discharge cutoff is
never changed by any of them.

## Load double-count check (diagnostics)

`load_double_count_check` summarises the per-day rows of `load_forecast_alignment` into one
measured verdict. For each closed day the ratio `lp_over_actual_plus_addback` compares the
LP load with the realised base load plus the flex add-back. The block reports
`days_requested`, `days_valid` (rows with a ratio), `ratio_mean`, `ratio_median`, the
`tolerance` (1.0 +/- 0.05, tunable constant `DOUBLE_COUNT_TOLERANCE`), `verdict` and `reason`.
It also reports `days_needed` (the minimum of valid days), `rejections` (counts of closed days
without a ratio per reason: `no_actual`, `no_plan`, `immature_addback`,
`non_positive_denominator`), `dominant_rejection` (the most frequent reason, `null` when none)
and `provisional_verdict`: with 1 or 2 valid days the same median rule gives `consistent` or
`suspect` as a labelled provisional reading, otherwise `null`. `verdict` and `reason` never
change because of it; a provisional reading is diagnostics only and no control reads it.
`rejected_detail` lists the last 7 rejected days (newest last) as `day`, `reason` and, for
`no_actual` and `no_plan`, `quarters_planned` (plan quarters), `quarters_actual` (measured
quarters, `null` for an old accumulator), `quarters_overlap` (quarters on both sides), `needed`
(minimum overlap) and `n_expected` (quarters of the day). A day with `quarters_overlap` below
`needed` shows which side is short. Diagnostics only.

Coverage rule: a day gives a row when at least `ALIGNMENT_MIN_COVERAGE_QUARTERS` (88 of 96,
scaled to 85 of 92 and 92 of 100 on DST days) quarters are present in both the LP series and
the realised load, for example after a Home Assistant restart. LP, add-back, champion and
actual are summed over those shared quarters only. Each row reports `n_quarters`,
`n_expected`, `coverage` and `partial` (true when quarters are missing). A day below the
threshold gives no row. Partial rows count as valid rows.

- `unknown` with reason `insufficient_days`: fewer than `DOUBLE_COUNT_MIN_DAYS` (3) days
  have a ratio; the ratios are then null.
- `consistent`: the median ratio lies inside the tolerance.
- `suspect`: the median ratio lies outside the tolerance.

The verdict uses the median, so one outlier day cannot flip it; the mean is only reported.

The block also carries a nested `airco_in_base` verdict (share of airco energy in the EV-only
learned base against `AIRCO_IN_BASE_MIN_SHARE` = 0.05, at least 3 valid days), fed by the
read-only `learned_base_airco_shadow` block; see the diagnostics guide.
`suspect` states a measurement, not a cause. The check changes no limit, factor or forecast.

## Skipped flex add-back on immature learner buckets (diagnostics)

When flexible sub-meters (airco, boiler) are classified, the learner trains on base load
and the planner adds the role means back. A learner bucket with fewer than 8 samples
(neither the day-of-week nor the weekday/weekend bucket) still returns the uncorrected
total, which already contains those roles, so the add-back is skipped for such quarters.
Mature buckets keep the add-back unchanged.

`forecast_history.provenance.load_components.addback_skipped_immature` shows how often this
happens: `quarters` and `kwh` for the current plan (the add-back that was not added), and
`per_day`, a persistent counter per local day with the distinct quarters and kWh (a later
plan overwrites the same quarter, so a day never counts twice). The counter survives a
restart and a load-basis change and keeps the last 7 days.

## Load forecast metric (diagnostics)

`load_forecast_metric` names one leading consumption-forecast metric: the base load
(house load minus EV minus classified flex roles), because that series feeds the LP and the
bias correction. House load and grid import are context only. It reports windows of 7, 14
and 30 closed days (today is never included). A window with fewer than
`LOAD_METRIC_MIN_DAYS` (3) complete days is `unknown` with reason `insufficient_days`,
never an estimate. The issued champion is stored on the same base-load basis (classified
flex role means subtracted, floored at 0) and the window `bias_pct` is pooled: sum predicted
minus sum measured, over sum measured, across the closed days. Days stored before this
change stay on the old basis, so the first days mix both.

- `definition` names the one canonical bias definition (`house_load_without_ev_pooled`) and
  `definition_text` spells it out: predicted minus actual, pooled over the summed kWh, on
  house load without EV. The fixed boiler add-on is inside the compared forecast and the
  measured house load includes the boiler, so both sides hold it.
- `bias_pct` and `wape_pct` come from the same forecast-history days (house load without
  EV, `wape_basis`). A zero actual sum gives `unknown`.
- `base_load_bias_pct` and `quarters` come from the champion error trend (base load); this
  was the window `bias_pct` before. `base_load_bias_pct` is pooled (summed predicted minus
  summed measured, over summed measured) when the trend kept the measured sums of at least
  three days, else the quarter-weighted mean of the day percentages. `days` counts the
  closed days of the trend.
- `base_load_bias_pct` scores only quarters whose load-learner bucket was mature when the
  quarter was scored (decided before the quarter was learned, so the quarter that makes a
  bucket mature still counts as immature). `skipped_immature_quarters` reports the
  immature quarters that were left out, per window and at the top level (all closed days).
  A window that has closed days but no mature quarter reports `base_load_bias_pct: null`
  with `reason: no_mature_quarters`. This is observation only: the champion trend, the
  gate, the bias factors and the plan inputs are unchanged. Days stored before this change
  carry no maturity record, so right after the upgrade a window can say
  `insufficient_days` until enough new days exist.
- One definition, two blocks: `load_forecast_metric` (`bias_pct`) and the performance
  windows (`load_bias_pct`) use the same definition, `house_load_without_ev_pooled`, over the
  same forecast-history days, so the 7-day values are equal for the same history. Both carry
  the definition name. `base_load_bias_pct` is the other basis (champion error trend, base
  load) and is expected to differ from `bias_pct`; it is never the source of `bias_pct`.
- `cross_check` compares only the bias of both systems (`base_load_bias_pct` against `bias_pct`; `a_bias_pct`, `b_bias_pct`) over the days present in both
  (`overlap_days`, `delta_pp`). The bases differ (`basis_differs: true`), so a non-zero
  delta is expected and is informational: no status is derived from its size.
- `since_install` (`installed_version`, `started_at`, `quarters`, `bias_pct`, `mae_kwh`,
  `mae_pct_of_mean`, `status`) scores only champion quarters starting at or after
  `started_at`, the fixed start 2027-01-02 00:00 in the Home Assistant time zone, on flex
  and non-flex installs alike. The scored quarters are stored in the runtime store and
  survive a restart (`SINCE_INSTALL_MIN_QUARTERS` = 24 quarters, 6 h; at most 672 quarters
  kept). Below 24
  quarters `status` is `insufficient` (the figures are still reported), from 24 it is
  `ok`, and `unknown` (figures `null`) when `started_at` is missing.
- `gap_breakdown` makes the gap between the base-load bias and the house-load bias
  measurable (observe-only). The champion is the legacy baseline (EV removed only, so it
  still contains boiler and airco) scaled by the bucket correction, and it is scored
  against the base load. The block holds: `retention` (`in_memory_capped`) and
  `retention_cap_quarters` (192); `per_quarter` (champion and legacy total of the newest 16
  quarters still in memory, no actuals) with `per_quarter_total` (how many quarters are
  in memory, up to the cap); `per_day` (one entry per stored alignment day, up to 7:
  `champion_kwh`, `lp_load_kwh`, `addback_kwh`, `actual_base_kwh`, `bias_pct` and
  `quarters_skipped`; `champion_kwh` is `null` once the quarter left the store);
  `counters` (the learner buckets `buckets`, `at_clamp_low`, `at_clamp_high`, `immature`
  below `min_samples`, plus `quarters_skipped_total`); and `delta_pct_points` (mean
  `per_day` bias minus the house-load `b_bias_pct` of `cross_check`, `null` when either
  is missing).
- `shadow_base_native` scores a second, base-load-native issued series (observe-only,
  it never feeds the plan). Per quarter it is the issued legacy load minus the mean of
  each classified flexible role, floored at 0, recorded at issue time inside the load
  alignment state so it survives a restart. It reports `days`, `bias_pct` and
  `mae_kwh_per_day` against the actual base load over at most 7 closed days, with the
  champion's figures from the same days under `champion`. A day without a complete
  shadow series (or without flexible roles) is left out.

The block is read-only and changes no setting; it never touches the inverter's own 10 %
discharge cutoff or the reserve.

## Performance windows (diagnostics)

`performance_windows` reports ten KPIs over the 7, 14 and 30 closed days before today,
read from the stored finance day rows (no new storage; today is never included). Per window:
`days_requested`, `days_with_data` (days kept), `excluded_days` and `kpis`, each KPI with
`value`, `n_days`, `status` (`known`|`unknown`) and `reason`. Each window also carries
`settled_holds`, same shape, from the stored decision rows: `value` is `{count, total_eur}`
(sum of `settlement_eur` of the settled holds; each is a valuation on `settled_kwh`, which may be below `hold_kwh`, and `cash` is `false`; rows of schema 1 and 2 are uncapped). Days without a settled hold are not read as
0 EUR; with fewer than 3 such days the value is `None` with a reason. It is not one of the
ten KPIs.

- **Equal assumptions.** The reference day is the newest day of the window with
  `wear_rate_eur_per_dc_kwh`, `stored_value_rate_eur_kwh` and `efficiency_source` all present.
  A day that differs from it in any of the three, or lacks one, is excluded and counted in
  `excluded_days`. The reserve is not stored in the row and is not compared.
- **Minimum.** Fewer than 3 usable days gives `unknown`, a null `value` and a reason
  (`insufficient_days`, `insufficient_days_with_value`, `no_rows_in_window`,
  `no_reference_day`). A missing field is never counted as zero.
- `regret_eur_per_day`: mean of `missed_eur`. `execution_regret_eur_per_day`: mean of
  `missed_execution_eur`.
- `net_saving_after_wear_eur`: sum of `net_result_eur` (already after wear) over the days where
  `wear_eur` is also known.
- `recurring_cause`: the cause codes flagged by `recurring_faults` with the window as its
  parameter (default stays 7 days); `n_days` excludes days with an unknown cause.

- **Forecast-error KPIs** do not depend on the finance assumptions. `load_bias_pct` and
  `load_wape_pct` come from the forecast history (house load without EV, pooled over the closed
  days of the window), with the same definition as `load_forecast_metric`
  (`pooled_bias_pct`, `window_from_summaries`); each carries `definition`
  (`house_load_without_ev_pooled`). Their reasons are `insufficient_days`, `not_recorded` (no
  history rows) and `zero_actual` (the actual sum is 0). `pv_bias_pct` (sample-weighted mean of
  the daily bias) and `pv_wape_pct` (100 x sum of absolute error / sum of actual) still come from
  the champion error trend (`pv_correction`); a day stored before the sum of actuals was kept
  is not counted, and PV WAPE is `unknown` with `mixed_actuals` when a day carries an actual for
  only part of its samples, and with `zero_actual` when the actual sum is 0.
- `forecast_regret_share`: sum of `missed_forecast_eur` / sum of `missed_eur` over the equal-assumption
  days where both are present (a row without `missed_forecast_eur` is not counted; `zero_regret`
  when the sum of `missed_eur` is 0).
- `plan_execution_deviation` is always `unknown` with reason `not_recorded_per_day`: no per-day
  value is stored.
- Too few counted days gives `unknown` with `not_recorded` (none) or `insufficient_days`, never 0.

The block is read-only: it writes nothing and never touches the inverter's own 10 % discharge
cutoff or the reserve.

## Forecast-error records (storage only)

The champion error trend keeps, per day and per week, the sum of the actual kWh
and the number of samples that carried an actual, for load and PV. From them a
window reports `wape_pct` (100 x sum of absolute error / sum of actual). A window
reports it only when every sample in it carried an actual and the sum is above
zero; trend data stored before this record existed has no actual sum, so any
window that contains such a day reports `null` rather than a partial figure.

The finance day row also stores `missed_forecast_eur`, the forecast part of the
regret split (`missed_planning_eur` is the forecast plus the model threshold).
It stays empty, with the stored reason, when the split was not computed, and it
is in no sum and does not change whether a row is complete.

These records are information only. Nothing feeds back into dispatch, the bias
correction, the 10 % floor or the reserve.

## Planned boiler energy (storage only)

After each solve whose plan holds a boiler row, the day record of today and of
tomorrow stores the planned boiler kWh per quarter (`boiler_planned_kwh`, with
`boiler_planned_at`). The latest plan wins for a quarter until it has started;
from then on its value is frozen. Days of 92 and 100 quarters keep a list of
that length. A day without a boiler plan stores nothing, and a record written
before this field existed loads with the field empty. It is information only,
kept for a later planned versus measured comparison: nothing reads it back.
The same record also keeps `boiler_components`, the plan's energy split (`draw`,
`losses`, `heat_up`, `legionella_extra`, `element`, `heat_pump`, in kWh of
electricity) of the first solve of that day; an older record loads with it empty.
It is only exported in the boiler diagnostics and never enters a total.

## Boiler draw profile (planning)

The boiler planner no longer spreads the daily hot-water draw evenly over the
96 quarters. From the stored boiler role series (electric kWh per quarter) it
builds a profile per quarter of the local day: the mean per quarter over the
complete days (at least 90 % of the quarters read), smoothed over about three
hours and scaled so that one day sums to the learned daily draw. Days that
overlap a legionella run window are left out. With fewer than 7 complete days,
or without a learned or overridden daily demand, the draw stays flat. The
diagnostics block `boiler_plan.draw_profile` shows `source` (`learned` or
`flat`), `days_used`, `day_type` (`workday`, `weekend` or `pooled`, for the day
the plan starts on) and the daily total. The profile is learned per day type:
once at least 10 complete days of the same type (Saturday and Sunday count as
weekend, holidays as workdays) exist, that type uses only its own days; below
that it uses the pooled profile of all days, unchanged. The type is taken per
quarter step from its local date, so a plan that runs past midnight switches
profile there. There is no season factor. The electricity lags the draw (the tank
is heated after the use), so the profile is a proxy for when water is drawn;
the smoothing softens that lag but does not remove it.

## Legionella cycle energy (planning)

The shadow plan adds the electric energy of the device's own legionella run to
the due day. It used a fixed 1.6 kWh. Now the energy is learned: for each
recorded legionella run window the stored boiler role quarters (electric kWh)
inside the window are summed, and the median of the newest three complete
windows is used, clamped to 0.5 to 6 kWh. A window with a missing quarter is
not used. Without a complete window the planner keeps 1.6 kWh. The sum also
contains normal heating inside the window, so it is an upper estimate. The
value is stored in the learned state (`boiler_legionella_learned`). Nothing is
written to the boiler. The diagnostics block `boiler_legionella.extra_kwh`
shows `learned`, `default` and `used`.

## PV forecast-error report (offline, shadow)

`scripts/pv_error_report.py --data FILE [--out FILE]` prints the PV forecast error per day, per
quarter, per day part (morning, midday, afternoon via `bucket_of`) and per weather class
(`clear`, `cloudy`, `unknown`, from the actuals only by `classify_day`), plus the sum of
`missed_forecast_eur`. It reads a JSON file kept outside the repo and changes no behaviour:

```json
{"days": [{"day": "YYYY-MM-DD", "predicted": [0.0, 0.1], "actual": [0.0, 0.2],
           "status": ["valid", "valid"], "daylight": "01", "missed_forecast_eur": 0.12}]}
```

`predicted` is the stored snapshot field `p` (latest snapshot of the target day), `actual` and
`status` are the outcome fields `a` and `st`, `daylight` is the snapshot mask `d`, and
`missed_forecast_eur` comes from the finance day row (`null` is not counted as 0). Only `valid`
quarters are scored. The output holds aggregates only, hides groups of fewer than 3 days (`n<3`),
rejects entity-id-like strings, records the sha256 of the input, and `--out` refuses a path inside
a git tree.

### Skipping days whose stored plan was infeasible

Option `learning_skip_infeasible_plan_days` (advanced options page, default **off**). With it
on, a learner entry point that reads the stored regret split of a day skips that day when the
decision-day row of the same date has `planned_over_feasible` true. A missing row, a row of
schema below 6 or a flag that is not exactly true never excludes a day; stored rows are not
recomputed. Only the choice of learning evidence changes: the executed plan and all inverter
writes are untouched. `tests/test_learning_infeasible_plan_gate.py` pins which day-record keys
each entry point reads:

- `_advance_bias` (`ems_runtime/learned.py`): reads `regret`. Gated.
- `_collect_flex_evidence` (`ems_runtime/learned.py`): reads `regret`. Gated.
- `flex_shadow.promotion_status` (`ems/forecast/flex_shadow.py`): reads none of the day-record keys (only the shadow rows). Not gated.
- `load_promotion.promotion_status` (`ems/forecast/load_promotion.py`): reads none of the day-record keys (only the champion and challenger scores). Not gated.

The `days_without_regret` counter is unchanged by a skipped day, and `attribution` is not read
by any entry point.

### Skipping days with external-installation quarters

Option `learning_skip_external` (advanced options page, default **off**). The learners work on
whole days, so a day holding at least one quarter tagged `external_installation` (a restart,
install, update or reload disturbed it) is the unit that is skipped. With the option on,
`_advance_bias`, `_collect_flex_evidence`, the gate advance of the load challenger and the
error-trend recording (load and PV) skip such a day. With it off nothing changes; the days are
only counted in `bias_evidence.external_quarters`. The predicate is `is_external` in
`ems/insight/day_history.py`. The executed plan and all inverter writes are untouched.

## Boiler ambient temperature and water-band COP

The boiler model takes the ambient temperature around the tank from one helper
(`boiler_ambient_c` in `ems_runner.py`). A finite `coordinator.boiler_ambient_c` between
-30 and 45 °C wins; anything else falls back to the fixed 15 °C (`BOILER_AMBIENT_C`). No
option or sensor sets it yet, so today the fixed value applies. A warmer ambient lowers
the planned standing loss.

When the learned heat-up bands (`boiler_heatup_bands`) hold a value with confidence of at
least 0.5 for the band of the planning reference temperature (the middle of the boiler
band), the LP uses an effective COP per step: heat capacity per K divided by the learned
electric kWh per K, bounded to 1.0 to 4.5. A hotter band learns more kWh per K and so
gets a lower COP. Without such data the COP of the ambient temperature is used and the
plan is unchanged. The bounds are conservative on purpose: the COP research behind the
defaults was simulated, not measured. Mode: shadow.
