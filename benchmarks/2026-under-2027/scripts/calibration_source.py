"""Where the canonical 2026 calibration comes from: a file OUTSIDE git.

The calibration holds the installation's specifications (battery, inverter,
grid limit, efficiencies, reserve, wear, EV and boiler), which is household data
(decisions D-0487/D-0488), so the repository keeps only the fictional
``config/calibration.example.json`` that documents the structure. The real file
is passed with ``--calibration <path>`` or the ``BENCH_CALIBRATION`` environment
variable and identified by its sha256, pinned below, so a run still proves it
used exactly the file behind the committed results.

Results keep naming the file ``config/calibration.2026.json`` (its former place
in this folder): re-runs then reproduce the committed files byte for byte. The
sha256 is the identity, the name is only a label.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

_BASE = Path(__file__).resolve().parents[1]
_REPO = _BASE.parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from tools.simulation.privacy import inside_git_tree  # noqa: E402

ENV_VAR = "BENCH_CALIBRATION"
CANONICAL_SHA256 = "1c265280e210803767d3c1f2f32da7a43cc945d39ea6d0833dc0cf3ea40638ff"
CANONICAL_REL = "config/calibration.2026.json"  # label, relative to this folder
CANONICAL_LABEL = f"benchmarks/2026-under-2027/{CANONICAL_REL}"  # repo-relative label
EXAMPLE = _BASE / "config" / "calibration.example.json"

_HOW = (
    f"pass --calibration <path> or set {ENV_VAR}=<path> to the canonical "
    f"calibration file (sha256 {CANONICAL_SHA256}); it holds installation "
    "specifications and is kept outside git; config/calibration.example.json "
    "shows its structure with fictional values"
)


class CalibrationError(SystemExit):
    """A missing or wrong calibration file; exits a script with the message."""


def sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def given(path: Path | str | None = None) -> Path:
    """The calibration path from ``path`` (``--calibration``) or ``BENCH_CALIBRATION``.

    Any calibration is accepted (e.g. the example in tests); the file must exist.
    """
    raw = path if path not in (None, "") else os.environ.get(ENV_VAR, "")
    if not raw:
        raise CalibrationError(f"no calibration file given: {_HOW}")
    p = Path(raw).expanduser()
    if not p.is_file():
        raise CalibrationError(f"calibration file {p} does not exist: {_HOW}")
    return p


def canonical(path: Path | str | None = None) -> Path:
    """Like ``given`` but the bytes must hash to ``CANONICAL_SHA256`` and the file
    must live outside any git tree (so it cannot be committed by accident)."""
    p = given(path)
    digest = sha256(p)
    if digest != CANONICAL_SHA256:
        raise CalibrationError(
            f"calibration file {p} has sha256 {digest}, not the canonical "
            f"{CANONICAL_SHA256} ({CANONICAL_REL}): {_HOW}"
        )
    if inside_git_tree(p):
        raise CalibrationError(
            f"calibration file {p} is inside a git tree; keep it outside the "
            "repository (household data, D-0487)"
        )
    return p


def find() -> Path | None:
    """The canonical file from ``BENCH_CALIBRATION`` if it is set and valid, else
    None (tests that need the real calibration skip without it)."""
    try:
        return canonical(None)
    except CalibrationError:
        return None


def label(path: Path | str, repo: Path | str = _REPO) -> str | None:
    """Name recorded in results: ``CANONICAL_LABEL`` for the canonical bytes, the
    repo-relative path for a file inside the repository, else None."""
    if sha256(path) == CANONICAL_SHA256:
        return CANONICAL_LABEL
    try:
        return Path(path).resolve().relative_to(Path(repo).resolve()).as_posix()
    except ValueError:
        return None
