# PV per array and shared inverter limit (nl-real 2025, scenario 2027)

Question: what do east/west arrays and a shared hybrid-inverter AC limit do to the timing of PV and to the
savings of the strategies? **All orientations, tilts, kWp and limits below are generic EXAMPLE values**
(not any real installation). Setup for every row: `--data nl-real --year 2025 --scenario 2027
--capacity-kwh 10 --power-kw 5 --degradation-eur-kwh 0.04`, strategies `no_battery`, `self_consumption`,
`mpc_lp`, `perfect_foresight_lp`; full year per configuration (about 3-4 min each, so no sample weeks were needed).
Results: `results/pv-arrays-2025-{a-south,b-eastwest,c-eastwest-ac5,d-eastwest-ac3}/`.

```bash
B="--data nl-real --year 2025 --scenario 2027 --capacity-kwh 10 --power-kw 5 --degradation-eur-kwh 0.04 \
   --strategies no_battery,self_consumption,mpc_lp,perfect_foresight_lp"
python -m twin.run $B --pv-array south:6:180:35 --out results/pv-arrays-2025-a-south
python -m twin.run $B --pv-array east:3.6:90:30 --pv-array west:2.4:270:30 --out results/pv-arrays-2025-b-eastwest
python -m twin.run $B --pv-array east:3.6:90:30 --pv-array west:2.4:270:30 --inverter-ac-kw 5 --out results/pv-arrays-2025-c-eastwest-ac5
python -m twin.run $B --pv-array east:3.6:90:30 --pv-array west:2.4:270:30 --inverter-ac-kw 3 --out results/pv-arrays-2025-d-eastwest-ac3
```

| Configuration | Strategy | PV kWh/yr | PV before 10:00 / after 16:00 (%) | SoC-adj. total € | Savings vs no_battery € | % of PF | Curtailed kWh | Cycles |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| (a) south 6 kWp, tilt 35 | no_battery | 7227 | 10.2 / 19.4 | 185.51 | 0.00 |  | 0.0 | 0.0 |
|  | self_consumption | 7227 | 10.2 / 19.4 | 71.34 | 114.17 | 29.6 | 0.0 | 82.5 |
|  | mpc_lp | 7227 | 10.2 / 19.4 | -179.27 | 364.78 | 94.6 | 0.0 | 188.1 |
|  | perfect_foresight_lp | 7227 | 10.2 / 19.4 | -200.14 | 385.65 | 100.0 | 0.0 | 187.0 |
| (b) east 3.6 + west 2.4 kWp, tilt 30 | no_battery | 5844 | 14.6 / 20.5 | 255.26 | 0.00 |  | 0.0 | 0.0 |
|  | self_consumption | 5844 | 14.6 / 20.5 | 179.12 | 76.14 | 23.9 | 0.0 | 63.2 |
|  | mpc_lp | 5844 | 14.6 / 20.5 | -39.90 | 295.16 | 92.7 | 0.0 | 161.7 |
|  | perfect_foresight_lp | 5844 | 14.6 / 20.5 | -63.14 | 318.40 | 100.0 | 0.0 | 162.4 |
| (c) = b + `--inverter-ac-kw 5` | no_battery | 5844 | 14.6 / 20.5 | 255.26 | 0.00 |  | 0.0 | 0.0 |
|  | self_consumption | 5844 | 14.6 / 20.5 | 179.12 | 76.14 | 26.2 | 0.0 | 63.2 |
|  | mpc_lp | 5844 | 14.6 / 20.5 | -12.80 | 268.06 | 92.1 | 0.0 | 154.4 |
|  | perfect_foresight_lp | 5844 | 14.6 / 20.5 | -35.78 | 291.04 | 100.0 | 0.0 | 153.2 |
| (d) = b + `--inverter-ac-kw 3` (extra) | no_battery | 5844 | 14.6 / 20.5 | 255.26 | 0.00 |  | 0.0 | 0.0 |
|  | self_consumption | 5844 | 14.6 / 20.5 | 179.63 | 75.63 | 28.5 | 80.0 | 63.2 |
|  | mpc_lp | 5844 | 14.6 / 20.5 | 12.55 | 242.71 | 91.3 | 1.3 | 145.4 |
|  | perfect_foresight_lp | 5844 | 14.6 / 20.5 | -10.51 | 265.77 | 100.0 | 1.1 | 144.4 |

Shares are of the annual PV energy in local time. "SoC-adj. total" is the net cost plus degradation minus the value of the
end-minus-start SoC (README, "Accounting of the end SoC"); savings and "% of PF" use it. **"% of PF" is relative to the
perfect-foresight LP of the SAME configuration**, so it is not comparable across rows; compare the € savings instead.
`perfect_foresight_lp` is a near-upper bound (constant-efficiency LP re-simulated on the true model), and the MPC can
exceed 100 % on short windows because of the SoC valuation; over the full year it stays below.

## Reading

* **Timing.** East+west moves PV out of the midday: 14.6 % of the yield falls before 10:00 (south: 10.2 %) and 20.5 % after
  16:00 (south: 19.4 %). The yield is lower for the same 6 kWp (5.8 vs 7.2 MWh/yr) because the tilt-30 east/west planes see
  less annual irradiation than a tilt-35 south plane.
* **Savings.** With less midday PV the no_battery cost rises (255 vs 186 €) and every battery strategy saves less in absolute
  terms (mpc_lp 295 vs 365 €, perfect foresight 318 vs 386 €); self-consumption falls from 114 to 76 €. Part of this is the lower
  yield, not the timing; the table cannot separate the two (that would need an east/west case scaled to equal yield).
* **Shared AC limit.** The simulated east+west peak is 3.7 kW, so a 5 kW limit never clips PV (curtailed 0 kWh). It still costs
  money, by capping what the battery can do through the inverter: grid charging and discharge to the load/grid are held to
  `L +- pv` instead of the full battery power. mpc_lp loses 27 € (295 -> 268 €) and perfect foresight 27 € (318 -> 291 €), cycles drop by about 8.
  Self-consumption does not notice (its power stays below 5 kW). At 3 kW (extra case d) PV starts to be clipped (80 kWh for
  self-consumption, about 1 kWh for the optimisers, which pre-charge or discharge before the peak) and savings fall another
  ~25 € (mpc_lp 243 €).

## Limitations

* **Tilt and orientation are assumed** (example values; the real ones are not in git). Everything is sensitive to them.
* **No measured PV exists yet.** The model is a transposition of the De Bilt snapshot (GHI only: diffuse split by Erbs,
  Hay-Davies sky model, albedo 0.2, 15-min grid interpolated from hourly means), then the same placeholder PV model as before
  (system factor 0.86, temperature derating). Checked only against the snapshot's own tilted irradiance for a south plane at 35 degrees:
  annual agreement within 0.5 %, monthly within about 9 % (the snapshot's tilt is not documented). No shading, no soiling, no
  inverter clipping of the DC array outside the shared limit.
* **DC-coupled simplification.** The battery efficiency bands stay AC-referred as in the rest of the twin, and `pv_kw` already
  includes the losses, so there is no separate inverter efficiency (no double counting). The AC limit applies only when a
  battery (the hybrid inverter) is installed; `no_battery` is not limited. The LP may curtail while discharging (wasteful, never
  preferred except at negative prices), the simulator instead limits the discharge, so a plan can lose a little in re-simulation.
* **Forecast error per array** is synthetic: independent per issue, growing with lead, with 70 % of the log-error variance common to the
  arrays. The bias-correction hook (per array and hour of day) is only unit-tested on synthetic data and is not used in these runs.
  Day-ahead daily PV MAPE is 27 % in all configurations, in line with the earlier calibration (25-35 %), so the forecast-based
  results are an upper estimate like the rest of the MPC results.
* The pessimistic forecast sensitivity of the main report was not repeated here.

Note: the numbers above were computed from `results/`, which was generated with other battery defaults and is not regenerated.
