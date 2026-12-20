# Release notes 1.0.0-beta.87

Release on 1.0.0-beta.86 that makes the financial reserve hold more robust (it survives a restart and a spent plan-update budget, ignores small SoC drops and needs a minimum benefit), replaces the 14-day wear cliff with a smooth blend, adds boiler legionella planning and a Dutch boiler card, adds a daily performance comparison, corrects the load forecast per part of the day, and publishes more diagnostics (reserve decision log, read-back age, price cross-check, 2027 tariff gate).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. Nothing in this release is proven on the installation yet. The
gates are listed as evidence, not as pass: the full CI on the release PR decides pass.
Both runs are on the line head ade1497 and finished green (Nightly 22/22).

- Gate 7: evidence Nightly run 50685594382 on ade1497 (financial correctness: the financial hold, the daily performance comparison basis and the wear rate; tests/test_backup_reserve_writer.py, tests/test_financial_reserve_handover.py and the daily performance tests; the full CI on the release PR decides pass)
- Gate 8: evidence Nightly run 50685594382 on ade1497 (backup reserve writer: raise cap, restart restore, persisted write log and read-back refresh; tests/test_backup_reserve_writer.py; all synthetic; the full CI on the release PR decides pass)
- Gate 9: evidence Nightly run 50685594382 on ade1497 (diagnostics: reserve decision log, read-back age, SoC-capped financial target, price cross-check, 2027 tariff gate and legionella fields; tests/test_diagnostics.py and tests/test_diagnostics_ems.py; the full CI on the release PR decides pass)
- Gate 10: evidence Nightly run 50685594382 on ade1497 (regression: the tests listed under gates 7 to 9, the planner shift-without-wear pin and the load forecast tests; the full CI on the release PR decides pass)
- Gate 11: evidence Restart cycle run 50685601947 on ade1497 (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md)

## What changed

### Financial hold and backup reserve

- The combined raise cap (6 writes) limits a hold that returns inside the released window; plan updates are kept to 3 of the 6. (#3228, #3267)
- A small SoC drop is ignored when deciding whether to keep a hold. (#3267)
- A released hold can be restored when the plan-update budget is spent, and across an HA restart. (#3269)
- The raise is kept until the planned charge has SoC headroom to start; a zero-benefit charge with no headroom releases nothing and writes no reserve (pinned through the real step). (#3242, #3260)
- A minimum estimated benefit is required before a hold is released for a charge. (#3279)
- The per-write log `write_log_today` is persisted with the daily counters across an HA restart. (#3241)
- Diagnostics show the SoC-capped financial target; the floor(SoC) rule is pinned by regression tests. (#3244)
- After an HA restart the reserve level is proven right within one control round, never a fallback of 10. (#3264)
- The read-back is refreshed every 5 minutes and right after each write, and its age is published. (#3283)
- One reserve decision log in diagnostics: writes, financial decisions with benefit, refusals and charges not started. (#3282)

### Plan and quarter decision

- When a hold cannot be executed, the plan and the quarter decision state the executable action with a separate reason. (#3281)
- The steering status shows a separate `startup_check` status during the restart gate instead of `battery_recovering`. (#3220)
- After a dead-man stop, the legacy Force Charging arm is skipped cleanly instead of being planned and logging an ERROR. (#3245)

### Wear

- The cycles-per-year estimate is blended smoothly instead of the hard 14-day gate. (#3215)
- Wear diagnostics show why evidence days are not counted. (#3216)
- Test pin: shifting existing discharge in time carries no extra wear or round-trip loss. (#3262)

### Boiler

- One source of truth for boiler permission (`permit_boiler`); the legacy flag is retired. (#3243)
- Legionella: a real run is recognised, a persisted window list is kept and `next_due` is predicted. (#3246)
- Legionella: the tracker is backfilled from recorder statistics at start. (#3247)
- Legionella: the run's kWh is kept out of learned boiler demand. (#3248)
- Legionella: the run's extra energy is planned on its due day and shown in diagnostics. (#3265)
- Dutch boiler card on the dashboard with temperature, plan, legionella run and demand. (#3268)

### Forecast and daily performance

- Load forecast: the rest of the day is corrected from the actual load so far, per part of the day, and the plan is refreshed. (#3261)
- Daily performance: actual and hindsight optimum are compared on one cost basis (netting credit, wear, clamped export price). (#3229)
- Daily performance: fails loudly when the optimum is worse than the actual on the same basis. (#3230)
- Research test of the terminal battery value against known next-day prices. (#3259)

### Diagnostics and robustness

- Price cross-check also runs for the day the own price store leads, and publishes status, reason, maximum deviation and compared count. (#3280)
- Tariff gate diagnostics publish the planning basis for quarters past 31-12 and the missing and unconfirmed 2027 fields; a regression test pins that a plan crossing 31-12 with an incomplete profile plans only confirmed quarters and says so. (#3284, #3286)
- Role sub-meters without a usable power entity are reported instead of silently yielding no data. (#3271)
- The repeated EV charger unavailable warning after an HA restart is found and rate-limited. (#3285)
- Restart-cycle warm run: the short dead-man read-back is no longer judged "not applied" (root cause fixed). (#3221)

### Fixes after the first line runs

- Docs formatting of the terminal value review note. (#3288)
- The full-profile dashboard golden hash is repaired after the boiler card. (#3289)
- The SoC cap wins over the small-drop rule for the financial hold. (#3290)
- Diagnostics record why a financial hold was kept or a charge campaign did not start. (#3291)

### Tests only

- Dashboard e2e fails on "Entiteit niet gevonden" for profiles with and without boiler planning. (#3270)
- Reassert tests aligned with the combined raise cap.

## How to verify after installation

Not yet proven on the installation; these checks are for the first days after the install.

- The backup reserve diagnostics show the reserve decision log and the read-back age.
- After a restart the reserve level is correct within one control round and `write_log_today` is kept.
- The boiler card shows the legionella run and next due date when boiler planning is on.
- The tariff gate diagnostics list the missing and unconfirmed 2027 fields while the profile is incomplete.

## Safety

- Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer.
- The owner's 10 % inverter cutoff is not changed, lowered or overridden.

## Upgrade notes

No settings change. The legacy boiler permission flag is retired in favour of `permit_boiler`. Make a backup first: see [`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).
