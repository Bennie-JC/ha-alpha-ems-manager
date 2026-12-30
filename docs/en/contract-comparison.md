🇳🇱 [Nederlands](../nl/contract-comparison.md) | 🇬🇧 **English**

# Contract comparison

**In one sentence:** an indicative annual cost range per energy contract, based on your
own quarter-hour profile, with a status for every price component.

> **Current limitation.** The service prices the flows your installation has measured.
> It needs quarters in the learning store that have a measured grid import, a measured
> grid export and a matching market price. Without such quarters (for example on a
> fresh install, or when no price history is held yet) it returns
> `unavailable_reason: no_flow_data` and an empty `contracts` list. The result is only
> as good as the amount of measured data behind it; see `basis` below.

## What it is, and what it is not

The comparison gives ranges, not a verdict. It never orders contracts, never names a
"best" one and never tells you to switch. Every report carries the same fixed
disclaimer. Your data stays local: nothing is sent to a supplier or to any outside
service.

## Method

1. **Measured flows.** The input is your own measured grid import and export per
   quarter-hour, taken from the learning store, together with the market price of
   each quarter. Quarters that miss an import, an export or a price are skipped.
2. **Per-quarter prices.** Every usable quarter is priced with the market price of that
   quarter plus the contract's components (markup, energy tax, fixed fees, VAT).
3. **Scaled to one year.** The usable quarters are a sample, not a full year of data.
   They are scaled to one year of 365 days before the annual cost is added up, so the
   fewer measured days there are, the less the range tells you.
4. **Same flows for every contract.** The same measured flows are priced under each
   contract. The battery plan is not calculated again per contract, so the result does
   not show how you would change your behaviour under another contract.
5. **Sensitivity.** The result is repeated with a more and a less volatile market, and
   with each published conflicting value of a component, and the widest outcomes form
   the range.

## The service and the report

`compare_contracts` is a Home Assistant service that returns a response (it changes
nothing). The optional field `entry_id` selects the integration entry. The same report
appears in the diagnostics under `contract_comparison`.

Top level fields:

| Field | Meaning |
|---|---|
| `report_version` | Version of the report layout |
| `rules_reference_date` | The local date whose tax and levy rules were used |
| `disclaimer` | The fixed disclaimer, as `en` and `nl` text |
| `basis` | Present when quarters were found: `days` (number of days used) and `flows` (a description of the input) |
| `contracts` | One entry per contract |
| `truncated` | `true` when more contracts were given than the report holds |
| `unavailable_reason` | Only when `contracts` is empty: `no_supplier_selected` (no supplier or contract chosen), `terms_invalid` (your stored terms cannot be read), `own_profile_unavailable` (no profile of your contract applies on the reference date), `supplier_profile_unconfirmed` (the applicable profile version is not confirmed and a component is unknown or decision-relevant; `unknown_kinds` lists them), `invalid_inputs` (the stored flows could not be read) or `no_flow_data` |

Fields per contract:

| Field | Meaning |
|---|---|
| `contract`, `own` | The contract name, and whether it is the one you selected |
| `annual_cost_eur` | `low` and `high`: the annual cost range (positive = money paid) |
| `provisional` | `true` when any component is unconfirmed |
| `source_date` | Date of the published data the contract is based on |
| `components` | Per component: `name`, `status`, `source_date`, `provisional` |
| `volatility` | One range per volatility factor (label such as `x1.5`) |
| `conflicts` | One range per component with conflicting published values |
| `summary` | A neutral sentence in `en` and `nl` |

Example (invented household: 3,500 kWh per year, 4 kWp solar, 10 kWh battery). A
contract can read: annual cost `low` 610, `high` 690, `provisional` true. The sentence
then says the contract would cost EUR 610 to 690 per year. That is a range for this
invented household, not a prediction for yours.

## Reading a range and a status

- The range is a low and a high value. A wider range means more is uncertain: an
  unconfirmed component, a volatile market or conflicting published values.
- The status of a component tells how sure the data is. **Unconfirmed** means the value
  comes from a source nobody has checked against your contract yet. It is treated as
  provisional and it widens the range. It is never applied silently.
- `rules_reference_date` is the local date on which the report was built. Rules that
  apply on that date are used.

## Limits

- **Flexible loads.** The per-contract LP library (`run_contract_lp`) can carry
  flexible loads (EV, boiler, airco) through `load_factories`, solved per window, so a
  need that spans past a window is an approximation. The service does not pass any
  loads yet: today's comparison includes battery, PV and base load only.
- **2026 netting credit.** The credit for returned energy depends on your annual
  volume, which is only known at the end of the year. Pricing measured flows, scaled to
  one year, under the 2026 rules is therefore an approximation.
- **Measured flows only.** Because the battery is not re-planned per contract, the
  comparison does not capture a change in how you would use the battery.
- **2027 energy tax.** The 2027 level is unconfirmed until the Eerste Kamer vote on
  2026-12-15. It is shown as unconfirmed; follow the status in the tariff rules and
  not this page.
- **Battery double energy tax.** The correction for a home battery that is taxed twice
  is only an input of the comparison (`battery_double_tax_correction_eur`). The service
  does not pass it yet, so it is 0 here, and the finance day result does not include
  it either.
- **Bonuses have conditions.** A bonus counts only when you confirmed its condition
  (see below). Otherwise it is left out of the range.
- **Per-contract results are ranges.** They are not a recommendation.
- **Published data.** Contract data comes from the supplier's published conditions
  and can be out of date; check the supplier's own conditions.

## Correcting your personal terms

Personal discounts, member discounts and bonus conditions are not in published data.
You enter them yourself:

1. Open the integration options and go to the supplier and prices page.
2. Choose your supplier and open the step that confirms the supplier terms.
3. For each component, confirm the profile as shown or enter your own value. An own
   value counts as confirmed.
4. Tick the bonus conditions that really apply to you.

These terms are stored in the options of your own Home Assistant installation. They
are not part of the report or of the diagnostics block, and Alpha EMS sends them nowhere.

## Further reading

[Economics](economics.md) · [Diagnostics](diagnostics.md) · [Configuration](configuration.md)
