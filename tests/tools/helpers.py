"""Synthetic inputs for the daily_performance tool tests (invented numbers only)."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "tools" / "daily_performance.py"
TOOLS_DIR = REPO / "tools"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from daily_performance_lib.window import STEP, build_window  # noqa: E402

IDS = {
    "grid_import": "sensor.syn_grid_import",
    "grid_export": "sensor.syn_grid_export",
    "battery_charge": "sensor.syn_battery_charge",
    "battery_discharge": "sensor.syn_battery_discharge",
    "pv": "sensor.syn_pv",
    "load": "sensor.syn_load",
    "battery_soc": "sensor.syn_battery_soc",
}


def load_tool() -> Any:
    spec = importlib.util.spec_from_file_location("daily_performance_tool", TOOL)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def iso(dt: Any) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def cumulative(
    window: Any, per_quarter: Callable[[int], float]
) -> list[dict[str, Any]]:
    """Recorder rows with a running ``sum``, one row before the window included."""
    rows = [{"start": iso(window.quarters[0] - STEP), "sum": 100.0}]
    total = 100.0
    for i, q in enumerate(window.quarters):
        total += per_quarter(i)
        rows.append({"start": iso(q), "sum": total})
    return rows


def write_case(
    tmp: Path,
    window_start: str,
    *,
    flows: dict[str, Callable[[int], float]],
    import_price: float = 0.30,
    export_price: float = 0.10,
    plan_cost: float | None = 4.0,
    capacity: float | None = 10.0,
    soc: tuple[float, float] | None = None,
    plan_rows: list[dict[str, Any]] | None = None,
    reserve: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Write all input files for one window; returns the path/value args."""
    window = build_window(window_start)
    stats = {IDS[k]: cumulative(window, fn) for k, fn in flows.items()}
    if soc is not None:
        stats[IDS["battery_soc"]] = [
            {"start": iso(q), "state": soc[0] + (soc[1] - soc[0]) * i / window.n}
            for i, q in enumerate(window.quarters)
        ] + [{"start": iso(window.end), "state": soc[1]}]
    prices = [
        {
            "start": iso(q),
            "import_eur_kwh": import_price,
            "export_eur_kwh": export_price,
        }
        for q in window.quarters
    ]
    diag: dict[str, Any] = {"insight": {"plan_net_cost_eur": plan_cost}}
    if capacity is not None:
        diag["battery_capacity"] = {"value_kwh": capacity}
    if plan_rows is not None:
        diag["lp_plan_series"] = plan_rows
    if reserve is not None:
        diag["emergency_reserve"] = reserve
    files = {
        "statistics": stats,
        "prices": prices,
        "start-diagnostics": diag,
        "entity-map": IDS,
    }
    out: dict[str, str] = {}
    for name, payload in files.items():
        path = tmp / f"{name}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        out[name] = str(path)
    out["history"] = str(tmp / "history.jsonl")
    out["window-start"] = window_start
    return out


def argv(paths: dict[str, str], *extra: str) -> list[str]:
    out: list[str] = []
    for key, value in paths.items():
        out += [f"--{key}", value]
    return [*out, *extra]


def standard_flows() -> dict[str, Callable[[int], float]]:
    """First 48 quarters import (load 0.4, battery discharges 0.1), last 48 export.

    Last 48: load 0.2, PV 0.3, battery charges 0.05, so grid export is 0.05.
    """
    first = lambda i: i < 48  # noqa: E731
    return {
        "load": lambda i: 0.4 if first(i) else 0.2,
        "pv": lambda i: 0.0 if first(i) else 0.3,
        "battery_discharge": lambda i: 0.1 if first(i) else 0.0,
        "battery_charge": lambda i: 0.0 if first(i) else 0.05,
        "grid_import": lambda i: 0.3 if first(i) else 0.0,
        "grid_export": lambda i: 0.0 if first(i) else 0.05,
    }
