# AlphaESS dispatch block and modes

Reference only: nothing here changes behaviour. The data lives in
`DISPATCH_MODE_MAP` (`alphaess_device.py`). Only registers 0x0881, 0x0886 and
0x0887 are confirmed in this repository. Everything else comes from external
pages (a community AlphaESS write-up, partly an evcc issue) and is
**unconfirmed**: the official PDF and the Open API were not checked.

## Register block 0x0880-0x088A (partly confirmed)

| Register | Meaning | Status |
|---|---|---|
| 0x0880 | Dispatch start; 0 = stop | partly confirmed |
| 0x0881 | Power, `32000 + W` (signed, negative charges) | confirmed |
| 0x0886 | Cutoff SoC, `percent / 0.392` | confirmed (scale: see below) |
| 0x0887 | Duration in seconds, `minutes * 60`; the only duration register this repository reads or writes (guard: `DISPATCH_TIME_REGISTER`) | confirmed (see note) |
| 0x0882-0x0885, 0x0888-0x088A | Mode and further fields | unconfirmed |

Note: an external page may describe the duration as a 32-bit value with a low
word at 0x0888. No docs, adapter code, fake inverter or captured snapshot in this
repository confirms that, so 0x0888 stays **unconfirmed** and nothing here treats
it as part of the duration. The write guard allows 0x0887 only.

## Modes

| Mode | Meaning | Power / cutoff honoured | Status |
|---|---|---|---|
| 2 | State of charge control: charge, discharge, export (real runs only, never a hold) | yes / yes | partly confirmed |
| 1 | Charge from PV only; used only for a real PV-only charge run (negative power) behind the mode-1 gate | yes / unknown | partly confirmed |
| 3 | Not used | unknown | partly confirmed |
| 4, 5, 6, 7, 19 | Not used | unknown | unconfirmed |

The PV switch is not a mode: it combines with any mode. Mode 2 is the only
statically executable mode (`CONTROL_EXECUTABLE_DISPATCH_MODES = {2}`). Mode 1
is sendable only while the mode-1 gate is open and the SoC is above the mode-1
floor refusal; in every other case it is refused and no dispatch is written.

Sources: the community dispatch page
<https://projects.hillviewlodge.ie/alphaess/#dispatch> is **NOT official
AlphaESS documentation**. The official AlphaESS dispatch document V1.2 is not in
this repository, so only the community page is cited. The mode-1 semantics for
a PV-only charge run are unconfirmed on the device.

## Hold via the backup reserve

A hold is never written through the dispatch. No dispatch hold exists: no mode 1
at 0 W, no mode 2 hold at the floor and no EMS-written substitute. `hold_executable()`
always returns False. Dispatch is used only for real charge, discharge and
PV-only charge runs, always with the dead-man.

A hold is enforced only by raising the inverter backup reserve through the
managed reserve writer (`backup_reserve.py`):

- `effective_reserve = max(emergency reserve, min(financial target, SoC))`,
  rounded and bounded to 10-100.
- There are at most 16 financial writes a day (15 plan slots, one kept for the restore), and a raise lasts at most 12 h.
- At or below the floor mode 1 is refused; the reserve raise covers the hold.

Outage and restart: a normal unload or restart keeps the raise
(`kept_on_unload`). Only disabling the entry releases it. The raise stays in the
inverter, and the inverter has no expiry timer of its own, so nothing lowers it
until the integration writes the release.

### What `hold_not_executable` means

The plan label `hold_not_executable` means that the hold is not executed via
dispatch. It is not an error. The quarter stays self-consumption.

## SoC scale

`CONTROL_CUTOFF_PERCENT_PER_BIT` is 0.392 in the repo. External sources say
0.4 %/bit (250 = 100 %). The difference is about 2 %. Decision: keep 0.392 and
treat the scale as uncertain until verified against the official PDF or the
Open API.

## Rules

- Never write the flash-backed registers repeatedly: charge/discharge periods,
  cutoff, 0x0800 and grid safety settings.
- 0x0800 is not honoured by dispatch, so the export limit is guarded in
  software.
- 0x0880 = 0 is the only stop. The inverter falls back to normal operation
  after the duration expires.

## Extended dispatch (gated)

Mode 1 (PV-only charge) is executable only while the mode-1 flag (`mode1_gate`)
is open. The flag needs the setup recogniser to say recognised, the helper
entities, and shadow evidence (the counter in `shadow_evidence.py`). The flag is
the only switch: there is no extra option. The `alphaess_extended_allowlist`
option is kept but no gate reads it.

With the flag open, a `pv_only_charge` row is armed and renewed in mode 1 with a
negative power, the mode label the select itself offers and the PV switch on
(never off on this path). Before every send and renewal (the refresh arm and
sustain, and the sixty-second tick) the floor guard reads
`max(rounded_write_floor_percent, read-back discharge cutoff)`; an unreadable
cutoff, SoC or write floor refuses. At or below that floor mode 1 is not sent:
a start arms nothing (the reserve raise covers the hold), and a running mode-1 run is stopped and cleaned up. After a mode-1
send the read-back also checks the PV field (on) and the power sign
(negative); a mismatch after the one retry stops the dispatch and cleans up.
The inverter's own discharge cutoff entity is only read, never written. A stop,
a cleanup stays sendable under the
PV-only intent whatever the flag says.
The PV switch off and curtail follow their own flag (`pv_switch_gate`): the
mode-1 flag plus the PV read-back. An unreadable read-back closes it, and so
does a recorded last PV command that differs from the read-back; with no
command history it does not close. It is always closed while the mode-1 flag is
closed. Unknown means refuse, and the mode-2-only behaviour stays.

- Transitions: PV-only charge never jumps from or to discharge; it passes
  through hold, and the dwell applies. No PV-off command is written; only a
  leftover claim is released by switching PV on.
- Limits: charge and discharge power, SoC window, AC power and export limit are
  checked on the plan; the cutoff rounds in the safe direction.
- Restore: stop (enable off), then, after the readback, cleanup with the PV
  switch on. The same path serves window end, an error and communication loss.
- **Not available:** battery temperature is neither read nor enforced here.
- **Current limits, not yet used:** the standard configuration provides read-only
  BMS max charge current and max discharge current sensors (unit A; the unit is
  not confirmed on every firmware). They are neither read nor enforced here.
  Converting a current to a power needs a voltage source. Which source to use is
  an open design choice, left to the charge-power learning work, which also
  covers learning the feasible charge power.

Covered by `tests/test_alphaess_extended_dispatch.py`.

## Dead-man decision table (issue #3017)

Every dispatch writer takes its duration from one choice point
(`_deadman_minutes`). The decision rule: keep one simple financial dead-man,
remove only what serves the hold alone. When in doubt, keep and record why.
Result: all four lines are used by financial runs, so none was removed.

| Line | Decision | Evidence |
|---|---|---|
| `DISPATCH_DEADMAN_MINUTES=(3.0, 2.5)` and the 60 s renewal alternation (`alphaess_device.py`, `dispatch.py` `deadman_minutes`) | Keep | `_duration_to_command` feeds it to every live financial arm and re-arm (`CONTROL_LIVE_DISPATCH_INTENTS`). The vendor automation fires on a state change of the duration helper, so writing the same value twice re-arms nothing; the alternation is needed by financial runs too, not only the hold. Covered by `tests/test_deadman_rearm_alternation.py` and `tests/test_dispatch_deadman_short.py`. |
| `LEGACY_DISPATCH_DEADMAN_MINUTES=(20, 25)` and `is_own_deadman_minutes` | Keep | `is_own_deadman_minutes` is part of the ownership evidence of a financial run (`coordinator.py` duration verdict). A financial run armed before an upgrade still carries 20 or 25 minutes and must stay recognised and stoppable. Never written any more. Covered by `test_legacy_20_and_25_minutes_are_recognised_as_own`. |
| `DEADMAN_FALLBACK_MINUTES=(5.0, 10.0)`, `_deadman_review`, `_deadman_not_applied` | Keep | The vendor helper is an input_number with step 5, so 3.0/2.5 needs a verified read-back. Since D-0387 no run is armed, renewed or kept while the fallback is active: a run start is refused and a running run is stopped at once with `deadman_not_short`, and no run is written in dispatch mode 1.  Diagnostics `deadman_fallback_active` and `deadman_rule` follow this rule and stay. Option `deadman_review_after_stop_guard` (default on): the review discards a pending short write without a verdict once a rest-value write (`CONTROL_MIN_DURATION_MINUTES`) followed it or the dispatch is no longer active, so a correct stop is not read as a refused short timer; a short timer ignored while the dispatch is active still enters the fallback. Covered by `tests/test_dispatch_deadman_fallback.py` and `tests/test_deadman_review_after_stop.py`. |
| `FLOOR_HOLD_RENEW_*` constants | Keep | Only the renewal timing constants remain; `_async_renew_floor_hold` is gone with the dispatch hold. The dead-man minutes stay above this renewal interval, and a financial run renews through the normal 60 s run tick. |

Guards unchanged: the dispatch time never goes below `DISPATCH_TIME_MIN_SECONDS`,
the cutoff stays `max(wanted, inverter cutoff)`, and registers 0x0712 and 0x084F
are never written. A charge start and a discharge start both write a
self-expiring duration (`test_a_financial_start_writes_a_duration_that_expires_on_its_own`).

## Refused starts (`start_refused` gap records, #4806)

Every refusal of the start branch (`deadman_not_short` first, then the other reasons of
`_start_refusal_reason` and the Mode 1 floor refusal) files one `start_refused` record in
`dispatch_gap_records`: `kind`, `at`, `reason`, `explanation`, `quarter_start`; once per quarter and
reason. Record only: no register write and no plan row changes.
