# Dispatch mode per situation

One row per situation. The selection is `dispatch.py:mode_for_situation`, which is
pure and never reads a price. Vendor reference:
<https://projects.hillviewlodge.ie/alphaess/#dispatch> (only part of the page has
been verified; everything else is labelled **unconfirmed**).

| Situation | Mode | Registers written | Persistent / volatile | Executable | Source |
|---|---|---|---|---|---|
| Hold (discharge does not pay; the house uses the grid) | 2 | power 0, cutoff = floor, duration, PV switch on, enable last | volatile dispatch registers only | yes | vendor page, Mode 2 power / duration / cutoff |
| Grid charge | 2 | power negative, cutoff = charge ceiling, duration, PV switch on, enable last | volatile | yes | vendor page, Mode 2 |
| Discharge to the floor | 2 | power positive, cutoff = floor (never below), duration, PV switch on, enable last | volatile | yes | vendor page, Mode 2 |
| Self-consumption above the floor | normal mode (3 or 5) with bounded power | none selected | n/a | **no, unconfirmed** | vendor page lists Modes 3 and 5 as normal; bounded power in them is not proven by the fake |

Other modes on the vendor page: 6 and 7 force charge at full power, 19 forbids
charge. None is executable in this release; `CONTROL_EXECUTABLE_DISPATCH_MODES`
stays `{2}`.

Notes:

- The cutoff SoC does not end a dispatch on its own (vendor behaviour as modelled
  by the test fake); the dispatch ends when its duration expires, so the hold is
  renewed before it lapses.
- No flash-backed register is written by any row.
- Reboot behaviour of the inverter itself is **unconfirmed**.
