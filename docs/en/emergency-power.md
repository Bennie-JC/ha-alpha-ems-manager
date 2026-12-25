🇳🇱 [Nederlands](../nl/emergency-power.md) | 🇬🇧 **English**

# Emergency power management and safety validation

An optional feature that decides, during a grid outage, which devices keep running on
battery power. This page explains the modes, the balance profiles, the shadow default, the
validation gate and how to validate the feature safely before you let it act. It is
different from the [emergency backup reserve](emergency-reserve.md), which only holds back
battery energy before an outage.

## Modes

During an outage the planner picks one mode from the energy that is left in the battery:

| Mode | Meaning |
|---|---|
| Normal | The grid is fine, nothing changes |
| Comfort | Plenty of energy: all devices stay on |
| Saving | Less energy: heavy devices are limited or paused |
| Survival | Little energy: only essential devices stay on |
| Vital | Almost empty: only the protected set stays on |

## Balance profiles

The balance profile sets how early the planner moves to a more frugal mode:

- **Maximum comfort** keeps comfort as long as possible.
- **Intelligent** (default) balances comfort and the expected outage length.
- **Maximum autonomy** saves energy early to last as long as possible.

## Automatic phase-voltage source

Without any setting, Alpha EMS looks for the phase voltages of your inverter. It takes the
enabled, visible voltage sensors (device class voltage, unit V) of the recognised inverter
device and its child devices, sorted by entity id, at most three. A meter or any other device
is never used. The search runs again after a change in the entity or device registry, and every
five minutes while nothing was found.

If the battery's state of charge sensor has no entity-registry entry (for example a sensor defined in YAML without a unique id), or has one but no device and no config entry (for example a YAML platform sensor with a unique id), the search falls back to the state machine: it takes the voltage sensors whose entity id starts with the same prefix as that sensor, and the diagnostics report the scope `states`.

- **Confirmation time.** An outage is confirmed only after all phases stay bad for the
  confirmation time: the option `outage_confirm_seconds`, default 30 seconds. A shorter dip
  returns to normal and is never an outage.
- **Discovered across devices.** The phase voltages are looked up on the battery entity's device
  first, then on all devices of the same integration entry. The diagnostics entry
  `outage.discovery` summarises the search, without entity ids. The option
  `outage_detect_phase_voltages` can be chosen on the outage options page (Emergency power:
  priorities): pick all three phase voltage sensors, since all three are needed. A manual choice
  wins over automatic discovery. Leaving all three empty returns to discovery.
- **Unknown is never an outage.** An unreadable, unavailable or stale source gives unknown. The
  state stays normal, the reserve floor stays as it is, and the diagnostics entry
  `outage.source_unknown` is true.

Alpha EMS only reads these sensors. It never changes the inverter's own discharge cutoff.

## Grid outage binary sensor

`binary_sensor.alpha_ems_grid_outage` (diagnostic, device class problem) exists on every
install, also when no outage source is configured or found. It is on while the outage state is
confirmed or partial, and off while the grid is good, suspected, flickering or recovering.

When no source is found, or no source can be read, the state is **unknown**, not off: do not
treat unknown as "the grid is fine". The `reason` attribute says why ("no outage source found"
or "source unreadable"). An unreadable source is never shown as an outage.

| Attribute | Values |
| --- | --- |
| `source` | `phase_voltage`, `work_mode` or `none` |
| `detection_state` | `good`, `suspect`, `partial`, `confirmed`, `recovering` or `unknown` |
| `since` | ISO time the current outage state began, or empty |
| `reason` | Only while the state is unknown |

The entity creates no notification and no repair issue; it only shows the detection result.

### The inverter work mode releases a hold

The inverter work mode is a live source that only **releases**. Alpha EMS finds the work-mode
entity of your inverter itself (same device or integration as the battery SoC entity); an
entity you set in the options wins. When it reports UPS mode (text `ups`, `UPS Mode`, or the
numeric code `2`), any running dispatch is released at once, without waiting for the next
refresh, and nothing is written until the work mode has been Online again and the grid has
been stable for the usual window. Wait, Bypass and Fault are not treated as an outage.

The numeric code `2` counts by default whenever a work-mode entity exists. Switch "Use numeric
UPS code 2" off in the options to turn it off. The work mode is never used to limit discharge,
and the inverter's own discharge cutoff is never written.

## Managed backup reserve (option, off by default)

With the option "Managed backup reserve" (`managed_backup_reserve`, advanced options) on and a
probe hub set, Alpha EMS keeps the inverter's own backup reserve in line with its emergency
reserve, so the inverter itself holds the reserve level it was last given, also while Home Assistant
is down. The reserve
dispatch hold is released automatically only while the inverter manages the reserve: the writer
is armed, the last read-back equals the resolved level, it is at most two probe intervals old,
there is no mismatch and no write is pending. In every other case (including right after a
restart, before the first read-back) the hold stays as the fallback, so exactly one guard is
active. The advanced option "Release hold if inverter guards reserve" (`inverter_guards_reserve`,
on by default) is the kill switch: off, the hold always stays. Outage handling is unchanged. The
`backup_reserve` diagnostics block shows `reserve_guard` (`inverter` or `ems_fallback`) and
`reserve_guard_reason`.

- The one register written is the AlphaESS backup reserve, with exactly the level the emergency
  reserve already resolves (season, weather warnings, announced outages, agenda, override and your
  own targets), rounded to a whole percent between 10 and 100 and never below the inverter's own
  cutoff. The writer has no level logic of its own. The two other reserve and time-period
  registers are never written.
- It writes only when the level changes against a fresh read-back, at most 6 times a day and at
  least 15 minutes apart, never during an outage or while the outage source is unknown. After a
  restart it reads first and does not write because of the restart.
- An increase has priority over a decrease. A change held back by these rules stays pending and
  is written at the first allowed moment. The last daily write is kept for increases, so a
  decrease never uses it; at the daily cap the reserve dispatch hold stays the safety net until
  the register matches.
- After a write it reads the register back once. If the old value is still there (some inverters
  ignore the write while the time-period discharge flag is off), the state is `mismatch`: no
  retry, no further write until the level changes again. Alpha EMS never writes the flag to work
  around this. See the `backup_reserve` block in the diagnostics.

**While Home Assistant is down.** The inverter keeps the last level written. The emergency level
stays in the inverter. A financially raised level is kept as well until Home Assistant is running
again: the end of a financial raise (at most 12 hours) is enforced only by Alpha EMS in Home
Assistant, and no inverter-side timer is known. This is safe for backup power, but the battery
cannot discharge below the raised level in that time, so that income is lost. Do not read it as a
guarantee that the level stays forever: it stays until Alpha EMS writes a new value.

- On a clean unload or reload of the integration, Alpha EMS returns a raised level to the
  emergency level (best effort, bounded wait; if the write fails, the stored end time and the
  startup check cover it).
- If Home Assistant stops without a clean unload, or the integration fails to load, nothing is
  written and the raise stays until Alpha EMS runs again and writes the level.

## Boiler setpoint during an outage

While the planner is suspended during an outage, the boiler gets no new planned setpoints. If the EMS last wrote a setpoint above the base setpoint, the usual one-hour fallback still runs: one write back to the base setpoint, never higher and never above 60 °C. The same gates apply as for every boiler write (permission, control mode, ownership, capability). Nothing is written when the EMS wrote nothing or the hour has not passed.

## Shadow by default

Shadow mode is on by default. In shadow mode Alpha EMS detects an outage, computes the
energy budget, the mode and a per-device plan, and stores the result for you to read. It
**never switches a device**. Automatic control stays inert until the validation gate is open.

## The validation gate

Automatic control can only act when both pieces of evidence exist:

1. A shadow export of the plan is present.
2. The owner has explicitly approved the outcome of the validation.

If either is missing the gate stays closed and the feature keeps acting as shadow, even when
automatic control is switched on.

## The protected set

Some devices are never limited, paused or switched off by this feature, for example a
medical device or a freezer in the synthetic example `switch.example_freezer`. You choose the
protected set in the options. The physical safety limits of the battery stay in force in all
cases.

## Safety validation guide

Follow these steps in order:

1. Leave the feature in shadow mode and let it run through normal days.
2. Export the shadow results and check that the plan keeps the protected set on.
3. The team runs the private simulation on the real history via the read-only route; the director only approves the outcome.
4. Open the validation gate only after the approval, then enable automatic control.
5. Keep reading the plan after the change and go back to shadow if anything looks wrong.

## How the private run works

The private simulation reads your own history from a folder that is mounted read-only under
`/inputs/<folder>/`. The run is isolated and writes aggregates only: no entity names, no raw
values and no file contents. The result is stored outside the repository, and the run records
a checksum of every input so you can see which data it used. The history itself never
becomes part of the public project.
