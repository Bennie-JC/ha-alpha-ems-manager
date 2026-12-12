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
