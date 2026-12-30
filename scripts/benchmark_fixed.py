#!/usr/bin/env python3
"""Fixed benchmark: input hash check, manifest hash, result-row append and run.

``run`` benchmarks a release tag or commit through the archived harness and
appends one history row. It is tooling only and never runs in CI.
Prints names and hashes only, never file contents or calibration values.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

DEFAULT_MANIFEST = Path("benchmarks/fixed-2026/manifest.json")
DEFAULT_HISTORY = Path("benchmarks/fixed-2026/history.jsonl")
ROW_FIELDS = (
    "version",
    "commit",
    "manifest_hash",
    "manifest_version",
    "eur_per_year",
    "cycles",
    "wear_eur",
    "net_before_wear_eur_per_year",
    "dc_kwh_charged",
    "dc_kwh_discharged",
    "net_eur_by_month",
    "regime",
    "input_hashes",
    "runtime_s",
    "harness_commit",
)
# Optional keys of one annual.totals entry of the harness results.json.
DC_CHARGED_KEY = "dc_kwh_charged"
DC_DISCHARGED_KEY = "dc_kwh_discharged"
MONTHLY_KEY = "net_eur_by_month"
OPTIONAL_KEYS = (DC_CHARGED_KEY, DC_DISCHARGED_KEY, MONTHLY_KEY)
_CHUNK = 1024 * 1024
PINNED_FILES = frozenset(
    {
        "benchmarks/2026-under-2027/results/MANIFEST.md",
        "benchmarks/2026-under-2027/scripts/calibration_source.py",
    }
)
RUNNERS_DIR = "benchmarks/2026-under-2027/runners"
END_SOC_FRAC = "0.5"
PLANNER_NAME = "S3"


def _load(manifest_path: Path) -> dict:
    return json.loads(Path(manifest_path).read_text(encoding="utf-8"))


def canonical_bytes(manifest: dict) -> bytes:
    """The single definition of the canonical manifest form."""
    return json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def manifest_hash(manifest_path: Path) -> str:
    return hashlib.sha256(canonical_bytes(_load(manifest_path))).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def verify_inputs(manifest_path: Path, inputs_dir: Path) -> list[str]:
    """Return the problems found; an empty list means every input matches."""
    inputs = _load(manifest_path).get("inputs", [])
    names = [item["file_name"] for item in inputs]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        return [f"duplicate file_name in manifest: {n}" for n in duplicates]
    root = Path(inputs_dir)
    problems: list[str] = []
    for item in inputs:
        name = item["file_name"]
        matches = sorted(p for p in root.rglob(name) if p.is_file())
        if not matches:
            problems.append(f"missing: {name}")
        elif len(matches) > 1:
            rel = ", ".join(str(p.relative_to(root)) for p in matches)
            problems.append(f"ambiguous: {name} ({len(matches)} matches: {rel})")
        else:
            actual = file_sha256(matches[0])
            if actual != item["sha256"]:
                problems.append(
                    f"differs: {name} (expected {item['sha256']}, got {actual})"
                )
    return problems


def _per_strategy(values: dict | None, strategies) -> dict | None:
    """Null rule: None as a whole when no strategy has a value, else one entry
    per strategy with None for the missing ones. Never 0, never invented."""
    if not values or all(values.get(k) is None for k in strategies):
        return None
    return {k: values.get(k) for k in strategies}


def _net_before_wear(eur_per_year, wear_eur) -> dict | None:
    if not isinstance(eur_per_year, dict) or not isinstance(wear_eur, dict):
        return None
    return _per_strategy(
        {
            k: (
                eur_per_year[k] - wear_eur[k]
                if eur_per_year.get(k) is not None and wear_eur.get(k) is not None
                else None
            )
            for k in eur_per_year
        },
        eur_per_year,
    )


def build_row(
    *,
    version: str,
    commit: str,
    manifest_path: Path,
    eur_per_year: dict,
    cycles: float,
    wear_eur: float,
    runtime_s: float,
    harness_commit: str | None = None,
    dc_kwh_charged: dict | None = None,
    dc_kwh_discharged: dict | None = None,
    net_eur_by_month: dict | None = None,
) -> dict:
    """Build one history row (aggregates and hashes only).

    `eur_per_year[s]` is the net energy cost including wear, in EUR per year
    (lower is better; never a return or savings figure). `cycles`, `wear_eur`
    and the optional fields below are dicts keyed by strategy like it:

    - `net_before_wear_eur_per_year[s] = eur_per_year[s] - wear_eur[s]`: the
      net energy cost before wear. The harness total_cost_eur includes wear
      exactly once, so the wear is subtracted.
    - `dc_kwh_charged[s]`, `dc_kwh_discharged[s]`: battery DC kWh per year.
    - `net_eur_by_month[s]`: {"YYYY-MM": EUR}, net cost including wear.
    - `regime`: copied from the manifest; `input_hashes`: {role: sha256}.

    An optional field no strategy has is None as a whole; one only some
    strategies have is None for the others. Old rows lack these fields.
    """
    manifest = _load(manifest_path)
    if harness_commit is None:
        harness_commit = manifest.get("harness", {}).get("commit")
    return {
        "version": version,
        "commit": commit,
        "manifest_hash": manifest_hash(manifest_path),
        "manifest_version": manifest.get("manifest_version"),
        "eur_per_year": eur_per_year,
        "cycles": cycles,
        "wear_eur": wear_eur,
        "net_before_wear_eur_per_year": _net_before_wear(eur_per_year, wear_eur),
        "dc_kwh_charged": _per_strategy(dc_kwh_charged, eur_per_year),
        "dc_kwh_discharged": _per_strategy(dc_kwh_discharged, eur_per_year),
        "net_eur_by_month": _per_strategy(net_eur_by_month, eur_per_year),
        "regime": manifest.get("regime"),
        "input_hashes": {
            item["role"]: item["sha256"]
            for item in manifest.get("inputs", [])
            if "role" in item
        },
        "runtime_s": runtime_s,
        "harness_commit": harness_commit,
    }


def append_row(row: dict, history_path: Path, manifest_path: Path) -> None:
    """Append one JSON line; refuse a row whose manifest hash is stale."""
    if row.get("manifest_hash") != manifest_hash(manifest_path):
        raise ValueError("row manifest_hash differs from the hash of the manifest")
    line = json.dumps(row, sort_keys=True) + "\n"
    with open(history_path, "a", encoding="utf-8") as handle:
        handle.write(line)


class BenchmarkError(Exception):
    """A refusal or failure of the run; the message is safe to print."""


def default_run_command(argv, cwd=None, env=None):
    """Default command runner: subprocess behind an injectable function."""
    done = subprocess.run(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, check=False)
    return SimpleNamespace(returncode=done.returncode, stdout=done.stdout)


def _git(run_command, repo, *args) -> bytes:
    res = run_command(["git", "-C", str(repo), *args], None, None)
    if res.returncode != 0:
        raise BenchmarkError(f"git {args[0]} failed in {repo}")
    return res.stdout


def check_harness(manifest: dict, harness_dir: Path, run_command) -> None:
    harness = manifest["harness"]
    if not Path(harness_dir).is_dir():
        raise BenchmarkError(
            f"harness dir missing: {harness_dir}. Fetch the archive tag "
            f"{harness.get('archive_tag')} in a fresh `git init` repository "
            "(git init; git fetch --depth 1 <repo-url> refs/tags/<tag>; "
            "git checkout FETCH_HEAD), then apply the calibration pin patch."
        )
    head = _git(run_command, harness_dir, "rev-parse", "HEAD").decode().strip()
    if head != harness["commit"]:
        raise BenchmarkError(
            f"harness HEAD {head} differs from the expected commit {harness['commit']}"
        )
    status = _git(run_command, harness_dir, "status", "--porcelain").decode()
    modified = set()
    for line in status.splitlines():
        if line[:2].strip() != "M":
            modified.add(f"{line[:2]}!{line[3:]}")
        else:
            modified.add(line[3:])
    if modified != PINNED_FILES:
        extra = sorted(modified ^ PINNED_FILES)
        raise BenchmarkError(
            "harness modified files differ from the two pinned files: "
            + ", ".join(extra)
        )
    patch = _git(run_command, harness_dir, "diff")
    actual = hashlib.sha256(patch).hexdigest()
    if actual != harness["pin_patch_sha256"]:
        raise BenchmarkError(
            f"git diff hash {actual} differs from pin_patch_sha256 "
            f"{harness['pin_patch_sha256']}"
        )


def _input_name(manifest: dict, role: str) -> str:
    for item in manifest["inputs"]:
        if item.get("role") == role:
            return item["file_name"]
    raise BenchmarkError(f"manifest has no input with role {role}")


def _input_hash(manifest: dict, role: str) -> str:
    for item in manifest["inputs"]:
        if item.get("role") == role:
            return item["sha256"]
    raise BenchmarkError(f"manifest has no input with role {role}")


def runner_commands(manifest, inputs_dir, planner_commit, planner_repo, work_dir):
    """The four harness command lines, in run order, as (name, argv)."""
    py = sys.executable
    runners = RUNNERS_DIR
    bundle = str(Path(inputs_dir) / _input_name(manifest, "modelled_bundle"))
    joint = str(Path(inputs_dir) / _input_name(manifest, "joint_bundle"))
    work = Path(work_dir)
    # run_variants.py is run without --repo, as in the research; the archived
    # harness could not be inspected for a --repo/--worktree-parent option.
    planner = [
        py,
        f"{runners}/run_continuous_planner.py",
        *("--bundle", bundle),
        *("--out", str(work / "planner")),
        *("--name", PLANNER_NAME),
        *("--planner-ref", planner_commit),
        *("--repo", str(planner_repo)),
        *("--end-soc-frac", END_SOC_FRAC),
        *("--worktree-parent", str(work / "wt" / "planner")),
    ]
    return [
        (
            "ref",
            [
                py,
                f"{runners}/run_continuous.py",
                "--bundle",
                bundle,
                "--out",
                str(work / "ref"),
            ],
        ),
        ("planner", planner),
        (
            "variants",
            [
                py,
                f"{runners}/run_variants.py",
                "--bundle",
                bundle,
                "--out",
                str(work / "variants"),
                "--planner-ref",
                planner_commit,
            ],
        ),
        (
            "joint",
            [
                py,
                f"{runners}/run_joint.py",
                "--bundle",
                joint,
                "--out",
                str(work / "joint"),
            ],
        ),
    ]


def read_results(path: Path, calibration_sha: str) -> dict:
    """Return {name: (eur, cycles, wear)} from one results.json.

    `eur` is total_cost_eur: the net energy cost including wear (lower is
    better; the no-battery strategy has 0.0 cycles and 0.0 wear).
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BenchmarkError(f"cannot read {path}: {type(exc).__name__}") from exc
    if data.get("calibration_sha256") != calibration_sha:
        raise BenchmarkError(f"calibration_sha256 in {path} differs from the manifest")
    totals = (data.get("annual") or {}).get("totals")
    if not isinstance(totals, dict) or not totals:
        raise BenchmarkError(f"missing annual.totals in {path}")
    out = {}
    for name, entry in totals.items():
        try:
            out[name] = (
                entry["total_cost_eur"],
                entry["cycles"],
                entry["wear_eur"],
            )
        except (KeyError, TypeError) as exc:
            raise BenchmarkError(f"incomplete totals for {name} in {path}") from exc
    return out


def read_optional(path: Path, calibration_sha: str) -> dict:
    """Return {name: {key: value|None}} for the optional totals keys."""
    read_results(path, calibration_sha)  # same validation and errors
    totals = json.loads(Path(path).read_text(encoding="utf-8"))["annual"]["totals"]
    out = {}
    for name, entry in totals.items():
        found = {k: entry.get(k) for k in OPTIONAL_KEYS}
        if not isinstance(found[MONTHLY_KEY], dict):
            found[MONTHLY_KEY] = None
        for key in (DC_CHARGED_KEY, DC_DISCHARGED_KEY):
            if isinstance(found[key], bool) or not isinstance(found[key], (int, float)):
                found[key] = None
        out[name] = found
    return out


def baseline_difference(manifest: dict, eur_per_year: dict) -> str:
    base = next(
        (b for b in manifest["baselines"]["beta.117"] if b.get("id") == "planner"),
        None,
    )
    if base is None or PLANNER_NAME not in eur_per_year:
        return "planner baseline difference unavailable"
    value = eur_per_year[PLANNER_NAME]
    diff = value - base["net_eur_per_year"]
    return (
        f"{PLANNER_NAME}: {value:.4f} EUR/yr, baseline beta.117 "
        f"{base['net_eur_per_year']:.4f}, difference {diff:+.4f}"
    )


def registry_hashes(manifest: dict, planner_repo: Path) -> list[str]:
    tariff = manifest.get("tariff_set", {})
    lines = [f"tariff_set.source: {tariff.get('source')} (information)"]
    for key in ("registry_path", "registry_index_path"):
        path = Path(planner_repo) / tariff.get(key, "")
        got = file_sha256(path) if path.is_file() else "unavailable"
        lines.append(f"planner {key}: sha256 {got}")
    for ver, rec in tariff.get("versions", {}).items():
        lines.append(
            f"manifest {ver}: registry {rec['registry_sha256']} "
            f"index {rec['registry_index_sha256']}"
        )
    return lines


def run_benchmark(
    *,
    manifest_path,
    inputs_dir,
    harness_dir,
    planner_ref,
    planner_repo,
    work_dir,
    history_path=DEFAULT_HISTORY,
    run_command=default_run_command,
    clock=time.monotonic,
    out=print,
) -> dict:
    problems = verify_inputs(manifest_path, inputs_dir)
    if problems:
        raise BenchmarkError("verify failed: " + "; ".join(problems))
    return _run_after_verify(
        manifest_path=manifest_path,
        inputs_dir=inputs_dir,
        harness_dir=harness_dir,
        planner_ref=planner_ref,
        planner_repo=planner_repo,
        work_dir=work_dir,
        history_path=history_path,
        run_command=run_command,
        clock=clock,
        out=out,
    )


def _run_after_verify(
    *,
    manifest_path,
    inputs_dir,
    harness_dir,
    planner_ref,
    planner_repo,
    work_dir,
    history_path,
    run_command,
    clock,
    out,
) -> dict:
    manifest = _load(manifest_path)
    # The runners start with the harness as cwd, so every path they receive
    # must be absolute.
    inputs_dir = Path(inputs_dir).resolve()
    planner_repo = Path(planner_repo).resolve()
    check_harness(manifest, harness_dir, run_command)
    commit = (
        _git(run_command, planner_repo, "rev-parse", f"{planner_ref}^{{commit}}")
        .decode()
        .strip()
    )
    calibration_sha = _input_hash(manifest, "calibration")
    env = dict(os.environ)
    env["BENCH_CALIBRATION"] = str(
        Path(inputs_dir) / _input_name(manifest, "calibration")
    )
    work = Path(work_dir).resolve()
    started = clock()
    results: dict = {}
    optional: dict = {}
    commands = runner_commands(manifest, inputs_dir, commit, planner_repo, work)
    for name, argv in commands:
        res = run_command(argv, str(harness_dir), env)
        if res.returncode != 0:
            raise BenchmarkError(f"runner {name} failed with exit {res.returncode}")
        for strategy, values in read_results(
            work / name / "results.json", calibration_sha
        ).items():
            if strategy in results:
                raise BenchmarkError(f"strategy {strategy} occurs in two result files")
            results[strategy] = values
        optional.update(read_optional(work / name / "results.json", calibration_sha))
    runtime = clock() - started
    row = build_row(
        version=planner_ref,
        commit=commit,
        manifest_path=manifest_path,
        eur_per_year={k: v[0] for k, v in results.items()},
        cycles={k: v[1] for k, v in results.items()},
        wear_eur={k: v[2] for k, v in results.items()},
        runtime_s=runtime,
        **{
            key: {k: optional.get(k, {}).get(key) for k in results}
            for key in OPTIONAL_KEYS
        },
    )
    append_row(row, history_path, manifest_path)
    out(f"row appended for {planner_ref} ({commit})")
    out(baseline_difference(manifest, row["eur_per_year"]))
    for line in registry_hashes(manifest, planner_repo):
        out(line)
    return row


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fixed benchmark bookkeeping")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="check input files against the manifest")
    verify.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    verify.add_argument("--inputs-dir", type=Path, required=True)
    mhash = sub.add_parser("manifest-hash", help="print the canonical manifest hash")
    mhash.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    run = sub.add_parser("run", help="benchmark a tag or commit and append a row")
    run.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    run.add_argument("--inputs-dir", type=Path, required=True)
    run.add_argument("--harness-dir", type=Path, required=True)
    run.add_argument("--planner-ref", required=True)
    run.add_argument("--planner-repo", type=Path, required=True)
    run.add_argument("--work-dir", type=Path, required=True)
    run.add_argument("--history", type=Path, default=DEFAULT_HISTORY)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "manifest-hash":
        print(manifest_hash(args.manifest))
        return 0
    if args.command == "run":
        try:
            run_benchmark(
                manifest_path=args.manifest,
                inputs_dir=args.inputs_dir,
                harness_dir=args.harness_dir,
                planner_ref=args.planner_ref,
                planner_repo=args.planner_repo,
                work_dir=args.work_dir,
                history_path=args.history,
            )
        except BenchmarkError as exc:
            print(f"error: {exc}")
            return 1
        return 0
    problems = verify_inputs(args.manifest, args.inputs_dir)
    for problem in problems:
        print(problem)
    if problems:
        return 1
    print("ok: all inputs match the manifest")
    return 0


if __name__ == "__main__":
    sys.exit(main())
