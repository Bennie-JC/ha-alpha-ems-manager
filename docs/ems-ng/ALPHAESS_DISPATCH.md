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
| 0x0887 | Duration, `minutes * 60` | confirmed |
| 0x0882-0x0885, 0x0888-0x088A | Mode and further fields | unconfirmed |

## Modes

| Mode | Meaning | Power / cutoff honoured | Status |
|---|---|---|---|
| 2 | State of charge control: hold, charge, discharge, export | yes / yes | partly confirmed |
| 1 | Charge from PV only | unknown | partly confirmed |
| 3 | Not used | unknown | partly confirmed |
| 4, 5, 6, 7, 19 | Not used | unknown | unconfirmed |

The PV switch is not a mode: it combines with any mode. Only mode 2 is
executable (`CONTROL_EXECUTABLE_DISPATCH_MODES = {2}`).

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
a start arms nothing and the existing floor hold (mode 2 at zero) takes the
battery, and a running mode-1 run is stopped and cleaned up. After a mode-1
send the read-back also checks the PV field (on) and the power sign
(negative); a mismatch after the one retry stops the dispatch and cleans up.
The inverter's own discharge cutoff entity is only read, never written. A stop,
a cleanup and the floor hold (no non-zero power) stay sendable under the
PV-only intent whatever the flag says.
The PV switch off and curtail follow their own flag (`pv_switch_gate`): the
mode-1 flag plus the PV read-back. An unreadable read-back closes it, and so
does a recorded last PV command that differs from the read-back; with no
command history it does not close. It is always closed while the mode-1 flag is
closed. Unknown means refuse, and the mode-2-only behaviour stays.

- Transitions: PV-only charge and PV off never jump from or to discharge; they
  pass through hold, and the dwell applies.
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
