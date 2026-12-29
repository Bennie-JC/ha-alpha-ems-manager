"""Read-only report of the PV forecast error per day and per quarter.

Shadow tool: it measures, it changes no behaviour. It is NOT stdlib-only: it
puts the repo root on ``sys.path`` and imports pure modules from
``custom_components.alpha_ems_manager`` (nothing that writes: no Store, ``hass``
or service call). The input file is private and stays OUTSIDE the repo.

Input JSON (stored PV history entries):

    {"days": [{"day": "YYYY-MM-DD",
               "predicted": [kWh|null x n],   # PvSnapshot.to_dict()["p"]
               "actual": [kWh|null x n],      # PvOutcome.to_dict()["a"]
               "status": ["valid"|... x n],   # PvOutcome.to_dict()["st"]
               "daylight": "0/1 mask string", # PvSnapshot.to_dict()["d"]
               "missed_forecast_eur": number|null}]}

Only ``valid`` quarters are scored. Output is Markdown with aggregates only: bias,
MAE (kWh) and WAPE per day, per quarter, per day part (morning, midday,
afternoon) and per weather class (clear, cloudy, unknown; from the actuals), and
the sum of ``missed_forecast_eur``. Groups with fewer than 3 days show ``n<3``.
Input key names, entity ids and raw rows are never printed; any string that looks
like an entity id (``domain.object``) rejects the input. The sha256 of the input
is recorded.

Usage:
    python scripts/pv_error_report.py --data FILE [--out FILE]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from custom_components.alpha_ems_manager.ems.forecast import (  # noqa: E402
    pv_error_report as rep,
)

ENTITY_ID = re.compile(r"[A-Za-z_]+\.[A-Za-z_][A-Za-z0-9_]*")
DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
MAX_DAYS = 4000
MAX_STEPS = 96
NA = "n/a"


class ToolError(Exception):
    """A one-line refusal; the message never carries input content."""


def _walk_strings(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _walk_strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk_strings(v)
    elif isinstance(node, str):
        yield node


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def _validate_day(d) -> dict:
    if not isinstance(d, dict):
        raise ToolError("a day entry is not an object")
    day = d.get("day")
    if not isinstance(day, str) or not DAY_RE.fullmatch(day):
        raise ToolError("a day label is not YYYY-MM-DD")
    pred, act, st, dl = (
        d.get("predicted"),
        d.get("actual"),
        d.get("status"),
        d.get("daylight"),
    )
    if not (isinstance(pred, list) and isinstance(act, list) and isinstance(st, list)):
        raise ToolError("predicted, actual and status must be lists")
    n = len(pred)
    if not 0 < n <= MAX_STEPS or len(act) != n or len(st) != n:
        raise ToolError("predicted, actual and status differ in length")
    if not all(v is None or _num(v) for v in pred + act):
        raise ToolError("predicted and actual hold only numbers or null")
    if not all(isinstance(s, str) for s in st):
        raise ToolError("status holds only strings")
    if not isinstance(dl, str) or len(dl) != n or set(dl) - {"0", "1"}:
        raise ToolError("daylight must be a 0/1 string of the same length")
    eur = d.get("missed_forecast_eur")
    if eur is not None and not _num(eur):
        raise ToolError("missed_forecast_eur must be a number or null")
    return {
        "day": day,
        "predicted": pred,
        "actual": act,
        "status": st,
        "daylight": dl,
        "missed_forecast_eur": eur,
    }


def load_input(path: Path) -> tuple[list[dict], str]:
    raw = path.read_bytes()
    try:
        data = json.loads(raw)
    except ValueError:
        raise ToolError("the input is not valid JSON") from None
    if any(ENTITY_ID.search(s) for s in _walk_strings(data)):
        raise ToolError("the input holds an entity-id-like string")
    if not isinstance(data, dict) or not isinstance(data.get("days"), list):
        raise ToolError("the input needs a days list")
    if not 0 < len(data["days"]) <= MAX_DAYS:
        raise ToolError("the day count is out of range")
    days = [_validate_day(d) for d in data["days"]]
    return days, hashlib.sha256(raw).hexdigest()


def _pct(v: float | None) -> str:
    return NA if v is None else f"{100.0 * v:.1f}%"


def _row(label: str, s: dict) -> str:
    if s["days"] < rep.MIN_GROUP_DAYS:
        return f"| {label} | {s['days']} | n<3 | n<3 | n<3 |"
    mae = NA if s["mae"] is None else f"{s['mae']:.4f}"
    return f"| {label} | {s['days']} | {_pct(s['bias'])} | {mae} | {_pct(s['wape'])} |"


def _table(title: str, first: str, rows: list[tuple[str, dict]]) -> list[str]:
    out = [
        f"## {title}",
        "",
        f"| {first} | days | bias | MAE kWh | WAPE |",
        "|---|---|---|---|---|",
    ]
    out += [_row(label, s) for label, s in rows]
    return [*out, ""]


def render(days: list[dict], sha: str) -> str:
    lines = [
        "# PV forecast error report (shadow)",
        "",
        f"- input sha256: {sha}",
        f"- days: {len(days)}",
        "",
    ]
    lines += [
        "## Per day",
        "",
        "| day | class | scored quarters | signed kWh | WAPE | missed EUR |",
        "|---|---|---|---|---|---|",
    ]
    for d in days:
        s = rep.day_stats(d["predicted"], d["actual"], d["status"])
        eur = d["missed_forecast_eur"]
        wape = NA if s["wape"] is None else f"{100.0 * s['wape']:.1f}%"
        signed = NA if not s["n"] else f"{s['signed_error_kwh']:.3f}"
        eur_s = NA if eur is None else f"{eur:.2f}"
        lines.append(
            f"| {d['day']} | {rep.day_class(d)} | {s['n']} | {signed} | {wape} "
            f"| {eur_s} |"
        )
    lines.append("")
    lines += _table(
        "Per day part", "day part", [(k, v) for k, v in rep.per_day_part(days).items()]
    )
    lines += _table(
        "Per weather class (from actuals)",
        "class",
        [(k, {**v, "days": v["class_days"]}) for k, v in rep.per_class(days).items()],
    )
    quarters = rep.per_quarter(days)
    lines += _table(
        "Per quarter",
        "quarter",
        [
            (f"{(i * 15) // 60:02d}:{(i * 15) % 60:02d}", quarters[i])
            for i in sorted(quarters)
        ],
    )
    e = rep.missed_eur_summary(days)
    lines += [
        "## Missed forecast EUR",
        "",
        f"- sum of missed_forecast_eur: {e['sum_eur']:.2f}",
        f"- days with a value: {e['days_with_value']}",
        f"- days without a value (not counted as 0): {e['days_without_value']}",
        "",
    ]
    return "\n".join(lines)


def _in_git_tree(out: Path) -> bool:
    out = out.resolve()
    if out == REPO or REPO in out.parents:
        return True
    parent = out.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    try:
        r = subprocess.run(
            ["git", "-C", str(parent), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return r.returncode == 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--data", type=Path, required=True, help="private JSON outside the repo"
    )
    ap.add_argument("--out", type=Path, help="output file outside any git tree")
    a = ap.parse_args(argv)
    try:
        if a.out is not None and _in_git_tree(a.out):
            raise ToolError("--out must be outside any git tree")
        try:
            days, sha = load_input(a.data)
        except OSError:
            raise ToolError("the input file cannot be read") from None
        text = render(days, sha)
    except ToolError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if a.out is not None:
        a.out.write_text(text, encoding="utf-8")
        print("ok")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
