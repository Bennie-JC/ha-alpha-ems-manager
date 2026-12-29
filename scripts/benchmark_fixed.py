#!/usr/bin/env python3
"""Fixed benchmark: input hash check, manifest hash and result-row append.

Verification and bookkeeping half only; the run orchestration lives elsewhere.
Prints names and hashes only, never file contents or calibration values.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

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
    "runtime_s",
    "harness_commit",
)
_CHUNK = 1024 * 1024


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
) -> dict:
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fixed benchmark bookkeeping")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="check input files against the manifest")
    verify.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    verify.add_argument("--inputs-dir", type=Path, required=True)
    mhash = sub.add_parser("manifest-hash", help="print the canonical manifest hash")
    mhash.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "manifest-hash":
        print(manifest_hash(args.manifest))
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
