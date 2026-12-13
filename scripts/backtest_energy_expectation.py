"""Offline backtest CLI: old vs new house-load expectation per horizon.

Wraps the pure core ``ems/energy/backtest.py`` and supplies the OLD path from
the live forecaster (``forecast.build_forecast``). It runs on a recorder
long-term-statistics export plus a role -> statistic id mapping, both read from
files outside the repository. The core and this script never write raw series.

The old path is a fair but not exact replay: the live learner records
quarter-hours as they happen, while hourly statistics are spread evenly over
four quarters, so the old-path figures are coarser than live learning. The old
path covers today and tomorrow only; day+2 and day+3 are n/a.

Private-data safeguards (modelled on the twin's private run, copied here
because the experiment tree is not a package of the integration): output is
built from allow-listed keys, strings that look like an entity id are refused,
lists longer than 13 are refused, horizons with too few days are hidden, --out
refuses paths inside a git work tree, and the sha256 of both inputs is recorded.
"""

# ruff: noqa: E402
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from custom_components.alpha_ems_manager.ems.energy import (
    backtest as core,
)
from custom_components.alpha_ems_manager.forecast import (
    build_forecast,
    collect_forecast_inputs,
)
from custom_components.alpha_ems_manager.storage import (
    DayRecord,
    expected_quarters_for,
)

# Copied from experiments/twin/twin/private_run.py (ENTITY_TOKEN, MAX_LIST,
# inside_git_worktree); keep in step by hand, tests pin the behaviour.
ENTITY_TOKEN = re.compile(r"[a-z_]+\.[a-z0-9_]+", re.I)  # no lookbehind
MAX_LIST = 13
DEFAULT_TZ = "Europe/Amsterdam"
METRIC_KEYS = ("n_days", "mae_kwh", "mape_pct", "wmape_pct")


class CliError(Exception):
    """A failure with a fixed message; never carries input content."""


def inside_git_worktree(path: Path) -> bool:
    """True if ``path`` lies in this repository or under any dir with ``.git``."""
    p = path.resolve()
    if p.is_relative_to(REPO_ROOT):
        return True
    return any((q / ".git").exists() for q in (p, *p.parents))


def check_output(obj: Any, trail: str = "output") -> None:
    """Refuse lists over MAX_LIST and entity-id shaped strings (keys included)."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            check_output(str(key), f"{trail}.key")
            check_output(value, f"{trail}.{key}")
    elif isinstance(obj, (list, tuple)):
        if len(obj) > MAX_LIST:
            raise CliError("refusing to write a long list")
        for value in obj:
            check_output(value, trail)
    elif isinstance(obj, str) and ENTITY_TOKEN.search(obj):
        raise CliError("refusing to write an entity-like string")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:  # never echo the offending argument
        self.exit(2, "error: invalid command line arguments (see --help)\n")


# ------------------------------------------------------------ old-path adapter
def make_old_forecast(roles: dict[str, core.DaySeries], tz: ZoneInfo) -> Any:
    """Build the ``old_forecast`` callable for the core from the live forecaster.

    For decision day D it passes ONLY records with ``day < D`` and ``reference =
    D`` to ``build_forecast``; ForecastInputs are built per call, never reused.
    """
    total, ev = roles["total"], roles.get("ev")
    tz_key = str(tz.key)

    def record_for(day: date) -> DayRecord | None:
        series = total.get(day)
        if series is None:
            return None
        n = expected_quarters_for(day, tz)
        measured = (list(series) + [None] * n)[:n]
        rec = DayRecord(day=day, tz_key=tz_key, interval_count=n)
        rec.measured = measured
        if ev is None:
            rec.ev = [None] * n
            rec.ev_expected = [False] * n
        else:
            rec.ev = (list(ev.get(day) or []) + [None] * n)[:n]
            rec.ev_expected = [True] * n
        return rec

    def old_forecast(
        history: dict[date, list[float | None]], decision: date, target: date
    ) -> list[float | None] | None:
        records = []
        for day in sorted(history):
            if day >= decision:  # causal cut-off, independent of the caller
                continue
            rec = record_for(day)
            if rec is not None:
                records.append(rec)
        inputs = collect_forecast_inputs(records, decision)
        forecast = build_forecast(records, decision, target, tz, inputs)
        return list(forecast.intervals)

    return old_forecast


# --------------------------------------------------------------------- output
def _fmt(value: Any, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _path_cells(res: dict[str, Any]) -> tuple[str, ...]:
    if res.get("applicable") is False or res.get("available") is False:
        return ("n/a", "n/a", "n/a", "n/a")
    if res.get("hidden"):
        return ("hidden", "hidden", "hidden", "hidden")
    return (
        str(res["n_days"]),
        _fmt(res["mae_kwh"], 3),
        _fmt(res["mape_pct"]),
        _fmt(res["wmape_pct"]),
    )


def allow_listed(result: dict[str, Any], hashes: dict[str, str]) -> dict[str, Any]:
    """Copy only the allow-listed keys of the core result."""
    horizons: dict[str, Any] = {}
    for h in core.HORIZONS:
        entry: dict[str, Any] = {}
        for path in ("old", "new"):
            res = result["horizons"][h][path]
            out: dict[str, Any] = {}
            for key in ("applicable", "available", "hidden", *METRIC_KEYS):
                if key in res:
                    out[key] = res[key]
            if out.get("hidden"):  # hidden means no figures at all
                out = {"hidden": True, "n_days": out.get("n_days", 0)}
            entry[path] = out
        horizons[h] = entry
    return {
        "new_label": str(result["new_label"]),
        "new_source": str(result["new_source"]),
        "new_path_model": str(result["new_path_model"]),
        "min_days": int(result["min_days"]),
        "inputs": {
            "stats_sha256": hashes["stats"],
            "mapping_sha256": hashes["mapping"],
        },
        "horizons": horizons,
    }


def render_table(out: dict[str, Any]) -> str:
    lines = [
        f"new path: {out['new_path_model']} ({out['new_label']}); "
        f"horizons with fewer than {out['min_days']} days are hidden",
        f"stats sha256:   {out['inputs']['stats_sha256']}",
        f"mapping sha256: {out['inputs']['mapping_sha256']}",
        "",
        f"{'horizon':<9}{'path':<5}{'n_days':>7}{'MAE kWh':>10}"
        f"{'MAPE %':>9}{'wMAPE %':>9}",
    ]
    for h, entry in out["horizons"].items():
        for path in ("old", "new"):
            cells = _path_cells(entry[path])
            lines.append(
                f"{h:<9}{path:<5}{cells[0]:>7}{cells[1]:>10}{cells[2]:>9}{cells[3]:>9}"
            )
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------- plumbing
def _read(path: str) -> tuple[Any, str]:
    try:
        raw = Path(path).read_bytes()
    except OSError:
        raise CliError("cannot read an input file") from None
    digest = hashlib.sha256(raw).hexdigest()
    try:
        return json.loads(raw), digest
    except ValueError:
        raise CliError("an input file is not valid JSON") from None


def run(argv: list[str]) -> str:
    ap = _Parser(
        prog="backtest",
        description="Offline backtest of the old and new house-load expectation "
        "per horizon. The old path is a fair but not exact replay: hourly "
        "statistics are coarser than live quarter-hour learning. Old day+2 and "
        "day+3 are n/a.",
    )
    ap.add_argument("--stats", required=True, help="recorder statistics JSON")
    ap.add_argument("--mapping", required=True, help="role -> statistic id JSON")
    ap.add_argument("--format", choices=("table", "json"), default="table")
    ap.add_argument("--out", help="write the output here (outside any git tree)")
    ap.add_argument("--tz", default=DEFAULT_TZ, help="IANA timezone")
    args = ap.parse_args(argv)

    out_path = Path(args.out) if args.out else None
    if out_path is not None and inside_git_worktree(out_path):
        raise CliError("refusing to write inside a git work tree; use --out elsewhere")
    try:
        tz = ZoneInfo(args.tz)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise CliError("unknown timezone") from None

    export, stats_hash = _read(args.stats)
    mapping, mapping_hash = _read(args.mapping)
    if not isinstance(export, dict) or not export:
        raise CliError("statistics export is empty")
    if not isinstance(mapping, dict) or "total" not in mapping:
        raise CliError("mapping needs a 'total' role")
    if any(role not in core.ROLES for role in mapping):
        raise CliError("mapping has an unknown role")
    try:
        roles = core.parse_statistics(export, mapping, tz)
        result = core.run_backtest(export, mapping, tz, make_old_forecast(roles, tz))
    except ValueError:
        raise CliError("a mapped role has no usable statistics rows") from None

    out = allow_listed(result, {"stats": stats_hash, "mapping": mapping_hash})
    check_output(out)
    text = (
        json.dumps(out, indent=2, sort_keys=True) + "\n"
        if args.format == "json"
        else render_table(out)
    )
    if ENTITY_TOKEN.search(text):
        raise CliError("refusing to write an entity-like string")
    if out_path is not None:
        try:
            out_path.write_text(text, encoding="utf-8")
        except OSError:
            raise CliError("cannot write the output file") from None
    return text


def main(argv: list[str] | None = None) -> int:
    try:
        text = run(sys.argv[1:] if argv is None else argv)
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
