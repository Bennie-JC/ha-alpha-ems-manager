"""Guarded wrapper for a contract comparison on PRIVATE data (the comparison itself is injected).

    run_guarded(compare, data, out, input_names)

``out`` is refused before ``data`` is opened: it must lie outside any git work tree (symlinks resolved) and
outside the data directory. The comparison result must match ``CONTRACT_ALLOWED_KEYS`` exactly and pass
``private_run.check_output``; only that aggregate table is written. Errors name a path, never a value
(lesson fd8e09e5). The comparison is a plain callable, so this module does not import the package.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from .ems_private_run import _is_hex64, refuse_out, walk_schema
from .private_data import sha256_file
from .private_run import check_output

SCHEMA_VERSION = 1
OUT_NAME = "contract_summary.json"
MAX_CONTRACTS = 12  # walk_schema caps every row list at 12
INPUT_KEYS = ("prices", "load", "pv", "config")
ROW_KEYS = (
    "scenario",
    "total_high_eur",
    "total_low_eur",
)  # numeric only; scenario is an index, not a name
CONTRACT_ALLOWED_KEYS = {
    "schema_version": None,
    "input_sha256": dict.fromkeys(INPUT_KEYS),
    "contracts": ROW_KEYS,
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
) -> Path:
    """Run ``compare(data)`` and write the validated aggregates to ``out/contract_summary.json``.

    ``inputs`` maps a fixed input name (see ``INPUT_KEYS``) to a file below ``data``; their sha256 is recorded.
    ``compare`` returns ``{"contracts": [...]}``; schema version and hashes are added here.
    """
    data, out = Path(data), Path(out)
    reason = refuse_out(out, data)  # before anything below touches ``data``
    if reason:
        raise ValueError(reason)
    hashes = {}
    for name, rel in (inputs or {}).items():
        if name not in INPUT_KEYS:
            raise ValueError("unknown input name")
        hashes[name] = sha256_file(data / rel)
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
