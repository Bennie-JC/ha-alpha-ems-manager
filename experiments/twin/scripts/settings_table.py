"""Aggregate the sample-week results of the DP settings experiment into markdown tables.

usage: python scripts/settings_table.py results/synthetic-2027-current/sample-weeks
"""
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
WEEKS = ["2025-01-13", "2025-04-14", "2025-07-14", "2025-10-13"]
PROFILES = [("live", "P0 live"), ("degradation", "P1 degradation"), ("fine", "P2 fine (hourly)"), ("matched-eff", "P3 matched-eff")]


def load(p, w):
    f = root / p / w / "summary.json"
    return json.loads(f.read_text()) if f.exists() else None


rows = {}  # label -> week -> dict
rt = {}
for p, label in PROFILES:
    for w in WEEKS:
        s = load(p, w)
        if not s:
            continue
        pf = s["strategies"]["perfect_foresight_lp"]["savings_vs_no_battery_eur"]
        t = json.loads((root / p / w / "timings.json").read_text())["current_integration"]
        d = s["strategies"]["current_integration"]
        rows.setdefault(label, {})[w] = (d, pf)
        rt.setdefault(label, []).append(t)
live = {w: load("live", w) for w in WEEKS}
for name, label in (("self_consumption", "self_consumption (AlphaESS default)"), ("mpc_lp", "mpc_lp"), ("perfect_foresight_lp", "perfect_foresight_lp")):
    for w in WEEKS:
        if live[w]:
            d = live[w]["strategies"][name]
            pf = live[w]["strategies"]["perfect_foresight_lp"]["savings_vs_no_battery_eur"]
            rows.setdefault(label, {})[w] = (d, pf)


def cell(d, pf):
    return f"{d['savings_vs_no_battery_eur']:+.2f} ({100 * d['savings_vs_no_battery_eur'] / pf:.0f} %)"


print("### SoC-adjusted savings vs no_battery, € (% of PF)\n")
print("| Strategy | " + " | ".join(WEEKS) + " | Total |\n|---|" + "---|" * 5)
tot = {}
for label, ws in rows.items():
    sav = sum(d["savings_vs_no_battery_eur"] for d, _ in ws.values())
    pf = sum(p for _, p in ws.values())
    tot[label] = (sav, pf)
    print(f"| {label} | " + " | ".join(cell(*ws[w]) if w in ws else "n/a" for w in WEEKS) + f" | {sav:+.2f} ({100 * sav / pf:.0f} %) |")
print("\n### Cycles / degradation € (twin accounting 0.04 €/kWh DC) per week, total\n")
print("| Strategy | " + " | ".join(WEEKS) + " | Total |\n|---|" + "---|" * 5)
for label, ws in rows.items():
    c = sum(d["cycles"] for d, _ in ws.values())
    g = sum(d["degradation_eur"] for d, _ in ws.values())
    print(f"| {label} | " + " | ".join(f"{ws[w][0]['cycles']:.1f} / {ws[w][0]['degradation_eur']:.2f}" if w in ws else "n/a" for w in WEEKS) + f" | {c:.1f} / {g:.2f} |")
print("\n### DP runtime per call\n")
print("| Profile | calls (4 weeks) | mean ms (per week) | p95 ms (per week) |\n|---|---|---|---|")
for label, ts in rt.items():
    print(f"| {label} | {sum(t['dp_calls'] for t in ts)} | " + " / ".join(f"{t['dp_mean_ms']:.0f}" for t in ts) + " | " + " / ".join(f"{t['dp_p95_ms']:.0f}" for t in ts) + " |")
print("\n### Share of the gap to mpc_lp / PF closed (totals)\n")
base = tot.get("self_consumption (AlphaESS default)")
labs = [l for l in tot if l.startswith("P")]
mpc = tot["mpc_lp"][0] if "mpc_lp" in tot else None
for l in labs:
    print(f"- {l}: {tot[l][0]:+.2f} € = {100 * tot[l][0] / tot[l][1]:.0f} % of PF" + (f"; {100 * tot[l][0] / mpc:.0f} % of mpc_lp savings" if mpc else ""))
