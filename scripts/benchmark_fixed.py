#!/usr/bin/env python3
"""Fixed benchmark: input hash check, manifest hash, result-row append, run, compare.

``run`` benchmarks a release tag or commit through the archived harness and
appends one history row. It is tooling only and never runs in CI.
Prints names and hashes only, never file contents or calibration values.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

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
    "row_schema",
    "missed_eur_by_cause",
    "forecast_mae_by_horizon",
    "learning",
    "levels",
    "corrected",
)
ROW_SCHEMA = 2
# Optional, schema-versioned blocks of a row: scalar or flat dict of scalars.
BLOCK_KEYS = (
    "missed_eur_by_cause",
    "forecast_mae_by_horizon",
    "learning",
    "levels",
)
FORECAST_KINDS = ("load", "pv", "airco", "ev", "price")
LEAD_BUCKETS = ("h0_1", "h1_6", "h6_24", "h24_plus")
# Per-strategy figures: {strategy: scalar} dicts, read for PLANNER_NAME.
STRATEGY_FIGURES = (
    "eur_per_year",
    "cycles",
    "wear_eur",
    "net_before_wear_eur_per_year",
    "dc_kwh_charged",
    "dc_kwh_discharged",
)
SCALAR_FIELDS = (
    "version",
    "commit",
    "manifest_hash",
    "manifest_version",
    "runtime_s",
    "harness_commit",
    "corrected",
)
# The one list of canonical figure names. A name is a top-level figure or
# `block.key`; `<cause>` and `<item>` are slugs [a-z][a-z0-9_]*, `<forecast>`
# one of FORECAST_KINDS and `<lead_bucket>` one of LEAD_BUCKETS.
FIGURE_NAMES = (
    *STRATEGY_FIGURES,
    "runtime_s",
    "missed_eur_by_cause.<cause>",
    "forecast_mae_by_horizon.<forecast>_<lead_bucket>_mae",
    "learning.<item>_effect_eur",
    "learning.<item>_degradation",
    "levels.theoretical_eur_per_year",
    "levels.simulated_eur_per_year",
    "levels.realised_eur_per_year",
    "levels.gap_theoretical_simulated_eur",
    "levels.gap_simulated_realised_eur",
)
_SLUG = "[a-z][a-z0-9_]*"
_PLACEHOLDERS = {
    "<cause>": _SLUG,
    "<item>": _SLUG,
    "<forecast>": "(?:" + "|".join(FORECAST_KINDS) + ")",
    "<lead_bucket>": "(?:" + "|".join(LEAD_BUCKETS) + ")",
}
_MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])\Z")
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
NO_BATTERY_NAME = "S0"
SELF_CONSUMPTION_NAME = "S1"
ASSUMED_FIELDS = (
    "wear_eur",
    "eur_per_year",
    "net_before_wear_eur_per_year",
    "net_eur_by_month",
    "net_eur_by_quarter",
)
MEASURED_FIELDS = ("cycles", "dc_kwh_charged", "dc_kwh_discharged", "runtime_s")
ASSUMED_LABEL = "assumed (wear tariff)"
MEASURED_LABEL = "measured"
NOT_AVAILABLE = "not available"
REQUIRED_STRATEGY_FIELDS = ("eur_per_year", "cycles", "wear_eur")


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


def _template_regex(template: str) -> re.Pattern:
    out = re.escape(template)
    for key, pattern in _PLACEHOLDERS.items():
        out = out.replace(re.escape(key), pattern)
    return re.compile(out + r"\Z")


_FIGURE_PATTERNS = tuple((t, _template_regex(t)) for t in FIGURE_NAMES)


def match_figure(name: str) -> str | None:
    """Return the FIGURE_NAMES template that `name` matches, or None."""
    if not isinstance(name, str):
        return None
    for template, pattern in _FIGURE_PATTERNS:
        if pattern.match(name):
            return template
    return None


def figure_value(row: dict, name: str):
    """Stored value of a figure in a row, or None when absent.

    A per-strategy figure returns the value of PLANNER_NAME."""
    if match_figure(name) is None:
        return None
    if "." in name:
        block, key = name.split(".", 1)
        values = row.get(block)
        return values.get(key) if isinstance(values, dict) else None
    value = row.get(name)
    if name in STRATEGY_FIGURES:
        return value.get(PLANNER_NAME) if isinstance(value, dict) else None
    return value


def _is_scalar(value) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _flat_scalars(value) -> bool:
    return isinstance(value, dict) and all(_is_scalar(v) for v in value.values())


def validate_row(row: dict) -> None:
    """Raise ValueError for a row that is not a valid history row.

    Rows without `row_schema` (the old form) are valid. Only aggregates are
    allowed: scalars, flat dicts, and the nested `net_eur_by_month`."""
    if not isinstance(row, dict):
        raise ValueError("row must be a dict")
    unknown = sorted(set(row) - set(ROW_FIELDS))
    if unknown:
        raise ValueError(f"row has unknown fields: {', '.join(unknown)}")
    schema = row.get("row_schema")
    if schema is not None and (
        isinstance(schema, bool) or not isinstance(schema, int) or schema < 1
    ):
        raise ValueError("row_schema must be a positive integer")
    for field in STRATEGY_FIGURES:
        value = row.get(field)
        if not (_is_scalar(value) or _flat_scalars(value)):
            raise ValueError(f"{field} must be a scalar or a flat dict of scalars")
    months = row.get("net_eur_by_month")
    if months is not None:
        if not isinstance(months, dict):
            raise ValueError("net_eur_by_month must be a dict per strategy")
        for per_month in months.values():
            ok = per_month is None or (
                isinstance(per_month, dict)
                and all(
                    _MONTH.match(str(k))
                    and isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    for k, v in per_month.items()
                )
            )
            if not ok:
                raise ValueError(
                    "net_eur_by_month must hold {YYYY-MM: number} per strategy"
                )
    if not _is_scalar(row.get("regime")):
        raise ValueError("regime must be a scalar")
    hashes = row.get("input_hashes")
    if hashes is not None and not (
        _flat_scalars(hashes) and all(isinstance(v, str) for v in hashes.values())
    ):
        raise ValueError("input_hashes must be a flat dict of hashes")
    for field in SCALAR_FIELDS:
        if not _is_scalar(row.get(field)):
            raise ValueError(f"{field} must be a scalar")
    for block in BLOCK_KEYS:
        value = row.get(block)
        if value is None or _is_scalar(value):
            continue
        if not _flat_scalars(value):
            raise ValueError(f"{block} must be a scalar or a flat dict of scalars")
        for key in value:
            if match_figure(f"{block}.{key}") is None:
                raise ValueError(f"{block}.{key} is not a known figure name")


def read_overlay_days(path: Path | None) -> list[str]:
    """ISO days with a usable correction in the private overlay file.

    Same file as the integration (`{"entries": [{"day": ..., ...}]}`). A missing
    path, missing or invalid file gives no days: the benchmark then reads raw
    values. A withdrawn entry counts as overlaid (its value never counts).
    """
    if path is None:
        return []
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))["entries"]
        days = {
            e["day"]
            for e in entries
            if isinstance(e, dict) and isinstance(e.get("day"), str)
        }
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return sorted(days)


def build_row(
    *,
    version: str,
    commit: str,
    manifest_path: Path,
    eur_per_year: dict,
    cycles: dict | float,
    wear_eur: dict | float,
    runtime_s: float,
    harness_commit: str | None = None,
    dc_kwh_charged: dict | None = None,
    dc_kwh_discharged: dict | None = None,
    net_eur_by_month: dict | None = None,
    missed_eur_by_cause: dict | None = None,
    forecast_mae_by_horizon: dict | None = None,
    learning: dict | None = None,
    levels: dict | None = None,
    overlay_days: list | None = None,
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

    `row_schema` is ROW_SCHEMA. The blocks `missed_eur_by_cause`,
    `forecast_mae_by_horizon`, `learning` and `levels` are flat dicts of
    aggregates keyed per FIGURE_NAMES; a block that is not given is None.

    `corrected` is True when the figures were read through the correction
    overlay (`overlay_days`, see `read_overlay_days`), else None. Only the
    flag is stored, never the overlay numbers.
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
        "row_schema": ROW_SCHEMA,
        "missed_eur_by_cause": missed_eur_by_cause or None,
        "forecast_mae_by_horizon": forecast_mae_by_horizon or None,
        "learning": learning or None,
        "levels": levels or None,
        "corrected": True if overlay_days else None,
    }


def append_row(row: dict, history_path: Path, manifest_path: Path) -> None:
    """Append one JSON line; refuse a row whose manifest hash is stale."""
    if row.get("manifest_hash") != manifest_hash(manifest_path):
        raise ValueError("row manifest_hash differs from the hash of the manifest")
    validate_row(row)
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
    overlay_path=None,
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
        overlay_path=overlay_path,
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
    overlay_path=None,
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
    extra: dict[str, Any] = {
        key: {k: optional.get(k, {}).get(key) for k in results} for key in OPTIONAL_KEYS
    }
    row = build_row(
        version=planner_ref,
        commit=commit,
        manifest_path=manifest_path,
        eur_per_year={k: v[0] for k, v in results.items()},
        cycles={k: v[1] for k, v in results.items()},
        wear_eur={k: v[2] for k, v in results.items()},
        runtime_s=runtime,
        overlay_days=read_overlay_days(overlay_path),
        **extra,
    )
    append_row(row, history_path, manifest_path)
    out(f"row appended for {planner_ref} ({commit})")
    out(baseline_difference(manifest, row["eur_per_year"]))
    for line in registry_hashes(manifest, planner_repo):
        out(line)
    return row


def load_version_row(history_path: Path, version: str) -> dict:
    """Latest history row of `version`; BenchmarkError when there is none."""
    found = None
    if Path(history_path).exists():
        with open(history_path, encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                row = json.loads(line)
                if row.get("version") == version:
                    found = row
    if found is None:
        raise BenchmarkError(f"no history row for version {version}")
    return found


def advantage_eur_per_year(row: dict, reference: str, strategy: str) -> float | None:
    """Cost difference `cost(reference) - cost(strategy)` in EUR per year.

    Positive means the strategy is cheaper. The costs are `eur_per_year`
    entries: net energy cost including wear, same period and same tariffs
    within one row. For reference S1 (default self-consumption) this is the
    same definition as the shared self-consumption saving of the integration
    (#5196): net cost including wear of the reference minus that of the
    strategy. The shared function works on ledger rows at runtime and is not
    importable from this tooling script, so no second saving calculation is
    added: this is the same difference of the two cost figures, pinned by a
    test on sign and basis.
    """
    costs = row.get("eur_per_year") or {}
    ref, own = costs.get(reference), costs.get(strategy)
    if ref is None or own is None:
        return None
    return ref - own


def _check_strategy(row: dict, strategy: str) -> None:
    for field in REQUIRED_STRATEGY_FIELDS:
        values = row.get(field)
        if not isinstance(values, dict) or strategy not in values:
            raise BenchmarkError(
                f"strategy {strategy} missing in {field} of row {row.get('version')}"
            )


def _pick(row: dict, field: str, strategy: str):
    values = row.get(field)
    if not isinstance(values, dict):
        return None
    return values.get(strategy)


def _months(row: dict, strategy: str) -> dict:
    months = _pick(row, MONTHLY_KEY, strategy)
    return months if isinstance(months, dict) else {}


def _quarters(row: dict, strategy: str) -> dict:
    """{"YYYY-Qn": sum of its three months, or None when a month is null}."""
    months = _months(row, strategy)
    out: dict = {}
    for key in sorted(months):
        year, _, month = key.partition("-")
        out.setdefault(f"{year}-Q{(int(month) - 1) // 3 + 1}", None)
    for quarter in out:
        year, q = quarter.split("-Q")
        keys = [f"{year}-{m:02d}" for m in range(3 * int(q) - 2, 3 * int(q) + 1)]
        vals = [months.get(k) for k in keys]
        out[quarter] = None if any(v is None for v in vals) else sum(vals)
    return out


def _fmt(value) -> str:
    if value is None:
        return NOT_AVAILABLE
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def _delta(a, b) -> str:
    if a is None or b is None:
        return NOT_AVAILABLE
    return f"{b - a:+.4f}"


def _line(label, a, b, basis) -> str:
    return f"| {label} | {_fmt(a)} | {_fmt(b)} | {_delta(a, b)} | {basis} |"


PLANNER_PKG = "custom_components/alpha_ems_manager/ems"
PLANNER_SCOPE = (
    f"{PLANNER_PKG}/optimizer",
    f"{PLANNER_PKG}/assets",
    f"{PLANNER_PKG}/forecast",
    f"{PLANNER_PKG}/tariffs",
    f"{PLANNER_PKG}/emergency_reserve/shortfall.py",
)
# The planner files the harness loads: the modules it imports
# (ems.optimizer.model, ems.optimizer.terminal, ems.assets.battery,
# ems.assets.pv; planner_versions.py:126-131 in archive tag
# archive/benchmark-2026-final-20261229) plus what those import. Derived once
# from those imports, not measured: a file imported indirectly can be missing.
HARNESS_EXERCISED = frozenset(
    {
        f"{PLANNER_PKG}/optimizer/model.py",
        f"{PLANNER_PKG}/optimizer/terminal.py",
        f"{PLANNER_PKG}/assets/battery.py",
        f"{PLANNER_PKG}/assets/pv.py",
        f"{PLANNER_PKG}/assets/load.py",
        f"{PLANNER_PKG}/emergency_reserve/shortfall.py",
    }
)
EXERCISED_LABEL = "exercised by the benchmark"
NOT_EXERCISED_LABEL = "not exercised by the benchmark"


def changed_files(run_command, repo, from_commit, to_commit) -> list[str]:
    """Files changed between two commits inside PLANNER_SCOPE (read-only git)."""
    if not from_commit or not to_commit:
        raise BenchmarkError("row commit missing: changed planner files unknown")
    out = _git(
        run_command,
        repo,
        "diff",
        "--name-only",
        from_commit,
        to_commit,
        "--",
        *PLANNER_SCOPE,
    )
    return sorted(x for x in out.decode().splitlines() if x.strip())


def classify(files) -> list[tuple[str, bool]]:
    """(file, exercised by the harness) per file, in the given order."""
    return [(f, f in HARNESS_EXERCISED) for f in files]


def equal_verdict(from_row: dict, to_row: dict, strategy: str, files) -> str | None:
    """Verdict line when the results are equal; None when they differ."""
    for field in ("eur_per_year", "cycles"):
        a, b = _pick(from_row, field, strategy), _pick(to_row, field, strategy)
        if a is None or b is None or a != b:
            return None
    if any(exercised for _, exercised in classify(files)):
        return "equal despite changed exercised files"
    return (
        "expected equal: no exercised file changed "
        "(not proof that the change is neutral)"
    )


def planner_files_section(
    from_row: dict, to_row: dict, strategy: str, planner_repo, run_command
) -> list[str]:
    if planner_repo is None:
        return ["", f"Changed planner files: {NOT_AVAILABLE}"]
    files = changed_files(
        run_command, planner_repo, from_row.get("commit"), to_row.get("commit")
    )
    lines = ["", "Changed planner files:"]
    for name, exercised in classify(files):
        label = EXERCISED_LABEL if exercised else NOT_EXERCISED_LABEL
        lines.append(f"- {name}: {label}")
    if not files:
        lines.append("- none")
    verdict = equal_verdict(from_row, to_row, strategy, files)
    if verdict:
        lines += ["", verdict]
    return lines


def compare_rows(
    from_row: dict,
    to_row: dict,
    strategy: str = PLANNER_NAME,
    allow_manifest_change: bool = False,
    planner_repo=None,
    run_command=default_run_command,
) -> str:
    """Markdown table of two history rows for one strategy; delta = to - from.

    Refuses (BenchmarkError) on a different regime, manifest hash or input
    hash, and on a row lacking the strategy. `allow_manifest_change` lifts
    only the manifest hash refusal and the input hash refusal that follows
    from it; the regime refusal stays.
    """
    for row in (from_row, to_row):
        for field in ("regime", "input_hashes", "manifest_hash"):
            if row.get(field) is None:
                raise BenchmarkError(
                    f"{field} missing in row {row.get('version')}: "
                    "comparability cannot be proven"
                )
    if from_row["regime"] != to_row["regime"]:
        raise BenchmarkError("regime differs between the two rows")
    manifest_changed = from_row["manifest_hash"] != to_row["manifest_hash"]
    if manifest_changed and not allow_manifest_change:
        raise BenchmarkError("manifest_hash differs between the two rows")
    f_in, t_in = from_row["input_hashes"], to_row["input_hashes"]
    differing = sorted(r for r in set(f_in) | set(t_in) if f_in.get(r) != t_in.get(r))
    if differing and not (manifest_changed and allow_manifest_change):
        raise BenchmarkError(f"input_hashes differ for role {', '.join(differing)}")
    _check_strategy(from_row, strategy)
    _check_strategy(to_row, strategy)

    lines = [
        f"# Fixed benchmark: {from_row['version']} -> {to_row['version']}",
        "",
        f"Strategy: {strategy}",
        f"Regime: {from_row['regime']}",
        "Other regimes: not available",
    ]
    if manifest_changed:
        lines.append(
            f"MANIFEST CHANGED: {from_row['manifest_hash']} -> "
            f"{to_row['manifest_hash']}"
        )
        lines.append(f"Differing input roles: {', '.join(differing) or 'none'}")
    lines += [
        f"Manifest hash: {from_row['manifest_hash']} -> {to_row['manifest_hash']}",
        f"Manifest version: {from_row.get('manifest_version')} -> "
        f"{to_row.get('manifest_version')}",
        "Input hashes:",
    ]
    for role in sorted(set(f_in) | set(t_in)):
        lines.append(f"- {role}: {f_in.get(role)} -> {t_in.get(role)}")
    lines += [
        "",
        "Net energy cost is in EUR/yr: lower is better. Delta = to - from.",
        "",
        f"| Metric | {from_row['version']} | {to_row['version']} | Delta | Basis |",
        "| --- | --- | --- | --- | --- |",
    ]
    rows = [
        ("Net energy cost before wear (EUR/yr)", "net_before_wear_eur_per_year"),
        ("Net energy cost including wear (EUR/yr)", "eur_per_year"),
        ("Cycles", "cycles"),
        ("Wear (EUR)", "wear_eur"),
        ("DC kWh charged", "dc_kwh_charged"),
        ("DC kWh discharged", "dc_kwh_discharged"),
    ]
    for label, field in rows:
        basis = ASSUMED_LABEL if field in ASSUMED_FIELDS else MEASURED_LABEL
        lines.append(
            _line(
                label,
                _pick(from_row, field, strategy),
                _pick(to_row, field, strategy),
                basis,
            )
        )
    for label, fn in (("Net per month", _months), ("Net per quarter", _quarters)):
        f_vals, t_vals = fn(from_row, strategy), fn(to_row, strategy)
        if not f_vals and not t_vals:
            lines.append(_line(label, None, None, ASSUMED_LABEL))
        for period in sorted(set(f_vals) | set(t_vals)):
            lines.append(
                _line(
                    f"{label} {period}",
                    f_vals.get(period),
                    t_vals.get(period),
                    ASSUMED_LABEL,
                )
            )
    for label, reference in (
        ("Advantage versus no battery (S0)", NO_BATTERY_NAME),
        ("Advantage versus self-consumption (S1)", SELF_CONSUMPTION_NAME),
    ):
        lines.append(
            _line(
                f"{label}, cost({reference}) - cost({strategy}) (EUR/yr)",
                advantage_eur_per_year(from_row, reference, strategy),
                advantage_eur_per_year(to_row, reference, strategy),
                ASSUMED_LABEL,
            )
        )
    lines.append(
        _line(
            "Runtime (s)",
            from_row.get("runtime_s"),
            to_row.get("runtime_s"),
            MEASURED_LABEL,
        )
    )
    lines += planner_files_section(
        from_row, to_row, strategy, planner_repo, run_command
    )
    return "\n".join(lines) + "\n"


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
    run.add_argument("--overlay", type=Path, default=None)
    cmp_ = sub.add_parser("compare", help="markdown table of two versions")
    cmp_.add_argument("--from", dest="from_version", required=True)
    cmp_.add_argument("--to", dest="to_version", required=True)
    cmp_.add_argument("--strategy", default=PLANNER_NAME)
    cmp_.add_argument("--allow-manifest-change", action="store_true")
    cmp_.add_argument("--history", type=Path, default=DEFAULT_HISTORY)
    cmp_.add_argument("--output", type=Path, default=None)
    cmp_.add_argument("--planner-repo", type=Path, default=None)
    gate = sub.add_parser(
        "gate", help="compare per-day net EUR with and without a correction"
    )
    gate.add_argument("--baseline", type=Path, required=True)
    gate.add_argument("--corrected", type=Path, required=True)
    gate.add_argument("--label", required=True)
    gate.add_argument("--output", type=Path, default=None)
    return parser


def _load_gate_module() -> Any:
    import importlib.util

    path = Path(__file__).resolve().with_name("benchmark_shadow_gate.py")
    spec = importlib.util.spec_from_file_location("benchmark_shadow_gate", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "manifest-hash":
        print(manifest_hash(args.manifest))
        return 0
    if args.command == "gate":
        gate = _load_gate_module()
        try:
            line = gate.evaluate_gate(
                gate.load_results(args.baseline),
                gate.load_results(args.corrected),
                label=args.label,
            )
        except gate.GateError as exc:
            print(f"error: {exc}")
            return 1
        gate.append_gate_line(line, args.output or gate.DEFAULT_GATE_HISTORY)
        print(json.dumps(line, sort_keys=True))
        return 0
    if args.command == "compare":
        try:
            text = compare_rows(
                load_version_row(args.history, args.from_version),
                load_version_row(args.history, args.to_version),
                strategy=args.strategy,
                allow_manifest_change=args.allow_manifest_change,
                planner_repo=args.planner_repo,
                run_command=default_run_command,
            )
        except BenchmarkError as exc:
            print(f"error: {exc}")
            return 1
        print(text, end="")
        if args.output:
            args.output.write_text(text, encoding="utf-8")
        return 0
    if args.command == "run":
        try:
            run_benchmark(
                manifest_path=args.manifest,
                inputs_dir=args.inputs_dir,
                harness_dir=args.harness_dir,
                planner_ref=args.planner_ref,
                planner_repo=args.planner_repo,
                run_command=default_run_command,
                work_dir=args.work_dir,
                history_path=args.history,
                overlay_path=args.overlay,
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
