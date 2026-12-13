"""Aggregate the sample-week results of the settings experiment into markdown tables.

usage: python scripts/settings_table.py results/synthetic-2027-current/sample-weeks

The ``ems`` directory supplies the ``ems_lp`` row. A missing directory or week renders
``n/a``.
"""

import json
import sys
from pathlib import Path

WEEKS = ["2025-01-13", "2025-04-14", "2025-07-14", "2025-10-13"]
# (directory, label, replan interval in 15-minute steps)
PROFILES = [
    ("live", "P0 live", 1),
    ("degradation", "P1 degradation", 4),
    ("fine", "P2 fine", 4),
    ("matched-eff", "P3 matched-eff", 4),
    ("degradation-quarterly", "P1 degradation", 1),
]
EMS_DIR = "ems"
SELF_LABEL = "self_consumption (AlphaESS default)"


def interval_name(n):
    return {1: "quarterly", 4: "hourly"}.get(n, f"every {n} steps")


def _read(f):
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return None


def main(root: Path) -> str:
    root = Path(root)
    out = []

    def load(p, w):
        return _read(root / p / w / "summary.json")

    def strat(s, name):
        d = ((s or {}).get("strategies") or {}).get(name)
        return d if isinstance(d, dict) and "savings_vs_no_battery_eur" in d else None

    live = {w: load("live", w) for w in WEEKS}

    def live_pf(w):
        d = strat(live[w], "perfect_foresight_lp")
        return d["savings_vs_no_battery_eur"] if d else None

    rows = {}  # label -> week -> (dict, pf)
    for p, name, default in PROFILES:
        label = f"{name} ({interval_name(default)})"
        for w in WEEKS:
            s = load(p, w)
            d = strat(s, "current_integration")
            pf = strat(s, "perfect_foresight_lp")
            pf = pf["savings_vs_no_battery_eur"] if pf else None
            if d and pf is not None:
                rows.setdefault(label, {})[w] = (d, pf)
        rows.setdefault(label, {})
    for w in WEEKS:
        d, pf = strat(live[w], "self_consumption"), live_pf(w)
        if d and pf is not None:
            rows.setdefault(SELF_LABEL, {})[w] = (d, pf)
    ems_label = "ems_lp"
    rows.setdefault(ems_label, {})
    for w in WEEKS:
        s, pf = load(EMS_DIR, w), live_pf(w)
        d = strat(s, "ems_lp")
        if d and pf is not None:
            rows[ems_label][w] = (d, pf)
    for name in ("mpc_lp", "perfect_foresight_lp"):
        for w in WEEKS:
            d, pf = strat(live[w], name), live_pf(w)
            if d and pf is not None:
                rows.setdefault(name, {})[w] = (d, pf)

    def pct(a, b):
        return f"{100 * a / b:.0f}" if b else "n/a"

    def cell(d, pf):
        sav = d["savings_vs_no_battery_eur"]
        return f"{sav:+.2f} ({pct(sav, pf)} %)"

    out.append("### SoC-adjusted savings vs no_battery, € (% of PF)\n")
    out.append("| Strategy | " + " | ".join(WEEKS) + " | Total |\n|---|" + "---|" * 5)
    tot = {}
    for label, ws in rows.items():
        if not ws:
            out.append(f"| {label} | " + " | ".join(["n/a"] * len(WEEKS)) + " | n/a |")
            continue
        sav = sum(d["savings_vs_no_battery_eur"] for d, _ in ws.values())
        pf = sum(p for _, p in ws.values())
        tot[label] = (sav, pf)
        out.append(
            f"| {label} | "
            + " | ".join(cell(*ws[w]) if w in ws else "n/a" for w in WEEKS)
            + f" | {sav:+.2f} ({pct(sav, pf)} %) |"
        )
    out.append(
        "\n### Cycles / degradation € (twin accounting 0.04 €/kWh DC) per week, total\n"
    )
    out.append("| Strategy | " + " | ".join(WEEKS) + " | Total |\n|---|" + "---|" * 5)
    for label, ws in rows.items():
        if not ws:
            out.append(f"| {label} | " + " | ".join(["n/a"] * len(WEEKS)) + " | n/a |")
            continue
        c = sum(d["cycles"] for d, _ in ws.values())
        g = sum(d["degradation_eur"] for d, _ in ws.values())
        out.append(
            f"| {label} | "
            + " | ".join(
                f"{ws[w][0]['cycles']:.1f} / {ws[w][0]['degradation_eur']:.2f}"
                if w in ws
                else "n/a"
                for w in WEEKS
            )
            + f" | {c:.1f} / {g:.2f} |"
        )
    out.append("\n### Share of the gap to mpc_lp / PF closed (totals)\n")
    labs = [k for k in tot if k.startswith("P")]
    mpc = tot["mpc_lp"][0] if "mpc_lp" in tot else None
    for k in labs:
        out.append(
            f"- {k}: {tot[k][0]:+.2f} € = {pct(tot[k][0], tot[k][1])} % of PF"
            + (f"; {pct(tot[k][0], mpc)} % of mpc_lp savings" if mpc else "")
        )
    return "\n".join(out)


if __name__ == "__main__":
    print(main(Path(sys.argv[1])))
