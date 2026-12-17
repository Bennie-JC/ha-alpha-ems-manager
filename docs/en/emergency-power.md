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

- **Confirmation time.** An outage is confirmed only after all phases stay bad for the
  confirmation time: the option `outage_confirm_seconds`, default 30 seconds. A shorter dip
  returns to normal and is never an outage.
- **Manual setting wins.** When you fill in `outage_detect_phase_voltages`, those entities are
  used and the automatic ones are ignored.
- **Unknown is never an outage.** An unreadable, unavailable or stale source gives unknown. The
  state stays normal, the reserve floor stays as it is, and the diagnostics entry
  `outage.source_unknown` is true.

Alpha EMS only reads these sensors. It never changes the inverter's own discharge cutoff.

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
