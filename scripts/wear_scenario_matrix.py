"""Wear scenario matrix: wear basis x annual throughput on the replay harness.

For each wear basis (current, marginal, throughput_bound) and each target of
cycles per year, the LP replays one series with the wear of that cell and the
tool reports the net return after wear (EUR per year). A second table holds the
wear (EUR per DC kWh) of each cell.

Approximation: the series (one synthetic day, or the supplied days) is scaled in
PV and load by one factor per cycle target so that the LP replay reaches that
cycle rate, then annualised linearly. This is a what-if matrix, not a forecast.

Without ``--data`` the series is the fixed-seed synthetic one. With ``--data``
(a CSV with columns ``market_eur_kwh, load_kwh, pv_kwh`` per quarter, kept
outside the repo) ``--out`` is required and must be outside any git tree; the
output holds only the numeric matrix, the basis names, the cycle targets, the
day count and the sha256 of the input.

Usage:
    python scripts/wear_scenario_matrix.py [--data FILE --out FILE] [--out FILE]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from custom_components.alpha_ems_manager.const import (  # noqa: E402
    CONF_BATTERY_EXPECTED_LIFE_CYCLES,
    CONF_BATTERY_INVESTMENT_EUR,
    CONF_BATTERY_RESIDUAL_VALUE_PERCENT,
    CONF_BATTERY_WEAR_BASIS,
    WEAR_BASES,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (  # noqa: E402
    resolve_wear_dc,
)
from tests.ems.lp_scenario_helpers import battery  # noqa: E402
from tests.replay.harness import (  # noqa: E402
    Scenario,
    prices_for,
    replay,
    synthetic_series,
)

CYCLE_TARGETS = (100, 140, 250, 311, 400)
TOLERANCE = 0.02
BISECT_ITERATIONS = 12
SCALE_BOUNDS = (0.1, 10.0)
STEPS_PER_DAY = 96
MIN_DAYS = 7
# Generic constants (no installation specs).
CAPACITY_KWH = 8.0
INVESTMENT_EUR = 4800.0
RESIDUAL_PERCENT = 10.0
# A generic pack whose rated life equals its warranted throughput (3,110 cycles).
EXPECTED_LIFE_CYCLES = 3110
ETA = 0.95
PLANNING_WEAR = 0.021  # the configured wear the cycle search plans with
NA = "n/a"
ENTITY_ID = re.compile(r"[A-Za-z_]+\.[A-Za-z_][A-Za-z0-9_]*")


class ToolError(Exception):
    """A one-line refusal; the message never carries input content."""


def _scenario(
    market: list[float], load: list[float], pv: list[float], f: float, wear: float
) -> Scenario:
    imp, exp = prices_for(market, [False] * len(market))
    return Scenario(
        tuple(imp),
        tuple(exp),
        tuple(v * f for v in load),
        tuple(v * f for v in pv),
        battery(capacity_kwh=CAPACITY_KWH, wear=wear),
        0.0,
    )


def _eta_discharge(s: Scenario) -> float:
    return s.battery.bands[0].eta_discharge


def _run(series, f: float, wear: float):
    s = _scenario(*series, f, wear)
    res = replay(s)
    dc = sum(d / _eta_discharge(s) for d in res["lp"].flows.discharge_ac_kwh)
    return s, res, dc


def _cycles_per_year(series, f: float, days: float) -> float | None:
    try:
        _, _, dc = _run(series, f, PLANNING_WEAR)
    except AssertionError:
        return None  # scaled series breaks a harness unit bound
    return dc / CAPACITY_KWH * 365.0 / days


def find_scale(series, target: float, days: float) -> float | None:
    """Scale factor reaching ``target`` cycles/year within 2 %, else None."""
    lo, hi = SCALE_BOUNDS
    best: tuple[float, float] | None = None
    for _ in range(BISECT_ITERATIONS):
        mid = (lo + hi) / 2
        cpy = _cycles_per_year(series, mid, days)
        if cpy is None:
            hi = mid  # too large for the harness bounds
            continue
        err = abs(cpy - target) / target
        if best is None or err < best[0]:
            best = (err, mid)
        if err <= TOLERANCE:
            return mid
        if cpy < target:
            lo = mid
        else:
            hi = mid
    return None


def wear_for(basis: str, cycles: float) -> float:
    opts = {
        CONF_BATTERY_WEAR_BASIS: basis,
        CONF_BATTERY_INVESTMENT_EUR: INVESTMENT_EUR,
        CONF_BATTERY_RESIDUAL_VALUE_PERCENT: RESIDUAL_PERCENT,
        CONF_BATTERY_EXPECTED_LIFE_CYCLES: EXPECTED_LIFE_CYCLES,
    }
    # The scenario cycles stand for a full year of measured use.
    return resolve_wear_dc(
        opts,
        CAPACITY_KWH,
        "generic",
        ETA,
        ETA,
        cpy_est=float(cycles),
        evidence_days=365,
    ).eur_per_dc_kwh


def build_matrix(series, days: float) -> dict:
    """{'net': {basis: [value|None per target]}, 'wear': {...}}."""
    net: dict[str, list[float | None]] = {b: [] for b in WEAR_BASES}
    wears: dict[str, list[float | None]] = {b: [] for b in WEAR_BASES}
    annual = 365.0 / days
    for target in CYCLE_TARGETS:
        f = find_scale(series, target, days)
        for basis in WEAR_BASES:
            if f is None:
                net[basis].append(None)
                wears[basis].append(None)
                continue
            wear = wear_for(basis, target)
            _, res, dc = _run(series, f, wear)
            gain = res["no_battery"].cost_eur - res["lp"].cost_eur - wear * dc
            net[basis].append(gain * annual)
            wears[basis].append(wear)
    return {"net": net, "wear": wears}


def _cell(v: float | None, digits: int) -> str:
    return NA if v is None else f"{v:.{digits}f}"


def render(matrix: dict, days: float, source: str, sha: str | None, fmt: str) -> str:
    head = [""] + [str(c) for c in CYCLE_TARGETS]
    tables = (
        ("Net return after wear (EUR per year)", "net", 2),
        ("Wear (EUR per DC kWh)", "wear", 4),
    )
    if fmt == "csv":
        lines = []
        for title, key, digits in tables:
            lines.append(title)
            lines.append(",".join(["basis", *head[1:]]))
            for b in WEAR_BASES:
                lines.append(",".join([b] + [_cell(v, digits) for v in matrix[key][b]]))
        out = "\n".join(lines) + "\n"
    else:
        lines = [
            "# Wear scenario matrix",
            "",
            f"Source: {source} series, {round(days * STEPS_PER_DAY)} quarters "
            f"({days:g} day), annualised linearly.",
            "Approximation: PV and load are scaled by one factor per column so "
            "the LP replay reaches the cycles-per-year target (within 2 %), "
            "then annualised. Generic battery and price constants: 8 kWh, "
            "4800 EUR, 10 % residual, rated life 3110 cycles (equal to the "
            "warranted throughput), calendar life and floors at their defaults. "
            "A what-if "
            "matrix, not a forecast. `n/a`: target not reachable. Rows need not "
            "rise smoothly: each column rescales the series and the wear steps "
            "with the cycle rate. At low cycle rates marginal is the lowest wear "
            "and throughput_bound the highest; marginal meets throughput_bound "
            "at 400 cycles per year.",
            "",
        ]
        if sha:
            lines += [f"Input sha256: {sha}", ""]
        for title, key, digits in tables:
            lines += [
                f"## {title}",
                "",
                "| basis \\ cycles per year | " + " | ".join(head[1:]) + " |",
                "|---|" + "---|" * len(CYCLE_TARGETS),
            ]
            for b in WEAR_BASES:
                lines.append(
                    f"| {b} | "
                    + " | ".join(_cell(v, digits) for v in matrix[key][b])
                    + " |"
                )
            lines.append("")
        out = "\n".join(lines)
    if sha and ENTITY_ID.search(out.replace(sha, "")):
        raise ToolError("output rejected: entity-id-like string")
    return out


def load_private(path: Path) -> tuple[list[float], list[float], list[float], str]:
    try:
        raw = path.read_bytes()
        rows = list(csv.DictReader(raw.decode("utf-8").splitlines()))
        market = [float(r["market_eur_kwh"]) for r in rows]
        load = [float(r["load_kwh"]) for r in rows]
        pv = [float(r["pv_kwh"]) for r in rows]
    except (OSError, UnicodeDecodeError, KeyError, ValueError, TypeError):
        raise ToolError("cannot read the data file") from None
    if len(market) < MIN_DAYS * STEPS_PER_DAY:
        raise ToolError(f"data covers fewer than {MIN_DAYS} days")
    return market, load, pv, hashlib.sha256(raw).hexdigest()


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
    ap.add_argument("--data", type=Path, help="private CSV outside the repo")
    ap.add_argument("--out", type=Path, help="output file (.csv for CSV)")
    a = ap.parse_args(argv)
    try:
        if a.data is not None:
            if a.out is None:
                raise ToolError("--out is required with --data")
            if _in_git_tree(a.out):
                raise ToolError("--out must be outside any git tree")
            market, load, pv, sha = load_private(a.data)
            source = "supplied"
        else:
            market, load, pv = synthetic_series()
            sha, source = None, "synthetic"
        days = len(market) / STEPS_PER_DAY
        fmt = "csv" if a.out is not None and a.out.suffix == ".csv" else "md"
        try:
            matrix = build_matrix((market, load, pv), days)
        except AssertionError:
            raise ToolError("the series breaks the replay unit checks") from None
        text = render(matrix, days, source, sha, fmt)
    except ToolError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if a.out is not None:
        a.out.write_text(text, encoding="utf-8")
    if a.data is None:
        print(text, end="")
    else:
        print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
