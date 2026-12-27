"""Read decision rows and actuals from a private COPY of the HA snapshot input.

Pure parsing: no Home Assistant import, no network. The dump path is private
and given with ``--dump``; it is never committed. Layout read from the copy
(derived from ``ems_evidence_store`` and ``evidence_sections.history_entry``):

* ``<dump>/.storage/*.ev.<YYYY-MM>``: HA storage JSON
  ``{"data": {"days": {"<day>": {"quarter_history": {"quarters": {"HH:MM": row}}}}}}``.
  Decision row: ``planned_action``, ``planned_battery_kwh``, ``price``,
  ``quarter_start``.
* ``<dump>/actuals.json`` (optional, MISSING from the evidence store, which
  keeps no measured load/PV): ``{"quarters": [{"quarter_start", "load_kwh",
  "pv_kwh"}]}``.

Refuses a dump inside a git tree and a call without ``--i-confirm-copy``,
before any read. CLI output is aggregates only and passes ``check_sim_output``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .privacy import PrivacyError, check_sim_output, inside_git_tree

SECTION = "quarter_history"


class DumpError(ValueError):
    """The dump is refused or malformed."""


@dataclass(frozen=True)
class DecisionRow:
    quarter_start: str
    action: str | None
    kwh: float | None
    price: float | None


@dataclass(frozen=True)
class Actual:
    quarter_start: str
    load_kwh: float | None
    pv_kwh: float | None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value == value and abs(value) != float("inf") else None


def check_dump_path(dump: Path, confirmed: bool) -> Path:
    """Validate before any read; return the resolved dump directory."""
    if not confirmed:
        raise DumpError("refused: pass --i-confirm-copy, the dump must be a copy")
    if inside_git_tree(dump):
        raise PrivacyError("refused: the dump must not be inside a git tree")
    if not dump.is_dir():
        raise DumpError("dump path is not a directory")
    return dump.resolve()


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise DumpError("dates must be YYYY-MM-DD") from None


def _in_range(quarter_start: str, start: date, end: date) -> bool:
    try:
        day = datetime.fromisoformat(quarter_start.replace("Z", "+00:00")).date()
    except ValueError:
        return False
    return start <= day <= end


def read_decision_rows(dump: Path, start: date, end: date) -> list[DecisionRow]:
    """Decision rows of local days ``start..end`` (inclusive), by quarter start."""
    rows: list[DecisionRow] = []
    for path in sorted((dump / ".storage").glob("*.ev.*")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))["data"]["days"]
        except (OSError, ValueError, KeyError, TypeError):
            raise DumpError("an evidence partition is unreadable") from None
        if not isinstance(data, dict):
            raise DumpError("an evidence partition is malformed")
        for day_key, sections in data.items():
            try:
                if not start <= date.fromisoformat(day_key) <= end:
                    continue
            except ValueError:
                continue
            quarters = (sections.get(SECTION) or {}).get("quarters")
            if not isinstance(quarters, dict):
                continue
            for entry in quarters.values():
                if not isinstance(entry, dict) or not isinstance(
                    entry.get("quarter_start"), str
                ):
                    continue
                action = entry.get("planned_action")
                rows.append(
                    DecisionRow(
                        entry["quarter_start"],
                        action if isinstance(action, str) else None,
                        _num(entry.get("planned_battery_kwh")),
                        _num(entry.get("price")),
                    )
                )
    return sorted(rows, key=lambda r: r.quarter_start)


def read_actuals(dump: Path, start: date, end: date) -> list[Actual]:
    """Measured load/PV per quarter from ``actuals.json`` (empty when absent)."""
    path = dump / "actuals.json"
    if not path.is_file():
        return []
    try:
        quarters = json.loads(path.read_text(encoding="utf-8"))["quarters"]
    except (OSError, ValueError, KeyError, TypeError):
        raise DumpError("actuals.json is unreadable") from None
    out = [
        Actual(q["quarter_start"], _num(q.get("load_kwh")), _num(q.get("pv_kwh")))
        for q in quarters
        if isinstance(q, dict)
        and isinstance(q.get("quarter_start"), str)
        and _in_range(q["quarter_start"], start, end)
    ]
    return sorted(out, key=lambda a: a.quarter_start)


def summarize(rows: list[DecisionRow], actuals: list[Actual]) -> dict[str, Any]:
    """Aggregates only: counts, never a per-quarter value.

    Only keys already on ``SIM_ALLOWED_KEYS`` are used; the allow-list is not
    widened here.
    """
    return {
        "schema_version": 1,
        "rows": len(rows),
        "days": len({r.quarter_start[:10] for r in rows}),
        "scored_quarters": len(actuals),
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dump", type=Path, required=True, help="private dump copy")
    ap.add_argument("--i-confirm-copy", action="store_true")
    ap.add_argument("--start", required=True, help="first day, YYYY-MM-DD")
    ap.add_argument("--end", required=True, help="last day, YYYY-MM-DD")
    args = ap.parse_args(argv)
    try:
        dump = check_dump_path(args.dump, args.i_confirm_copy)
        start, end = _day(args.start), _day(args.end)
        summary = summarize(
            read_decision_rows(dump, start, end), read_actuals(dump, start, end)
        )
        check_sim_output(summary)
    except (DumpError, PrivacyError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
