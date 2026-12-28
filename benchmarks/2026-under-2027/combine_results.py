"""Combine the per-group year results into the annual table.

Each parallel agent runs its strategies over the whole year in one continuous
timeline and writes one file ``<group>.json`` (groups: reference, s3, s4,
variants, joint; old names base/s0 and s4s5 are aliases) in the shape of
``run_benchmark.py``/``run_planners.py`` ``results.json``: ``monthly`` entries
with ``strategies`` per month, the
``modelled`` flag (months with simulated quarters) and ``complete``. Periods of
different runs are never stitched: a (month, strategy) pair in two groups must
agree, else ``ValueError``. A missing group is listed as missing, not an error.
A file without ``monthly`` is a status note, listed in the output.

Calibration proof: every data group must declare ``calibration_sha256`` equal
to the sha256 of the canonical calibration file (pinned in
``scripts/calibration_source.py``; the file itself is kept outside git, and
``--calibration PATH`` compares against another file instead). A group without
it or with another hash is
listed as "calibration not proven" and kept out of the totals (own section).

The views follow the runner: ``measured_only`` (complete, not modelled months),
``modelled`` (complete months with simulated quarters) and ``full_year`` (all
complete months). Output: the three views, the measured-only view scaled
linearly to 365 days, the full year scaled to 365 days for the uncovered days,
and the sensitivity range from ``results/sensitivity.json`` (its ``annual_eur``
block, or a bare mapping ``case -> strategy -> number or {"full_year_eur":
number}``; the file is also passed through). ``results/split_proof.json`` is
passed through as is.

Final table (``combined.json`` / ``combined.md``): the official figure per
strategy is the whole single trace, every month including the partial last one;
it must equal the group file's ``annual.totals`` (else ``ValueError``). Per
strategy: total and end-SoC-adjusted cost, per month, the difference to S0 (no
battery) and S1 (plain self-consumption), the gap to perfect foresight of the
same scope (R; joint runs against J_perfect_foresight_theoretical), cycles,
wear and the kind (causal, noisy oracle, theoretical). Free-end figures from the
same files (``comparison``, ``superseded_free_end``, the split proof's runner
comparison) are listed apart, labelled SUPERSEDED / non-official.
``combined.json`` passes ``check_sim_output``. The group files and the final
table are derived from private meter data and stay outside git (a git-ignored
copy in ``results/`` or ``$BENCH_PRIVATE_RESULTS``); ``results/MANIFEST.md``
records their sha256.

Usage::

    python combine_results.py --results-dir RESULTS_DIR --out OUT_DIR

Figures are simulations (S0-S5) or theoretical (R); the result files are private
aggregates, so ``--out`` must be outside git.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_SCRIPTS = Path(__file__).resolve().parent / "scripts"
for _p in (str(_REPO), str(_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import calibration_source as cs  # noqa: E402

from tools.simulation.privacy import check_out_path, check_sim_output  # noqa: E402

GROUPS = ("reference", "s3", "s4", "variants", "joint")
# Old file names still read; a group counts as present when any of its files exists.
ALIASES = {"reference": ("base", "s0"), "s4": ("s4s5",)}
SUM_KEYS = (
    "import_kwh",
    "export_kwh",
    "variable_cost_eur",
    "wear_eur",
    "fixed_eur",
    "energy_tax_owed_eur",
    "tax_reduction_eur",
    "residual_kwh",
    "residual_value_eur",
    "total_cost_eur",
    "adjusted_cost_eur",
)
COST_KEY = "adjusted_cost_eur"
YEAR_DAYS = 365.0
TOLERANCE = 1e-6
VIEWS = {
    "measured_only": lambda m: m["complete"] and not m["modelled"],
    "modelled": lambda m: m["complete"] and m["modelled"],
    "full_year": lambda m: m["complete"],
}
# Final table: the official figure of a strategy is the whole single trace (every
# month, also the incomplete last one), equal to the file's ``annual.totals``.
OFFICIAL = "official"
SUPERSEDED = "SUPERSEDED / non-official (free end SoC)"
TRACE_TOLERANCE_EUR = 0.01
NO_BATTERY = "S0"
SELF_CONSUMPTION = "S1"
PERFECT_BATTERY = "R"
PERFECT_JOINT = "J_perfect_foresight_theoretical"
THEORETICAL = frozenset({"R"})
# Kinds, in table order: causal = could have been realised by an EMS (forecasts
# from the past only); noisy oracle = forecast is the actual future x a random
# error (a what-if, not causal); theoretical = (near-)perfect foresight.
CAUSAL = "causal"
NOISY = "noisy oracle"
KINDS = (CAUSAL, NOISY, "theoretical")
BASE_LABELS = {
    "S0": "no battery",
    "S1": "inverter-default self-consumption (plain self-consumption)",
    "S2": "maximal PV self-consumption",
    "R": "perfect foresight, one-year LP (THEORETICAL)",
    "S3": "planner release beta 113 (79cf2ef), causal profile forecast, 48 h",
    "S4": "planner of the programme head (line ems-beta116), options at defaults",
}


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


EQUALS_RE = re.compile(r"equals?\s+(S\d)", re.IGNORECASE)


def _merge_months(months: dict, path: Path, data: dict) -> None:
    """Add one group's monthly entries; the same (month, strategy) must agree."""
    for m in data["monthly"]:
        quarters = m.get("quarters_simulated", m.get("quarters"))
        if quarters is None:
            raise ValueError(f"{path.name}: month {m['month']} has no quarter count")
        cur = months.setdefault(
            m["month"],
            {
                "quarters": quarters,
                "complete": bool(m.get("complete", True)),
                "modelled": bool(m.get("modelled", False)),
                "strategies": {},
            },
        )
        if (cur["quarters"], cur["modelled"]) != (
            quarters,
            bool(m.get("modelled", False)),
        ):
            raise ValueError(f"month {m['month']}: groups disagree on the period")
        for name, row in m["strategies"].items():
            old = cur["strategies"].get(name)
            if old is None:
                cur["strategies"][name] = row
            elif abs(old[COST_KEY] - row[COST_KEY]) > TOLERANCE:
                raise ValueError(
                    f"month {m['month']} strategy {name}: two groups disagree"
                )


def _apply_equals(notes: list[dict], *month_sets: dict) -> None:
    """``S4 equals S3``: add S4 with S3's figures wherever S3 is present."""
    for note in notes:
        hit = EQUALS_RE.search(note["status"])
        target = hit.group(1).upper() if hit else None
        name = Path(note["file"]).stem.upper()
        if not target or not re.fullmatch(r"S\d", name):
            continue
        for months in month_sets:
            for m in months.values():
                if target in m["strategies"] and name not in m["strategies"]:
                    m["strategies"][name] = {
                        **m["strategies"][target],
                        "equals": target,
                    }
                    note["equals"] = {name: target}


def load_groups(results_dir: Path, expected_sha: str | None = None, groups=GROUPS):
    """Merge the group files; split them by calibration proof.

    Returns ``(proven, unproven, missing, notes, calibration)``: ``proven`` holds
    the months of the group files that declare ``calibration_sha256`` equal to
    ``expected_sha``; ``unproven`` the others (no hash or a different one), which
    never enter the totals. A group file without ``monthly`` (``{"status",
    "reason"}``, e.g. s4.json when S4 equals S3) is a status note, not data:
    when it says the strategy equals another one, the strategy is added with
    that one's figures (marked ``equals``) in whichever set holds them.
    """
    proven: dict[str, dict] = {}
    unproven: dict[str, dict] = {}
    missing: list[str] = []
    notes: list[dict] = []
    calibration: dict[str, dict] = {}
    paths = []
    for group in groups:
        found = [
            results_dir / f"{n}.json"
            for n in (group, *ALIASES.get(group, ()))
            if (results_dir / f"{n}.json").is_file()
        ]
        if not found:
            missing.append(group)
        paths.extend(found)
    for path in paths:
        data = _read(path)
        if not isinstance(data, dict) or "monthly" not in data:
            raw = data if isinstance(data, dict) else {}
            notes.append(
                {
                    "file": path.name,
                    "status": str(raw.get("status", "")),
                    "reason": str(raw.get("reason", "")),
                }
            )
            calibration[path.name] = {
                "declared_sha256": raw.get("calibration_sha256"),
                "proven": None,
                "kind": "status note (no data)",
            }
            continue
        declared = data.get("calibration_sha256")
        ok = expected_sha is not None and declared == expected_sha
        calibration[path.name] = {
            "declared_sha256": declared,
            "declared_file": data.get("calibration_file"),
            "proven": ok,
            "kind": "data",
        }
        _merge_months(proven if ok else unproven, path, data)
    _apply_equals(notes, proven, unproven)
    return proven, unproven, missing, notes, calibration


def view(months: dict[str, dict], pick) -> dict:
    """Sum per strategy over the picked months (strategies present in all of them)."""
    chosen = {k: m for k, m in months.items() if pick(m)}
    if not chosen:
        return {"days": 0.0, "months": [], "strategies": {}}
    common = set.intersection(*(set(m["strategies"]) for m in chosen.values()))
    out = {}
    for name in sorted(common):
        agg = {
            k: sum(m["strategies"][name][k] for m in chosen.values()) for k in SUM_KEYS
        }
        agg["reduction_exceeds_tax_owed"] = (
            agg["tax_reduction_eur"] > agg["energy_tax_owed_eur"]
        )
        out[name] = agg
    return {
        "days": sum(m["quarters"] for m in chosen.values()) / 96.0,
        "months": sorted(chosen),
        "strategies": out,
    }


def scale(block: dict, factor: float) -> dict:
    return {
        n: {k: v * factor for k, v in agg.items() if k in SUM_KEYS}
        for n, agg in block["strategies"].items()
    }


def sensitivity_range(sens, full: dict) -> dict:
    """strategy -> {low, high, nominal, cases}; tolerant of the file layout.

    The committed ``sensitivity.json`` keeps its cases under ``annual_eur``
    (``case -> strategy -> EUR`` next to ``cv``, ``factors`` etc.); a bare
    ``case -> strategy`` mapping is read as is.
    """
    out: dict[str, dict] = {}
    if not isinstance(sens, dict):
        return out
    if isinstance(sens.get("annual_eur"), dict):
        sens = sens["annual_eur"]
    for case, per in sens.items():
        if not isinstance(per, dict):
            continue
        for name, val in per.items():
            if isinstance(val, dict):
                val = val.get("full_year_eur")
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                continue
            out.setdefault(name, {})[case] = float(val)
    result = {}
    for name, cases in out.items():
        nominal = full["strategies"].get(name, {}).get(COST_KEY)
        result[name] = {
            "nominal_eur": nominal,
            "low_eur": min(cases.values()),
            "high_eur": max(cases.values()),
            "cases": cases,
        }
    return result


def _strategy_info(data: dict) -> dict[str, dict]:
    """name -> {label, theoretical, totals, ref} from one group file."""
    info: dict[str, dict] = {}
    planner = data.get("planner") if isinstance(data.get("planner"), dict) else {}
    totals = (data.get("annual") or {}).get("totals") or {}
    described = {}
    for block in (data.get("strategies"), data.get("variants")):
        if isinstance(block, dict):
            described.update({k: v for k, v in block.items() if isinstance(v, dict)})
    names = set(totals) | set(described)
    for m in data.get("monthly", []):
        names |= set(m.get("strategies", {}))
    for name in names:
        desc = described.get(name, {})
        label = str(desc.get("label") or BASE_LABELS.get(name, name))
        settings = desc.get("settings")
        if isinstance(settings, dict) and "horizon_h" in settings and "(" not in label:
            label += (
                f" ({settings['horizon_h']} h, hurdle "
                f"{settings.get('hurdle_eur_kwh', 0.0)} EUR/kWh, "
                f"{settings.get('forecast')} forecast"
                + (
                    f", sigma {settings['sigma']}"
                    if settings.get("forecast") == "noisy"
                    else ""
                )
                + ")"
            )
        theoretical = (
            name in THEORETICAL
            or bool(desc.get("theoretical"))
            or label.lower().startswith("theoretical")
        )
        noisy = isinstance(settings, dict) and settings.get("forecast") == "noisy"
        info[name] = {
            "label": label,
            "kind": "theoretical" if theoretical else NOISY if noisy else CAUSAL,
            "totals": totals.get(name),
            "ref": planner.get("sha") or planner.get("ref"),
        }
    return info


def load_trace_info(results_dir: Path, calibration: dict, notes: list[dict]) -> dict:
    """Strategy info of the proven data files; ``S4 equals S3`` copies S3's."""
    info: dict[str, dict] = {}
    for fname, cal in calibration.items():
        if cal["proven"] is True:
            data = _read(results_dir / fname)
            for name, row in _strategy_info(data).items():
                info[name] = row | {"group": Path(fname).stem}
    for note in notes:
        for name, target in (note.get("equals") or {}).items():
            if target in info and name not in info:
                info[name] = info[target] | {
                    "label": BASE_LABELS.get(name, name),
                    "group": Path(note["file"]).stem,
                    "equals": target,
                }
    return info


def _perfect_reference(name: str) -> str:
    """Perfect-foresight strategy of the same scope (joint vs battery only)."""
    return PERFECT_JOINT if name.startswith("J") else PERFECT_BATTERY


def _order(name: str, row: dict) -> tuple:
    return (KINDS.index(row["kind"]), name.startswith("J"), name)


def final_table(months: dict, info: dict) -> dict:
    """The official whole-trace figure per strategy, per month and compared.

    Sums every month of the single trace (also the incomplete last one). Where
    the group file holds ``annual.totals``, the monthly sum must equal it (else
    ``ValueError``); end SoC and the residual-adjusted cost come from there,
    because monthly residual corrections do not add up to the trace's one.
    """
    trace = view(months, lambda m: True)
    rows: dict[str, dict] = {}
    for name, agg in trace["strategies"].items():
        meta = info.get(name, {})
        totals = meta.get("totals")
        per_month = [m["strategies"][name] for _, m in sorted(months.items())]
        if totals is not None and (
            abs(totals["total_cost_eur"] - agg["total_cost_eur"]) > TRACE_TOLERANCE_EUR
        ):
            raise ValueError(
                f"strategy {name}: monthly sum {agg['total_cost_eur']:.2f} differs "
                f"from the file total {totals['total_cost_eur']:.2f}"
            )
        row = {
            "label": meta.get("label", BASE_LABELS.get(name, name)),
            "kind": meta.get("kind", CAUSAL),
            "status": OFFICIAL,
            "total_cost_eur": agg["total_cost_eur"],
            "adjusted_cost_eur": totals.get("adjusted_cost_eur") if totals else None,
            # relative only: absolute SoC kWh reveal the battery size (D-0488)
            "end_soc_vs_start_pct": _pct_of_start(totals) if totals else None,
            "cycles": sum(r.get("cycles", 0.0) for r in per_month),
            "wear_eur": agg["wear_eur"],
            "import_kwh": agg["import_kwh"],
            "export_kwh": agg["export_kwh"],
            "by_month": {
                k: m["strategies"][name]["total_cost_eur"]
                for k, m in sorted(months.items())
            },
        }
        if totals is None:
            row["end_condition"] = "unknown (no annual totals in the group file)"
        elif row["cycles"] == 0.0:
            row["end_condition"] = "no battery use"
        elif abs(totals.get("residual_kwh", 0.0)) <= 1e-6:
            row["end_condition"] = "end SoC = start SoC (hard end)"
        else:
            row["end_condition"] = (
                f"end SoC {row['end_soc_vs_start_pct']:.0f} % of the start "
                "(rule-based; the residual is valued in adjusted_cost_eur)"
            )
        if meta.get("ref"):
            row["ref"] = meta["ref"]
        if meta.get("equals"):
            row["reason"] = f"status note: reported with {meta['equals']}'s figures"
        rows[name] = row
    for name, row in rows.items():
        total = row["total_cost_eur"]
        row["delta_vs_baseline"] = {
            base: total - rows[base]["total_cost_eur"]
            for base in (NO_BATTERY, SELF_CONSUMPTION)
            if base in rows
        }
        ref = _perfect_reference(name)
        row["gap_to_perfect_foresight_eur"] = (
            {ref: total - rows[ref]["total_cost_eur"]} if ref in rows else {}
        )
    ordered = dict(sorted(rows.items(), key=lambda kv: _order(*kv)))
    complete = [k for k, m in months.items() if m["complete"]]
    return {
        "period": {
            "start": min(months) if months else None,
            "end": max(months) if months else None,
            "days": trace["days"],
            "months": trace["months"],
            "complete_months": sorted(complete),
        },
        "strategies": ordered,
    }


def _pct_of_start(row: dict, start: float | None = None) -> float | None:
    """End SoC as a percentage of the start SoC (None when unknown)."""
    end = row.get("end_soc_kwh", row.get("runner_end_soc_kwh"))
    start = row.get("start_soc_kwh", start)
    if end is None or not start:
        return None
    return round(100.0 * end / start, 2)


def _free_row(
    label: str, row: dict, total_key: str, adjusted_key: str, start: float | None
) -> dict:
    return {
        "label": label,
        "status": SUPERSEDED,
        "total_cost_eur": row.get(total_key),
        "adjusted_cost_eur": row.get(adjusted_key),
        "end_soc_vs_start_pct": _pct_of_start(row, start),
    }


def superseded_figures(results_dir: Path) -> list[dict]:
    """Every free-end figure in the committed files, labelled non-official."""
    out: list[dict] = []

    def load(name: str):
        path = results_dir / f"{name}.json"
        data = _read(path) if path.is_file() else None
        return data if isinstance(data, dict) else {}

    # every run starts at the same canonical SoC: the official S3 start
    s3_totals = ((load("s3").get("annual") or {}).get("totals") or {}).get("S3") or {}
    start = s3_totals.get("start_soc_kwh")
    for group in ("s3", "s4"):
        for name, row in (load(group).get("comparison") or {}).items():
            if isinstance(row, dict):
                out.append(
                    _free_row(
                        f"{name}: {group} run without end condition",
                        row,
                        "total_cost_eur",
                        "adjusted_cost_eur",
                        start,
                    )
                )
    free = load("variants").get("superseded_free_end") or {}
    for name, row in ((free.get("annual") or {}).get("totals") or {}).items():
        out.append(
            _free_row(
                f"{name}: variants run without end condition",
                row,
                "total_cost_eur",
                "adjusted_cost_eur",
                start,
            )
        )
    runner = load("split_proof").get("runner_comparison")
    if isinstance(runner, dict):
        out.append(
            _free_row(
                "S3 in the split proof (runner comparison, free end)",
                runner,
                "runner_total_cost_eur",
                "runner_adjusted_cost_eur",
                start,
            )
        )
    return out


def final_document(res: dict, results_dir: Path) -> dict:
    """The committed form (``combined.json``): allow-listed keys only."""
    table = res["final"]
    sources = []
    for fname, cal in res["group_calibration"].items():
        path = results_dir / fname
        sources.append(
            {
                "label": Path(fname).stem,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "calibration_sha256": cal["declared_sha256"],
                "status": {True: "proven", False: "calibration not proven"}.get(
                    cal["proven"], cal["kind"]
                ),
            }
        )
    for name in ("sensitivity", "split_proof"):
        path = results_dir / f"{name}.json"
        if path.is_file():
            sources.append(
                {
                    "label": name,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "status": "side run (free end SoC), not part of the totals",
                }
            )
    official = table["strategies"]
    sens = {}
    for name, s in res["sensitivity"].items():
        base = s["cases"].get("base")
        off = official.get(name, {}).get("total_cost_eur")
        same = (
            base is not None
            and off is not None
            and abs(base - off) <= TRACE_TOLERANCE_EUR
        )
        sens[name] = {
            "min": s["low_eur"],
            "max": s["high_eur"],
            "base": base,
            "status": "base equals the official figure" if same else SUPERSEDED,
        }
    proof = res.get("split_proof")
    doc = {
        "schema_version": 1,
        "tariff_regime": "2027",
        "calibration_file": res["calibration_file"],
        "calibration_sha256": res["calibration_sha256"],
        "sources": sources,
        "period": table["period"],
        "strategies": official,
        "superseded_free_end": res["superseded"],
        "sensitivity": sens,
    }
    if isinstance(proof, dict):
        doc["split_proof"] = {
            "verdict": proof.get("verdict"),
            "status": "proof run with a free end SoC: its costs are non-official",
        }
    check_sim_output(doc)
    return doc


def render_final(doc: dict) -> str:
    """Markdown of ``combined.json``: final table, months, non-official figures."""

    def f(v, sign: bool = False) -> str:
        if v is None:
            return "n/a"
        return (f"{v:+,.2f}" if sign else f"{v:,.2f}").replace(",", " ")

    def pct(v) -> str:
        return "n/a" if v is None else f"{v:.0f} %"

    rows = doc["strategies"]
    per = doc["period"]
    lines = [
        "# Benchmark 2026 under the 2027 rules: final table per strategy",
        "",
        f"Single trace {per['start']} to {per['end']} ({per['days']:.2f} days, "
        f"{len(per['complete_months'])} complete months; the last month is partial). "
        "Net cost in EUR (2027 tariffs, wear included). Every figure in the first "
        "two tables is OFFICIAL: the whole-trace total of the committed group "
        "file, hard end SoC = start where the strategy plans the battery "
        "(`--end-soc-frac`). All figures are simulations; kind `causal` = "
        "forecasts from the past only (what an EMS could have realised); `noisy "
        "oracle` = forecast is the actual future x a log-normal error (a what-if "
        "for forecast quality, not causal); `theoretical` = perfect or near-perfect "
        "foresight, not achievable.",
        "",
        f"Calibration `{doc['calibration_file']}` sha256 "
        f"`{doc['calibration_sha256']}`.",
        "",
        "| Strategy | Description | Kind | Total (official) | Adjusted for end SoC "
        "| vs S0 | vs S1 | Gap to perfect foresight | Cycles | Wear | End condition |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for name, r in rows.items():
        gap = ", ".join(
            f"{f(v, True)} vs {k}" for k, v in r["gap_to_perfect_foresight_eur"].items()
        )
        lines.append(
            f"| {name} | {r['label']} | {r['kind']} | {f(r['total_cost_eur'])} "
            f"| {f(r['adjusted_cost_eur'])} "
            f"| {f(r['delta_vs_baseline'].get(NO_BATTERY), True)} "
            f"| {f(r['delta_vs_baseline'].get(SELF_CONSUMPTION), True)} "
            f"| {gap or 'n/a'} | {r['cycles']:.1f} | {f(r['wear_eur'])} "
            f"| {r['end_condition']} |"
        )
    lines += [
        "",
        "Gap to perfect foresight: battery-only strategies against R, joint "
        "strategies (battery + boiler) against J_perfect_foresight_theoretical.",
        "",
        "## Per month (net cost, EUR, official)",
        "",
        "| Month | " + " | ".join(rows) + " |",
        "|---|" + "---:|" * len(rows),
    ]
    for month in per["months"]:
        cells = " | ".join(f(r["by_month"].get(month)) for r in rows.values())
        partial = "" if month in per["complete_months"] else " (partial)"
        lines.append(f"| {month}{partial} | {cells} |")
    lines += [
        "",
        "## Non-official figures (SUPERSEDED, free end SoC)",
        "",
        "Runs without an end condition end at another SoC than the start, so their "
        "totals are not comparable; they are kept only as a side comparison and "
        "never replace the official figures above.",
        "",
        "| Figure | Total | Adjusted | End SoC vs start | Status |",
        "|---|---:|---:|---:|---|",
    ]
    for r in doc["superseded_free_end"]:
        lines.append(
            f"| {r['label']} | {f(r['total_cost_eur'])} | "
            f"{f(r['adjusted_cost_eur'])} | {pct(r['end_soc_vs_start_pct'])} "
            f"| {r['status']} |"
        )
    if doc["sensitivity"]:
        lines += [
            "",
            "## Sensitivity (house load and PV +-1 CV, whole trace, EUR)",
            "",
            "| Strategy | base case | min | max | status |",
            "|---|---:|---:|---:|---|",
        ]
        for name, s in doc["sensitivity"].items():
            lines.append(
                f"| {name} | {f(s['base'])} | {f(s['min'])} | {f(s['max'])} "
                f"| {s['status']} |"
            )
    if doc.get("split_proof"):
        verdict = doc["split_proof"]["verdict"] or {}
        lines += [
            "",
            "## Split proof",
            "",
            ", ".join(f"{k}: {v}" for k, v in verdict.items())
            + f" ({doc['split_proof']['status']}).",
        ]
    lines += [
        "",
        "## Sources",
        "",
        "| File | sha256 | status |",
        "|---|---|---|",
    ]
    for s in doc["sources"]:
        lines.append(
            f"| `results/{s['label']}.json` | `{s['sha256']}` | {s['status']} |"
        )
    return "\n".join(lines) + "\n"


def _views(months: dict) -> dict:
    for m in months.values():  # the runner's flags need both keys
        m.setdefault("complete", True)
    return {k: view(months, p) for k, p in VIEWS.items()}


def combine(results_dir: Path, calibration_path: Path | None = None) -> dict:
    """``calibration_path`` None: groups must declare the pinned canonical sha256."""
    if calibration_path is None:
        expected, cal_shown = cs.CANONICAL_SHA256, cs.CANONICAL_LABEL
    else:
        expected = cs.sha256(calibration_path)
        cal_shown = cs.label(calibration_path, _REPO) or Path(calibration_path).name
    proven, unproven, missing, notes, calibration = load_groups(results_dir, expected)
    views = _views(proven)
    meas, full = views["measured_only"], views["full_year"]
    if meas["days"] <= 0:
        raise ValueError(
            "no complete measured month in the result files with a proven calibration"
        )
    sens_path = results_dir / "sensitivity.json"
    proof_path = results_dir / "split_proof.json"
    sens = _read(sens_path) if sens_path.is_file() else None
    final = final_table(proven, load_trace_info(results_dir, calibration, notes))
    # The committed sensitivity cases are whole-trace runs: compare with the trace.
    nominal = (
        {
            "strategies": {
                n: {COST_KEY: r["total_cost_eur"]}
                for n, r in final["strategies"].items()
            }
        }
        if isinstance(sens, dict) and isinstance(sens.get("annual_eur"), dict)
        else full
    )
    not_proven = sorted(k for k, v in calibration.items() if v["proven"] is False)
    return {
        "labels": {
            "S0-S5": "simulated",
            "R": "theoretical (perfect foresight)",
            "modelled": "house load and PV modelled from weather (model_gap.py)",
        },
        "cost_key": COST_KEY,
        "calibration_file": cal_shown,
        "calibration_sha256": expected,
        "group_calibration": calibration,
        "calibration_not_proven": not_proven,
        "missing_groups": missing,
        "notes": notes,
        "measured_only": meas,
        "measured_only_year": {
            "scaling": f"linear, x365/{meas['days']:.2f} days",
            "strategies": scale(meas, YEAR_DAYS / meas["days"]),
        },
        "modelled": views["modelled"],
        "full_year": {
            **full,
            "uncovered_days": max(0.0, YEAR_DAYS - full["days"]),
            "scaled_to_365": scale(
                full, YEAR_DAYS / full["days"] if full["days"] else 0.0
            ),
        },
        "not_proven": _views(unproven)["full_year"] if unproven else None,
        "sensitivity": sensitivity_range(sens, nominal),
        "sensitivity_file": sens,
        "split_proof": _read(proof_path) if proof_path.is_file() else None,
        "missing_files": [p.name for p in (sens_path, proof_path) if not p.is_file()],
        "final": final,
        "superseded": superseded_figures(results_dir),
    }


def render(res: dict) -> str:
    def f(v) -> str:
        return "n/a" if v is None else f"{v:,.2f}".replace(",", " ")

    lines = ["# Annual benchmark table (net cost, EUR, adjusted for end SoC)", ""]
    lines.append(
        "Simulated (S0-S5) or theoretical (R); modelled months rest on a weather "
        "model, not on measurements.\n"
    )
    lines.append(
        f"Calibration: `{res['calibration_file']}` sha256 "
        f"`{res['calibration_sha256']}`.\n"
    )
    lines += ["| Group file | declared calibration sha256 | proven |", "|---|---|---|"]
    for name, c in res["group_calibration"].items():
        state = {True: "yes", False: "calibration not proven", None: c["kind"]}[
            c["proven"]
        ]
        lines.append(f"| {name} | {c['declared_sha256'] or 'none'} | {state} |")
    lines.append("")
    for note in res["notes"]:
        label = note["file"].removesuffix(".json")
        eq = note.get("equals")
        tail = f" (reported with {', '.join(eq.values())}'s figures)" if eq else ""
        lines.append(f"{label}: {note['status']} - {note['reason']}{tail}\n")
    if res["missing_groups"] or res["missing_files"]:
        lines.append(
            "Missing: " + ", ".join(res["missing_groups"] + res["missing_files"]) + "\n"
        )
    lines.append(
        "| Strategy | measured only | measured only, x365 | modelled months | "
        "full year (covered days) | full year, x365 |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|")
    for n in res["full_year"]["strategies"]:
        meas = res["measured_only"]["strategies"].get(n)
        mod = res["modelled"]["strategies"].get(n)
        lines.append(
            f"| {n} | {f(meas[COST_KEY]) if meas else 'n/a'} "
            f"| {f(res['measured_only_year']['strategies'].get(n, {}).get(COST_KEY))} "
            f"| {f(mod[COST_KEY]) if mod else 'n/a'} "
            f"| {f(res['full_year']['strategies'][n][COST_KEY])} "
            f"| {f(res['full_year']['scaled_to_365'][n][COST_KEY])} |"
        )
    lines.append(
        f"\nDays: measured {res['measured_only']['days']:.2f}, modelled "
        f"{res['modelled']['days']:.2f}, full year {res['full_year']['days']:.2f} "
        f"(uncovered {res['full_year']['uncovered_days']:.2f})."
    )
    if res["not_proven"]:
        lines += [
            "",
            "## Calibration not proven (excluded from the totals above)",
            "",
            "Files: " + ", ".join(res["calibration_not_proven"]) + ".",
            "",
            "| Strategy | full year (covered days) |",
            "|---|---:|",
        ]
        for n, agg in res["not_proven"]["strategies"].items():
            lines.append(f"| {n} | {f(agg[COST_KEY])} |")
    if res["sensitivity"]:
        lines += ["", "## Sensitivity range of the full year (EUR)", ""]
        lines += ["| Strategy | nominal | low | high |", "|---|---:|---:|---:|"]
        for n, s in res["sensitivity"].items():
            lines.append(
                f"| {n} | {f(s['nominal_eur'])} | {f(s['low_eur'])} "
                f"| {f(s['high_eur'])} |"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--results-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument(
        "--calibration",
        default=None,
        help="calibration file whose sha256 the groups must declare (default: "
        "the pinned canonical sha256; no file needed)",
    )
    args = ap.parse_args(argv)
    out = Path(args.out)
    check_out_path(out)
    cal = Path(args.calibration) if args.calibration else None
    res = combine(Path(args.results_dir), cal)
    doc = final_document(res, Path(args.results_dir))
    out.mkdir(parents=True, exist_ok=True)
    (out / "annual.json").write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    (out / "annual.md").write_text(render(res), encoding="utf-8")
    (out / "combined.json").write_text(
        json.dumps(doc, indent=2) + "\n", encoding="utf-8"
    )
    (out / "combined.md").write_text(render_final(doc), encoding="utf-8")
    print(render_final(doc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
