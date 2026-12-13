"""Plausibility gate: daily house + EV expectation vs historical consumption.

Takes the daily expectation (the ``DayExpectation`` fields ``total_kwh``,
``base_kwh`` and ``components_kwh``, as a JSON list of objects) and a recorder
long-term-statistics export plus role mapping (same inputs as
``backtest_energy_expectation.py``), all read from paths given at run time.

Checks (every day of the expectation):
* ``missing_or_invalid``: a value is missing, NaN/inf or not a number;
* ``negative``: a value is below zero;
* ``total_out_of_band``: ``total_kwh`` lies outside the percentile band of
  historical daily totals, widened by ``--margin-pct``;
* ``base_out_of_band``: ``base_kwh`` lies outside the band of historical base
  days (total minus EV per quarter, as in the backtest; equals the total when
  no ``ev`` role is mapped).

The output holds aggregates only (counts, band limits); no dates, no per-day
values, no statistic ids. It passes the private-data guard ``check_output``
and ``--out`` refuses paths inside a git work tree. Exit code 0 on pass, 1 on
fail or error. The band thresholds are a release decision, hence CLI options.
"""

# ruff: noqa: E402
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from custom_components.alpha_ems_manager.ems.energy import backtest as core

# Reuse the privacy helpers of the backtest CLI instead of copying them.
_BT = REPO_ROOT / "scripts" / "backtest_energy_expectation.py"
_spec = importlib.util.spec_from_file_location("backtest_cli_for_plausibility", _BT)
_bt = importlib.util.module_from_spec(_spec)
sys.modules["backtest_cli_for_plausibility"] = _bt
_spec.loader.exec_module(_bt)
CliError = _bt.CliError
check_output = _bt.check_output
inside_git_worktree = _bt.inside_git_worktree
ENTITY_TOKEN = _bt.ENTITY_TOKEN

DEFAULT_TZ = "Europe/Amsterdam"
DEFAULT_LOW_PCT = 5.0
DEFAULT_HIGH_PCT = 95.0
DEFAULT_MARGIN_PCT = 20.0
MIN_HISTORY_DAYS = 7
CHECKS = (
    "missing_or_invalid",
    "negative",
    "total_out_of_band",
    "base_out_of_band",
)


def percentile(values: list[float], pct: float) -> float:
    """Linear-interpolated percentile (0..100) of a non-empty list."""
    xs = sorted(values)
    pos = (len(xs) - 1) * pct / 100.0
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def band(values: list[float], low: float, high: float, margin: float):
    lo, hi = percentile(values, low), percentile(values, high)
    return max(lo * (1 - margin / 100.0), 0.0), hi * (1 + margin / 100.0)


def _number(value: Any) -> float | None:
    """A finite float, or None for missing, non-numeric, NaN or inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _values(day: Any) -> list[Any]:
    """All kWh values of one expectation day; missing keys become None."""
    if not isinstance(day, dict):
        return [None]
    comps = day.get("components_kwh")
    comp_values = list(comps.values()) if isinstance(comps, dict) else [None]
    return [day.get("total_kwh"), day.get("base_kwh"), *comp_values]


def history_totals(
    export: Any, mapping: Any, tz: ZoneInfo
) -> tuple[list[float], list[float]]:
    """Daily kWh of the total and of the base load (total minus EV)."""
    try:
        roles = core.parse_statistics(export, mapping, tz)
    except ValueError:
        raise CliError("a mapped role has no usable statistics rows") from None

    def totals(days: core.DaySeries) -> list[float]:
        vals = (core.day_total(s) for s in days.values())
        return [v for v in vals if v is not None]

    return totals(roles["total"]), totals(core.base_days(roles))


def evaluate(
    days: list[Any],
    total_hist: list[float],
    base_hist: list[float],
    low: float,
    high: float,
    margin: float,
) -> dict[str, Any]:
    t_lo, t_hi = band(total_hist, low, high, margin)
    b_lo, b_hi = band(base_hist, low, high, margin)
    fails = dict.fromkeys(CHECKS, 0)
    for day in days:
        vals = _values(day)
        nums = [_number(v) for v in vals]
        if any(n is None for n in nums):
            fails["missing_or_invalid"] += 1
        if any(n is not None and n < 0 for n in nums):
            fails["negative"] += 1
        total = _number(day.get("total_kwh")) if isinstance(day, dict) else None
        base = _number(day.get("base_kwh")) if isinstance(day, dict) else None
        if total is not None and not t_lo <= total <= t_hi:
            fails["total_out_of_band"] += 1
        if base is not None and not b_lo <= base <= b_hi:
            fails["base_out_of_band"] += 1
    return {
        "passed": not any(fails.values()),
        "n_expectation_days": len(days),
        "n_history_days": len(total_hist),
        "failures": fails,
        "band": {
            "low_pct": low,
            "high_pct": high,
            "margin_pct": margin,
            "total_low_kwh": round(t_lo, 2),
            "total_high_kwh": round(t_hi, 2),
            "base_low_kwh": round(b_lo, 2),
            "base_high_kwh": round(b_hi, 2),
        },
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:  # never echo the offending argument
        self.exit(2, "error: invalid command line arguments (see --help)\n")


def _read_json(path: str) -> Any:
    try:
        return json.loads(Path(path).read_bytes())
    except OSError:
        raise CliError("cannot read an input file") from None
    except ValueError:
        raise CliError("an input file is not valid JSON") from None


def run(argv: list[str]) -> tuple[str, bool]:
    ap = _Parser(
        prog="check_expectation_plausibility",
        description="Check daily house + EV expectations against history.",
    )
    ap.add_argument("--expectation", required=True, help="JSON list of day objects")
    ap.add_argument("--stats", required=True, help="recorder statistics JSON")
    ap.add_argument("--mapping", required=True, help="role -> statistic id JSON")
    ap.add_argument("--low-pct", type=float, default=DEFAULT_LOW_PCT)
    ap.add_argument("--high-pct", type=float, default=DEFAULT_HIGH_PCT)
    ap.add_argument(
        "--margin-pct",
        type=float,
        default=DEFAULT_MARGIN_PCT,
        help="widen the percentile band by this percentage on both sides",
    )
    ap.add_argument("--tz", default=DEFAULT_TZ, help="IANA timezone")
    ap.add_argument("--out", help="write the output here (outside any git tree)")
    args = ap.parse_args(argv)

    out_path = Path(args.out) if args.out else None
    if out_path is not None and inside_git_worktree(out_path):
        raise CliError("refusing to write inside a git work tree; use --out elsewhere")
    if not (0 <= args.low_pct < args.high_pct <= 100) or args.margin_pct < 0:
        raise CliError("invalid band options")
    try:
        tz = ZoneInfo(args.tz)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise CliError("unknown timezone") from None

    days = _read_json(args.expectation)
    if not isinstance(days, list) or not days:
        raise CliError("expectation must be a non-empty JSON list")
    total_hist, base_hist = history_totals(
        _read_json(args.stats), _read_json(args.mapping), tz
    )
    if len(total_hist) < MIN_HISTORY_DAYS or len(base_hist) < MIN_HISTORY_DAYS:
        raise CliError("too few complete history days")

    result = evaluate(
        days, total_hist, base_hist, args.low_pct, args.high_pct, args.margin_pct
    )
    check_output(result)
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if ENTITY_TOKEN.search(text):
        raise CliError("refusing to write an entity-like string")
    if out_path is not None:
        try:
            out_path.write_text(text, encoding="utf-8")
        except OSError:
            raise CliError("cannot write the output file") from None
    return text, result["passed"]


def main(argv: list[str] | None = None) -> int:
    try:
        text, passed = run(sys.argv[1:] if argv is None else argv)
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(text)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
