# Release notes 1.0.0-beta.72

Feature and fix release on top of 1.0.0-beta.71. It carries what is merged on the beta.72 programme branch: a reserve that is enforced physically after a restart and when idle, one shared export rule, options steps that keep stored settings, a winter reserve that reaches the planner per step, derived wear cost with an export margin, and netting and tariff fixes. The per-change list is in [`CHANGELOG.md`](../../CHANGELOG.md). The evidence per gate point is in [`RELEASE_GATE_BETA72.md`](RELEASE_GATE_BETA72.md).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Release type

Publish beta.72 as a full release: `release.yml` is dispatched with the input `prerelease=false`. The workflow itself is unchanged.

## Highlights

- Reserve: plan and battery commands wait until the reserve attempt after a restart has completed; a 0 kW floor hold is written when the LP command is unknown and SoC is within the re-arm margin of the floor; the manual minimum SoC no longer lowers the floor while the automatic reserve is on; LP, projection, battery plan and command floor read one resolved floor.
- Export: one shared rule closes the planner's battery export for any closed gate reason; the extended dispatch gate needs no shadow evidence in active mode; execution refuses a `net_export` while the gate is closed.
- Options: every options step keeps stored values and API keys when a field is absent, with an explicit clear checkbox and a guard that never stores the redaction marker.
- Winter reserve: the season level is passed to the sizer and per LP step, and a change of the season level of the current step triggers a re-plan with a dwell against flapping.
- Wear and export margin: the wear cost can be derived from investment, warranty cycles and residual value and is charged once per cycle; a documented export margin and a capped forecast-uncertainty margin apply to battery-sourced export only, so self-consumption wins ties.
- Netting and tariffs: planned export consumes the netting headroom; the 2026 feed-in and purchase markup of one supplier have one consistent VAT basis.
- Netting: a partial year ledger gives headroom 0, so export is valued at the feed-in price (#2578). `insight.year_totals` names the reason per import and export meter (#2579). New optional setting `netting_ytd_balance_kwh` (year-to-date netting balance in kWh): used only when the statistics are missing and only in 2026 (#2580).
- Own run: a running `net_export` run stops when the reserve rises above its volatile cutoff and the floor hold takes over; a lowered floor never changes a running run (#2544).
- Campaign: the live status shows the measured battery-side campaign total (`campaign_battery_kwh`, `campaign_battery_measurable`, lifecycle mark `battery_kwh`) (#2576); the booking report is judged on the battery side (`booked_battery_kwh`, `basis`) (#2577).
- New diagnostics fields: `plan_execution.hold_divergence` (per-day count of plan and reality divergence in quarters without a battery command, #2482) and `wear_cost.time_bound` (equivalent full cycles per year against the time-bound warranty limit; display and flag only, #2559).
- Tool: offline `tools/daily_performance.py` compares planned and actual net cost per 24 h window with the hindsight optimum (#2557, #2558; `docs/DAILY_PERFORMANCE.md`).
- Repair: stale tests after integration were fixed (#2610); no behaviour change.
- Planning: quarters without a battery command are planned as natural self-consumption.
- Diagnostics: `emergency_reserve.floor_hold` block, configured minimum, inverter cutoff and binding value reported separately, a `wear_cost` block, per-quarter measured throughput, and the dashboard state.
- Dashboard: the `dashboard_modified` repair is removed and stale ones are cleared at setup; cards are not created for sensors that deliberately do not exist.
- Wear correction: defaults of 11000 EUR investment, 10000 warranty cycles and residual value 0 % give about 0.0241 EUR per kWh throughput, counted once per cycle; the stored option is only a floor; `parameter_provenance.wear` and `wear_cost` name the source, the floor and the warranty terms; a learned usage ratio feeds every wear reader; a calendar-ageing report shows the expected remaining life (the calendar share 0.3 is an assumption) (#2621, #2622, #2620, #2623, #2624, #2635, #2638, #2643).
- Netting headroom: a pure resolver is wired into the runner and bridge, a settlement period start option exists, and diagnostics show source, period, reliability and fallback (#2667, #2668, #2669, #2670, #2646).
- Prices: `PriceWatch` replans on a new price day or a corrected price, with one retry after the remaining wait; `price.watch` and `plan.last_replan` in diagnostics; `next_day_available` per target day; a missing current quarter names its own reason (#2658, #2659, #2660, #2661, #2662, #2663, #2664).
- 2027 supplier terms: registry terms with sources, a quoted-value check for a confirmed statutory year, a generic completeness test, a daily next-year status check in diagnostics and a dashboard card while tariffs are unconfirmed (#2640, #2647, #2648, #2649, #2650, #2651, #2652, #2653, #2654).
- No Home Assistant notifications: the registry-update and tariff-notice repair issues are removed (#2655, #2656).
- Floor hold: arms on an SoC change inside the margin (#2677); an explicit LP hold row is executed, and a hold that is not executed is shown as `self_consume` (#2627, #2628, #2629, #2630, #2631, #2634, #2636). Winter window option and winter-season diagnostics (#2615, #2616, #2617, #2618, #2619, #2637, #2639).
- CI repairs: tests only, plus a None guard (PRs #2713, #2714).

## Installer settings

Wear options (synthetic tests only; no practice evidence yet):

- `battery_investment_eur` (economics step): installation investment in EUR; empty means 11000.
- `battery_warranty_cycles` (economics step): warranty cycles; empty means 10000.
- `battery_residual_value_percent` (economics step): residual value in percent; the default is 0.
- `battery_capacity_kwh` (battery step): usable DC capacity of the battery in kWh.
- `battery_throughput_cost_eur_per_kwh` (advanced step): a floor only. The plan uses `max(derived, floor)`; a stored 0 has no effect and clearing returns to the derived value. A stored legacy 0.005 is removed by the migration.

## Merged PRs and issues

- PR #2713: no issue
- PR #2714: no issue
- PR #2703: #2621
- PR #2710: #2623
- PR #2712: #2643
- PR #2705: #2662
- PR #2711: #2635
- PR #2707: no issue
- PR #2708: #2638
- PR #2709: no issue
- PR #2706: #2654
- PR #2704: #2670
- PR #2698: #2622
- PR #2702: #2651
- PR #2701: #2652
- PR #2700: #2669
- PR #2697: #2661
- PR #2699: no issue
- PR #2681: #2647
- PR #2692: #2653
- PR #2696: #2634
- PR #2683: #2660
- PR #2695: #2631
- PR #2693: #2677
- PR #2691: no issue
- PR #2694: #2646
- PR #2690: #2664
- PR #2688: no issue
- PR #2679: #2621
- PR #2685: #2667
- PR #2689: #2668
- PR #2687: #2658
- PR #2686: #2656
- PR #2684: #2636
- PR #2680: #2619
- PR #2682: #2630
- PR #2678: #2618
- PR #2676: #2640
- PR #2675: #2660
- PR #2674: #2617
- PR #2673: #2659
- PR #2672: #2648
- PR #2671: #2649
- PR #2657: #2639
- PR #2666: #2650
- PR #2665: #2629
- PR #2645: no issue
- PR #2644: #2637
- PR #2642: #2628
- PR #2633: #2627
- PR #2632: #2620
- PR #2626: #2616
- PR #2625: #2615
- PR #2614: no issue
- PR #2613: no issue
- PR #2612: #2580
- PR #2607: #2576
- PR #2610: no issue
- PR #2611: #2571
- PR #2609: #2557, #2558
- PR #2608: #2544
- PR #2606: #2578, #2579
- PR #2605: #2559
- PR #2604: no issue
- PR #2603: #2482
- PR #2601: #2571
- PR #2599: #2553
- PR #2600: #2526
- PR #2598: #2542
- PR #2597: #2552
- PR #2592: #2481, #2483
- PR #2596: #2594, #2595
- PR #2593: #2525
- PR #2591: #2498
- PR #2590: #2538
- PR #2589: #2497
- PR #2587: #2494, #2496
- PR #2588: #2524
- PR #2586: #2507
- PR #2585: #2479, #2480
- PR #2584: #2523
- PR #2583: #2506
- PR #2582: #2495
- PR #2581: #2505
- PR #2575: #2493
- PR #2573: #2504
- PR #2574: #2550
- PR #2572: #2519
- PR #2570: #2521
- PR #2569: #2534
- PR #2568: #2551
- PR #2567: #2545
- PR #2563: #2535
- PR #2565: #2520
- PR #2566: #2539
- PR #2564: #2518
- PR #2560: #2543
- PR #2561: #2540
- PR #2556: #2515, #2516
- PR #2562: #2536
- PR #2555: #2527, #2530
- PR #2554: #2517
- PR #2549: #2533
- PR #2548: #2528, #2531
- PR #2547: #2541
- PR #2546: #2529
- PR #2514: #2501, #2502
- PR #2522: #2508, #2509, #2510
- PR #2513: #2503
- PR #2512: #2499
- PR #2511: #2500
- PR #2491: #2484
- PR #2492: #2485
- PR #2490: #2486
- Also referenced without being closed: #2641 (CI image pull retry, PR #2645), #2655 (PR #2691), #2663 (PR #2690).

The same index is in [`CHANGELOG.md`](../../CHANGELOG.md).

## Upgrade notes

- No manual action is needed. `netting_ytd_balance_kwh` is optional and empty by default. Check the wear settings above if you had changed them.
- The inverter's own discharge cutoff is never written, changed or lowered. It is only read.

## Gate evidence

- Per gate point: [`RELEASE_GATE_BETA72.md`](RELEASE_GATE_BETA72.md). Practice evidence is collected after installation and is not yet observed.
- All tests use synthetic values. Each gate item lists the reference "CI: workflow CI run 49946248426 on f636789"; the outcome of that run is not claimed here.
