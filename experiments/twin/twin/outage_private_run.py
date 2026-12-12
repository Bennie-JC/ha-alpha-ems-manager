"""Outage simulation over a PRIVATE read-only snapshot folder (aggregates only).

    python -m twin.outage_private_run --data /inputs/<folder> --out /out

``--data`` (or ``TWIN_PRIVATE_DATA``) is a folder with four JSON files, as
produced by the read-only snapshot route:

* ``states.json``: list of ``{"entity_id", "state", ...}`` (current states);
* ``history.json``: ``{entity_id: [{"state", "last_changed"}, ...]}``, or a
  list of such lists with an ``entity_id`` per row (Home Assistant shape);
* ``statistics.json``: ``{entity_id: [{"start", "mean"}, ...]}`` (hourly);
* ``roles.json``: ``{"mains_a", "mains_b", "soc", "load"}`` -> entity id
  (``soc`` in percent, ``load`` in W, mains entities ``on`` = grid present).

``--out`` is checked before ``--data`` is opened: it must lie outside any git
work tree and outside the data folder. The result is built from allow-listed
keys only (monthly groups of mode hours), passes ``private_run.check_output``
(no entity-id-shaped strings, dates or raw series) and groups with fewer than
``MIN_MONTH_DAYS`` days are hidden (counted only). The sha256 of each input is
recorded. Errors name a rule or a file role, never a value (lesson fd8e09e5).
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

from . import integration_shim
from .ems_private_run import _is_hex64, refuse_out
from .frame import DEFAULT_TZ as LOCAL_TZ
from .private_data import sha256_file
from .private_run import MIN_MONTH_DAYS, check_output

SCHEMA_VERSION = 1
OUT_NAME = "outage_summary.json"
STEP_S = 3600.0
INPUT_FILES = {
    "states": "states.json",
    "history": "history.json",
    "statistics": "statistics.json",
    "roles": "roles.json",
}
ROLE_KEYS = ("mains_a", "mains_b", "soc", "load")
TOP_KEYS = ("schema_version", "input_sha256", "step_s", "groups", "hidden_groups")
GROUP_KEYS = ("month_index", "days", "hours", "outage_hours", "mode_hours")
ENTITY_ID = re.compile(r"^[a-z_]+\.[a-z0-9_]+$", re.I)


def _outage_modules():
    integration_shim.load()
    pkg = integration_shim.PACKAGE
    sim = importlib.import_module(f"{pkg}.ems.outage.simulation")
    det = importlib.import_module(f"{pkg}.ems.outage.detection")
    const = importlib.import_module(f"{pkg}.ems.outage.const")
    return sim, det, const


def _read_json(path: Path, what: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError(f"{what}: file cannot be read as JSON") from None


def _ts(value) -> pd.Timestamp | None:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            ts = pd.Timestamp(value, unit="ms" if value > 1e11 else "s", tz="UTC")
        else:
            ts = pd.Timestamp(value)
    except (ValueError, TypeError, OverflowError):
        return None
    if ts is pd.NaT:
        return None
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def _by_entity(doc, what: str) -> dict[str, list]:
    if isinstance(doc, dict):
        out = {k: v for k, v in doc.items() if isinstance(v, list)}
    elif isinstance(doc, list):
        out = {}
        for part in doc:
            rows = part if isinstance(part, list) else [part]
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("entity_id"), str):
                    out.setdefault(row["entity_id"], []).append(row)
    else:
        raise ValueError(f"{what}: unexpected structure")
    return out


def load_snapshot(data: Path) -> dict:
    """Read the snapshot folder into plain series: hourly soc/load and mains states."""
    docs = {k: _read_json(data / f, k) for k, f in INPUT_FILES.items()}
    roles = docs["roles"]
    if not isinstance(roles, dict) or set(roles) != set(ROLE_KEYS):
        raise ValueError("roles: expected exactly the four role keys")
    if not all(
        isinstance(roles[k], str) and ENTITY_ID.match(roles[k]) for k in ROLE_KEYS
    ):
        raise ValueError("roles: every role must name an entity")
    states = docs["states"]
    if not isinstance(states, list):
        raise ValueError("states: expected a list")
    current = {
        s.get("entity_id"): s.get("state") for s in states if isinstance(s, dict)
    }
    history = _by_entity(docs["history"], "history")
    stats = _by_entity(docs["statistics"], "statistics")

    def hourly(role):
        rows = stats.get(roles[role], [])
        pairs = {}
        for r in rows:
            ts = _ts(r.get("start")) if isinstance(r, dict) else None
            try:
                v = float(r.get("mean"))
            except (TypeError, ValueError, AttributeError):
                continue
            if ts is not None and v == v:
                pairs[ts.floor("h")] = v
        return pd.Series(pairs, dtype=float).sort_index()

    def mains(role):
        ev = []
        for r in history.get(roles[role], []):
            ts = _ts(r.get("last_changed")) if isinstance(r, dict) else None
            if ts is not None:
                ev.append((ts, r.get("state")))
        ev.sort(key=lambda e: e[0])
        return ev, current.get(roles[role])

    return {
        "soc": hourly("soc"),
        "load": hourly("load"),
        "mains_a": mains("mains_a"),
        "mains_b": mains("mains_b"),
    }


def _state_at(events, fallback, ts, det):
    """Mains verdict at ``ts``: last event at or before it, else the current state."""
    raw = fallback
    for t, s in events:
        if t > ts:
            break
        raw = s
    if raw == "on":
        return det.SourceState.GOOD
    if raw in ("off", "unavailable"):
        return det.SourceState.BAD
    return det.SourceState.UNKNOWN


def build_scenario(snap: dict, sim, det):
    """Hourly scenario over the soc statistics; returns (scenario, hour index list)."""
    soc, load = snap["soc"], snap["load"]
    if soc.empty:
        raise ValueError("statistics: no usable soc values")
    hours = pd.date_range(soc.index[0], soc.index[-1], freq="h")
    steps, present = [], []
    last = float(soc.iloc[0])
    for h in hours:
        has = h in soc.index
        if has:
            last = float(soc[h])
        present.append(has)
        lw = float(load[h]) if h in load.index else None
        src = {
            n: (_state_at(*snap[n], h, det) if has else det.SourceState.UNKNOWN)
            for n in ("mains_a", "mains_b")
        }
        steps.append(
            sim.ScenarioStep(
                sources=src, soc_frac=min(max(last / 100.0, 0.0), 1.0), load_w=lw
            )
        )
    return sim.Scenario(steps=tuple(steps), step_s=STEP_S), hours, present


def aggregate(snap: dict) -> dict:
    """Run the simulation and aggregate to monthly groups (thin groups hidden)."""
    sim, det, const = _outage_modules()
    scenario, hours, present = build_scenario(snap, sim, det)
    trace = sim.simulate(scenario)
    local = hours.tz_convert(LOCAL_TZ)
    groups: dict[int, dict] = {}
    for step, ts, has in zip(trace.steps, local, present, strict=True):
        if not has:
            continue
        g = groups.setdefault(
            ts.month, {"days": set(), "hours": 0, "outage_hours": 0, "modes": Counter()}
        )
        g["days"].add(ts.date())
        g["hours"] += 1
        g["outage_hours"] += step.state == "confirmed"
        g["modes"][step.mode] += 1
    rows, hidden = [], 0
    for month in sorted(groups):
        g = groups[month]
        if len(g["days"]) < MIN_MONTH_DAYS:
            hidden += 1
            continue
        rows.append(
            {
                "month_index": month,
                "days": len(g["days"]),
                "hours": g["hours"],
                "outage_hours": g["outage_hours"],
                "mode_hours": {m: g["modes"].get(m, 0) for m in const.OUTAGE_MODES},
            }
        )
    return {"groups": rows, "hidden_groups": hidden}


def build_result(snap: dict, digests: dict) -> dict:
    agg = aggregate(snap)
    return {
        "schema_version": SCHEMA_VERSION,
        "input_sha256": dict(digests),
        "step_s": STEP_S,
        **agg,
    }


def validate_result(result: dict) -> None:
    """Allow-listed keys only, then the shared shape guards."""
    if not isinstance(result, dict) or tuple(sorted(result)) != tuple(sorted(TOP_KEYS)):
        raise ValueError("result keys differ from the allow-list")
    if tuple(sorted(result["input_sha256"])) != tuple(sorted(INPUT_FILES)) or not all(
        _is_hex64(v) for v in result["input_sha256"].values()
    ):
        raise ValueError("input_sha256 must hold one 64-hex digest per input")
    for g in result["groups"]:
        if tuple(sorted(g)) != tuple(sorted(GROUP_KEYS)):
            raise ValueError("group keys differ from the allow-list")
        if g["days"] < MIN_MONTH_DAYS:
            raise ValueError("group with too few days must be hidden")
    check_output(result)


def run(data: Path, out: Path) -> dict:
    reason = refuse_out(out, data)  # before ``data`` is opened
    if reason:
        raise ValueError(reason)
    digests = {}
    for name, fname in INPUT_FILES.items():
        try:
            digests[name] = sha256_file(data / fname)
        except OSError:
            raise ValueError(f"input {name!r}: file cannot be read") from None
    result = build_result(load_snapshot(data), digests)
    validate_result(result)
    out.mkdir(parents=True, exist_ok=True)
    (out / OUT_NAME).write_text(
        json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m twin.outage_private_run",
        description="Outage simulation on a private read-only snapshot folder.",
    )
    ap.add_argument(
        "--data",
        default=os.environ.get("TWIN_PRIVATE_DATA"),
        help="snapshot folder (default: env TWIN_PRIVATE_DATA)",
    )
    ap.add_argument(
        "--out", required=True, help="output directory outside any git work tree"
    )
    args = ap.parse_args(argv)
    if not args.data:
        raise SystemExit("--data is required (or env TWIN_PRIVATE_DATA)")
    try:
        result = run(Path(args.data), Path(args.out))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print(f"wrote {OUT_NAME} ({len(result['groups'])} groups)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
