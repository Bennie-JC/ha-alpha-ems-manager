"""Post-hoc audit of EMS decisions on a private snapshot export (steps 1-5).

    python -m twin.audit_private_run --data /data --out /out [--terms /terms.json]

With ``--terms`` it also writes the PRIVATE daily report ``report.json`` and
``report.md`` (``audit_report``; per-quarter values, so ``check_output`` is not
used on it, only the ``refuse_out`` destination guard).

Runs on PRIVATE data. ``--data`` (or ``TWIN_PRIVATE_DATA``) is a read-only
snapshot directory (schema: ``audit_loader``). ``--out`` is checked with
``ems_private_run.refuse_out`` (outside any git work tree, symlinks resolved,
outside the data directory) BEFORE anything is read or written; a refusal
creates nothing. The tool never touches the network or Home Assistant. Only the
allow-listed ``audit_load_summary.json`` (counts, data quality, flow aggregates,
input sha256) is written, after ``private_run.check_output`` accepted it;
per-quarter values stay in memory for the later audit steps.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .audit_classify import classify_quarters
from .audit_flows import balance_summary, reconstruct_flows
from .audit_hindsight import SUMMARY_KEYS as HINDSIGHT_KEYS
from .audit_hindsight import hindsight_audit, hindsight_summary
from .audit_loader import INPUT_NAMES, load_snapshot_dir
from .audit_prices import (
    check_price_parity,
    load_terms,
    price_summary,
)
from .audit_report import build_report, write_report
from .ems_private_run import _is_hex64, refuse_out
from .private_run import check_output

SCHEMA_VERSION = 1
# File names look like entity ids to ``check_output``: report them by stem.
INPUT_KEYS = tuple(Path(n).stem for n in INPUT_NAMES)
OUT_NAME = "audit_load_summary.json"
QUALITY_KEYS = (
    "statistics_gap_quarters",
    "statistics_duplicate_rows",
    "history_empty_quarters",
    "diagnostics_empty_quarters",
    "history_diagnostics_outside_statistics",
)
FLOW_KEYS = (
    "quarters",
    "quarters_unbalanced",
    "quarters_without_balance",
    "residual_total_kwh",
    "residual_abs_total_kwh",
    "residual_max_abs_kwh",
    "decisions_plan",
    "decisions_derived",
    "charge_loss_total_kwh",
    "wear_total_eur",
    "decision_charge",
    "decision_discharge",
    "decision_export",
    "decision_idle",
)
PRICE_KEYS = (
    "quarters_checked",
    "quarters_unpriced",
    "quarters_parity_failed",
    "price_delta_max_eur_kwh",
)
ALLOWED_KEYS = {
    "schema_version": None,
    "input_sha256": dict.fromkeys(INPUT_KEYS),
    "quarters": None,
    "n_states": None,
    "data_quality": dict.fromkeys(QUALITY_KEYS),
    "flows": dict.fromkeys(FLOW_KEYS),
    "prices": dict.fromkeys(PRICE_KEYS),
    "hindsight": dict.fromkeys(HINDSIGHT_KEYS),
}


def check_schema(result: dict) -> None:
    """Refuse a result whose keys differ from ``ALLOWED_KEYS``; errors name a path."""
    if set(result) != set(ALLOWED_KEYS):
        raise ValueError("unexpected keys at /")
    for k in ("input_sha256", "data_quality", "flows", "prices", "hindsight"):
        if set(result[k]) != set(ALLOWED_KEYS[k]):
            raise ValueError(f"unexpected keys at /{k}")
    if not all(_is_hex64(v) for v in result["input_sha256"].values()):
        raise ValueError("input_sha256 values must be 64-hex digests")


def build_result(
    data: Path, terms_path: Path | None = None, report: dict | None = None
) -> dict:
    """Run the audit steps; the price step needs ``terms_path`` (else keys are None).

    When ``report`` is a dict it is filled with the PRIVATE daily report (see
    ``audit_report``); it never becomes part of the returned summary.
    """
    frame, meta = load_snapshot_dir(data)
    flows = reconstruct_flows(frame)
    meta["flows"] = balance_summary(flows)
    if terms_path is None:
        meta["prices"] = dict.fromkeys(PRICE_KEYS)
        meta["hindsight"] = dict.fromkeys(HINDSIGHT_KEYS)
    else:
        terms = load_terms(terms_path)
        parity = check_price_parity(frame, terms)
        meta["prices"] = price_summary(parity)
        quarters, days = hindsight_audit(frame, flows, parity)
        meta["hindsight"] = hindsight_summary(days)
        if report is not None:
            classified = classify_quarters(frame, flows, parity, quarters)
            report.update(build_report(quarters, days, classified))
    meta["input_sha256"] = {Path(n).stem: h for n, h in meta["input_sha256"].items()}
    return {"schema_version": SCHEMA_VERSION, **meta}


def write_result(result: dict, out: Path) -> Path:
    """Guard first, then create ``out`` and write; a refusal creates nothing."""
    check_schema(result)
    check_output(result)
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    out.mkdir(parents=True, exist_ok=True)
    path = out / OUT_NAME
    path.write_text(text)
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m twin.audit_private_run", description=__doc__.split("\n\n")[0]
    )
    ap.add_argument(
        "--data",
        default=os.environ.get("TWIN_PRIVATE_DATA"),
        help="private snapshot dir (default: env TWIN_PRIVATE_DATA)",
    )
    ap.add_argument(
        "--out",
        required=True,
        help="output directory outside any git work tree and outside --data",
    )
    ap.add_argument(
        "--terms",
        default=os.environ.get("TWIN_AUDIT_TERMS"),
        help="supplier terms JSON outside the repo (default: env TWIN_AUDIT_TERMS)",
    )
    args = ap.parse_args(argv)
    if not args.data:
        raise SystemExit("--data is required (or env TWIN_PRIVATE_DATA)")
    reason = refuse_out(Path(args.out), Path(args.data))
    if reason:
        raise SystemExit(reason)
    report: dict = {}
    result = build_result(
        Path(args.data), Path(args.terms) if args.terms else None, report
    )
    write_result(result, Path(args.out))
    written = [OUT_NAME]
    if report:
        written += [
            p.name for p in write_report(report, Path(args.out), Path(args.data))
        ]
    print("wrote " + ", ".join(written), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
