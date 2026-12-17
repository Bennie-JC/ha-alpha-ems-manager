# Dispatch mode per situation

One row per situation. The selection is `dispatch.py:mode_for_situation`, which is
pure and never reads a price. Vendor reference:
<https://projects.hillviewlodge.ie/alphaess/#dispatch> (only part of the page has
been verified; everything else is labelled **unconfirmed**). That page is **NOT
official AlphaESS documentation**, and the official AlphaESS dispatch document
V1.2 is not in this repository, so only the community page is cited. The mode-1
semantics for a 0 W hold are unconfirmed on the device.

| Situation | Mode | Registers written | Persistent / volatile | Executable | Source |
|---|---|---|---|---|---|
| Hold (discharge does not pay; the house uses the grid) | 2 (1 for a PV-storing hold behind the mode-1 gate) | power 0, cutoff = floor, duration, PV switch on, enable last | volatile dispatch registers only | yes | vendor page, Mode 2 power / duration / cutoff |
| Grid charge | 2 | power negative, cutoff = charge ceiling, duration, PV switch on, enable last | volatile | yes | vendor page, Mode 2 |
| Discharge to the floor | 2 | power positive, cutoff = floor (never below), duration, PV switch on, enable last | volatile | yes | vendor page, Mode 2 |
| Self-consumption above the floor | normal mode (3 or 5) with bounded power | none selected | n/a | **no, unconfirmed** | vendor page lists Modes 3 and 5 as normal; bounded power in them is not proven by the fake |

### Hold situations

| Situation | Mode | Power | Cutoff |
|---|---|---|---|
| Full hold | 2 | 0 | floor |
| Hold and store PV | 1 only while the mode-1 gate is open and the SoC is above the mode-1 floor refusal, else 2 | 0 | floor |
| Normal self-consumption | no dispatch (normal mode) | n/a | n/a |
| Emergency reserve (the hold at the effective write floor) | 2 | 0 | effective write floor |

Fallback: with the gate closed, an unknown floor, an unreadable SoC, a SoC at or
below the refusal, or a hold that does not store PV, the hold is mode 2. Full
and reserve holds are always mode 2. Outage rule: no write limits discharge in
an outage and a hold stops at once; an outage never selects mode 1.

Other modes on the vendor page: 6 and 7 force charge at full power, 19 forbids
charge. None is executable in this release; `CONTROL_EXECUTABLE_DISPATCH_MODES`
stays `{2}` (mode 1 is sendable only behind the mode-1 gate, see above).

Notes:

- The cutoff SoC does not end a dispatch on its own (vendor behaviour as modelled
  by the test fake); the dispatch ends when its duration expires, so the hold is
  renewed before it lapses.
- No flash-backed register is written by any row.
- Reboot behaviour of the inverter itself is **unconfirmed**.
