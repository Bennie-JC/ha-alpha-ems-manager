"""CLI: ``python -m tools.simulation.run --bundle PATH --out DIR --seed N ...``."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from . import assumptions as asm
from .bundle import BundleError, bundle_record, load_bundle
from .privacy import PrivacyError, check_out_path, check_sim_output
from .replan import DEFAULT_TIME_LIMIT_S, ReplanError, run_replan


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m tools.simulation.run")
    p.add_argument("--bundle", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    asm.add_arguments(p)
    p.set_defaults(horizon_h=48)
    p.add_argument("--noise-sigma", type=float, default=0.0)
    p.add_argument("--max-hours", type=int, default=None)
    p.add_argument("--time-limit-s", type=float, default=DEFAULT_TIME_LIMIT_S)
    return p


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["beta113_vs_beta112"]:  # scenario registration
        from .scenarios import beta113_vs_beta112

        return beta113_vs_beta112.main(args[1:])
    p = parser()
    ns = p.parse_args(argv)
    try:
        assumptions = asm.from_args(ns)
        check_out_path(ns.out)
        if ns.noise_sigma < 0 or (ns.max_hours is not None and ns.max_hours < 1):
            p.error("--noise-sigma must be >= 0 and --max-hours >= 1")
        bundle = load_bundle(ns.bundle)
        outcome = run_replan(
            bundle,
            assumptions,
            noise_sigma=ns.noise_sigma,
            max_hours=ns.max_hours,
            time_limit_s=ns.time_limit_s,
        )
        ns.out.mkdir(parents=True, exist_ok=True)
        assumptions_path = ns.out / "assumptions.json"
        asm.write_assumptions(assumptions, assumptions_path)
        payload = {
            **bundle_record(bundle),
            "schema_version": asm.SCHEMA_VERSION,
            "assumptions_sha256": hashlib.sha256(
                assumptions_path.read_bytes()
            ).hexdigest(),
            "horizon_h": assumptions.horizon_h,
            "seed": assumptions.seed,
            "noise_sigma": ns.noise_sigma,
            "max_hours": ns.max_hours,
            "results": outcome["results"],
        }
        check_sim_output(payload)
        (ns.out / "results.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except (asm.AssumptionsError, BundleError, ReplanError, PrivacyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
