"""Output: the JSON history line and the markdown table."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMA = 1

WEAR_NOTE = (
    "PLANNED includes battery wear; ACTUAL is cash flow only (no wear), so part of "
    "actual minus planned is that wear."
)


def append_history(path: str | Path, record: dict[str, Any]) -> None:
    """Append one JSON line; existing content is never rewritten."""
    target = Path(path)
    prefix = ""
    if target.exists() and target.stat().st_size:
        with target.open("rb") as fh:
            fh.seek(-1, 2)
            if fh.read(1) != b"\n":
                prefix = "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(
            prefix + json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n"
        )


def _eur(value: Any) -> str:
    return "n/a" if value is None else f"{value:.4f}"


def _kwh(value: Any) -> str:
    return "n/a" if value is None else f"{value:.3f}"


def _pct(value: Any) -> str:
    return "n/a" if value is None else f"{value:.1f}"


def markdown_table(rec: dict[str, Any]) -> str:
    rows = [
        ("Planned (EUR)", _eur(rec.get("planned_eur"))),
        ("Actual (EUR)", _eur(rec.get("actual_eur"))),
        ("No-battery baseline (EUR)", _eur(rec.get("baseline_eur"))),
        ("Actual minus planned (EUR)", _eur(rec.get("actual_minus_planned_eur"))),
        ("Optimum (EUR)", _eur(rec.get("optimum_eur"))),
        ("Actual minus optimum (EUR)", _eur(rec.get("actual_minus_optimum_eur"))),
        ("Actual gap, % of optimum saving", _pct(rec.get("actual_gap_pct_of_saving"))),
        (
            "Planned gap, % of optimum saving",
            _pct(rec.get("planned_gap_pct_of_saving")),
        ),
        ("Battery DC throughput (kWh)", _kwh(rec.get("battery_throughput_kwh"))),
        ("Battery losses (kWh)", _kwh(rec.get("battery_losses_kwh"))),
    ]
    lines = [
        f"Window start: {rec['window_start']} ({rec['quarters']} quarters)",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        *(f"| {k} | {v} |" for k, v in rows),
    ]
    top = rec.get("top_missed_quarters") or []
    if top:
        lines += [
            "",
            "| Missed quarter | Missed (EUR) | Cause |",
            "| --- | --- | --- |",
        ]
        lines += [
            f"| {t['quarter_start']} | {t['missed_eur']:.4f} | {t['cause']} |"
            for t in top
        ]
    a = rec.get("assumptions") or {}
    if a:
        rt = a.get("round_trip_percent")
        lines += [
            "",
            "Assumptions (all results): round trip "
            + ("n/a" if rt is None else f"{rt:.2f}%")
            + f" ({a.get('round_trip_source')}), wear {a.get('wear_eur_per_dc_kwh')}"
            f" EUR/DC kWh ({a.get('wear_source')})",
        ]
    sens = rec.get("sensitivity")
    if sens:
        lines.append(
            f"Sensitivity (separate, round trip {sens['round_trip_percent']:.2f}%): "
            f"optimum {_eur(sens.get('optimum_eur'))} EUR, actual minus optimum "
            f"{_eur(sens.get('actual_minus_optimum_eur'))} EUR"
        )
    lines += ["", f"Optimum status: {rec.get('optimum_status')}", f"Note: {WEAR_NOTE}"]
    if rec.get("quality"):
        lines.append("Quality: " + ", ".join(rec["quality"]))
    return "\n".join(lines) + "\n"
