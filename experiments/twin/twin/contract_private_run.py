"""Guarded wrapper for a contract comparison on PRIVATE data.

    run_guarded(compare, data, out, input_names)

``out`` is refused before ``data`` is opened: it must lie outside any git work
tree (symlinks resolved) and outside the data directory. The comparison result
must match ``CONTRACT_ALLOWED_KEYS`` exactly and pass
``private_run.check_output``; only that aggregate table is written. Errors name
a path, never a value (lesson fd8e09e5). The comparison is an injected plain
callable, so this module does not import the package.

The CLI (``python -m twin.contract_private_run``) feeds ``run_guarded`` from the
twin simulator: one tariff parameter set per contract, read from a private JSON
file below ``--data``. Contracts are numbered by index; nothing else is output.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import sys
from argparse import Namespace
from collections.abc import Callable
from pathlib import Path

from .battery import BatteryParams
from .ems_private_run import (
    MIN_SEGMENT_DAYS,
    PESSIMISTIC_SCALE,
    _is_hex64,
    refuse_out,
    walk_schema,
)
from .private_data import MIN_QUARTERS, sha256_file
from .private_run import (
    MIN_MONTH_DAYS,
    build_segment_frame,
    check_output,
    day_segments,
    load_sources,
    monthly,
    run_strategy,
)
from .realdata import latest_snapshot, load_price_snapshot, load_weather_snapshot
from .run import pessimistic_frame
from .tariff import TariffParams

SCHEMA_VERSION = 3
OUT_NAME = "contract_summary.json"
MAX_CONTRACTS = 12  # walk_schema caps every row list at 12
INPUT_KEYS = ("prices", "load", "pv", "config", "contracts")
ROW_KEYS = (
    "scenario",
    "total_high_eur",
    "total_low_eur",
    "end_soc_fraction",
    "corrected_total_eur",
)  # numeric only; scenario is an index, not a name
GROUP_KEYS = ("scenario", "period", "days", "total_eur")  # period: month index
MAX_GROUP_ROWS = 12  # walk_schema caps every row list at 12
# Value of stored energy; copied from the package (lp_rerun.py
# STORED_ENERGY_PRICE_EUR_KWH, same formula as stored_energy_correction_eur):
# the twin cannot import the package.
CORRECTION_PRICE_EUR_KWH = 0.10
CONTRACT_ALLOWED_KEYS = {
    "schema_version": None,
    "input_sha256": dict.fromkeys(INPUT_KEYS),
    "contracts": ROW_KEYS,
    "groups": GROUP_KEYS,
}


def check_contract_result(result: dict) -> None:
    """Refuse a result outside ``CONTRACT_ALLOWED_KEYS`` or failing the shape guards."""
    walk_schema(result, CONTRACT_ALLOWED_KEYS, "")
    check_output(result)
    if not all(_is_hex64(v) for v in result["input_sha256"].values()):
        raise ValueError("input_sha256 values must be 64-hex digests")


def run_guarded(
    compare: Callable[[Path], dict],
    data: Path,
    out: Path,
    inputs: dict[str, str] | None = None,
    precomputed: dict[str, str] | None = None,
) -> Path:
    """Run ``compare(data)``; write the validated aggregates to ``out/OUT_NAME``.

    ``inputs`` maps a fixed input name (see ``INPUT_KEYS``) to a file below
    ``data``; their sha256 is recorded.
    ``precomputed`` maps an input name to a 64-hex digest of an input that is
    not a single file below ``data``. ``compare`` returns
    ``{"contracts": [...]}``; schema version and hashes are added here.
    """
    data, out = Path(data), Path(out)
    reason = refuse_out(out, data)  # before anything below touches ``data``
    if reason:
        raise ValueError(reason)
    hashes = {}
    for name, rel in (inputs or {}).items():
        if name not in INPUT_KEYS:
            raise ValueError("unknown input name")
        try:
            hashes[name] = sha256_file(data / rel)
        except OSError:
            raise ValueError(f"input {name!r}: file cannot be read") from None
    for name, digest in (precomputed or {}).items():
        if name not in INPUT_KEYS:
            raise ValueError("unknown input name")
        if not _is_hex64(digest):
            raise ValueError(f"input {name!r}: digest must be 64-hex")
        hashes[name] = digest
    if set(hashes) != set(INPUT_KEYS):
        raise ValueError("every fixed input must be provided")
    body = compare(data)
    if not isinstance(body, dict):
        raise ValueError("comparison result must be a dict")
    result = {"schema_version": SCHEMA_VERSION, "input_sha256": hashes, **body}
    check_contract_result(result)
    out.mkdir(parents=True, exist_ok=True)
    target = out / OUT_NAME
    target.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return target


_TARIFF_FIELDS = {f.name: f.type for f in dataclasses.fields(TariffParams)}
_BOOL_FIELDS = frozenset(k for k, t in _TARIFF_FIELDS.items() if t in (bool, "bool"))


def parse_contracts(path: Path, data: Path) -> list[TariffParams]:
    """Read the private contracts file (below ``data``); errors name an index only."""
    path, data = Path(path), Path(data)
    if not path.resolve().is_relative_to(data.resolve()):
        raise ValueError("contracts file must lie below the data directory")
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        raise ValueError("contracts file cannot be read as JSON") from None
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_CONTRACTS:
        raise ValueError(f"contracts must be a list of 1..{MAX_CONTRACTS} objects")
    out = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict) or not set(item) <= set(_TARIFF_FIELDS):
            raise ValueError(f"contract {i}: unknown keys or not an object")
        for key, val in item.items():
            if key in _BOOL_FIELDS:
                ok = isinstance(val, bool)
            else:
                ok = isinstance(val, int | float) and not isinstance(val, bool)
            if not ok:
                raise ValueError(f"contract {i}: non-numeric value")
        out.append(TariffParams(**item))
    return out


def load_frames(data_root: Path, seed: int) -> tuple[list, dict[str, str]]:
    """Segment frames of the private data plus the prices, load and pv digests."""
    data, _extra = load_sources(data_root, MIN_QUARTERS)
    segments, _dropped = day_segments(data.load, MIN_SEGMENT_DAYS)
    if not segments:
        raise ValueError("no segment of consecutive included days is long enough")
    snap_p, snap_w = latest_snapshot("prices"), latest_snapshot("weather")
    spot_all, wx_all = load_price_snapshot(snap_p), load_weather_snapshot(snap_w)
    fargs = Namespace(ev_mode="include", pv_array=[], pv_kwp=4.0)
    frames = []
    for seg in segments:
        keys = {d.strftime("%Y-%m-%d") for d in seg}
        rows = data.load[data.load["local_day"].isin(keys)]
        frame, _ = build_segment_frame(
            rows, spot_all, wx_all, fargs, None, "twin_forecast", None
        )
        for key in ("pv_forecast", "load_forecast"):
            if frame.attrs.get(key):
                frame.attrs[key] = {**frame.attrs[key], "seed": seed}
        frames.append(frame)
    load_digest = hashlib.sha256(
        "".join(f"{k}={v}" for k, v in sorted(data.hashes.items())).encode()
    ).hexdigest()
    digests = {
        "prices": sha256_file(snap_p),
        "load": load_digest,
        "pv": sha256_file(snap_w),
    }
    return frames, digests


def _month_groups(scenario: int, daily, keep: int) -> list[dict]:
    """Latest ``keep`` months with at least MIN_MONTH_DAYS days; period = month rank."""
    costs, _hidden = monthly({"x": daily}, min_days=MIN_MONTH_DAYS)
    days = daily.groupby(daily.index.str[:7]).size()
    months = sorted(costs["x"])
    first = len(months) - keep
    return [
        {
            "scenario": scenario,
            "period": k,
            "days": int(days[m]),
            "total_eur": costs["x"][m]["cost_eur"],
        }
        for k, m in enumerate(months)
        if k >= first
    ]


def make_compare(
    contracts: list[TariffParams], seed: int, frames: list | None = None
) -> Callable[[Path], dict]:
    """Build the ``compare`` callable: each contract is run through ``ems_lp``."""

    def compare(data: Path) -> dict:
        base = frames if frames is not None else load_frames(data, seed)[0]
        pess = [pessimistic_frame(f, PESSIMISTIC_SCALE) for f in base]
        has_pess = all(p is not None for p in pess)
        battery, rows, groups = BatteryParams(), [], []
        keep = max(1, MAX_GROUP_ROWS // max(1, len(contracts)))
        for i, tariff in enumerate(contracts):
            low, daily = run_strategy("ems_lp", base, tariff, battery, Namespace())
            high = low
            if has_pess:
                high, _ = run_strategy("ems_lp", pess, tariff, battery, Namespace())
            rows.append(
                {
                    "scenario": i,
                    "total_low_eur": round(float(low["total_cost_eur"]), 4),
                    "total_high_eur": round(float(high["total_cost_eur"]), 4),
                    "end_soc_fraction": round(
                        float(low["end_soc_kwh"]) / battery.capacity_kwh, 4
                    ),
                    "corrected_total_eur": round(
                        float(low["total_cost_eur"])
                        - (float(low["end_soc_kwh"]) - battery.initial_soc_kwh)
                        * CORRECTION_PRICE_EUR_KWH,
                        4,
                    ),
                }
            )
            groups.extend(_month_groups(i, daily, keep))
        return {"contracts": rows, "groups": groups}

    return compare


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m twin.contract_private_run",
        description="Contract comparison on private data through the twin simulator.",
    )
    ap.add_argument(
        "--data",
        default=os.environ.get("TWIN_PRIVATE_DATA"),
        help="private data root (default: env TWIN_PRIVATE_DATA)",
    )
    ap.add_argument(
        "--out",
        required=True,
        help="output directory outside any git work tree and outside --data",
    )
    ap.add_argument(
        "--contracts",
        required=True,
        help="private JSON list of tariff parameter sets, below --data",
    )
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)
    if not args.data:
        raise SystemExit("--data is required (or env TWIN_PRIVATE_DATA)")
    data, out = Path(args.data), Path(args.out)
    try:
        reason = refuse_out(out, data)  # before ``data`` is opened
        if reason:
            raise ValueError(reason)
        contracts_path = Path(args.contracts)
        contracts = parse_contracts(contracts_path, data)
        frames, digests = load_frames(data, args.seed)
        digests["config"] = hashlib.sha256(
            json.dumps({"seed": args.seed}).encode()
        ).hexdigest()
        digests["contracts"] = sha256_file(contracts_path)
        run_guarded(
            make_compare(contracts, args.seed, frames),
            data,
            out,
            {},
            digests,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print(f"wrote {OUT_NAME} ({len(contracts)} contracts)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
