# Terminal battery value review

Research note. No behaviour change. It checks whether the terminal value of
about EUR 0.295/kWh (the first slope of the end-of-horizon battery value) is
sensible when a higher price peak is known for the day after the horizon.
All prices below are synthetic; no household data is used.

## How the terminal value is derived

`terminal_from_scenarios` and `terminal_from_outlook` in
`custom_components/alpha_ems_manager/ems/optimizer/terminal.py` build a
concave piecewise-linear value of the stored energy `x` (DC kWh above the
minimum SoC) that the LP adds to its objective at the horizon end. The shared
`_build` step makes three slopes:

- `s_high = high_import * eta_d - wear` for the first `b1 = load / eta_d` kWh
  (energy that avoids buying from the grid later),
- `s_mid = min(s_high, mean(later_export) * eta_d - wear)` up to
  `b2 = usable - surplus * eta_c`,
- `s_low = min(s_mid, min(later_export) * eta_d - wear)` up to `usable`.

`high_import` is the mean of the later import prices
(`terminal_from_scenarios`) or of their top 20 % (`terminal_from_outlook`),
and in every production path it is **capped** by
`conservative_import_price(later, trailing) = min(q25(later), mean(trailing))`
(`max_high_import_eur_kwh`). Only the first slope is shown as
`plan_terminal_slope_eur_kwh` (`slopes_eur_kwh[0]`); it is a display, not the
derivation.

The callers in `ems_bridge.py` choose the price window:

- `later_outlook` set (`terminal_basis` `conservative_outlook`):
  `terminal_from_outlook`. `_later_outlook` in `ems_runner.py` has no supplier
  prices beyond the horizon, so its "later" prices are the last 96 import and
  export quarters of the horizon, not the real next day.
- else `terminal_for_horizon` (`horizon_tail`): the trailing 24 h of the
  horizon, cycled when the horizon is shorter than a day.
- else `terminal_from_scenario_tail` (`scenario_tail`): the same window with
  P10/P50/P90 load and PV for the expected net load and surplus.

Consequence: the first slope is bounded by the 25th percentile of a trailing
day of prices, minus wear. A known higher next-day peak after the horizon never
reaches the terminal value, because the production paths do not see it and the
cap would hold it at the quantile anyway. The EUR 0.295 figure is not a
constant: it is `q25 * eta_d - wear` of the trailing day.

## Synthetic replay

The script in the appendix replays the real `TerminalValue` code. Battery:
10 kWh, usable 8.5 kWh, eta 0.97, wear EUR 0.03/DC kWh, 5 kW. Load 0.3 kWh per
quarter, no PV, export price 30 % of import (floor 0.02). The start SoC is
2.0 kWh. Day 1 (96 quarters) is the horizon with an evening peak of EUR 0.364;
day 2 is after the horizon and has a peak of EUR 0.364, 0.408 or 0.500. Cost
basis for every row: day 1 planned with the terminal value, then day 2 planned
with hindsight from the resulting end SoC, both days costed, compared with a
hindsight optimum over both days (a DP on a 0.25 kWh SoC grid). "Loss" is the
extra cost of the row against that optimum. Rows: `none` (no terminal value),
`tail` and `outlook` (shipped derivation; `outlook` is fed the real day 2
prices here, more than production has), `uncapped` (candidate: the
`terminal_from_outlook` first slope without the conservative cap).

Winter-like day shape (night 0.335, morning 0.36, midday 0.34, evening peak,
late 0.345). The shipped first slope is exactly 0.295 here (q25 = 0.335).

| next-day peak | none | tail | outlook | uncapped (slope1) |
| --- | --- | --- | --- | --- |
| 0.364 | 0.000 | 0.000 | 0.000 | 0.000 (0.323) |
| 0.408 | 0.085 | 0.085 | 0.085 | 0.000 (0.366) |
| 0.500 | 0.105 | 0.105 | 0.105 | 0.204 (0.455) |

Solar-dip day shape (cheap midday 0.18, evening peak, q25 = 0.18). The shipped
first slope is 0.145.

| next-day peak | none | tail | outlook | uncapped (slope1) |
| --- | --- | --- | --- | --- |
| 0.364 | 0.059 | 0.059 | 0.059 | 0.528 (0.323) |
| 0.408 | 0.059 | 0.059 | 0.059 | 0.528 (0.366) |
| 0.500 | 0.059 | 0.059 | 0.059 | 0.528 (0.455) |

All values are EUR over the two days.

## Findings

- With the winter-like day the shipped value (0.295) ends the day with an empty
  battery, the same as no terminal value. When the next-day peak is 0.408 or
  0.500 this costs EUR 0.085 to 0.105 against hindsight. This matches the
  size of the open point (about EUR 0.1 per day), and it only occurs when the
  higher peak lies beyond the horizon.
- Making the first slope follow the later peak (uncapped) removes the loss at
  0.408 but is wrong at 0.500 (it holds the full 8.5 kWh, loss 0.204, because
  the later load cannot absorb it and exports are cheap) and badly wrong on the
  solar-dip day (loss 0.528 in all three cases: it holds energy that cheap
  midday prices refill for free). The cap is what prevents this.
- With a flat-peak next day (0.364) the shipped value is optimal.
- The 0.364 discharge threshold of the issue is not reproduced by the
  derivation: with these inputs discharge becomes worthwhile above
  `(0.295 + 0.03) / 0.97 = 0.335`. The threshold the planner shows also
  depends on the hold threshold and margins of `_hurdle_args`, which are out of
  scope here.
- In production the horizon usually already contains the published next-day
  prices, so the LP sees that peak directly. The terminal value only matters
  at the horizon end.

## Recommendation: keep

Keep the terminal value as derived. Reasons: the loss it leaves (about EUR
0.1 per day, only with a known peak beyond the horizon) is smaller than the
loss of the peak-following alternative in two of the three tested peaks and in
every solar-dip case, and the quantile cap is a deliberate protection against
over-holding.

No follow-up proposal is justified by this evidence. If one is wanted later,
it should be: use real next-day supplier prices for the `later_outlook` window
instead of the last 96 horizon quarters, and keep the cap. It needs real price
series for validation first.

Limits: synthetic prices only, one battery and one load level, a DP on a coarse
SoC grid, no PV. The numbers show direction and size, not a household result.

## Appendix: replay script

Save as `replay.py` and run `python3 -I replay.py` from the repository root.

```python
"""Synthetic replay of the terminal value (run from the repo root: python3 -I replay.py)."""

import sys

import importlib.util
import types

# Load terminal.py and battery.py without importing Home Assistant.
base = "custom_components/alpha_ems_manager/ems"
pkg = types.ModuleType("ems")
pkg.__path__ = [base]
sys.modules["ems"] = pkg
for name, sub in (("ems.assets", "assets"), ("ems.optimizer", "optimizer")):
    m = types.ModuleType(name)
    m.__path__ = [f"{base}/{sub}"]
    sys.modules[name] = m


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


battery_mod = load("ems.assets.battery", f"{base}/assets/battery.py")
term = load("ems.optimizer.terminal", f"{base}/optimizer/terminal.py")

BAT = battery_mod.BatterySpec(
    capacity_kwh=10.0, wear_eur_per_dc_kwh=0.03
)  # usable 8.5 kWh, eta 0.97 nominal
U = BAT.usable_kwh
ETA_C, ETA_D = BAT.nominal_efficiencies()
W = BAT.wear_eur_per_dc_kwh
Q = 96
LOAD = 0.3  # kWh per quarter
STEP = 0.25  # DC kWh grid
N = round(U / STEP)  # grid points 0..N (usable slightly off-grid: use N*STEP)
MAXK = 5  # 1.25 kWh DC per quarter


SHAPE = "winter"


def day(peak):
    if SHAPE == "winter":
        return [
            0.335
            if q < 24
            else 0.36
            if q < 36
            else 0.34
            if q < 64
            else peak
            if q < 84
            else 0.345
            for q in range(Q)
        ]
    out = []
    for q in range(Q):
        h = q / 4
        if h < 6:
            p = 0.22
        elif h < 9:
            p = 0.30
        elif h < 16:
            p = 0.18
        elif h < 21:
            p = peak
        else:
            p = 0.28
        out.append(p)
    return out


def exp_of(imp):
    return [max(0.02, p * 0.3) for p in imp]


def dp(imp, exp, start_k, terminal=None):
    """Min cost over the series; returns (cost, end_k path via policy)."""
    n = len(imp)
    top = int(U / STEP + 1e-9)
    tv = [terminal.value(k * STEP) if terminal else 0.0 for k in range(top + 1)]
    val = [-v for v in tv]  # cost-to-go at the end
    pol = []
    for t in range(n - 1, -1, -1):
        new, act = [], []
        for k in range(top + 1):
            best, ba = 1e18, 0
            for a in range(-MAXK, MAXK + 1):
                k2 = k + a
                if not 0 <= k2 <= top:
                    continue
                d = a * STEP
                ac = d / ETA_C if d > 0 else d * ETA_D
                g = LOAD + ac
                c = g * imp[t] if g >= 0 else g * exp[t]
                c += W * abs(d) + val[k2]
                if c < best:
                    best, ba = c, a
            new.append(best)
            act.append(ba)
        val = new
        pol.append(act)
    pol.reverse()
    k = start_k
    for t in range(n):
        k += pol[t][k]
    return val[start_k], k


def total(imp1, imp2, terminal, start_k, known_next=False):
    """Plan day 1 with terminal, then day 2 hindsight from the end SoC.

    Cost basis: both days, end SoC of day 2 valued at 0 (same for all)."""
    e1, e2 = exp_of(imp1), exp_of(imp2)
    if terminal == "hindsight":
        c, _ = dp(imp1 + imp2, e1 + e2, start_k)
        return c, None
    # day 1 with terminal; need the end SoC: recompute path cost without tv
    c1_tv, k_end = dp(imp1, e1, start_k, terminal)
    c1 = c1_tv + (terminal.value(k_end * STEP) if terminal else 0.0)
    c2, _ = dp(imp2, e2, k_end)
    return c1 + c2, k_end


def build(imp1, imp2, kind):
    load_kwh = Q * LOAD
    if kind == "tail":  # horizon_tail: window = day 1 itself
        w = imp1
        cap = term.conservative_import_price(w, w)
        return term.terminal_from_scenarios(
            w, exp_of(imp1), load_kwh, 0.0, BAT, max_high_import_eur_kwh=cap
        )
    if kind == "outlook":  # known next-day prices as the later period
        cap = term.conservative_import_price(imp2, imp1)
        return term.terminal_from_outlook(
            imp2, exp_of(imp2), load_kwh, 0.0, BAT, max_high_import_eur_kwh=cap
        )
    if kind == "uncapped":  # candidate: no conservative cap on the outlook
        return term.terminal_from_outlook(imp2, exp_of(imp2), load_kwh, 0.0, BAT)


if __name__ == "__main__":
    start_k = 8  # 2.0 kWh above the minimum SoC
    for shape in ("winter", "solar-dip"):
        SHAPE = shape
        imp1 = day(0.364)
        print(f"== shape {shape}, day-1 peak 0.364")
        for peak2 in (0.364, 0.408, 0.50):
            imp2 = day(peak2)
            h, _ = total(imp1, imp2, "hindsight", start_k)
            print(f"next-day peak {peak2:.3f}: hindsight {h:.3f}")
            for kind in ("none", "tail", "outlook", "uncapped"):
                tv = None if kind == "none" else build(imp1, imp2, kind)
                c, ke = total(imp1, imp2, tv, start_k)
                s1 = "-" if tv is None else f"{tv.slopes_eur_kwh[0]:.3f}"
                print(
                    f"  {kind:9s} loss {c - h:6.3f} EUR, end SoC {ke * STEP:4.2f} kWh, slope1 {s1}"
                )
```
