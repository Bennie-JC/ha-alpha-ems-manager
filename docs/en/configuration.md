🇳🇱 [Nederlands](../nl/configuration.md) | 🇬🇧 **English**

# Configuration

**In one sentence:** every field you can see in Alpha EMS Manager, explained in the order
Home Assistant presents it.

## How to use this page

Put this window beside Home Assistant and work top to bottom. The setup steps first,
then the four options pages — in exactly the order the screen shows them.

You can change anything later through **Settings → Devices & Services → Alpha EMS
Manager → Configure**. The integration reloads briefly; your learned history is kept.

A field you leave empty on the Battery, Grid, Solar or EV page keeps its stored value. To
remove an optional value, tick its **Clear: …** checkbox and save.

---

## The four measurement points

Before choosing sensors: Alpha EMS asks for four **different** electrical measurement
points. They do not measure the same thing and must not be swapped.

```
        Grid  ↔  House  ↔  Battery
                   ↑
                 Solar
```

| Point | What it measures |
|---|---|
| **Grid** | What crosses your grid connection, in or out |
| **House** | What your home consumes, wherever it comes from |
| **Battery** | What goes into or out of the pack |
| **Solar** | What your panels generate |

On a sunny afternoon your house may consume 2 kW while the meter reads 0 kW. Choose the
grid sensor as house load there, and Alpha EMS learns that your house uses nothing.

⚠️ **Note:** the most common mistake is choosing the grid or PV sensor as house load.
See [Troubleshooting](troubleshooting.md).

---

# Part 1 — The setup steps

## Step 1: Alpha EMS Manager

### Instance name

`name`
**What is this?** The name of this installation.

**What do I choose?** `Alpha EMS` if you have one battery system.

**Required:** yes. **Default:** `Alpha EMS`.

⚠️ **Note:** this name determines your entity IDs. With `Alpha EMS` you get
`sensor.alpha_ems_economic_action`; name it `Home` and you get
`sensor.home_economic_action`. Choose it correctly now — renaming later means reworking
every dashboard.

### House load power

`house_load_entity`
**What is this?** The sensor telling you how much your home is consuming right now.

**What do I choose?** On AlphaESS this is usually *Current House Load*. Not your grid
sensor.

**Unit:** W, kW or MW. **Required:** yes.

**What for?** This is the measurement the whole learning model runs on.

**Leave it empty?** You cannot — the form refuses, and without it the integration cannot
start.

### Daily house load (validation, optional)

`daily_house_load_entity`
**Where?** On the Advanced page of the options, not on the grid page.
**What is this?** A daily total of house consumption in kWh.

**What do I choose?** If you have such a sensor, pick it; otherwise leave it empty.

**Unit:** Wh, kWh or MWh. **Required:** no.

**What for?** Purely an end-of-day cross-check: does what Alpha EMS added up match what
the counter says?

**Leave it empty?** Fine. That check is skipped; nothing else changes.

### EV charger power (optional)

`ev_power_entity`
**What is this?** The power of your charge point.

**What do I choose?** Your charge point's power sensor, or empty if you have none.

**Unit:** W, kW or MW. **Required:** no.

**What for?** To subtract car charging from your house load, so a charging session is
not learned as ordinary demand.

**Leave it empty?** Then learned load equals measured load.

**Set wrongly?** It may not be the same sensor as *House load power*; that is refused.

⚠️ **Note:** choose a sensor that publishes `0` when idle. A charger reporting
`unavailable` while doing nothing makes almost every quarter unusable for learning.

### This system has solar panels

`has_pv`
**What is this?** Whether this system has solar panels.

**Required:** yes. **Default: on.**

**What for?** When on, an extra step appears where you pick your PV sensor.

**Turn it off?** Do that if you have no panels; the solar step is then skipped.

### Use a PV forecast source

`use_pv_forecast`
**What is this?** Whether Alpha EMS may use *expected* solar production.

**Required:** yes. **Default: off.**

**What for?** On means: ask Solcast what sun is coming today and tomorrow, and use it in
the plan.

**Turn it on without Solcast?** You get an immediate error on the field. Configure
[Solcast](solar.md) first.

**Normal choice:** on, if you have panels and Solcast is running.

---

### Write without read-back (optional)

`ev_write_without_readback`
**What is this?** Off by default. Only for a charger without a charger-limit read-back entity
(`ev_limit_readback_entity` empty and no limit in the charger entity's attributes). With it on
and the EV stage `live`, a limit write counts as done once the service call succeeded. The
write is then not read back and not verified, and the diagnostics show `readback: none`.

**Leave it off?** Then, without a read-back source, live EV writes stay blocked. A charger
limit that was written falls back by itself after its time to live.

## Step 2: Battery

### Battery state of charge

`battery_soc_entity`
**What is this?** Your battery's state of charge, as a percentage.

**What do I choose?** The SoC sensor from your AlphaESS system.

**Unit:** exactly `%`. **Required:** yes.

**What for?** Everything: how much is stored, how much room there is, whether the
reserve is reachable.

### Battery power

`battery_power_entity`
**What is this?** The power currently going into or out of the battery.

**Unit:** W, kW or MW. **Required:** yes.

**What for?** To measure what was really charged or discharged.

### Battery power sign convention

`battery_power_sign`
**What is this?** Whether a *negative* number means charging, or discharging.

**Options:** *Negative means charging (AlphaESS default)* · *Positive means charging*.

**Default:** negative is charging — what AlphaESS does.

See [The two sign conventions](#the-two-sign-conventions) below for a test.

### Usable battery capacity (DC)

`battery_capacity_kwh` — **What do I enter?** The **usable** capacity of your battery in kWh, from your
manufacturer's specification. Example: a pack with 21.6 kWh usable → `21.6`.

**Unit:** kWh. **Range:** 0.1 – 200.0, step 0.1. **Required:** yes (at setup).
**Default:** none — there is nothing to guess from.

**Set wrongly?**
- **Too high:** Alpha EMS thinks more energy is available than really is, and plans too
  tightly.
- **Too low:** Alpha EMS becomes unnecessarily conservative and leaves value unused.

⚠️ **Note:** enter the *usable* capacity, not the gross figure on the nameplate.

### Minimum state of charge

`battery_min_soc_percent` — **What is this?** The floor you set yourself: Alpha EMS never goes below it.

**Unit:** %. **Range:** 0.0 – 100.0, step 1.0. **Default:** `20`.
**Required:** yes (but always filled).

**Normal choice:** the default `20`, or whatever your inverter already holds back.

**Entering `0`** is allowed and means Alpha EMS keeps no reserve of its own; only your
inverter's floor applies.

**Set wrongly?** A value of 100 or more is refused.

⚠️ **Important:** this is the **hard floor**, not everything the battery holds back. The
[dynamic reserve](how-it-works.md#the-reserve) may temporarily require *more* than this
floor, because it looks ahead at what you still need this evening. Setting this to 15 %
does not mean the battery always runs down to 15 %.

### Maximum charge power (AC)

`battery_max_charge_kw` — **What do I enter?** Your inverter's maximum charge power in kW, from the specification.

**Unit:** kW. **Range:** 0.1 – 50.0, step 0.1. **Required:** yes (at setup).

**Set wrongly?** Too high and Alpha EMS plans charges your inverter cannot deliver, so
they fall short. Too low and it charges more slowly than it needs to.

### Maximum discharge power (AC)

`battery_max_discharge_kw`
The same, for discharging. Same unit, range and consequences.

### Round-trip efficiency

`battery_round_trip_efficiency_percent` — **What is this?** How much of the energy you put in comes back out.

**Unit:** %. **Range:** 50.0 – 100.0, step 1.0. **Default:** `90`.

**Normal choice:** the default `90`, unless you know your system's real figure.

**What for?** To decide whether keeping energy is worth more than selling it: a stored
kWh does not come back whole.

⚠️ **Note:** enter `90`, not `0.90`. The floor of 50 catches that mistake.

---

## Step 3: Solar production

*You only see this step if you answered yes to* This system has solar panels.

### PV production power

`pv_power_entity`
**What is this?** The sensor measuring what your panels generate now.

**Unit:** W, kW or MW. **Required:** yes, in this step.

**What for?** To see how much sun is spare beside your house load, and whether it fits
in the battery instead of going to the grid.

---

## Step 4: Grid meter

### Grid power

`grid_power_entity`
**What is this?** The sensor telling you how much power your home is currently drawing
from, or feeding back to, the grid.

**What do I choose?** Your P1/smart meter's power sensor — for example HomeWizard P1,
DSMR or SlimmeLezer.

**Unit:** W, kW or MW. **Required:** yes.

**What for?** This is the instrument that *defines* export. Alpha EMS uses it to stop a
discharge unintentionally reaching the grid, and to measure what was really sold.

### Grid power sign convention

`grid_power_sign`
**What is this?** Whether a *positive* number means you are drawing from the grid.

**Options:** *Positive means importing from the grid* · *Negative means importing*.

**Default:** positive is importing — the usual Dutch P1 convention.

### Cumulative grid export counter (optional)

`grid_export_energy_entity`
**Where?** On the Advanced page of the options, not on the grid page.
**What is this?** A rising total of everything you have fed back, in kWh.

**Unit:** Wh, kWh or MWh. **Required:** no.

**What for?** An extra cross-check of the export accounting against your meter reading.

**Leave it empty?** Fine; that check is skipped and nothing else changes.

### Year-to-date netting balance (optional)

`netting_ytd_balance_kwh`
**Where?** On the Advanced page of the options.
**What is this?** Your 2026 import minus export since 1 January, in kWh, from the energy meters.

**Unit:** kWh. **Range:** 0 or more. **Required:** no.

**What for?** A last resort for the netting budget. Priority, fixed: (1) recorder statistics of both energy meters; (2) a complete ledger of the current year; (3) this value, only in 2026 and only when the ledger is partial or of another year (diagnostics name the source `manual`); (4) the partial ledger, which gives budget 0. Statistics always win. Not an inverter or battery setting.

**Leave it empty?** Fine; nothing changes. Empty keeps the stored value; tick **Clear** to remove it.

---

## Step 5: Prices and forecast

### Frank Quarter Prices instance

`frank_entry_id`
**What do I choose?** Your configured Frank Quarter Prices instance.

**Required:** no. Leave it empty to use the built-in price engine alone.

**Why an instance and not an entity?** So the link keeps working if you rename an entity
later.

**No Frank?** Nothing to do: the field is not shown and Alpha EMS adds fine.
[Frank Quarter Prices](requirements.md#3-frank-quarter-prices) is only an optional fallback.

### Solcast PV Forecast instance

`solcast_entry_id`
*You only see this field if you enabled* Use a PV forecast source.

**What do I choose?** Your configured Solcast instance. **Required:** yes, when the
forecast is on.

---

# Part 2 — The options pages

**Settings → Devices & Services → Alpha EMS Manager → Configure** gives a menu of four
pages.

## Options menu

The options menu is a device-category skeleton, in this order: **Battery**, **Grid and meter**,
**Solar**, **EV**, **Boiler**, **Airco**, **Supplier and tariff** (with its statutory values and
trading economics), **Emergency power** (outage, priorities and reserve), **Preferences** and
**Advanced** (control, energy dashboard and learned values). Boiler and Airco currently open the
same page, which holds both the boiler and the airco settings. A category is shown only when the installation profile contains that
equipment; the supplier, preferences and advanced entries are always shown. Airco, boiler and
weather settings are on the Boiler and Airco entries; the steering choice, boiler
temperatures, EV departure time and EV energy moved to Preferences (the same fields as the
setup wizard step); the tariff, supplier and price-source fields moved to Supplier and tariff and Advanced. Every setting is on
exactly one page. The former *Sources* page is split over Grid and meter, Solar, Battery
and EV, and the *Battery planning* page is part of Battery. Stored values and
their keys are unchanged.

The Boiler page also lets you choose the boiler energy sensor (`boiler_energy_entity`, device class energy) and the boiler power sensor (`boiler_power_entity`, device class power). The sensors are only read; nothing is sent to the boiler. A power sensor that is also the house, grid, solar, battery, EV or another device's power sensor is rejected, because the boiler would be counted twice. Once a sensor is set here, the boiler row on the energy dashboard page is read-only. Tick the clear box to remove a sensor.

## Sources

The same sensors as at setup, plus three fields that only appear here. The on-screen
order is: house load, daily house load, battery SoC, battery power, battery sign, has
PV, PV power, grid power, grid sign, Frank, PV forecast, Solcast, EV charger, Solcast
sites, export counter.

Everything explained above applies unchanged. Three additions:

### PV production power (on this page)

Here the field is technically optional, but if *This system has solar panels* is on and
you clear it, you get an error. To remove the PV sensor for real, switch that toggle off
first.

### Solcast sites that belong to this system

`selected_solcast_site_ids` — *You only see this field if:* the PV forecast is on, a Solcast instance is selected,
Solcast is reachable, **and** its sites could actually be read.

**What do I choose?** The rooftops belonging to *this* home. A Solcast account may also
hold rooftops at another address.

**Default:** every site found.

A site Solcast no longer offers stays in the list, marked *(no longer offered by
Solcast)*, so it does not disappear silently.

### Clearing fields

On this page you really can clear *daily house load*, *EV charger power*, *cumulative
grid export counter*, *PV production power* and *Solcast instance*; the earlier value is
erased.

The **instance name** cannot be changed here. Rename the integration itself in Home
Assistant instead — and remember that does not rename your entity IDs.

---

## Battery planning

The same five fields as setup step 2: capacity, minimum SoC, max charge, max discharge,
efficiency.

**One difference, and it matters.** Capacity, max charge and max discharge are
**optional** here. Clear one and Alpha EMS does not guess: battery planning becomes
unavailable with a stated reason, and the entities depending on it read `unknown`.
Learning and forecasting carry on.

Minimum SoC and efficiency cannot be cleared; they always hold a value.

---

## Control

Three settings.

### Export safety margin

`control_export_margin_percent` — **What is this?** A safety margin on how much your connection can still absorb before
unintended export happens.

**Unit:** %. **Range:** 0 – 50, step 1. **Default:** `10`.

**What for?** Your house load can change between the moment of measuring and the moment
of commanding. This margin absorbs that.

**When to change it?** *Advanced.* Higher makes Alpha EMS more cautious and its commands
smaller.

### Grid energy budget per charge run

`grid_charge_budget_kwh` — **What is this?** An upper bound on how many kWh may be bought from the grid per charge
run.

**Unit:** kWh. **Range:** 0.0 – 50.0, step 0.1. **Default:** `0.0`.

⚠️ **`0` means no limit — not "do not buy".** If you do not want grid buying, switch
*Allow buying from the grid* off on the Trading and battery economics page (menu entry *Supplier: trading and economics*).

**When to change it?** *Only change this if* you deliberately want a per-run ceiling.

### Allow Alpha EMS to send commands

**What is this?** The master switch for sending commands
(`control_execution_enabled`).

**Default: off.**

| | |
|---|---|
| **OFF** | Alpha EMS calculates everything and sends nothing — not even in *Live*. |
| **ON** | Commands may be sent, **provided** Control Mode is set to *Live*. |

This is one of two consents. The other is the **Control Mode** entity, and neither
implies the other. See [Control and safety](control-and-safety.md).

⚠️ **Note:** only switch this on after watching what Alpha EMS would do in *Shadow*.

### Create and update the Alpha EMS dashboard

**What is this?** Alpha EMS creates a dashboard called *Alpha EMS* (`/alpha-ems`)
and updates it after an upgrade (`auto_dashboard`).

**Default: on.**

| | |
|---|---|
| **OFF** | Alpha EMS neither creates nor updates the dashboard. An existing dashboard is left exactly as it is. |
| **ON** | The dashboard is created on first start and regenerated after an upgrade, **only while you have not changed it**. |

If you edited the dashboard, Alpha EMS keeps your version and shows the repair
issue *Alpha EMS dashboard was changed*. To get the new dashboard, delete it in
*Settings → Dashboards* and reload the integration. Other dashboards are never
touched, and the dashboard stays when you unload or remove the integration.

**Devices by area.** The dashboard has a *Devices by area* view with the devices of your
energy dashboard: one section per area, one card per device, shown under the real device name
and function. When Alpha EMS cannot tell for sure what a device is, the card says so and a repair
issue *Device … needs a role* lets you choose its role. See [Dashboard example](dashboard.md#devices-by-area).

### Weather entities (optional)

**What is this?** Two optional `weather` entities (`weather_entity` and
`weather_fallback_entity`): the primary and a second source for the weather
forecast. **Default: empty.** Clear a field to remove it.

### Primary and second weather source

The primary entity (`weather_entity`) is the source Alpha EMS reads the
temperature forecast from. The second entity (`weather_fallback_entity`) is only
consulted when the primary one has no usable forecast. Pick an entity from a
weather integration that provides an hourly forecast, for example
`weather.test_primary` and `weather.test_secondary`.

If neither entity gives a usable forecast, Alpha EMS goes down a chain of five
steps and uses the first that works: (1) the primary entity, (2) the second
entity, (3) the stored forecast (future part only, at most 12 h old), (4) a
seasonal profile per month and local hour, (5) the current temperature repeated.
A forecast is stale, and skipped, when it is older than 3 h (hourly) or 12 h
(daily). From step 3 on, the **Weather forecast degraded** repair issue is shown;
it clears after 3 planning rounds on a live source.

### Check the forecast with weather.get_forecasts

Before relying on a source, open **Developer tools → Actions** and call
`weather.get_forecasts` with `type: hourly` for your entity (for example
`weather.test_primary`). If the response holds a list of hourly entries with a
temperature each, the entity works. An empty response means the entity does not
offer an hourly forecast; choose another one.

### Solcast stays the PV source

The weather entities only feed the temperature-driven forecasts. Solar production
is still forecast by Solcast; a weather entity never replaces it.

### The 48 h planning horizon

The planner looks up to 48 hours ahead (up to 96 hours with the extended horizon
option), depending on how far the prices cover. The Plan horizon sensor shows the
planned length; its `max_horizon_h` attribute shows the maximum. Temperature
forecasts beyond the planned horizon are not used for the plan. How good the temperature forecast is per lead time, and how much
weather improves the load model, is published as `weather_quality` in the insight
block of the diagnostics download (see [Diagnostics](diagnostics.md)). The load
R² is an in-sample figure and therefore an upper estimate.

---

## Supplier and prices, economics and advanced

The supplier and price settings are spread over five option steps. They separate what **you
confirm** (your contract data) from what is **automatic** (statutory values) and from the
technical settings, which now live on **Advanced**.

| Step id | Page title | Fields |
|---|---|---|
| `supplier` | Supplier and prices (menu entry: Supplier and tariff) | `supplier_id`, `contract_id`, `clear_supplier_id`, `clear_contract_id` (tick and save to clear the stored value; leaving a field empty keeps it) |
| `supplier_terms` | Confirm your supplier terms | `confirm_profile`, `confirmed_conditions`, `confirm_*` and `override_*` per component |
| `supplier_terms_next` | Confirm your next supplier terms | The same fields (`confirm_profile`, `confirmed_conditions`, `confirm_*`, `override_*`) for the upcoming profile, so it is confirmed before its start date; each purchase markup and fixed fee override has an incl. VAT switch (also on the supplier terms step) |
| `supplier_advanced` | Statutory values - override only (menu entry: Supplier: statutory values) | `energy_tax_eur_kwh`, `export_tax_refund_eur_kwh`, `export_floor_eur_kwh`, `feed_in_fee_eur_kwh`, `energy_tax_table`, `tax_reduction_eur_year`, `tax_reduction_from`, `registry_remote_update`, `clear_energy_tax_eur_kwh`, `clear_export_tax_refund_eur_kwh`, `clear_export_floor_eur_kwh`, `clear_feed_in_fee_eur_kwh` (tick and save to clear the stored value; leaving a field empty keeps it) |
| `economics` | Trading and battery economics (menu entry: Supplier: trading and economics) | `max_export_kw`, `grid_connection_a_per_phase`, `grid_phase_power_entity_l1`, `grid_phase_power_entity_l2`, `grid_phase_power_entity_l3`, `allow_grid_charging`, `allow_battery_export`, `battery_investment_eur`, `battery_subsidy_eur`, `other_one_time_credit_eur`, `battery_investment_date`, `pv_investment_eur`, `heat_pump_investment_eur`, `boiler_investment_eur`, `battery_investment_require_configured` (show an unset battery investment as unknown in the finance figures instead of 11,000 / 1,250 euro, default off; no effect on the plan), `battery_residual_value_percent`, `battery_expected_life_cycles` (technical life, wear divisor, default 10000; wins over the legacy `battery_warranty_cycles`), `battery_warranty_cycles`, `calendar_life_years` (calendar life, default 15), `marginal_wear_floor` (lowest marginal wear factor, default 0.25), `battery_wear_basis` (wear basis: current (default), marginal or throughput-bound), `dwell_run_shift` (let a cut charge run start a quarter earlier, default off), `financial_hold_between_charges`, `named_refusal_no_open_quarter` (write the held SoC in a hold of at least two quarters between two charges instead of keeping the remembered reserve level, default on; off keeps the remembered level), `financial_hold_slot_protection` (default on: during a charge block the remembered reserve level is kept and the reserve is written once after the last charge, so a plan slot stays free for a day-long hold; off restores the stepwise write of `financial_hold_between_charges`), `financial_keep_adjacent_hold` (keep a financial reserve raise through one non-hold plan quarter when the plan holds again within the next quarter, so no end write and no 15-minute wait precede the next raise, default off), `financial_raise_min_benefit_floor` (default off: a financial reserve raise that does not protect a planned charge and has a known benefit below EUR 0.10 is skipped as hold_below_min_benefit and takes no plan slot), `financial_cap_reserve_at_soc` (lower a financial reserve level to the live SoC at the moment it is written, default on; off writes the level decided earlier), `clear_max_export_kw`, `clear_grid_connection_a_per_phase`, `clear_battery_investment_eur`, `clear_battery_subsidy_eur`, `clear_other_one_time_credit_eur`, `clear_battery_investment_date`, `clear_boiler_investment_eur`, `clear_pv_investment_eur`, `clear_heat_pump_investment_eur` (tick and save to clear the stored value; leaving a field empty keeps it), `clear_grid_phase_power_entity_l1`, `clear_grid_phase_power_entity_l2`, `clear_grid_phase_power_entity_l3` |
| `advanced` | Advanced: learned values (menu entry: Advanced: learned and overrides) | `battery_throughput_cost_eur_per_kwh`, `grid_charge_margin_eur_per_kwh`, `minimum_trade_gain_eur`, `own_price_source_order`, `entsoe_token`, `price_retention_days`, `netting_ytd_balance_kwh`, plus the source and override fields of the control and sensor settings |

**You confirm** your contract data on `supplier` and `supplier_terms`. **Automatic** are the
statutory values (energy tax, export tax refund, export floor, feed-in fee, tax reduction): they
are shown on `supplier_advanced` for override only, and an empty field means automatic.
The technical trading settings (wear cost, extra margin, minimum gain) and the price sources
(own price source, ENTSO-E token, price history) are on `advanced`.

The `economics` page has seven fields. **Three affect the plan** (`max_export_kw`,
`allow_grid_charging`, `allow_battery_export`) and **seven affect only reporting**. `max_export_kw`
is your site export limit in kW. `grid_connection_a_per_phase` is the main fuse value per phase in A (three phases, 230 V assumed, so 25 A is 5.75 kW per phase). Empty means no per-phase limit. It sets the effective import limit (the smaller of this value and `ev_grid_import_limit_kw`). That limit caps the grid import of the executed plan and drives the battery charge guard (see `grid_import_guard` in the diagnostics); it also feeds the EV shadow joint plan (`phase_limit_binding_quarters`). While the EV is outside the plan (stage off or shadow) and charging with a fresh power reading, the measured car power is deducted from the cap. Boiler and airco are assumed to load all three phases. The three optional phase sensors (`grid_phase_power_entity_l1`, `_l2`, `_l3`, P1 power per phase) let the guard also keep each phase under the value per phase: import is positive, export and negative readings count as zero, and the battery charge is assumed to split evenly over the three phases. The house-load sensor must include the car, because the guard counts the car only through the house load.

In Active mode the plan also stops planning battery-to-grid export while a Live export is known to be refused for a persistent reason (execution disabled, a missing entity, no failsafe automation or a conflicting feature). PV surplus export stays planned, and `max_export_kw` is not changed. Unknown signals never close this gate, and Off and Shadow are unaffected.

| Setting | Key | Page | Affects |
|---|---|---|---|
| Site export limit (kW) | `max_export_kw` | `economics` | **the plan** |
| Grid connection per phase (A) | `grid_connection_a_per_phase` | `economics` | the executed plan and the charge guard (and the EV shadow joint plan) |
| Grid phase 1 power sensor | `grid_phase_power_entity_l1` | `economics` | the charge guard only: import positive, export counts as zero, even charge split over the phases |
| Grid phase 2 power sensor | `grid_phase_power_entity_l2` | `economics` | the charge guard only: import positive, export counts as zero, even charge split over the phases |
| Grid phase 3 power sensor | `grid_phase_power_entity_l3` | `economics` | the charge guard only: import positive, export counts as zero, even charge split over the phases |
| Allow buying from the grid | `allow_grid_charging` | `economics` | **the plan** |
| Allow selling from the battery | `allow_battery_export` | `economics` | **the plan** |
| Minimum gain per trade | `minimum_trade_gain_eur` | `advanced` | **the plan** |
| Extra margin per grid-charged kWh | `grid_charge_margin_eur_per_kwh` | `advanced` | **the plan** |
| Battery wear cost floor (EUR per AC kWh, optional) | `battery_throughput_cost_eur_per_kwh` | `advanced` | **the plan** |
| Battery investment (gross) | `battery_investment_eur` | `economics` | Battery Return and the wear cost (empty: 11,000 EUR; unknown in the finance figures when `battery_investment_require_configured` is on) |
| Subsidy received | `battery_subsidy_eur` | `economics` | Battery Return and the wear cost (empty: 1,250 EUR) |
| Other one-time credit | `other_one_time_credit_eur` | `economics` | Battery Return |
| Purchase date | `battery_investment_date` | `economics` | reporting only |
| Solar panels investment | `pv_investment_eur` | `economics` | reporting only |
| Heat pump or air conditioner investment | `heat_pump_investment_eur` | `economics` | reporting only |
| Boiler investment | `boiler_investment_eur` | `economics` | reporting only |

That distinction matters: entering your investment changes **nothing** about when your
battery trades. It only changes what the *Battery Return* sensor shows.

### Minimum gain per trade

**What is this?** The amount a single action must earn before it is worth planning.

**Unit:** EUR. **Range:** 0.00 – 5.00, step 0.01. **Default:** `0.10`.

**What for?** To stop your plan filling with two-cent trades. It is charged once per
continuous action, not per kWh — and only for actions Alpha EMS itself chooses, never
for absorbed sunshine.

**Normal choice:** the default.

**Entering `0`** means: take every action that earns anything.

### Extra margin per grid-charged kWh

**What is this?** An extra requirement **per kWh** on top of the fixed minimum, for
energy actually bought from the grid.

**Unit:** EUR/kWh. **Range:** 0.00 – 2.00, step 0.01. **Default:** `0.0` (off).

**Why alongside the previous one?** A fixed amount does not scale. Once one action
clears that threshold, the volume behind it is unbounded. With this margin, every bought
kWh has to earn its keep.

**When to change it?** *Only change this if* you think too much volume is being traded
for too little margin.

Your own solar, the solar share of a mixed quarter, discharging to your house and buying
for safety all fall **outside** it.

### Battery wear cost floor

**What is this?** What a kWh through the battery costs you in wear. The plan derives this
itself and uses the derived, usage-dependent marginal value as the source. This field is only
a **floor** under it: the plan uses the higher of the derived value and the floor.

**Derived value and its inputs.** The default basis is an installation investment of
11000 EUR minus a 1250 EUR subsidy, net 9750 EUR (the inverter and installation are included, so it is an upper bound for the
module cost; a hybrid boiler is not included) and a rated battery life of 10000 cycles at
22.8 kWh. That gives 9750 / (10000 x 22.8 x 2), about 0.0214 EUR per kWh throughput, with
charge and discharge each counted and the wear counted once per cycle. These are defaults:
change the investment, subsidy, residual value and expected life (`battery_expected_life_cycles`, the wear divisor;
the older `battery_warranty_cycles` is a legacy alias (read only when the new key is unset; it is a technical life, not the warranty of 3,110 cycles or 10 years) and the new key wins when both are
set) in the economics step to match your installation. The marginal value then follows the limit that ends the battery life first
(calendar or cycles): the estimated cycles per year against the expected life cycles divided by
`calendar_life_years`, never below `marginal_wear_floor`, and the capacity trend. When no
battery investment is known, the fixed fallback `0.06` EUR per DC kWh applies. The unit
everywhere is EUR per kWh throughput.

**Wear basis (`battery_wear_basis`).** `current` (default) keeps the calendar marginal factor described above. `marginal` replaces it by the marginal throughput wear: the expected cycles over the warranty (estimated cycles per year x the 10 warranty years, 3,650 while there is no usage history) are compared with the warranty throughput of 3,110 cycles. Up to the knee the value is a fixed share of the throughput-bound wear, then it rises linearly to it. `throughput_bound` spreads the net investment over the full 3,110 warranty cycles. For both new bases the capacity trend still applies, a stored floor (`battery_throughput_cost_eur_per_kwh`) still wins when it is higher, and the fallback value is unchanged. A missing or invalid value counts as `current`. The diagnostics wear block shows `wear_basis`, `expected_cycles_over_warranty` and `wear_basis_eur_per_dc_kwh`.

**Warranty terms and their status** (AlphaESS, Warranty Conditions for the AlphaESS
Residential Product SMILE-G3 Series, EU, systems installed from 2026-01-01; PDF
20260115044658444_1083101_685473):

| Term | Value | Status |
|---|---|---|
| Warranty years | 10 | `confirmed` (document s1.1) |
| Guaranteed throughput | 3.11 MWh per kWh usable (3110 cycles) | `confirmed` (document s1.2) |
| End-of-warranty capacity | 70 % | `confirmed` (document s1.2) |
| Residual value | 40 % | `assumption` (economic, not in the document) |
| Product family | SMILE-G3 | `assumption` (the installed family is not verified) |

Residual value and end-of-warranty capacity are different things. Residual value is
economic: what the battery is still worth in euros at the end of its life, and it lowers
the wear per kWh. End-of-warranty capacity is physical: the share of the original capacity
the supplier guarantees to be left, and it never enters the euro value.

**Floor semantics.**

- A value above the derived value becomes the floor and the plan uses it. It counts per AC
  kWh through the battery, both ways. In low-use periods a floor can exceed the derived
  value, so an old stored value keeps raising the wear until you clear it.
- `0` (or a negative value) has no effect: it gives exactly the same result as no value.
- To return to the derived value, clear the field in the advanced step and save.
- No migration was needed: stored values are unchanged. The old untouched default `0.005`
  was already removed by the 2.9 to 2.10 migration; `0.0`, `0.02`, `0.037` and `0.05`
  stay and act as a floor.

The diagnostics block `wear_cost` shows the value, its `source` (`derived`, `fallback` or
`floor`), the `capacity_source` (`system` or `option`), the warranty basis and the inputs.
It also shows the sourced warranty terms and where the floor comes from; the exact fields
are described in the diagnostics documentation. The `basis` is `dc_discharge`: the daily
and sealed-day wear in the net return is this same value times the measured DC discharge,
never charge plus discharge.

**Unit:** EUR/kWh AC (the floor), EUR per kWh throughput (the derived value).
**Range:** 0.000 – 1.000, step 0.001. **Default:** none (derived).

**Normal choice:** leave it empty.

### Allow buying from the grid

**Default: off.**

| | |
|---|---|
| **OFF** | Alpha EMS buys no grid energy to store. Absorbing your own solar is still allowed. |
| **ON** | Buying may become part of the plan. |

⚠️ **Your own solar filling the battery is not "buying from the grid".** This switch is
not needed for that.

### Allow selling from the battery

**Default: off.**

| | |
|---|---|
| **OFF** | Alpha EMS may calculate and show a selling opportunity, but will not act on it. |
| **ON** | Selling may become part of the plan, and may be executed once Control Mode is *Live* and command sending is enabled. |

### Quarter hand-over (`quarter_handover_continues`)

**Default: on.** Advanced options. A stored configuration without the key counts as on; an explicit off restores the beta.113 behaviour.

| | |
|---|---|
| **OFF** | As before (beta.113): when a discharge row ends and no executable row covers the next instant, the dispatch stops with `quarter_expired`. |
| **ON** | When the ended discharge row is followed by a row that also discharges and starts exactly at the boundary, the run continues without a stop or a restart write. When that next row is below the actuator's minimum delivery (not executable), the dispatch stays armed and one zero power write replaces the previous row's setpoint. A discharge row followed by a non-discharge row or a gap still stops with `quarter_expired`. |

The inverter's own 10 % discharge cutoff and the inverter registers are never changed.

### Minimum export campaign energy (`export_campaign_min_kwh`)

**Default: 0 (off).** Advanced options, in kWh of battery AC energy. A stored configuration without the key counts as 0. Submitting the advanced form stores the default 0.0 in the options.

| | |
|---|---|
| **0 (OFF)** | As before: the export campaign runs from the first export quarter to the last executable export quarter, so self-consume quarters in between stay inside it. |
| **Above 0** | Export quarters are split into runs that are contiguous in time (a quarter of another action ends a run). The first run whose battery AC energy reaches the minimum is published; smaller runs are not published, so no reserve release and no export start follows. When no run reaches the minimum, no export campaign is published. |

A too high minimum also suppresses small, economic exports. Only the published export target changes: the reserve floor, the inverter's own 10 % discharge cutoff and the inverter registers are never changed.

### Open a row for a published grid charge (`open_row_for_published_grid_charge`)

**Default: off.** Advanced options. Mode: off by default (option open_row_for_published_grid_charge).

| | |
|---|---|
| **OFF** | As before: when the boundary refresh leaves no schedule row for the running quarter, no quarter opens and the planned grid charge is filed as `no_schedule_row`, or as `no_soc_headroom` when the battery has no room for it. |
| **ON** | When the published target is an executable `grid_charge` covering now and the frozen schedule has no executable row for it, one row is admitted from that same target. SoC headroom and the safety guards still decide whether it starts and name a refusal if not. |

Reserve floor, the inverter's own 10 % discharge cutoff and the inverter registers are never changed.

### Open a row after a campaign boundary (`open_row_after_campaign_boundary`)

**Default: off.** Advanced options. Mode: off by default (option open_row_after_campaign_boundary).

| | |
|---|---|
| **OFF** | As before: nothing changes after a campaign ends on a quarter boundary. |
| **ON** | When a charge campaign ended within the first 75 seconds of a quarter, the previous schedule ended on that boundary and the frozen schedule has no executable row for the running quarter, one row is opened for the planned grid charge. The published grid charge target is used when there is one; otherwise the row the LP plan holds for the running quarter. Never when the quarter was aborted, when a row already covers it, or when the battery has no room (`no_soc_headroom` is recorded instead). |

Reserve floor, the inverter's own 10 % discharge cutoff and the inverter registers are never changed.

### Keep a run through a revision within one SoC step (`execution_carry_within_soc_step`)

**Default: off.** Advanced options. Mode: off by default (option execution_carry_within_soc_step).

| | |
|---|---|
| **OFF** | As before: when the next publication no longer re-affirms a carried charge run (for example the target flips from 0.387 to 0.29 kWh and the window moves), the run ends with `stage_a_hold`. |
| **ON** | A published target of the same intent whose energy differs from the run's by less than one SoC step (0.4 % of the configured battery capacity) and whose window starts no later than one quarter after the run's window end keeps the run; its accepted figures are not changed. A larger revision, a change of direction, a withdrawn target and an unknown battery capacity behave as before. |

The inverter's own 10 % discharge cutoff and the inverter registers are never changed.

### No small grid charge near a full battery (`plan_rows_suppress_charge_near_full`)

**Default: off.** Advanced options. Mode: off by default (option plan_rows_suppress_charge_near_full).

| | |
|---|---|
| **OFF** | As before: the plan rows are exactly what the planner derived. |
| **ON** | A grid_charge row of at most 0.5 kWh grid energy becomes a plain hold row (reason `grid_charge_below_headroom`) while the battery headroom, (100 - SoC) / 100 x capacity, is 1.0 kWh or less. Once suppressing, it continues until the headroom reaches 1.25 kWh, so SoC steps of 0.4 % do not toggle the row. An unknown battery capacity or SoC suppresses nothing. |

The optimiser is not changed; only the rows derived from the finished plan. The inverter's own 10 % discharge cutoff and the inverter registers are never changed.

### Restart after a plan hold without cooldown (`start_cooldown_after_stage_a_hold_exempt`)

**Default: off.** Advanced options. Mode: off by default (option start_cooldown_after_stage_a_hold_exempt).

| | |
|---|---|
| **OFF** | As before: a start after an own stop is refused with `cooldown` for up to 900 s, except after a `window_ended` stop in the next window. |
| **ON** | A start in the same direction in the same quarter window after a stop with reason `stage_a_hold` is not refused by the cooldown. A reversal of direction, a power increase and any other stop reason stay under the cooldown. |

The inverter's own 10 % discharge cutoff and the inverter registers are never changed.

### Running quarter export row (`export_running_quarter_row`)

**Default: on (emergency off-switch).** Advanced options. A stored configuration without the key counts as on; an explicit off restores the beta.117 behaviour. Needs `execution_single_authority`.

| | |
|---|---|
| **OFF** | As before (beta.117): a replan reaches the frozen schedule one quarter late, so its export row for the quarter that is running by then stays a frozen hold and nothing is exported in it. |
| **ON** | When the plan view exports in the quarter that is running and no power has been written in it, that quarter's row follows the plan view and is executed. When the row stays frozen (for example a live hold decision), the reason is recorded in `export_not_armed` (source `open_row_refresh`). A sub-minimum power remainder of an export quarter that already delivered its energy (within the 0.01 kWh meter tolerance) is no longer filed as `power_below_device_minimum`. |

Reserve floor, the inverter's own 10 % discharge cutoff and the inverter registers are never changed.

### Release the last slot without a night charge (`release_last_slot_without_night_charge`)

**Default: off.** Advanced options. Never switched on by a migration.

| | |
|---|---|
| **OFF** | As before: the last daily financial reserve-write slot is kept for a hold worth at least 0.10 euro and lasting at least 60 minutes (or one that protects a planned charge). Other holds are refused and counted under `hold_last_slot_reserved`. |
| **ON** | The last slot is also open to a hold that is not worthy on its own when no grid-fed charge lies ahead in the plan and no day-long hold is planned. The daily write budget stays 4. |

This differs from `reserve_slot_requires_grid_charge`: that option releases the charge-ahead slot (the slot kept back while a charge lies ahead) when only PV-fed charge is planned, while this one releases the last slot for a hold that is not worthy. When the release changes the verdict, diagnostics `backup_reserve.last_slot_released_no_night_charge` is true. The plan, the reserve floor, the inverter's own 10 % discharge cutoff and the inverter registers are never changed.

### Planned action follows the model (`planned_action_follows_model`)

**Default: off.** Advanced options. Never switched on by a migration.

| | |
|---|---|
| **OFF** | As before: a hold that the plan view models as self-consumption is recorded in `quarter_history` with `planned_action` `hold`, next to the modelled (non-zero) planned battery energy. |
| **ON** | Such a modelled hold is recorded as `self_consume`, so label and planned number agree. A genuine hold (no battery flow, not modelled) stays `hold` with planned energy 0. The hold-leak and hold-adjustment evidence then no longer count a modelled hold as a hold. The original decision stays visible in `execution.hold_execution`. |

Nothing is written to the inverter either way.

### Quarter start in the boundary tick (`quarter_start_same_tick`)

**Default: off.** Advanced options.

| | |
|---|---|
| **OFF** | As before: from a quarter start until the boundary refresh completes (about 30 s, at most 120 s) the physical tick neither retunes nor starts anything. |
| **ON** | When the frozen schedule, admitted before the boundary, already holds an executable row that starts exactly at the boundary, the boundary tick acts on it at once (no extra stop and start pair). Without such a row the tick still waits for the refresh. |

The inverter's own 10 % discharge cutoff and the inverter registers are never changed. See the diagnostics page for the cause.

### Learned base without airco (`learned_base_subtract_airco`)

**Default: off** (`DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO = False`). Advanced options.

| | |
|---|---|
| **OFF** | As before: the learned base load (forecast, learner buckets, measured baseline) is the house reading minus the EV only, so airco energy sits inside the base. |
| **ON** | With a device in the `airco` role, the airco sub-meter energy is subtracted per quarter as well, like the EV. A quarter without an airco sample is left out, never counted as zero. The `baseline_definition` of forecast snapshots gets the suffix `+airco`. |

The record-quality counters (`baseline_valid_count`, `baseline_total_kwh`) stay EV-only in both states. Nothing is written to the inverter.

### Skip external-installation quarters (`learning_skip_external`)

**Default: off** (`DEFAULT_LEARNING_SKIP_EXTERNAL = False`). Advanced options.

| | |
|---|---|
| **OFF** | As before: every closed day is learning evidence. The `bias_evidence.external_quarters` diagnostics block only counts the days and quarters that would have been skipped. |
| **ON** | A day holding at least one quarter tagged `external_installation` (disrupted by a restart, install, update or reload) is skipped by the learners and by the model-error statistics, and the diagnostics count it. |

Only the choice of learning evidence changes. Nothing is written to the inverter and the plan is untouched. The missed EUR of such quarters stays in its own `external_installation` figure and is not part of the execution-fault total.

### Year-end period as its own day type (`holiday_period_day_type`)

**Default: off** (`DEFAULT_HOLIDAY_PERIOD_DAY_TYPE = False`). Advanced options.

| | |
|---|---|
| **OFF** | As before: 25/26 December and 1 January count as weekend days, 24 and 27 to 31 December as ordinary weekdays. `baseline_definition` and the forecast fingerprint are unchanged. |
| **ON** | 24, 25, 26, 27, 28, 29, 30 and 31 December and 1 January form their own day type `holiday_period`, which wins over weekend and public holiday. A target day in that period is predicted from earlier days of the same type, and history days of those dates are typed the same way. `day_type_reason` keeps the holiday name for 25/26 December and 1 January and reports `holiday_period` for the other days. |

Honest limit: a look-back window with fewer than `MIN_OBSERVATIONS_PER_WINDOW` (2) observations of the type is dropped and falls back to all days, and with fewer than `MIN_DAYS_FOR_DAY_TYPE` (2) learned days of the type all days are pooled. Until a year-end period has been learned the result equals today's forecast. The type is derived from the date; nothing new is stored. Nothing is written to the inverter.

### Boiler draw matches the LP (`boiler_draw_lp_consistent`)

**Default: on.** Advanced options. A missing key counts as on; only an explicit off restores the old behaviour.

| | |
|---|---|
| **OFF** | As before: the measured electric boiler kWh per day is turned into the planned thermal draw with the reference heating COP (about 3.7). With a learned heat rate this overestimates the electric draw of the plan by a factor of about 2.7. |
| **ON** | With a learned heat rate the same conversion uses the LP's own thermal kWh per electric kWh, so the LP spends the measured electric kWh again. Without a learned rate nothing changes. Floor and cap of the draw still apply. |

`draw_basis` in the boiler diagnostics shows `learned_draw_kwh_el`, `planned_draw_kwh_el` and `conversion`. The inverter cutoff, registers and emergency reserve are never touched.

### Serialize control writes (`serialize_control_writes`)

**Default: on.** Advanced options. A missing key counts as on; only an explicit off restores the old behaviour.

| | |
|---|---|
| **OFF** | As before: every control write is sent in order, even when an earlier write to the same entity, or the Home Assistant automation it started, is still running. |
| **ON** | A write to an entity whose earlier write is still being awaited is skipped, not queued. A write to the dispatch power or dispatch duration helper while the automation that the previous write started (`automation.alphaess_update_dispatch_power`, `automation.alphaess_update_force_charging_duration_2`, mode `single`) is still running is held back and sent once that automation is idle again (at most about 10 seconds); of several held writes only the latest is sent, so the final setpoint always arrives. Every write that is not sent at once is counted as `skipped_overlapping_writes` in the `control` block of the diagnostics. Writes to other entities are not held up. A failing or cancelled write frees its entity. Without those automations nothing is held. |

Confirmed source: the Home Assistant system log of the installation showed `Already running` warnings for those two automations (10 and 1 times in 30 hours). The integration wrote the helper twice within 0.3 to 2.7 seconds (for example the force-charging duration 3.0, then 2.5), so the second state change hit the `single`-mode automation while it still ran.

The inverter's own 10 % discharge cutoff and the inverter registers are never changed.

### Write budget in plan (`write_budget_constraint`)

**Default: off.** Advanced options. It must not be switched on until practice evidence of the write-budget shadow exists.

| | |
|---|---|
| **OFF** | The plan is as before: one solve. The planner does not know the daily write budget, so a hold it plans may be skipped by the execution layer (the battery then covers the house). |
| **ON** | After the first solve the planner checks the planned holds against the write budget (the `write_feasibility` shadow). When some holds could not be carried out, those quarters may not hold: they become self-consume quarters and the plan is solved once more. At most 2 solves; when the second solve fails, or does not leave fewer infeasible holds, the first plan is kept. |

With the option on, the plan's discharge power limit also gets the same 5 % margin that charge already has (the limit is multiplied by 0.95, on top of any learned limit). Design choice: margin only, there is no discharge SoC band table. With the option off the discharge limit is unchanged.

The option only removes holds. The emergency reserve floor, the inverter's own 10 % discharge cutoff and the inverter registers are never changed. The two costs are shown in `write_feasibility.lp_constraint` of the diagnostics.

### Cap plan rows on achievable power (`planner_cap_rows_on_achievable_power`)

**Default: on** (since the #5234 replay). Advanced options.

Result of the synthetic on/off replay (`scripts/benchmark_cap_rows_replay.py`, invented evening like 30-12, 24 quarters, discharge band 7 kW at 50-70 % SoC, wear 0.05 EUR per DC kWh, plan executed open loop against the true band; 15 cases, aggregate only): rows above the band 30 off versus 0 on (2 of 24 quarters per case); summed net cost including wear: off -26.955, on -35.920 (difference -8.965, lower is better), wear 16.960 off versus 18.120 on, energy moved 334.7 kWh off versus 357.2 kWh on. The net result with the cap on is not worse, so the default is on. Limits: synthetic data, one band shape, open-loop execution.

| | |
|---|---|
| **OFF** | The plan is as before: one learned limit read at the SoC at planning start bounds every quarter. |
| **ON** | Every planned charge and discharge row is capped on the learned limit (`min(configured, guard-approved learned)`) of the band of the SoC that quarter is expected to start at, per direction (7 kW means at most 1.75 kWh per quarter). The plan is solved again with the lowered bound on the rows above their cap (6 rounds at most); energy above the cap moves to another quarter or lapses. A failed re-solve keeps the previous plan. |

The scalar limit did not bind because it is read once, at the SoC at planning start, and then holds for the whole horizon: a plan that starts above a band edge keeps the higher limit for quarters that fall into a lower band. The option only lowers power. The reserve floor, the inverter's own 10 % discharge cutoff and the registers are never touched.

### Count the grid-charge margin once (`grid_margin_single_count`)

Default off. Every AC kWh the battery charges carries the hold threshold (`battery_hold_threshold_eur_per_kwh`); a grid-charged kWh also carries the grid-charge hurdle, so its margin is counted twice.

| | |
|---|---|
| **OFF** | The plan is as before: a grid-charged kWh carries the hurdle and the hold threshold. Nothing is added to the model. |
| **ON** | The hold threshold is taken off per kWh of grid charging, so a grid-charged kWh carries the hurdle only. PV charging keeps the hold threshold. The model also gets two upper bounds per quarter, grid charge at most the battery charge and at most the grid import; without them the LP would be unbounded. The configured hold threshold itself is unchanged, so the hold-value gate keeps working. |

A replay of 21-30 December 2026 showed no net benefit for 2027 yet (more grid charging, more wear), which is why it stays off.

### Charge from PV surplus only (`pv_charge_surplus_only`)

Default off. Option label: "Charge from PV surplus only". Without it, the optimizer can book PV that the house consumes at the same moment as battery PV charging, even while the house imports from the grid.

| | |
|---|---|
| **OFF** | The plan is as before. Nothing is added to the model. |
| **ON** | Per quarter, battery charge from PV is limited to the PV surplus above the house load. The optimizer adds one row per quarter: grid charge is at least the AC charge minus the PV surplus (`max(0, pv - load)`). PV that is consumed alongside grid import cannot be booked as battery PV charge. PV surplus above the load still charges the battery without the grid-charge hurdle, and grid charging still goes to the cheapest quarters. |

Switch it on when you want the plan to show only real PV surplus as PV charging and every other charged kWh as grid charging. Off keeps the plan exactly as before.

### Tolerate role gaps (`tolerate_role_gaps`)

**Default in code: off.** Advanced options. Release 1.0.0-beta.122 tells the installer to switch it **on** at install, because the options form freezes the stored value on submit and a changed code default would not reach an installation that already saved the form. The code default (`DEFAULT_TOLERATE_ROLE_GAPS`) stays off.

| | |
|---|---|
| **OFF** | A day's base load is summed only from complete role measurements, as before. |
| **ON** | Two effects. (1) Up to four missing airco or boiler role quarters per day are filled (mean of the neighbouring quarters) when the base load of the heating fit is summed. (2) For the load double-count check a day counts with at least 72 covered quarters of 96 (75 percent, scaled for 92 and 100 quarter days) instead of 88; plan and actual are compared over the same quarters. |

Rollback. Switch it off again when the load double-count check deviates after 3 valid days.

### Evening hold probe (`evening_hold_probe`)

**Default: off.** Advanced options. Shadow only: nothing the probe computes is ever applied.

| | |
|---|---|
| **OFF** | No extra solve happens; the plan and the diagnostics are as before. |
| **ON** | After each planner run the same problem is solved four more times: with the charge-ceiling envelope off, with the hold threshold at 0, with the terminal value replaced by a constant slope (the first-segment slope of the real one), and with all three combined. Per variant the diagnostics record the plan cost, the cost difference against the plan in use, the evening hold in kWh above the reserve and the end SoC. This costs four extra solves per run. |

The probe measures why the battery can stay above the reserve in the evening; it proves no fix. The reserve, the inverter's own 10 % discharge cutoff and the registers are never touched. The record is `write_feasibility.evening_hold_probe` in the diagnostics.

### Planner variants (`planner_variant_shadow`)

**Default: off.** Advanced options. Mode: shadow: nothing a variant computes is ever applied.

| | |
|---|---|
| **OFF** | No extra solve happens; the plan and the diagnostics are as before. |
| **ON** | After each successful planner run the same problem is solved once per registered variant, in the executor with a time limit of 10 seconds. Per variant the diagnostics record the status, the solve time, an estimated euro difference and the number of quarters whose net battery energy differs from the plan in use. Without a registered variant nothing is solved. |

The euro figure is a flat-price estimate, not a bound. The reserve, the inverter's own 10 % discharge cutoff and the registers are never touched. The record is `write_feasibility.planner_variant_shadow` in the diagnostics and lives in memory only.

### Cap on estimated prices (`estimated_price_cap`)

**Default: off.** Advanced options.

| | |
|---|---|
| **OFF** | The plan is unchanged: estimated quarters keep their own estimated price. |
| **ON** | A quarter whose price is estimated (not yet published) is capped at the price of the same position one day earlier, when that position is a published quarter. Published quarters are never changed. The capped series feeds the planner and the outlook only. |

The cap only lowers a price, never raises it. The reserve, the inverter's own 10 % discharge cutoff and the registers are never touched. What the cap would do is always visible, also when the option is off, in `insight.price_fill.estimated_cap_shadow` in the diagnostics.

### Battery investment (gross)

**What do I enter?** What your battery cost, including tax and installation.

**Unit:** EUR. **Range:** 0 – 1,000,000, step 1. **Required:** no.

**What for?** For the *Battery Return* sensor, which tracks how much you have
recovered, and for the derived battery wear cost.

**Leave it empty?** Then the default of 11,000 EUR gross is used, together with the
default subsidy of 1,250 EUR (net 9,750 EUR, no boiler). An investment you enter
always wins, and an explicit subsidy of 0 is kept. With the option `battery_investment_require_configured` on (default off), an empty amount is shown as unknown (`battery_investment_not_configured`) in the finance figures instead; the wear cost and the plan still use the default.

### Subsidy received · Other one-time credit

Amounts deducted from your gross investment. Same unit and range. They feed *Battery Return* and the wear cost. An empty subsidy means the default of 1,250 EUR; enter 0 for no subsidy. An empty other credit means 0.

### Purchase date

**What is this?** The purchase date, so the payback period is counted from the right
moment.

**Leave it empty?** The period is simply not stated; the rest of the sensor works.

⚠️ **Known behaviour:** these four optional money fields currently cannot be *cleared*
through the interface. Fill one in and empty it later, and the old value is kept.
Entering a different value works normally.

### Tariff rules and supplier (optional)

**What is this?** The optional statutory fields on the "Statutory values - override only" page (menu entry *Supplier: statutory values*) (empty means automatic): the energy tax (`energy_tax_eur_kwh`, `energy_tax_table`), `export_tax_refund_eur_kwh`, `export_floor_eur_kwh`, `feed_in_fee_eur_kwh`, your own yearly tax reduction (`tax_reduction_eur_year` with `tax_reduction_from`: used by the contract comparison from the calendar year of that date; empty means the built-in value). The supplier choice (`supplier_id`, `contract_id`) stays on the supplier and prices page.

**Leave it empty?** Then the supplier terms are simply not used. The tariff rules date is not a field: the rules are selected automatically, and the page description shows the active date, its source (automatic or a stored override) and the fields that are not confirmed. A date stored by an older version stays in force as an override; supplier and contract must be chosen together or both left empty.

After you choose a supplier and contract and save, a **Confirm your supplier terms** step follows: check each component, optionally enter your own value, and confirm. Values marked unconfirmed (including the 2027 rules, which are not final yet) are never applied silently. When the registry changes your profile, prices keep using the last confirmed profile and a repair issue asks you to confirm again. Details: [Economics: supplier registry](economics.md#supplier-registry-2027-rules-and-confirmation).

---

## Emergency backup reserve

Optional options page, off by default. When enabled, the manual minimum reserve is replaced
by an automatic reserve that follows the risk of a grid outage; the physical safety limits
stay in force. Location, postcode and API key stay on this installation. All fields,
sources, defaults and dashboard cards are described in
[Emergency backup reserve](emergency-reserve.md).

---

## The two sign conventions

This is the setting most often got wrong, and the consequences are large: with the wrong
convention Alpha EMS reads charging as discharging, or importing as exporting.

### Testing the battery

1. Look at your battery at a moment when it is **clearly charging**.
2. Look at your *Battery power* sensor's value.
3. Is there a **minus** sign (`-1200 W`)? → choose *Negative means charging*.
4. Is there **no** minus sign (`1200 W`)? → choose *Positive means charging*.

For AlphaESS the first is almost always right, which is why it is the default.

### Testing the grid

1. Pick a moment when you are **certain you are importing** — evening, no sun, no
   battery discharging.
2. Look at your *Grid power* sensor.
3. `+1200 W` → choose *Positive means importing from the grid*.
4. `-1200 W` → choose *Negative means importing*.

### How do you spot a wrong setting?

Download diagnostics and look at the energy balance. With an inverted sign the residual
is ten to twenty times its allowance — impossible to miss. See
[Diagnostics](diagnostics.md#is-the-energy-balance-healthy).

---

## Next

[How Alpha EMS works](how-it-works.md) · [Control and safety](control-and-safety.md)
