🇳🇱 [Nederlands](../nl/emergency-reserve.md) | 🇬🇧 **English**

# Emergency backup reserve

An optional feature for homes where the battery can power the house during a grid outage.
When enabled, Alpha EMS holds back part of the battery as an **emergency reserve** that
grows with the risk of a power cut and is released again when the risk has passed.

The feature is **off by default**. Nothing in this page changes behaviour until you enable
it in the options (**Emergency backup reserve** page, menu entry *Emergency power: reserve*).

## Three different limits

| Limit | What it is | Who sets it |
|---|---|---|
| **Physical floor** | The lowest state of charge the battery or inverter allows | The hardware and your safety settings |
| **Economic reserve** | Energy kept for the coming evening because it is worth more than selling now ([the reserve](how-it-works.md#the-reserve)) | The planner, from prices and forecasts |
| **Emergency reserve** | Energy kept so the house can ride out a grid outage | This feature, from the risk level |

They are separate on purpose. The planner never goes below the physical floor, and it keeps
the larger of the economic and the emergency reserve; they are not added together.

When the emergency reserve is enabled it **replaces the manual minimum reserve** (the
minimum state of charge on the Battery planning page). The **physical safety limits of the
battery stay in force** in all cases.

## Risk levels and default targets

The risk level decides the target state of charge. Defaults (all configurable):

| Level | When | Default target |
|---|---|---|
| Normal | No elevated risk | 30 % |
| Winter | Mean forecast outdoor temperature below 5 °C | 40 % |
| Elevated | Wind, storm, thunderstorm or ice warning, or an unplanned outage ongoing | 60 % |
| Storm | Severe weather warning | 80 % |
| Announced | A planned interruption of the grid that starts within 48 hours or is ongoing | 100 % |

The highest applicable level wins. Raising the level is immediate; lowering waits until the
risk window has ended plus a minimum dwell time of two hours, so the reserve does not
flap.

### How much is actually reserved

The target is a floor, not a ceiling. The EMS sizes the reserve from the energy the
house is expected to need during the risk window (default: about 4 hours when no window is
known), limited by your critical load and backup maximum power when you entered them. It
**never reserves less than the target of the current level**: expected load can raise the
reserve above that target (up to your maximum SoC), never below it.

One explicit owner option changes this: **Lower reserve below level target on load**
(off by default, also for existing installations). When on, the reserve follows the expected
load even when that is lower than the level target, so it lowers the emergency reserve below the
level target. It never goes below the physical floor or your inverter's own discharge cutoff, which
the EMS does not change. Diagnostics show `emergency_reserve.load_below_target_allowed`.

### Written values and the daily bound

The EMS writes the inverter's backup reserve (the "UPS Reserve" setting, 1 % scale) only
through its managed writer. Emergency and restore writes use the resolved level (30, 40, 60,
80 or 100 %, raised to your inverter's discharge cutoff when that is higher). Financial hold
writes use `floor(min(target, SoC))`, so values such as 72, 92, 98 or 99 % are **intended**:
the reserve is rounded down so it never sits above the state of charge and never makes the
inverter charge from the grid. With the option `financial_cap_reserve_at_soc` (default on) the
level is clamped once more to `floor(SoC)` with the SoC read at the moment of the write, so a
pending or restored raise decided at a higher SoC never sits above the battery; a planned
charge row that targets the level keeps its protection write, and the level never goes below
the emergency level. No value below 10 % is ever written. The emergency path makes at most 6
writes per day (the counter survives restarts), at least 15 minutes apart. Financial plan
writes have their own budget of 16 per day (15 plan slots, one kept for the restore) and
financial raises and re-asserts together stay within 16 per day.

### Without backup

If you switch **Battery has backup (EPS) output** off, the battery cannot power the house
in an outage, so there is nothing to hold back for. The sensors still show the risk, but
no emergency reserve is applied and the backup duration is unavailable.

## Sources

| Source | What it gives | What leaves your home |
|---|---|---|
| KNMI / MeteoAlarm warning feed (keyless) | Weather warnings | Nothing personal; your location is matched **locally** against the warning areas |
| KNMI Open Data (optional personal key) | Fallback for the weather warnings | Only the request with your own key |
| Liander open outage feed | Planned and unplanned outages | Only the 4-digit postcode |
| Home Assistant calendar | Announced interruptions you add yourself | Nothing |

Other grid operators do not publish a machine-readable outage feed. For them, choose the
operator in the options and add the announcement as an event in a Home Assistant
calendar; select that calendar in the same form.

### Stale or unavailable sources

Every source reports a status, its last fetch time and a detail text, shown on the
**Emergency sources healthy** sensor. A source that is stale or unavailable keeps counting
for twice its normal freshness window. After that it is dropped and the reason names the
source (for example `stale_source:<name>`, or `source_unavailable:<name>` when it never succeeded), so a failing feed never silently looks like
"no risk". The season-based level (normal or winter) always remains as a floor of the risk: before and after a risk window the sizer keeps the season target (winter on a mean forecast below 5 °C), not the normal one. The season is decided per LP step: each quarter uses the mean forecast temperature of the 24 h from its own start, so a cold night after a mild day gets the winter target for the steps it affects. A step without temperature data uses the horizon mean; without any forecast the season stays normal. Inside a risk window the higher floor of the risk level and the step season applies.


When the season level of the current step differs from the level the plan in use was solved with, the planner re-plans straight away instead of waiting for the next normal plan round (trigger `season`). This happens at most once per dwell period (2 hours), so a temperature that oscillates around 5 °C cannot cause a stream of solves. The plan in use stays valid until the new solve lands, and nothing happens while the reserve is off.

A source that is unavailable, stale or expired is shown in the reason code and in `unavailable_sources`. It is a health label. It never raises the level and never raises the percentage; the percentage is explained by `percent_basis`.

The `emergency_reserve` diagnostics section has three keys for this:

| Key | Meaning |
|---|---|
| `percent_basis` | Why `percent` (the floor of the first planning step) has its value: `target` (the level target), `load` (the expected load over the risk window needs more than the target), `floor` (the physical floor) or `cap` (your maximum SoC). `null` for a decision that predates the field. |
| `reason_kind` | `source_status` when the reason code is `source_unavailable:*` or `stale_source:*`, otherwise `risk`. |
| `unavailable_sources` | Sorted names of the sources that are stale, unavailable or in error (names only). |
| `soc_below_step_floor` | `true` when the SoC is below the current step floor (the floor of the first planning step, `percent`), `false` when at or above it. `null` when no measurement exists (reserve off, or a decision without one). |
| `soc_below_level_target` | The same against the level target of the current risk level. The step floor equals the level target unless expected load raises it, so below the target is below the floor. |
| `minutes_below` | Minutes the SoC has been below the step floor. Taken from the differences between consecutive tick times; reset to 0 when the SoC is at or above the floor. `null` without a measurement. |
| `minutes_below_level_target` | The same counter against the level target. |
| `last_at_or_above_step_floor` | Tick time (ISO) of the last tick at or above the step floor; `null` when none was seen or without a measurement. |

## Configuration fields

All fields are on the **Emergency backup reserve** options page (menu entry *Emergency power: reserve*); see also
[Configuration](configuration.md#emergency-backup-reserve).

| Field | Meaning |
|---|---|
| Enable the emergency reserve | Master switch (default off) |
| Battery has backup (EPS) output | Whether the battery can power the house in an outage |
| Backup maximum power | Optional, kW; caps the energy the reserve is sized for |
| Critical load | Optional, kW; the load you want to keep powered |
| Latitude / Longitude | Default to the Home Assistant home location; stay on this installation |
| Postcode (PC4) | Optional, 4 digits only; used for the outage feed |
| Grid operator | None, Liander, Stedin, Enexis, Westland, Coteq, Rendo or other |
| KNMI API key | Optional fallback key; stored on this installation only |
| Calendar | Optional Home Assistant calendar with announced interruptions |
| Targets (normal, winter, elevated, storm, announced) | Whole percentages, defaults 30 / 40 / 60 / 80 / 100 |

Targets must not decrease from normal up to announced; otherwise the form shows an error.

### Keeping a raise through an adjacent hold

With the option `financial_keep_adjacent_hold` (off by default), a financial raise is not ended when the plan row covering now is not a hold but the plan holds again within the next quarter. The raise stays at its level, so no end write is spent and no 15-minute interval wait delays the next raise. The kept raise still ends at the 12-hour limit, when the SoC falls below the raised level, or when a discharge row comes first. A next hold more than one quarter away ends the raise as before. The writer gates (15 minutes apart, daily cap, last-slot rule) and the 10 % inverter cutoff are untouched.

## Sensors

Eight optional sensors show the state of the feature. Entity ids below use the placeholder
`sensor.<device>_<key>`; see [Finding your entity ids](dashboard.md#finding-your-entity-ids).

| Key | What it shows |
|---|---|
| `emergency_reserve_percent` | Current reserve, % |
| `emergency_reserve_kwh` | Current reserve, kWh |
| `emergency_backup_hours` | Hours the energy held in the reserve (`emergency_reserve_kwh`) carries the expected load, whatever the current charge. Attribute `usable_reserve_hours` counts only the part above the 10 % owner protection floor |
| `emergency_reserve_reason` | Risk level and reason (attributes: level, reason code, window, next change time and reason) |
| `emergency_weather_warnings` | Number of active warnings (attributes list them) |
| `emergency_interruptions` | Number of known interruptions (attributes list them) |
| `emergency_reserve_cost` | Estimated cost of holding the reserve, euro |
| `emergency_sources` | Number of healthy sources (attributes: status and age per source) |

## Dashboard cards

Copy-paste Lovelace examples with standard cards. Replace `<device>` with your device prefix.

```yaml
type: entities
title: Emergency reserve
entities:
  - entity: sensor.<device>_emergency_reserve_reason
  - entity: sensor.<device>_emergency_sources
```

```yaml
type: horizontal-stack
cards:
  - type: gauge
    entity: sensor.<device>_emergency_reserve_percent
    min: 0
    max: 100
  - type: statistic
    entity: sensor.<device>_emergency_reserve_kwh
    stat_type: state
  - type: statistic
    entity: sensor.<device>_emergency_backup_hours
    stat_type: state
```

```yaml
type: entities
title: Warnings and outages
entities:
  - entity: sensor.<device>_emergency_weather_warnings
  - entity: sensor.<device>_emergency_interruptions
  - entity: sensor.<device>_emergency_reserve_cost
```

```yaml
type: markdown
title: Source health
content: >-
  {% for id, s in (state_attr('sensor.<device>_emergency_sources', 'sources') or {}).items() %}
  - {{ id }}: {{ s.status }}, {{ s.age_s }} s old
  {% endfor %}
```

## Financial impact and backup hours

Holding energy back means it cannot be sold or used for load shifting. **Emergency reserve
cost** estimates that opportunity cost in euro; it is an estimate from current prices, not a
bill. A higher risk level usually costs more, which is the price of the extra protection.

**Backup hours** is the reserve energy divided by your critical load (or the expected house
load when you did not enter one), limited by the backup maximum power. It is an estimate:
real consumption during an outage can differ.

The last daily financial raise slot is kept for a hold worth at least 0.10 euro and lasting at
least 60 minutes (or one that protects a planned charge). A hold refused for that reason is
counted under the `hold_last_slot_reserved` key of `hold_skips`, once per window. A hold that
was running before a restart and is restored from storage is not refused by this rule or by
the minimum-benefit rule in the first plan round after the restart. With the advanced option
`release_last_slot_without_night_charge` on (off by default), the last slot is also open to a hold
that is not worthy when no grid-fed charge lies ahead and no day-long hold is planned; the daily
budget stays 4 and the diagnostics key `last_slot_released_no_night_charge` is then true.

## Privacy

- Location, postcode and API key stay on this installation and are not written to
  diagnostics or logs.
- The weather feeds are matched locally; no coordinates are sent.
- The outage feed receives only the 4-digit postcode, nothing else.
- The calendar is read locally from Home Assistant.

## The reserve guard: inverter first, EMS hold as fallback

Exactly one guard carries the reserve at any time.

- **Inverter guard.** With the option "Managed backup reserve" on, Alpha EMS writes the
  resolved reserve level to the inverter's backup reserve (register 0x0850). While the
  read-back is fresh and equals that level, with no mismatch and no write pending, the
  inverter itself guards the reserve and Alpha EMS writes no hold. See
  [Emergency power](emergency-power.md).
- **EMS hold (fallback).** In every other case (option off, no read-back yet, a stale or
  different read-back, a mismatch, or the kill switch `inverter_guards_reserve` off) the
  reserve is carried by a volatile floor hold: a dispatch at 0 kW whose cutoff is the larger
  of the reserve floor and the inverter's own discharge cutoff. The hold only makes sense
  near the floor. While the battery is more than 5 percentage points above the floor, Alpha
  EMS releases its own hold (stop, then the resting values) so the inverter supplies the
  house itself. The hold is written again once the battery is at or below 2 points above
  the floor; in between nothing changes, so a state of charge that wobbles around a
  threshold does not cause repeated writes.

The inverter's own cutoff setting is never written. The `backup_reserve` diagnostics block
names the active guard (`reserve_guard`: `inverter` or `ems_fallback`).

The dispatch duration (the dead-man) is one simple timer shared by every run and the
fallback hold: 3 and 2.5 minutes, renewed every minute. See
[Control and safety](control-and-safety.md#the-dead-man-timer).

### During an outage

While the grid state is suspected, partial, confirmed or recovering, the EMS writes no dispatch
commands. It does not write or renew the floor hold or any run, and a running hold or run is
stopped once. Only the stop and the resting cleanup are still sent, and the cleanup writes the
read-back inverter discharge cutoff only (nothing when it is unreadable). Your inverter's own
discharge cutoff stays in force. With no grid status, nothing changes.
